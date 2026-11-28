"""งานตามเวลาที่ผู้ใช้ตั้งเอง (ไม่ hard-code): "เตือนทุกจันทร์ 8 โมง", "สรุปข่าว X ทุกเช้า"

ผู้ใช้สั่งในแชต -> Aetium เรียก schedule_task (ผู้ใช้กดอนุมัติ) -> ถึงเวลา Aetium ทำงานนั้นในแชตใหม่ แล้วแจ้งเตือน
งานตามเวลาใช้เครื่องมือที่ต้องอนุมัติ (ส่งอีเมล ฯลฯ) และเครื่องมือบน PC ไม่ได้ เพราะไม่มีคนกดยืนยันตอนนั้น
"""
from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from datetime import datetime, timedelta

import config
import db

log = logging.getLogger("aetium.scheduler")
DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
        "จันทร์": 0, "อังคาร": 1, "พุธ": 2, "พฤหัส": 3, "พฤหัสบดี": 3, "ศุกร์": 4, "เสาร์": 5, "อาทิตย์": 6}
_started = False


def next_run(spec: str, after: float | None = None) -> float:
    """คำนวณเวลาครั้งถัดไป (epoch) จากรูปแบบ daily HH:MM / weekly <วัน> HH:MM / once YYYY-MM-DD HH:MM / every Nh|Nm"""
    now = datetime.fromtimestamp(after or time.time(), db.TZ)
    s = " ".join((spec or "").strip().lower().split())
    if m := re.fullmatch(r"daily (\d{1,2}):(\d{2})", s):
        t = now.replace(hour=int(m[1]), minute=int(m[2]), second=0, microsecond=0)
        return (t if t > now else t + timedelta(days=1)).timestamp()
    if m := re.fullmatch(r"weekly (\S+) (\d{1,2}):(\d{2})", s):
        if m[1] not in DAYS:
            raise ValueError("วันไม่ถูกต้อง ใช้ mon..sun หรือ จันทร์..อาทิตย์")
        t = now.replace(hour=int(m[2]), minute=int(m[3]), second=0, microsecond=0)
        t += timedelta(days=(DAYS[m[1]] - now.weekday()) % 7)
        return (t if t > now else t + timedelta(days=7)).timestamp()
    if m := re.fullmatch(r"once (\d{4}-\d{2}-\d{2}) (\d{1,2}):(\d{2})", s):
        t = datetime.fromisoformat(f"{m[1]}T{int(m[2]):02d}:{m[3]}").replace(tzinfo=db.TZ)
        if t <= now:
            raise ValueError("เวลานี้ผ่านไปแล้ว")
        return t.timestamp()
    if m := re.fullmatch(r"every (\d+)\s*(h|m)", s):
        minutes = int(m[1]) * (60 if m[2] == "h" else 1)
        if minutes < 15:
            raise ValueError("ถี่ที่สุดทุก 15 นาที")
        return now.timestamp() + minutes * 60
    raise ValueError("รูปแบบเวลาไม่ถูกต้อง ใช้ 'daily 08:00', 'weekly mon 08:00', 'once 2026-12-01 09:00' หรือ 'every 2h'")


def run_one(sch: dict) -> dict:
    import agent
    from tools import Ctx
    user = db.user_by_id(sch["user_id"])
    if not user or not user.get("active", 1):
        db.update_schedule(sch["id"], enabled=0)
        return {"skipped": "ผู้ใช้ถูกปิด"}
    conv_id = uuid.uuid4().hex
    history: list = [{"role": "user", "content": f"[งานตามเวลา: {sch['title']}] {sch['prompt']}"}]
    ctx = Ctx(user=user, conversation_id=conv_id, mode="scheduled", query=sch["prompt"])
    db.save_conversation(conv_id, user["id"], f"⏰ {sch['title']}", history)
    try:
        result = agent.chat(history, ctx)
        reply = result.get("reply") or result.get("note") or "(ต้องให้ผู้ใช้อนุมัติ จึงทำต่อไม่ได้)"
        if result.get("pending"):
            reply += "\n\n(มีขั้นตอนที่ต้องอนุมัติ เปิดแชตนี้แล้วสั่งต่อได้)"
    except Exception as e:  # ล้มเหลวก็แจ้งผู้ใช้ ไม่หยุดตัวจัดตารางทั้งหมด
        reply = f"ทำงานตามเวลาไม่สำเร็จ: {e}"
        log.warning("schedule %s failed: %s", sch["id"], e)
    db.save_conversation(conv_id, user["id"], f"⏰ {sch['title']}", history)
    db.notify(user["id"], f"⏰ {sch['title']}", reply[:500], conv_id)
    nxt = None
    if not sch["spec"].startswith("once"):
        try:
            nxt = next_run(sch["spec"])
        except ValueError:
            nxt = None
    db.update_schedule(sch["id"], last_run=time.time(), last_conv=conv_id,
                       **({"next_run": nxt} if nxt else {"enabled": 0}))
    return {"conversation_id": conv_id, "reply": reply}


def tick() -> int:
    due = db.due_schedules(time.time())
    for sch in due:
        # เลื่อนเวลาก่อน กันรันซ้ำถ้าใช้เวลานาน
        db.update_schedule(sch["id"], next_run=time.time() + 3600)
        run_one(sch)
    return len(due)


def start() -> None:
    global _started
    if _started or not config.SCHEDULER:
        return
    _started = True

    def loop():
        while True:
            try:
                tick()
            except Exception as e:
                log.warning("scheduler tick failed: %s", e)
            time.sleep(30)
    threading.Thread(target=loop, daemon=True, name="aetium-scheduler").start()
