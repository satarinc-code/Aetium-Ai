"""เครื่องมือที่รันบน PC ของผู้ใช้ (ผ่าน Aetium Desktop) — เซิร์ฟเวอร์ไม่รันเอง

ไฟล์นี้ใช้ 2 ที่: เซิร์ฟเวอร์ใช้แค่ PC_TOOL_DEFS (คำอธิบายเครื่องมือ)
ส่วน desktop.py ใช้ PC_HANDLERS รันจริงบนเครื่อง ภายใน WORKSPACE_DIR เท่านั้น
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

S = {"type": "string"}
PC_TOOL_DEFS = [
    {"name": "list_workspace", "description": "แสดงรายการไฟล์/โฟลเดอร์ในโฟลเดอร์งาน (workspace) บน PC ของผู้ใช้",
     "input_schema": {"type": "object", "properties": {"path": {"type": "string", "description": "โฟลเดอร์ย่อย ไม่ระบุ = ราก"}}, "required": []}},
    {"name": "read_workspace_file", "description": "อ่านไฟล์โค้ด/คอนฟิก/log ใน workspace บน PC ของผู้ใช้",
     "input_schema": {"type": "object", "properties": {"path": S}, "required": ["path"]}},
    {"name": "write_workspace_file",
     "description": "สร้างหรือเขียนทับไฟล์ใน workspace บน PC ของผู้ใช้ ด้วยเนื้อหาทั้งไฟล์ (เก็บสำเนาก่อนแก้ไว้ ผู้ใช้กดย้อนทั้งงานได้)",
     "input_schema": {"type": "object", "properties": {"path": S, "content": S}, "required": ["path", "content"]}},
    {"name": "run_command",
     "description": "รันคำสั่ง PowerShell บน PC ของผู้ใช้ (เช่น ทดสอบโค้ด ipconfig Test-NetConnection Get-Service "
                    "หรือ ssh user@host 'คำสั่ง' ไปยังเซิร์ฟเวอร์/อุปกรณ์เครือข่ายที่ตั้ง key ไว้แล้ว) รันได้ทันทีโดยไม่ต้องถาม "
                    "ยกเว้นคำสั่งอันตราย (ลบ ฟอร์แมต ปิด/รีสตาร์ตเครื่อง แก้ registry/บัญชีผู้ใช้) ที่เครื่องจะถามผู้ใช้ก่อน "
                    "เริ่มจากคำสั่งอ่านอย่างเดียว ห้ามรันคำสั่งที่เปลี่ยนแปลงระบบโดยผู้ใช้ไม่ได้ขอ",
     "input_schema": {"type": "object", "properties": {
         "command": S, "purpose": {"type": "string", "description": "คำสั่งนี้ทำอะไร (แสดงให้ผู้ใช้ดูตอนอนุมัติ)"},
         "cwd": {"type": "string", "description": "โฟลเดอร์ย่อยใน workspace (ไม่ระบุ = ราก)"}}, "required": ["command", "purpose"]}},
    {"name": "scan_file",
     "description": "สแกนไฟล์บน PC หาไวรัส/โทรจัน (Windows Defender + ตรวจนามสกุลปลอม มาโคร ฯลฯ) ตรวจอย่างเดียว ไม่ลบ ไม่แก้ไฟล์ "
                    "ใช้กับไฟล์ที่ผู้ใช้ดาวน์โหลดมาหรือสงสัย path เป็นไฟล์ใน workspace หรือ path เต็มก็ได้",
     "input_schema": {"type": "object", "properties": {"path": S}, "required": ["path"]}},
    {"name": "quarantine_file",
     "description": "กักกันไฟล์อันตรายใน workspace โดยย้ายไปโฟลเดอร์ .quarantine (ไม่ลบ ย้อนกลับได้ด้วย restore=true) "
                    "ห้ามลบไฟล์ที่น่าสงสัยเอง ให้กักกันแล้วถามผู้ใช้ว่าจะลบหรือเก็บไว้ใช้",
     "input_schema": {"type": "object", "properties": {"path": S, "restore": {"type": "boolean"}}, "required": ["path"]}},
]
# ควบคุมหน้าจอ (เปิดด้วย COMPUTER_USE=true และใช้ได้เฉพาะโหมด Claude) ทุกการกด/พิมพ์ต้องยืนยันบนเครื่องเสมอ
PC_TOOL_DEFS += [
    {"name": "screenshot", "description": "ถ่ายภาพหน้าจอ PC ของผู้ใช้ เพื่อดูว่าตอนนี้หน้าจอเป็นอย่างไร (อ่านอย่างเดียว)",
     "input_schema": {"type": "object", "properties": {}, "required": []}},
    {"name": "click", "description": "คลิกเมาส์ที่ตำแหน่ง x,y บนภาพหน้าจอล่าสุด (ผู้ใช้ต้องยืนยันทุกครั้ง)",
     "input_schema": {"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "integer"},
                                                        "button": {"type": "string", "enum": ["left", "right"]},
                                                        "double": {"type": "boolean"},
                                                        "purpose": S}, "required": ["x", "y", "purpose"]}},
    {"name": "type_text", "description": "พิมพ์ข้อความลงช่องที่โฟกัสอยู่ (ผู้ใช้ต้องยืนยันทุกครั้ง ห้ามพิมพ์รหัสผ่าน)",
     "input_schema": {"type": "object", "properties": {"text": S, "purpose": S}, "required": ["text", "purpose"]}},
    {"name": "key", "description": "กดปุ่มคีย์บอร์ด เช่น enter, tab, ctrl+s (ผู้ใช้ต้องยืนยันทุกครั้ง)",
     "input_schema": {"type": "object", "properties": {"keys": S, "purpose": S}, "required": ["keys", "purpose"]}},
]
# ควบคุมโปรแกรมด้วย UI Automation ของ Windows: ส่งรายชื่อปุ่ม/ช่องเป็นข้อความ โมเดลเล็กในเครื่องใช้ได้ (ไม่ต้องดูภาพ)
PC_TOOL_DEFS += [
    {"name": "ui_list", "description": "ดูหน้าต่างที่เปิดอยู่ หรือรายชื่อปุ่ม/ช่อง/เมนูในหน้าต่างที่ระบุ (อ่านอย่างเดียว) "
                                       "ใช้ก่อน ui_click/ui_type เสมอ",
     "input_schema": {"type": "object", "properties": {"window": {"type": "string", "description": "ชื่อหน้าต่างบางส่วน ไม่ระบุ = แสดงรายการหน้าต่าง"}},
                      "required": []}},
    {"name": "ui_click", "description": "คลิกปุ่ม/เมนู/แท็บตามชื่อที่ได้จาก ui_list (ผู้ใช้ต้องยืนยันทุกครั้ง)",
     "input_schema": {"type": "object", "properties": {"window": S, "name": S, "purpose": S}, "required": ["window", "name", "purpose"]}},
    {"name": "ui_type", "description": "พิมพ์ข้อความลงช่องตามชื่อที่ได้จาก ui_list (ผู้ใช้ต้องยืนยันทุกครั้ง ห้ามพิมพ์รหัสผ่าน)",
     "input_schema": {"type": "object", "properties": {"window": S, "name": S, "text": S, "purpose": S},
                      "required": ["window", "name", "text", "purpose"]}},
]
# คุณหมอPC: ตรวจเครื่องอ่านอย่างเดียว + แก้ด้วยวิธีที่กำหนดไว้ (pcdoctor.py)
import pcdoctor  # noqa: E402
PC_TOOL_DEFS += pcdoctor.TOOL_DEFS
import winusers  # noqa: E402
PC_TOOL_DEFS += winusers.TOOL_DEFS
# ควบคุม PC: เปิดโปรแกรม/ไฟล์ + ควบคุม Chrome/Edge (pcapps.py, browserctl.py)
import browserctl  # noqa: E402
import pcapps  # noqa: E402
PC_TOOL_DEFS += pcapps.TOOL_DEFS + browserctl.TOOL_DEFS
BROWSER_TOOLS = set(browserctl.HANDLERS)
UIA_TOOLS = {"ui_list", "ui_click", "ui_type"}
SCREEN_TOOLS = {"screenshot", "click", "type_text", "key"}
SCREEN_ACTIONS = {"click", "type_text", "key", "ui_click", "ui_type"} | browserctl.ACTIONS   # เปลี่ยนแปลงหน้าจอ: ยืนยันเสมอ แม้ AUTO_APPROVE
PC_TOOL_NAMES = [t["name"] for t in PC_TOOL_DEFS]
PC_NEEDS_APPROVAL = {"write_workspace_file", "run_command", "quarantine_file", "pc_fix", "pc_user_admin"} | SCREEN_ACTIONS
# เครื่องมือที่อ่านข้อมูลจากภายนอก: เนื้อหาอาจมีคำสั่งแฝง (prompt injection)
UNTRUSTED_TOOLS = {"read_workspace_file", "read_webpage", "read_my_file", "search_web", "web_fetch", "web_search",
                   "search_my_files", "read_scanned", "screenshot", "delegate_research", "list_inbox", "read_email",
                   "deep_research", "ui_list", "browser_open", "browser_read", "browser_click", "browser_type",
                   "browser_key", "browser_back"}


def workspace() -> Path:
    return Path(os.getenv("WORKSPACE_DIR") or Path.home() / "Aetium-workspace").expanduser().resolve()


def _ws_path(rel: str | None) -> Path:
    root = workspace()
    p = (root / (rel or ".")).resolve()
    if p != root and root not in p.parents:
        raise ValueError("เข้าถึงได้เฉพาะไฟล์ใน workspace")
    return p


def list_workspace(a: dict) -> dict:
    workspace().mkdir(parents=True, exist_ok=True)
    p = _ws_path(a.get("path"))
    skip = {".git", ".venv", "node_modules", "__pycache__", ".aetium"}
    return {"root": str(workspace()), "entries": sorted(
        (c.name + ("/" if c.is_dir() else "")) for c in p.iterdir() if c.name not in skip)[:500]}


def read_workspace_file(a: dict) -> str:
    return _ws_path(a["path"]).read_text(encoding="utf-8", errors="replace")[:80000]


def write_workspace_file(a: dict) -> dict:
    import journal
    p = _ws_path(a["path"])
    if ".aetium" in p.relative_to(workspace()).parts:
        raise PermissionError("โฟลเดอร์ .aetium เป็นของระบบ (บันทึกการเปลี่ยนแปลง) เขียนไม่ได้")
    p.parent.mkdir(parents=True, exist_ok=True)
    journal.before_write(workspace(), p, a.get("_task", ""), "write_workspace_file")
    p.write_text(a["content"], encoding="utf-8")
    return {"ok": True, "path": str(p), "bytes": len(a["content"].encode())}


# คำสั่งที่ย้อนกลับไม่ได้หรือกระทบทั้งเครื่อง: Aetium Desktop จะถามยืนยันเสมอแม้เปิดโหมดทำงานเลย (AUTO_APPROVE)
DANGEROUS = re.compile(
    r"\b(remove-item|rm|rmdir|rd|del|erase|format(?!-)|format-volume|clear-disk|initialize-disk|diskpart|mkfs\w*|dd|"
    r"shutdown|restart-computer|stop-computer|reboot|halt|poweroff|"
    r"reg\s+(delete|add)|remove-itemproperty|set-itemproperty|"
    r"net\s+user|net\s+localgroup|remove-localuser|set-localuser|"
    r"stop-service|remove-service|sc(\.exe)?\s+(delete|stop|config)|"
    r"cipher\s+/w|vssadmin|bcdedit|takeown|icacls|set-executionpolicy|"
    r"git\s+(push|reset\s+--hard|clean)|drop\s+(table|database)|truncate\s+table|"
    # รูปแบบที่โทรจัน/แฮกเกอร์ใช้บ่อย
    r"invoke-expression|iex|mshta|regsvr32|rundll32|wscript|cscript|certutil|bitsadmin|"
    r"start-bitstransfer|schtasks|register-scheduledtask|new-service|"
    r"set-mppreference|add-mppreference|"
    r"vssadmin|wbadmin|wevtutil\s+cl|clear-eventlog|"
    r"netsh\s+(advfirewall|firewall)|set-netfirewallprofile|new-netfirewallrule|"
    r"add-type|frombase64string|downloadstring|downloadfile)\b"
    r"|-e(nc|ncodedcommand)?\s+[a-z0-9+/=]{16,}"
    r"|(iwr|irm|invoke-webrequest|invoke-restmethod|curl|wget)\b[^\n|;]*[|;&][^\n]*\b(iex|sh|bash|start-process|\.exe)\b"
    r"|\\(currentversion\\run|winlogon)\b"
    r"|>\s*[a-z]:\\|/dev/sd|:\(\)\s*\{", re.I)


def is_dangerous(name: str, args: dict) -> bool:
    if name in SCREEN_ACTIONS or name in ("pc_fix", "pc_user_admin"):
        return True   # pc_fix เปลี่ยนการตั้งค่าเครื่อง: ถามบนเครื่องเสมอ แม้ AUTO_APPROVE
    if name == "run_command":
        return bool(DANGEROUS.search(args.get("command", "")))
    return False


def scan_file(a: dict) -> dict:
    import security
    raw = a["path"]
    p = Path(raw).expanduser() if Path(raw).expanduser().is_absolute() else _ws_path(raw)
    p = p.resolve()
    if not p.is_file():
        raise FileNotFoundError(f"ไม่พบไฟล์ {p}")
    r = security.scan_file(p)
    r["path"] = str(p)
    if r["verdict"] != "clean":
        r["advice"] = "ไม่ควรเปิดไฟล์นี้ แนะนำให้กักกัน (quarantine_file) แล้วถามผู้ใช้ก่อนลบ เผื่อผู้ใช้ตั้งใจใช้งาน"
    return r


def _quarantine_dir() -> Path:
    return workspace() / ".quarantine"


def quarantine_file(a: dict) -> dict:
    if a.get("restore"):
        name = Path(a["path"]).name
        src = _quarantine_dir() / name
        if not src.is_file():
            raise FileNotFoundError(f"ไม่พบไฟล์ {name} ใน .quarantine")
        dest = workspace() / name.split("__q_", 1)[-1]
        src.rename(dest)
        import journal
        journal.record_move(workspace(), src, dest, a.get("_task", ""), "quarantine_file")
        return {"ok": True, "restored_to": str(dest)}
    p = _ws_path(a["path"])
    if not p.is_file():
        raise FileNotFoundError(f"ไม่พบไฟล์ {p}")
    _quarantine_dir().mkdir(parents=True, exist_ok=True)
    dest = _quarantine_dir() / f"{int(__import__('time').time())}__q_{p.name}"
    p.rename(dest)
    import journal
    journal.record_move(workspace(), p, dest, a.get("_task", ""), "quarantine_file")
    return {"ok": True, "moved_to": str(dest),
            "note": "ไฟล์ยังอยู่ ไม่ได้ลบ ย้อนกลับได้ด้วย restore=true ถ้าจะลบให้ถามผู้ใช้ก่อน"}


def run_command(a: dict) -> str:
    if os.getenv("ALLOW_COMMANDS", "true").lower() != "true":
        raise PermissionError("ผู้ดูแลปิดการรันคำสั่งไว้ (ALLOW_COMMANDS=false ใน .env ของ Aetium Desktop)")
    cwd = _ws_path(a.get("cwd"))
    cwd.mkdir(parents=True, exist_ok=True)
    shell = ["powershell", "-NoProfile", "-NonInteractive", "-Command"] if sys.platform == "win32" else ["bash", "-lc"]
    r = subprocess.run(shell + [a["command"]], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=int(os.getenv("COMMAND_TIMEOUT", "120")))
    out = f"exit code: {r.returncode}\n--- stdout ---\n{r.stdout[-15000:]}"
    if r.stderr.strip():
        out += f"\n--- stderr ---\n{r.stderr[-5000:]}"
    return out


def _gui():
    if os.getenv("COMPUTER_USE", "true").lower() != "true":
        raise PermissionError("ปิดการควบคุมหน้าจอไว้ (ตั้ง COMPUTER_USE=true ใน .env ของ Aetium Desktop)")
    try:
        import pyautogui
    except ImportError as e:
        raise RuntimeError("ต้องติดตั้ง pyautogui (pip install pyautogui)") from e
    pyautogui.FAILSAFE = True  # เลื่อนเมาส์ไปมุมจอ = หยุดทันที
    return pyautogui


def screenshot(a: dict) -> str:
    import base64
    import io
    import json
    g = _gui()
    img = g.screenshot()
    w, h = img.size
    if w > 1366:  # ย่อให้โมเดลอ่านง่ายและประหยัดโทเค็น พิกัดจะถูกขยายกลับตอนคลิก
        img = img.resize((1366, int(h * 1366 / w)))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    os.environ["AETIUM_SCREEN_SCALE"] = str(w / img.size[0])
    return json.dumps({"image_base64": base64.b64encode(buf.getvalue()).decode(), "media_type": "image/png",
                       "note": f"ภาพหน้าจอ {img.size[0]}x{img.size[1]}"})


def _scale(v) -> int:
    return int(int(v) * float(os.getenv("AETIUM_SCREEN_SCALE", "1")))


def click(a: dict) -> dict:
    g = _gui()
    x, y = _scale(a["x"]), _scale(a["y"])
    g.click(x, y, clicks=2 if a.get("double") else 1, button=a.get("button") or "left")
    return {"ok": True, "clicked": [x, y]}


def type_text(a: dict) -> dict:
    g = _gui()
    text = a["text"]
    if text.isascii():
        g.write(text, interval=0.02)
    else:  # ภาษาไทย: วางผ่านคลิปบอร์ด
        import subprocess as sp
        if sys.platform == "win32":
            sp.run(["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $input"], input=text, text=True,
                   encoding="utf-8")
            g.hotkey("ctrl", "v")
        else:
            raise RuntimeError("พิมพ์ภาษาไทยรองรับเฉพาะ Windows")
    return {"ok": True, "typed": len(text)}


def key(a: dict) -> dict:
    g = _gui()
    keys = [k.strip().lower() for k in a["keys"].split("+") if k.strip()]
    g.hotkey(*keys) if len(keys) > 1 else g.press(keys[0])
    return {"ok": True, "keys": keys}


def _uia():
    try:
        from pywinauto import Desktop
    except ImportError as e:
        raise RuntimeError("ต้องติดตั้ง pywinauto (pip install -r requirements-extra.txt) และใช้บน Windows") from e
    return Desktop(backend="uia")


def _window(title: str):
    d = _uia()
    wins = [w for w in d.windows() if title.lower() in (w.window_text() or "").lower()]
    if not wins:
        raise LookupError(f"ไม่พบหน้าต่างที่มีชื่อ '{title}' ใช้ ui_list ดูรายชื่อหน้าต่างก่อน")
    return wins[0]


UIA_KINDS = {"Button", "Edit", "MenuItem", "TabItem", "ListItem", "CheckBox", "RadioButton", "ComboBox", "Hyperlink",
             "TreeItem", "Document", "SplitButton"}


def ui_list(a: dict) -> str:
    if not a.get("window"):
        names = [w.window_text() for w in _uia().windows() if (w.window_text() or "").strip()]
        return "หน้าต่างที่เปิดอยู่:\n" + "\n".join(f"- {n}" for n in names[:60])
    w = _window(a["window"])
    rows = []
    for c in w.descendants():
        try:
            kind = c.element_info.control_type
            name = (c.window_text() or c.element_info.name or "").strip()
        except Exception:
            continue
        if kind in UIA_KINDS and name and len(rows) < 150:
            rows.append(f"- {kind}: {name[:80]}")
    return f"หน้าต่าง '{w.window_text()}':\n" + ("\n".join(rows) or "(ไม่พบปุ่ม/ช่องที่อ่านได้)")


def _control(a: dict):
    w = _window(a["window"])
    name = a["name"].strip().lower()
    best = None
    for c in w.descendants():
        try:
            t = (c.window_text() or c.element_info.name or "").strip().lower()
        except Exception:
            continue
        if t == name:
            return c
        if name in t and best is None:
            best = c
    if best is None:
        raise LookupError(f"ไม่พบ '{a['name']}' ในหน้าต่าง ใช้ ui_list ดูชื่อที่ถูกต้อง")
    return best


def ui_click(a: dict) -> dict:
    c = _control(a)
    c.click_input()
    return {"ok": True, "clicked": a["name"]}


def ui_type(a: dict) -> dict:
    c = _control(a)
    try:
        c.set_edit_text(a["text"])
    except Exception:
        c.click_input()
        c.type_keys(a["text"], with_spaces=True, pause=0.01)
    return {"ok": True, "typed_chars": len(a["text"])}


PC_HANDLERS = {"ui_list": ui_list, "ui_click": ui_click, "ui_type": ui_type, "screenshot": screenshot, "click": click, "type_text": type_text, "key": key,
               "list_workspace": list_workspace, "read_workspace_file": read_workspace_file,
               "write_workspace_file": write_workspace_file, "run_command": run_command,
               "scan_file": scan_file, "quarantine_file": quarantine_file,
               "pc_diagnose": pcdoctor.diagnose, "pc_fix": pcdoctor.fix, **winusers.HANDLERS, **pcapps.HANDLERS, **browserctl.HANDLERS}
