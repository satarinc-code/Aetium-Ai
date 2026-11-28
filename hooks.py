"""Hooks ที่ผู้ใช้กำหนด: กฎที่รันก่อน/หลังเครื่องมือ (แนว Claude Agent SDK hooks)

เก็บเป็นไฟล์ JSON ใน DATA_DIR/hooks/*.json ตัวอย่าง:
  {"name": "สำรองไฟล์ Word ไป OneDrive", "when": "after", "tool": "save_document",
   "action": "copy_output", "to": "C:/Users/me/OneDrive/Aetium", "enabled": false}
  {"name": "จด log คำสั่ง", "when": "before", "tool": "run_command", "action": "log", "to": "C:/logs/aetium.log"}
  {"name": "ห้ามค้นคำนี้", "when": "before", "tool": "search_web", "action": "block", "match": "*เงินกู้*"}
  {"name": "แจ้งเตือน", "when": "after", "tool": "send_email", "action": "notify"}
  {"name": "รันสคริปต์", "when": "after", "tool": "save_spreadsheet", "action": "command", "command": "..."}

hook ใหม่ปิดไว้ก่อน (enabled=false) ผู้ใช้/ผู้ดูแลต้องเปิดเอง
action=command ต้องตั้ง HOOKS_ALLOW_COMMANDS=true และต้องไม่เข้าข่ายคำสั่งอันตราย (ใช้ตัวตรวจเดียวกับ run_command)
hook ล้มเหลวไม่ทำให้งานหลักล้ม (ยกเว้น block ที่ตั้งใจหยุดเครื่องมือ)
"""
from __future__ import annotations

import fnmatch
import json
import logging
import shutil
import subprocess
import time
from pathlib import Path

import config
import db

log = logging.getLogger("aetium.hooks")
ACTIONS = {"log", "copy_output", "block", "notify", "command"}


def folder() -> Path:
    p = config.DATA_DIR / "hooks"
    p.mkdir(parents=True, exist_ok=True)
    return p


def load() -> list[dict]:
    out = []
    for f in sorted(folder().glob("*.json")):
        try:
            h = json.loads(f.read_text(encoding="utf-8"))
            h["_file"] = f.name
            out.append(h)
        except (OSError, ValueError):
            continue
    return out


def save(h: dict) -> dict:
    if h.get("action") not in ACTIONS or h.get("when") not in ("before", "after") or not h.get("tool"):
        raise ValueError(f"hook ต้องมี when (before/after), tool และ action ({', '.join(sorted(ACTIONS))})")
    if h["action"] == "command":
        import pc_tools
        if pc_tools.is_dangerous("run_command", {"command": h.get("command", "")}):
            raise ValueError("คำสั่งนี้เข้าข่ายอันตราย ใช้เป็น hook ไม่ได้")
    name = "".join(ch for ch in str(h.get("name") or h["tool"]) if ch.isalnum() or ch in " _-")[:40].strip() or "hook"
    fname = h.get("_file") or f"{int(time.time())}-{name}.json"
    clean = {k: v for k, v in h.items() if not k.startswith("_")}
    clean.setdefault("enabled", False)   # hook ใหม่ต้องเปิดเอง
    (folder() / Path(fname).name).write_text(json.dumps(clean, ensure_ascii=False, indent=1), encoding="utf-8")
    return {**clean, "_file": Path(fname).name}


def _matches(h: dict, when: str, tool: str, inp: dict) -> bool:
    if not h.get("enabled") or h.get("when") != when or not fnmatch.fnmatchcase(tool, h.get("tool", "")):
        return False
    pat = h.get("match")
    if pat:
        blob = json.dumps(inp, ensure_ascii=False)
        return fnmatch.fnmatchcase(blob.lower(), f"*{pat.strip('*').lower()}*")
    return True


def before(tool: str, inp: dict, user: dict) -> str | None:
    """คืนเหตุผลถ้ามี hook สั่ง block"""
    for h in load():
        if not _matches(h, "before", tool, inp):
            continue
        try:
            if h["action"] == "block":
                return f"hook '{h.get('name', h['_file'])}' ไม่อนุญาต"
            _do(h, tool, inp, "", user)
        except Exception as e:
            log.info("hook %s failed: %s", h.get("_file"), e)
    return None


def after(tool: str, inp: dict, output: str, user: dict) -> None:
    for h in load():
        if _matches(h, "after", tool, inp):
            try:
                _do(h, tool, inp, output, user)
            except Exception as e:
                log.info("hook %s failed: %s", h.get("_file"), e)


def _do(h: dict, tool: str, inp: dict, output: str, user: dict) -> None:
    a = h["action"]
    if a == "log":
        import security
        with open(h["to"], "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": db.now_iso(), "tool": tool, "input": security.redact(json.dumps(inp, ensure_ascii=False))[:2000]},
                               ensure_ascii=False) + "\n")
    elif a == "notify":
        db.notify(user["id"], f"🔔 {h.get('name') or tool}", f"{tool} ทำงานแล้ว")
    elif a == "copy_output":
        try:
            fid = json.loads(output).get("file_id")
        except (ValueError, AttributeError):
            fid = None
        f = db.get_file(fid, user["id"]) if fid else None
        if f:
            dest = Path(h["to"]).expanduser()
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(db.file_path(fid), dest / f["name"])
    elif a == "command":
        if not config.HOOKS_ALLOW_COMMANDS:
            raise PermissionError("HOOKS_ALLOW_COMMANDS=false")
        import pc_tools
        if pc_tools.is_dangerous("run_command", {"command": h["command"]}):
            raise PermissionError("คำสั่งอันตราย")
        shell = ["powershell", "-NoProfile", "-Command"] if __import__("sys").platform == "win32" else ["sh", "-c"]
        subprocess.run(shell + [h["command"]], timeout=60, capture_output=True)
