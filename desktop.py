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

คลิกขวาที่ไฟล์ใน Explorer > "สรุปด้วย Aetium" (ตัวติดตั้งเพิ่มให้) = desktop.py --file <ไฟล์>
ถ้าโปรแกรมเปิดอยู่แล้ว ไฟล์จะถูกส่งเข้าหน้าต่างเดิม ไม่เปิดหน้าต่างใหม่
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
_lock = None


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
    if name == "ui_click":
        return f"คลิก '{args.get('name')}' ในหน้าต่าง '{args.get('window')}'\n\nเหตุผล: {args.get('purpose', '-')}"
    if name == "ui_type":
        return (f"พิมพ์ลงช่อง '{args.get('name')}' ในหน้าต่าง '{args.get('window')}':\n{str(args.get('text', ''))[:600]}"
                f"\n\nเหตุผล: {args.get('purpose', '-')}")
    if name == "key":
        return f"กดปุ่ม {args.get('keys')}\n\nเหตุผล: {args.get('purpose', '-')}"
    if name == "browser_click":
        return f"คลิกหมายเลข {args.get('ref')} ในหน้าเว็บ\n\nเหตุผล: {args.get('purpose', '-')}"
    if name == "browser_type":
        return (f"พิมพ์ลงช่องหมายเลข {args.get('ref')} ในหน้าเว็บ:\n{str(args.get('text', ''))[:600]}"
                + ("\n(แล้วกด Enter)" if args.get("enter") else "") + f"\n\nเหตุผล: {args.get('purpose', '-')}")
    if name == "pc_fix":
        import pcdoctor
        try:
            desc, cmd, admin = pcdoctor.plan_fix(args)
        except ValueError as e:
            desc, cmd, admin = str(e), "", False
        return (f"คุณหมอPC ขอแก้ปัญหา: {desc}\n\nเหตุผล: {args.get('purpose', '-')}\n\nคำสั่ง:\n{cmd}"
                + ("\n\n(ต้องใช้สิทธิ์ผู้ดูแล Windows จะถาม UAC อีกครั้ง)" if admin else ""))
    if name == "pc_user_admin":
        import winusers
        try:
            desc = winusers.plan(args)[0]
        except ValueError as e:
            desc = str(e)
        return (f"คุณหมอPC ขอแก้บัญชีผู้ใช้ Windows: {desc}\n\nเหตุผล: {args.get('purpose', '-')}"
                "\n\n(Windows จะถาม UAC อีกครั้ง" + (" แล้วเปิดหน้าต่างให้คุณพิมพ์รหัสผ่านเอง AI ไม่เห็นรหัส)" if args.get("action") == "reset_password" else ")"))
    return json.dumps(args, ensure_ascii=False)[:1500]


def _local_dir() -> Path:
    """ที่เก็บของโปรแกรมบนเครื่อง: แบบพกพา (External Harddisk) เก็บบนไดรฟ์ ไม่ทิ้งร่องรอยบนเครื่องที่เสียบ"""
    if os.getenv("AETIUM_PORTABLE") and os.getenv("DATA_DIR"):
        return Path(os.environ["DATA_DIR"]) / "local"
    return Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share") / "Aetium"


def _log_path() -> Path:
    base = _local_dir()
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


HANDOFF_PORT = int(os.getenv("AETIUM_HANDOFF_PORT", "47611"))         # จองพอร์ตในเครื่องไว้บอกว่ามีหน้าต่าง Aetium เปิดอยู่แล้ว (ไม่รับการเชื่อมต่อจริง)
HANDOFF_MAX = 25 * 1024 * 1024
_pending: dict[str, str] = {}  # รหัส -> เส้นทางไฟล์ที่ผู้ใช้สั่งจากคลิกขวา (หน้าเว็บขอไฟล์ตามรหัสเท่านั้น)


def _handoff_dir() -> Path:
    d = _log_path().parent / "handoff"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _queue_handoff(path: str) -> None:
    rec = {"path": str(Path(path).resolve()), "at": time.time()}
    (_handoff_dir() / f"{time.time_ns()}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")


