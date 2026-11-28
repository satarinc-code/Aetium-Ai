"""Aetium Desktop — หน้าต่างโปรแกรมบน PC (Windows/macOS/Linux)

เปิดหน้าเว็บ Aetium ของเซิร์ฟเวอร์ของคุณ (AETIUM_SERVER) ในหน้าต่างโปรแกรม แล้วเพิ่มความสามารถที่เว็บทำไม่ได้:
ให้ Aetium อ่าน/เขียนไฟล์ใน "โฟลเดอร์งาน" และรันคำสั่งบนเครื่องนี้ได้ทันที (AUTO_APPROVE=true ค่าเริ่มต้น)
ยกเว้นคำสั่งอันตราย (ลบ ฟอร์แมต ปิด/รีสตาร์ตเครื่อง แก้ registry/บัญชี ฯลฯ) ที่ยังถามยืนยันในกล่องของ Windows เสมอ
ทุกการกระทำถูกบันทึกในไฟล์ actions.log (ดูย้อนหลังได้ว่า Aetium ทำอะไรไปบ้าง)

ตั้งค่าในไฟล์ .env ข้างโปรแกรม:
  AETIUM_SERVER=https://aetium.local          ที่อยู่เซิร์ฟเวอร์ Aetium (ไม่ใส่ = รันเซิร์ฟเวอร์ในเครื่องนี้เอง)
  WORKSPACE_DIR=C:\\Users\\me\\Aetium-workspace   โฟลเดอร์ที่ Aetium เข้าถึงได้
  AUTO_APPROVE=true                         false = ถามยืนยันทุกครั้งที่เขียนไฟล์/รันคำสั่ง (แบบเดิม)
  ALLOW_COMMANDS=true                       false = ไม่ให้ Aetium รันคำสั่งเลย
"""
from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

import webview  # noqa: E402  (pywebview)

import pc_tools  # noqa: E402

window = None


def _summary(name: str, args: dict) -> str:
    if name == "run_command":
        return (f"Aetium ขอรันคำสั่งบนเครื่องนี้\n\nเหตุผล: {args.get('purpose', '-')}\n\n"
                f"คำสั่ง:\n{args.get('command', '')}\n\nโฟลเดอร์: {pc_tools._ws_path(args.get('cwd'))}")
    if name == "write_workspace_file":
        content = args.get("content", "")
        preview = content[:600] + ("\n…" if len(content) > 600 else "")
        return f"Aetium ขอเขียนไฟล์\n{pc_tools._ws_path(args.get('path'))}\n({len(content)} ตัวอักษร)\n\n{preview}"
    if name == "click":
        return f"คลิกที่ ({args.get('x')}, {args.get('y')})\n\nเหตุผล: {args.get('purpose', '-')}"
    if name == "type_text":
        return f"พิมพ์ข้อความ:\n{str(args.get('text', ''))[:600]}\n\nเหตุผล: {args.get('purpose', '-')}"
    if name == "key":
        return f"กดปุ่ม {args.get('keys')}\n\nเหตุผล: {args.get('purpose', '-')}"
    return json.dumps(args, ensure_ascii=False)[:1500]


def _log_path() -> Path:
    base = Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share") / "Aetium"
    base.mkdir(parents=True, exist_ok=True)
    return base / "actions.log"


def _log(name: str, args: dict, status: str, output: str = "") -> None:
    try:
        rec = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "tool": name, "status": status,
               "args": {k: (v if len(str(v)) < 400 else str(v)[:400] + "…") for k, v in args.items()},
               "output": output[:300]}
        with _log_path().open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _must_confirm(name: str, args: dict, tainted: bool = False) -> bool:
    if pc_tools.is_dangerous(name, args):
        return True  # คำสั่งอันตราย: ถามเสมอ
    if tainted and name in pc_tools.PC_NEEDS_APPROVAL:
        return True  # AI เพิ่งอ่านเว็บ/ไฟล์ภายนอก อาจถูกคำสั่งแฝงหลอก: ถามก่อนเสมอ
    auto = os.getenv("AUTO_APPROVE", "true").lower() == "true"
    return name in pc_tools.PC_NEEDS_APPROVAL and not auto


