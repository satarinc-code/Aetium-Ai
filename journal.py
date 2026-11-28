"""บันทึกการเปลี่ยนแปลงไฟล์ใน workspace + ย้อนงานทั้งงานได้ (checkpoint/undo)

ทุกครั้งที่ Aetium เขียนทับ/สร้าง/กักกันไฟล์ใน workspace จะเก็บสำเนาก่อนแก้ไว้ใน workspace/.aetium/snapshots
และบันทึกลง workspace/.aetium/journal.jsonl พร้อมรหัสงาน (แชต) ผู้ใช้กด "ย้อนงานนี้" เพื่อคืนไฟล์ทั้งหมดของงานนั้นได้
คำสั่ง PowerShell (run_command) แก้อะไรนอก workspace ได้ จึงย้อนด้วยวิธีนี้ไม่ได้ (คำสั่งอันตรายยังถามก่อนเสมอ)
"""
from __future__ import annotations

import json
import shutil
import time
import uuid
from pathlib import Path

KEEP_DAYS = 30


def _root(ws: Path) -> Path:
    r = ws / ".aetium"
    (r / "snapshots").mkdir(parents=True, exist_ok=True)
    return r


def _log(ws: Path) -> Path:
    return _root(ws) / "journal.jsonl"


def _rel(ws: Path, p: Path) -> str:
    return str(p.resolve().relative_to(ws.resolve())).replace("\\", "/")


def _write(ws: Path, rec: dict) -> None:
    with _log(ws).open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def before_write(ws: Path, p: Path, task: str, tool: str) -> None:
    """เรียกก่อนเขียนไฟล์ p: เก็บสำเนาเดิม (ถ้ามี)"""
    snap = None
    if p.is_file():
        snap = uuid.uuid4().hex
        shutil.copy2(p, _root(ws) / "snapshots" / snap)
    _write(ws, {"id": uuid.uuid4().hex[:12], "at": time.time(), "task": task or "-", "tool": tool, "op": "write",
                "path": _rel(ws, p), "snapshot": snap, "undone": False})


def record_move(ws: Path, src: Path, dest: Path, task: str, tool: str) -> None:
    _write(ws, {"id": uuid.uuid4().hex[:12], "at": time.time(), "task": task or "-", "tool": tool, "op": "move",
                "path": _rel(ws, src), "dest": _rel(ws, dest), "undone": False})


def entries(ws: Path, limit: int = 500) -> list[dict]:
    try:
        lines = _log(ws).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for x in lines[-limit:]:
        try:
            out.append(json.loads(x))
        except ValueError:
            pass
    return out


def tasks(ws: Path) -> list[dict]:
    """รวมรายการตามงาน (ล่าสุดก่อน)"""
    by: dict[str, dict] = {}
    for e in entries(ws):
        t = by.setdefault(e["task"], {"task": e["task"], "first": e["at"], "last": e["at"], "files": [], "undone": True})
        t["last"] = e["at"]
        if e["path"] not in t["files"]:
            t["files"].append(e["path"])
        t["undone"] = t["undone"] and e.get("undone", False)
    return sorted(by.values(), key=lambda t: -t["last"])


def undo_task(ws: Path, task: str) -> dict:
    """คืนไฟล์ทุกไฟล์ที่งานนี้แก้ ย้อนจากล่าสุดไปเก่าสุด ไฟล์ที่งานนี้สร้างใหม่จะถูกย้ายไป .aetium/undone (ไม่ลบทิ้ง)"""
    all_e = entries(ws, 100000)
    mine = [e for e in all_e if e["task"] == task and not e.get("undone")]
    if not mine:
        return {"ok": False, "restored": [], "note": "ไม่มีการเปลี่ยนแปลงที่ย้อนได้ในงานนี้"}
    restored, kept = [], []
    trash = _root(ws) / "undone" / time.strftime("%Y%m%d-%H%M%S")
    for e in reversed(mine):
        p = (ws / e["path"]).resolve()
        if ws.resolve() not in p.parents:
            continue
        if e["op"] == "move":
            d = (ws / e["dest"]).resolve()
            if d.is_file() and not p.exists():
                p.parent.mkdir(parents=True, exist_ok=True)
                d.rename(p)
                restored.append(e["path"])
        elif e.get("snapshot"):
            p.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(_root(ws) / "snapshots" / e["snapshot"], p)
            restored.append(e["path"])
        elif p.is_file():   # งานนี้สร้างไฟล์ใหม่: ย้ายเก็บ ไม่ลบ
            trash.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), trash / p.name)
            kept.append(str((trash / p.name).relative_to(ws)))
        e["undone"] = True
    ids = {e["id"] for e in mine}
    with _log(ws).open("w", encoding="utf-8") as f:
        for e in all_e:
            if e["id"] in ids:
                e["undone"] = True
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    return {"ok": True, "restored": sorted(set(restored)), "moved_aside": kept,
            "note": "ไฟล์ที่งานนี้สร้างใหม่ถูกย้ายไป .aetium/undone (ไม่ได้ลบ)" if kept else ""}


def prune(ws: Path, days: int = KEEP_DAYS) -> int:
    """ลบสำเนาที่เก่ากว่า days วัน (เรียกตอนเปิดโปรแกรม)"""
    cutoff = time.time() - days * 86400
    keep, n = [], 0
    for e in entries(ws, 100000):
        if e["at"] < cutoff:
            if e.get("snapshot"):
                (_root(ws) / "snapshots" / e["snapshot"]).unlink(missing_ok=True)
            n += 1
        else:
            keep.append(e)
    if n:
        with _log(ws).open("w", encoding="utf-8") as f:
            for e in keep:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
    return n