def _single_instance():
    """คืน socket ที่จองพอร์ตไว้ ถ้ามีหน้าต่างอื่นจองอยู่แล้วคืน None"""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", HANDOFF_PORT))
        return s
    except OSError:
        s.close()
        return None


def _watch_handoff() -> None:
    """หน้าต่างที่เปิดอยู่คอยรับไฟล์จากคลิกขวา แล้วส่งให้หน้าแชตอัปโหลดและขอสรุป"""
    import uuid
    while True:
        time.sleep(1)
        if window is None:
            continue
        for f in sorted(_handoff_dir().glob("*.json")):
            try:
                rec = json.loads(f.read_text(encoding="utf-8"))
                f.unlink()
            except (OSError, ValueError):
                continue
            if time.time() - rec.get("at", 0) > 600 or not Path(rec["path"]).is_file():
                continue
            hid = uuid.uuid4().hex
            _pending[hid] = rec["path"]
            try:
                window.evaluate_js(f"window.aetiumHandoff && window.aetiumHandoff({json.dumps(hid)}, {json.dumps(Path(rec['path']).name)})")
                window.restore()
            except Exception:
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

    def run_tool(self, name: str, args: dict, tainted: bool = False, task: str = "") -> dict:
        args = dict(args or {})
        args.pop("_task", None)   # รหัสงานมาจากหน้าแชตเท่านั้น ไม่ใช่จาก AI
        handler = pc_tools.PC_HANDLERS.get(name)
        if not handler:
            return {"output": f"ไม่รู้จักเครื่องมือ {name}", "is_error": True}
        try:
            if _must_confirm(name, args, bool(tainted)):
                if name in ("browser_click", "browser_type"):
                    title = "🌐 Aetium ขอควบคุมเบราว์เซอร์"
                elif name in pc_tools.SCREEN_ACTIONS:
                    title = "🖱 Aetium ขอควบคุมโปรแกรม/หน้าจอ"
                elif pc_tools.is_dangerous(name, args):
                    title = "⚠ Aetium ขอรันคำสั่งที่อาจลบ เปลี่ยนแปลงเครื่อง หรือเป็นรูปแบบที่โทรจันใช้"
                elif tainted:
                    title = "⚠ Aetium เพิ่งอ่านเว็บ/ไฟล์ภายนอก โปรดตรวจว่าคุณต้องการให้ทำสิ่งนี้จริง"
                else:
                    title = "Aetium ขออนุญาต"
                if not window.create_confirmation_dialog(title, _summary(name, args)):
                    _log(name, args, "denied")
                    return {"output": "ผู้ใช้ไม่อนุญาตบนเครื่อง", "is_error": True}
            result = handler({**args, "_task": task} if name in ("write_workspace_file", "quarantine_file") else args)
            out = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
            _log(name, args, "ok" + (" (tainted)" if tainted else ""), out)
            return {"output": out, "is_error": False}
        except Exception as e:  # ส่งข้อผิดพลาดกลับให้ Aetium อ่าน ไม่ให้โปรแกรมล้ม
            _log(name, args, "error", f"{type(e).__name__}: {e}")
            return {"output": f"{type(e).__name__}: {e}", "is_error": True}

    def install_portable(self) -> dict:
        """ติดตั้ง Aetium ลง External Harddisk: เปิดหน้าต่าง PowerShell ให้ผู้ใช้เลือกไดรฟ์และดูความคืบหน้าเอง"""
        if sys.platform != "win32":
            return {"ok": False, "note": "ใช้ได้บน Windows เท่านั้น"}
        import subprocess
        import config
        copy = window.create_confirmation_dialog(
            "ติดตั้ง Aetium ลง External Harddisk",
            "เสียบ External Harddisk หรือแฟลชไดรฟ์ (ว่างอย่างน้อย 8 GB) ไว้ก่อน\n\n"
            "คัดลอกความจำ ไฟล์ และบัญชีของคุณไปด้วยไหม\n"
            "OK = คัดลอกไปด้วย (ใช้งานต่อได้เหมือนเดิม)\nCancel = เริ่มใหม่บนไดรฟ์ (บัญชีเริ่มต้น)\n\n"
            "แนะนำเปิด BitLocker To Go กับไดรฟ์ ถ้าไดรฟ์หายข้อมูลจะไม่รั่ว")
        args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-NoExit", "-File",
                str(BASE_DIR / "windows" / "portable.ps1"), "-Source", str(BASE_DIR),
                "-HashFile", str(BASE_DIR / "windows" / "account.hash")]
        if copy:
            args += ["-CopyData", "-DataFrom", str(config.DATA_DIR)]
        subprocess.Popen(args, creationflags=0x00000010)   # CREATE_NEW_CONSOLE: เห็นความคืบหน้า
        return {"ok": True, "copy_data": bool(copy)}

    def is_portable(self) -> bool:
        return bool(os.getenv("AETIUM_PORTABLE"))

    def handoff_file(self, hid: str) -> dict:
        """ไฟล์ที่ผู้ใช้คลิกขวา "สรุปด้วย Aetium" (ส่งเป็น base64 ให้หน้าแชตอัปโหลดตามปกติ ผ่านการสแกนไฟล์ของเซิร์ฟเวอร์)"""
        import base64
        path = _pending.pop(hid, None)
        if not path:
            return {"ok": False, "note": "ไม่พบไฟล์"}
        p = Path(path)
        if p.stat().st_size > HANDOFF_MAX:
            return {"ok": False, "note": f"ไฟล์ใหญ่เกิน {HANDOFF_MAX // 2**20} MB"}
        _log("handoff_file", {"path": path}, "ok")
        return {"ok": True, "name": p.name, "b64": base64.b64encode(p.read_bytes()).decode()}

    def file_history(self) -> list:
        """งานที่แก้ไฟล์ใน workspace (ล่าสุดก่อน) สำหรับหน้า ประวัติไฟล์"""
        import journal
        return journal.tasks(pc_tools.workspace())[:100]

    def undo_task(self, task: str) -> dict:
        import journal
        ws = pc_tools.workspace()
        t = next((x for x in journal.tasks(ws) if x["task"] == task), None)
        if not t:
            return {"ok": False, "note": "ไม่พบงานนี้"}
        files = "\n".join(t["files"][:20]) + ("\n…" if len(t["files"]) > 20 else "")
        if not window.create_confirmation_dialog("ย้อนการเปลี่ยนแปลงไฟล์ของงานนี้?",
                                                 f"ไฟล์ที่จะถูกคืนเป็นแบบเดิม:\n{files}\n\nไฟล์ที่งานนี้สร้างใหม่จะถูกย้ายไป .aetium/undone (ไม่ลบ)"):
            return {"ok": False, "note": "ยกเลิก"}
        r = journal.undo_task(ws, task)
        _log("undo_task", {"task": task}, "ok", json.dumps(r, ensure_ascii=False))
        return r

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
    os.environ["AETIUM_DESKTOP"] = "1"   # เซิร์ฟเวอร์รู้ว่าเปิดเบราว์เซอร์ของเครื่องนี้ได้ (เช่น หน้าเข้าสู่ระบบ Google)

    import server
    import config as _cfg
    _cfg.LOCAL_ONLY = True   # Desktop: รับเฉพาะคำขอที่ Host เป็นเครื่องนี้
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
            if _lock:
                _lock.close()  # ปล่อยพอร์ตให้หน้าต่างใหม่
            subprocess.Popen([sys.executable, str(BASE_DIR / "desktop.py")], cwd=BASE_DIR)
            window.destroy()
    except Exception:
        pass


