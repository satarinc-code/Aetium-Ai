"""งานเบื้องหลังที่ยาวหลายนาที-หลายชั่วโมง (background tasks)

สั่ง "ไปทำ X แล้วแจ้งเมื่อเสร็จ" -> งานเข้าคิว ทำทีละงาน (ประหยัด CPU/RAM) ผู้ใช้ปิดหน้าเว็บได้
- สถานะ: queued / running / waiting (รอยืนยัน) / done / failed / cancelled
- บันทึกจุดพัก (ประวัติแชต/ความคืบหน้า) ทุกขั้น เปิดโปรแกรมใหม่แล้วทำต่อจากจุดเดิม
- ถึงขั้นที่ต้องยืนยัน: หยุดรอ แจ้งเตือน ผู้ใช้เปิดแชตของงานแล้วกดอนุมัติ
ชนิดงาน: chat (งานทั่วไปผ่าน agent), research (ค้นคว้าเชิงลึกโหมดฟรี), transcribe (ถอดเสียงประชุม + สรุป)
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
import uuid

import config
import db

log = logging.getLogger("aetium.tasks")
_q: "queue.Queue[str]" = queue.Queue()
_cancel: set[str] = set()
_started = False


class Cancelled(Exception):
    pass


# ---------------- ฐานข้อมูล ----------------
def create(uid: int, title: str, prompt: str, kind: str = "chat", payload: dict | None = None) -> dict:
    tid = uuid.uuid4().hex[:16]
    now = db.now_iso()
    with db.conn() as c:
        c.execute("INSERT INTO tasks(id,user_id,title,prompt,kind,status,checkpoint,created_at,updated_at) "
                  "VALUES (?,?,?,?,?,?,?,?,?)",
                  (tid, uid, title[:200], prompt, kind, "queued", json.dumps(payload or {}, ensure_ascii=False), now, now))
    if config.TASK_WORKER:
        start()
        _q.put(tid)
    return get(tid, uid)


def get(tid: str, uid: int | None = None) -> dict | None:
    with db.conn() as c:
        r = c.execute("SELECT * FROM tasks WHERE id=?" + (" AND user_id=?" if uid is not None else ""),
                      (tid, uid) if uid is not None else (tid,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["checkpoint"] = json.loads(d.get("checkpoint") or "{}")
    return d


def list_for(uid: int, limit: int = 50) -> list[dict]:
    with db.conn() as c:
        rows = c.execute("SELECT id,title,kind,status,conv_id,progress,result,error,created_at,updated_at FROM tasks "
                         "WHERE user_id=? ORDER BY created_at DESC LIMIT ?", (uid, limit)).fetchall()
    return [dict(r) for r in rows]


def update(tid: str, **fields) -> None:
    if "checkpoint" in fields and not isinstance(fields["checkpoint"], str):
        fields["checkpoint"] = json.dumps(fields["checkpoint"], ensure_ascii=False)
    fields["updated_at"] = db.now_iso()
    cols = ", ".join(f"{k}=?" for k in fields)
    with db.conn() as c:
        c.execute(f"UPDATE tasks SET {cols} WHERE id=?", (*fields.values(), tid))


def cancel(tid: str, uid: int) -> bool:
    t = get(tid, uid)
    if not t or t["status"] in ("done", "failed", "cancelled"):
        return False
    _cancel.add(tid)
    if t["status"] in ("queued", "waiting"):
        update(tid, status="cancelled")
    return True


def resume_waiting(tid: str) -> None:
    """ผู้ใช้อนุมัติในแชตแล้ว: งานที่รออยู่ถือว่าเดินต่อ (การอนุมัติทำผ่านแชตตามปกติ)"""
    update(tid, status="done", progress="ผู้ใช้ทำต่อในแชตแล้ว")


def _check(tid: str) -> None:
    if tid in _cancel:
        raise Cancelled()


# ---------------- ตัวรัน ----------------
def _run_chat(t: dict, user: dict) -> str:
    import agent
    from tools import Ctx
    cid = t["conv_id"] or uuid.uuid4().hex
    conv = db.get_conversation(cid, user["id"])
    history = conv["history"] if conv else [{"role": "user", "content": f"[งานเบื้องหลัง] {t['prompt']}"}]
    title = f"🛠 {t['title']}"
    db.save_conversation(cid, user["id"], title, history)
    update(t["id"], conv_id=cid)
    ctx = Ctx(user=user, conversation_id=cid, mode="background", query=t["prompt"])
    steps = {"n": 0}

    def on_tool(name, inp, out, is_error):
        steps["n"] += 1
        db.save_conversation(cid, user["id"], title, history)   # จุดพักทุกขั้น
        update(t["id"], progress=f"ขั้นที่ {steps['n']}: {name}")
        _check(t["id"])

    last = history[-1]
    if last["role"] == "assistant" and agent._pending_tool_uses(history):
        r = {"pending": agent._pending_tool_uses(history)}
    else:
        r = agent.chat(history, ctx, on_tool)
    db.save_conversation(cid, user["id"], title, history)
    if r.get("pending"):
        update(t["id"], status="waiting", progress="รอคุณยืนยันในแชต")
        db.notify(user["id"], f"⏸ รอยืนยัน: {t['title']}", "เปิดแชตของงานนี้แล้วกดอนุมัติเพื่อทำต่อ", cid)
        return ""
    return r.get("reply") or ""


def _run(tid: str) -> None:
    t = get(tid)
    if not t or t["status"] in ("done", "failed", "cancelled", "waiting"):
        return
    user = db.user_by_id(t["user_id"])
    if not user:
        update(tid, status="failed", error="ไม่พบผู้ใช้")
        return
    update(tid, status="running")
    try:
        if t["kind"] == "research":
            import research
            result = research.run(user, t["prompt"], t["checkpoint"],
                                  lambda cp, msg: (_check(tid), update(tid, checkpoint=cp, progress=msg)))
        elif t["kind"] == "transcribe":
            import meeting
            t["checkpoint"]["task_id"] = tid
            result = meeting.run(user, t["checkpoint"], lambda msg: (_check(tid), update(tid, progress=msg)))
        else:
            result = _run_chat(t, user)
        if get(tid)["status"] == "waiting":
            return
        update(tid, status="done", result=str(result)[:20000], progress="เสร็จแล้ว")
        db.notify(user["id"], f"✅ เสร็จแล้ว: {t['title']}", str(result)[:500], get(tid).get("conv_id") or "")
    except Cancelled:
        update(tid, status="cancelled", progress="ยกเลิกแล้ว")
    except Exception as e:
        log.warning("task %s failed: %s", tid, e)
        update(tid, status="failed", error=str(e)[:1000])
        db.notify(user["id"], f"❌ ไม่สำเร็จ: {t['title']}", str(e)[:300], t.get("conv_id") or "")
    finally:
        _cancel.discard(tid)


def _worker() -> None:
    while True:
        tid = _q.get()
        try:
            _run(tid)
        except Exception as e:  # ตัวรันล้มต้องไม่ทำให้คิวหยุด
            log.warning("worker error: %s", e)


def recover() -> int:
    if not config.TASK_WORKER:
        return 0
    start()
    return _requeue()


def _requeue() -> int:
    """เปิดโปรแกรมใหม่: งานที่ค้าง (queued/running) กลับเข้าคิว ทำต่อจากจุดพัก"""
    with db.conn() as c:
        ids = [r["id"] for r in c.execute("SELECT id FROM tasks WHERE status IN ('queued','running') ORDER BY created_at")]
    for tid in ids:
        update(tid, status="queued")
        _q.put(tid)
    return len(ids)


def start() -> None:
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_worker, daemon=True, name="aetium-tasks").start()


def run_now(tid: str) -> None:
    """ใช้ในเทสต์: รันงานทันทีในเธรดนี้"""
    _run(tid)


__all__ = ["create", "get", "list_for", "cancel", "recover", "start", "time"]