class PcBridge:
    """หน้าเว็บเรียกผ่าน window.pywebview.api.<ชื่อฟังก์ชัน>"""

    def info(self) -> dict:
        return {"workspace": str(pc_tools.workspace()),
                "commands": os.getenv("ALLOW_COMMANDS", "true").lower() == "true",
                "auto_approve": os.getenv("AUTO_APPROVE", "true").lower() == "true",
                "platform": sys.platform}

    def run_tool(self, name: str, args: dict, tainted: bool = False) -> dict:
        args = args or {}
        handler = pc_tools.PC_HANDLERS.get(name)
        if not handler:
            return {"output": f"ไม่รู้จักเครื่องมือ {name}", "is_error": True}
        try:
            if _must_confirm(name, args, bool(tainted)):
                if name in pc_tools.SCREEN_ACTIONS:
                    title = "🖱 Aetium ขอควบคุมหน้าจอ"
                elif pc_tools.is_dangerous(name, args):
                    title = "⚠ Aetium ขอรันคำสั่งที่อาจลบ เปลี่ยนแปลงเครื่อง หรือเป็นรูปแบบที่โทรจันใช้"
                elif tainted:
                    title = "⚠ Aetium เพิ่งอ่านเว็บ/ไฟล์ภายนอก โปรดตรวจว่าคุณต้องการให้ทำสิ่งนี้จริง"
                else:
                    title = "Aetium ขออนุญาต"
                if not window.create_confirmation_dialog(title, _summary(name, args)):
                    _log(name, args, "denied")
                    return {"output": "ผู้ใช้ไม่อนุญาตบนเครื่อง", "is_error": True}
            result = handler(args)
            out = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
            _log(name, args, "ok" + (" (tainted)" if tainted else ""), out)
            return {"output": out, "is_error": False}
        except Exception as e:  # ส่งข้อผิดพลาดกลับให้ Aetium อ่าน ไม่ให้โปรแกรมล้ม
            _log(name, args, "error", f"{type(e).__name__}: {e}")
            return {"output": f"{type(e).__name__}: {e}", "is_error": True}

    def action_log(self, n: int = 50) -> list:
        """หน้าเว็บเรียกดูประวัติการกระทำล่าสุดบนเครื่องนี้"""
        try:
            lines = _log_path().read_text(encoding="utf-8").splitlines()[-n:]
            return [json.loads(x) for x in lines]
        except (OSError, ValueError):
            return []


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_local_server() -> str:
    """โหมดออฟไลน์/ทดลอง: รันเซิร์ฟเวอร์ Aetium ในเครื่องนี้ (ต้องมี ANTHROPIC_API_KEY ใน .env)"""
    import uvicorn

    import server
    port = _free_port()
    cfg = uvicorn.Config(server.app, host="127.0.0.1", port=port, log_level="warning")
    threading.Thread(target=uvicorn.Server(cfg).run, daemon=True).start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    return url


def _after_update(r: dict) -> None:
    """อัปเดตเสร็จ (เบื้องหลัง): ถามว่าจะเปิดโปรแกรมใหม่เลยไหม"""
    for _ in range(60):
        if window is not None:
            break
        time.sleep(1)
    msg = f"อัปเดต Aetium จาก {r['from']} เป็น {r['to']} แล้ว\n\n{r.get('notes') or ''}\n\nเปิดโปรแกรมใหม่ตอนนี้เลยไหม"
    try:
        if window and window.create_confirmation_dialog("Aetium อัปเดตแล้ว", msg):
            import subprocess
            subprocess.Popen([sys.executable, str(BASE_DIR / "desktop.py")], cwd=BASE_DIR)
            window.destroy()
    except Exception:
        pass


def main() -> None:
    global window
    import updater
    threading.Thread(target=updater.auto, args=(_after_update,), daemon=True).start()
    pc_tools.workspace().mkdir(parents=True, exist_ok=True)
    url = os.getenv("AETIUM_SERVER", "").strip().rstrip("/") or _start_local_server()
    webview.settings["ALLOW_DOWNLOADS"] = True  # ให้ดาวน์โหลดไฟล์ .docx/.xlsx ที่ Aetium สร้างได้
    import updater
    window = webview.create_window(f"Aetium {updater.current_version()}", url, js_api=PcBridge(), width=1200, height=820, min_size=(720, 520))
    storage = Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share") / "Aetium" / "webview"
    storage.mkdir(parents=True, exist_ok=True)
    # private_mode=False + storage_path = จำการเข้าสู่ระบบไว้ ไม่ต้อง login ทุกครั้ง
    webview.start(private_mode=False, storage_path=str(storage))


if __name__ == "__main__":
    main()