APP_ID = "Aetium.Desktop"


def _taskbar_identity() -> None:
    """ให้ taskbar แสดงเป็นโปรแกรม Aetium (ไม่รวมกลุ่มกับ Python) ต้องเรียกก่อนสร้างหน้าต่าง"""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


def _set_window_icon(title: str) -> None:
    """ใส่โลโก้ Aetium ให้หน้าต่าง (แถบชื่อ + taskbar + Alt+Tab) แทนไอคอน Python"""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        u = ctypes.windll.user32
        u.FindWindowW.restype = ctypes.c_void_p
        u.LoadImageW.restype = ctypes.c_void_p
        u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
        ico = str(BASE_DIR / "static" / "aetium.ico")
        hwnd = None
        for _ in range(40):
            hwnd = u.FindWindowW(None, title)
            if hwnd:
                break
            time.sleep(0.25)
        if not hwnd:
            return
        big = u.LoadImageW(None, ico, 1, 256, 256, 0x10)    # IMAGE_ICON, LR_LOADFROMFILE
        small = u.LoadImageW(None, ico, 1, 32, 32, 0x10)
        if big:
            u.SendMessageW(hwnd, 0x80, ctypes.c_void_p(1), ctypes.c_void_p(big))     # WM_SETICON ICON_BIG
        if small:
            u.SendMessageW(hwnd, 0x80, ctypes.c_void_p(0), ctypes.c_void_p(small))   # ICON_SMALL
    except Exception:
        pass


