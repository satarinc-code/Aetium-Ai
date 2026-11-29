"""เปิดโปรแกรม/ไฟล์/โฟลเดอร์บน PC (ส่วนหนึ่งของ "ควบคุม PC")

open_app: เปิดได้เฉพาะโปรแกรมที่มีไอคอนในเมนู Start หรือโปรแกรมระบบที่รู้จัก (ไม่รันไฟล์ .exe ที่ดาวน์โหลดมาเอง)
open_path: เปิดไฟล์/โฟลเดอร์ด้วยโปรแกรมปกติของเครื่อง หรือเปิดเว็บ http(s) ไฟล์ที่รันได้ (.exe .bat ...) ไม่เปิด
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

SYSTEM_APPS = {"notepad": "notepad.exe", "calculator": "calc.exe", "calc": "calc.exe", "explorer": "explorer.exe",
               "paint": "mspaint.exe", "cmd": None, "settings": "ms-settings:", "control panel": "control.exe",
               "task manager": "taskmgr.exe", "device manager": "devmgmt.msc", "snipping tool": "ms-screenclip:",
               "เครื่องคิดเลข": "calc.exe", "โน้ตแพด": "notepad.exe", "ตั้งค่า": "ms-settings:"}
RUNNABLE = {".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".msi", ".scr", ".com", ".lnk", ".hta", ".jar", ".reg"}


def _shortcuts() -> list[Path]:
    roots = [Path(os.getenv("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
             Path(os.getenv("PROGRAMDATA", r"C:\ProgramData")) / r"Microsoft\Windows\Start Menu\Programs"]
    out = []
    for r in roots:
        if r.exists():
            out += [p for p in r.rglob("*.lnk") if "uninstall" not in p.name.lower()]
    return out


def _start(target: str) -> None:
    if sys.platform != "win32":
        raise RuntimeError("ใช้ได้บน Windows เท่านั้น")
    os.startfile(target)  # noqa: S606  (เป้าหมายผ่านการตรวจแล้ว)


def list_apps(a: dict) -> dict:
    q = (a.get("query") or "").lower()
    names = sorted({p.stem for p in _shortcuts() if q in p.stem.lower()})
    return {"apps": names[:80], "system": sorted(k for k in SYSTEM_APPS if SYSTEM_APPS[k])}


def open_app(a: dict) -> dict:
    name = a["name"].strip()
    low = name.lower()
    if SYSTEM_APPS.get(low):
        _start(SYSTEM_APPS[low])
        return {"ok": True, "opened": name}
    cands = _shortcuts()
    exact = [p for p in cands if p.stem.lower() == low]
    part = exact or [p for p in cands if low in p.stem.lower()]
    if not part:
        raise LookupError(f"ไม่พบโปรแกรม '{name}' ในเมนู Start ใช้ list_apps ดูชื่อที่มี")
    best = sorted(part, key=lambda p: len(p.stem))[0]
    _start(str(best))
    return {"ok": True, "opened": best.stem, "note": "ใช้ ui_list ดูปุ่ม/ช่องในหน้าต่างโปรแกรมได้"}


def open_path(a: dict) -> dict:
    import pc_tools
    t = a["path"].strip()
    if re.match(r"https?://", t, re.I):
        _start(t)
        return {"ok": True, "opened": t}
    p = Path(t).expanduser()
    p = p if p.is_absolute() else pc_tools._ws_path(t)
    if not p.exists():
        raise FileNotFoundError(f"ไม่พบ {p}")
    if p.is_file() and p.suffix.lower() in RUNNABLE:
        raise PermissionError("ไฟล์นี้เป็นโปรแกรม/สคริปต์ ไม่เปิดเอง ถ้าต้องการรันให้ใช้ run_command (เครื่องจะถามก่อนถ้าเสี่ยง)")
    _start(str(p))
    return {"ok": True, "opened": str(p)}


def open_vscode(a: dict) -> dict:
    """เปิดโฟลเดอร์/ไฟล์ใน VS Code ถ้ามี (ไม่มีก็เปิดโฟลเดอร์ใน Explorer)"""
    import pc_tools
    t = a.get("path") or ""
    p = Path(t).expanduser() if t and Path(t).expanduser().is_absolute() else pc_tools._ws_path(t or None)
    code = next((c for c in (Path(os.getenv("LOCALAPPDATA", "")) / r"Programs\Microsoft VS Code\Code.exe",
                             Path(os.getenv("PROGRAMFILES", r"C:\Program Files")) / r"Microsoft VS Code\Code.exe") if c.exists()), None)
    if code:
        subprocess.Popen([str(code), str(p)], creationflags=0x08000000)
        return {"ok": True, "opened_in": "VS Code", "path": str(p)}
    _start(str(p if p.is_dir() else p.parent))
    return {"ok": True, "opened_in": "Explorer", "path": str(p), "note": "ไม่พบ VS Code ในเครื่อง จึงเปิดโฟลเดอร์ให้แทน"}


S = {"type": "string"}
TOOL_DEFS = [
    {"name": "list_apps", "description": "ดูรายชื่อโปรแกรมที่ติดตั้งในเครื่อง (จากเมนู Start) ใส่ query เพื่อค้น",
     "input_schema": {"type": "object", "properties": {"query": S}, "required": []}},
    {"name": "open_app", "description": "เปิดโปรแกรมในเครื่องตามชื่อ (เฉพาะที่มีในเมนู Start หรือโปรแกรมระบบ เช่น notepad, calculator, settings)",
     "input_schema": {"type": "object", "properties": {"name": S}, "required": ["name"]}},
    {"name": "open_path", "description": "เปิดไฟล์/โฟลเดอร์ด้วยโปรแกรมปกติของเครื่อง หรือเปิดเว็บ http(s) ในเบราว์เซอร์หลัก (ไม่เปิดไฟล์ที่รันได้)",
     "input_schema": {"type": "object", "properties": {"path": S}, "required": ["path"]}},
    {"name": "open_vscode", "description": "เปิดโฟลเดอร์งาน/โปรเจกต์ใน VS Code (ไม่มี VS Code จะเปิดโฟลเดอร์ให้)",
     "input_schema": {"type": "object", "properties": {"path": S}, "required": []}},
]
HANDLERS = {"list_apps": list_apps, "open_app": open_app, "open_path": open_path, "open_vscode": open_vscode}