def main() -> None:
    global window
    _taskbar_identity()
    if "--file" in sys.argv:
        i = sys.argv.index("--file")
        if i + 1 < len(sys.argv) and Path(sys.argv[i + 1]).is_file():
            _queue_handoff(sys.argv[i + 1])
    global _lock
    _lock = _single_instance()
    if _lock is None:  # มีหน้าต่างเปิดอยู่แล้ว: ไฟล์ถูกส่งเข้าคิวให้หน้าต่างนั้นแล้ว
        return
    threading.Thread(target=_watch_handoff, daemon=True).start()
    import updater
    threading.Thread(target=updater.auto, args=(_after_update,), daemon=True).start()
    pc_tools.workspace().mkdir(parents=True, exist_ok=True)
    try:
        import journal
        journal.prune(pc_tools.workspace())
    except Exception:
        pass
    if not os.getenv("AETIUM_SERVER", "").strip():
        try:   # เข้ารหัสข้อมูลในเครื่อง (EFS) ก่อนเปิดฐานข้อมูล ผู้ใช้ไม่ต้องทำอะไร
            import atrest
            atrest.ensure()
        except Exception:
            pass
    url = os.getenv("AETIUM_SERVER", "").strip().rstrip("/") or _start_local_server()
    webview.settings["ALLOW_DOWNLOADS"] = True  # ให้ดาวน์โหลดไฟล์ .docx/.xlsx ที่ Aetium สร้างได้
    import updater
    title = f"Aetium {updater.current_version()}"
    window = webview.create_window(title, url, js_api=PcBridge(), width=1200, height=820, min_size=(720, 520),
                                   text_select=True)   # คลุมดำคัดลอกข้อความแชตได้ (pywebview ปิดไว้เป็นค่าเริ่มต้น)
    storage = _local_dir() / "webview"
    storage.mkdir(parents=True, exist_ok=True)
    # private_mode=False + storage_path = จำการเข้าสู่ระบบไว้ ไม่ต้อง login ทุกครั้ง
    window.events.shown += lambda: threading.Thread(target=_set_window_icon, args=(title,), daemon=True).start()
    try:
        webview.start(private_mode=False, storage_path=str(storage))
    except Exception:
        # เครื่องที่ไม่มี WebView2 (เช่น เสียบ External Harddisk กับเครื่องเก่า): เปิดผ่านเบราว์เซอร์ของเครื่องแทน
        # (โหมดนี้ใช้เครื่องมือบน PC เช่น คุณหมอPC ไม่ได้ ติดตั้ง WebView2 จาก Microsoft แล้วเปิดใหม่)
        import webbrowser
        webbrowser.open(url)
        while True:
            time.sleep(3600)


if __name__ == "__main__":
    main()
