"""เข้ารหัสข้อมูลของ Aetium ที่เก็บในเครื่อง (encryption at rest) แบบอัตโนมัติ ผู้ใช้แค่ login เหมือนเดิม

Windows Pro/Enterprise/Education: ใช้ EFS ของ Windows กับโฟลเดอร์ข้อมูล (แชต ความจำ ไฟล์ ฐานข้อมูล)
- กุญแจผูกกับบัญชี Windows ของคุณ: เปิดได้เฉพาะเมื่อ login Windows บัญชีนี้ คนที่ถอดฮาร์ดดิสก์ไปอ่าน
  หรือบัญชีอื่นในเครื่องเดียวกันเปิดไฟล์ไม่ได้ ไฟล์ใหม่ในโฟลเดอร์ถูกเข้ารหัสเองทันที
- ทำครั้งเดียวตอนเปิดโปรแกรม (ก่อนเปิดฐานข้อมูล) ไม่มีหน้าต่างถาม ไม่ต้องตั้งรหัสเพิ่ม
- สำรองใบรับรอง EFS ได้ที่ ฟังก์ชัน > Security (ถ้ามีคนรีเซ็ตรหัสผ่าน Windows ของคุณแทนการเปลี่ยนเอง จะต้องใช้ใบสำรองนี้)
ข้ามเมื่อ: ไม่ใช่ Windows, Windows Home (ไม่มี EFS), โหมด External Harddisk (ต้องเปิดได้ทุกเครื่อง), AETIUM_ENCRYPT_DATA=false
รหัสลับ (SMTP/token) เข้ารหัสด้วย DPAPI อีกชั้นใน vault.py อยู่แล้ว
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import config

FILE_ATTRIBUTE_ENCRYPTED = 0x4000
NO_WINDOW = 0x08000000


def _state_path() -> Path:
    return config.DATA_DIR / ".atrest.json"


def enabled() -> bool:
    return (sys.platform == "win32" and os.getenv("AETIUM_ENCRYPT_DATA", "true").lower() != "false"
            and not os.getenv("AETIUM_PORTABLE"))


def is_encrypted(p: Path) -> bool:
    try:
        return bool(os.stat(p).st_file_attributes & FILE_ATTRIBUTE_ENCRYPTED)
    except (AttributeError, OSError):
        return False


def _unencrypted(root: Path, limit: int = 5000) -> list[Path]:
    out = []
    for i, p in enumerate(root.rglob("*")):
        if i > limit:
            break
        if p.is_file() and not is_encrypted(p):
            out.append(p)
    return out


def status() -> dict:
    root = config.DATA_DIR
    st = {}
    try:
        st = json.loads(_state_path().read_text(encoding="utf-8"))
    except Exception:
        pass
    if sys.platform != "win32":
        return {"on": False, "method": "", "note": "เข้ารหัสอัตโนมัติรองรับบน Windows (EFS)"}
    if not enabled():
        return {"on": False, "method": "", "note": "ปิดอยู่ (โหมด External Harddisk หรือ AETIUM_ENCRYPT_DATA=false)"}
    left = len(_unencrypted(root)) if root.exists() else 0
    on = is_encrypted(root) and left == 0
    return {"on": on, "method": "Windows EFS" if is_encrypted(root) else "", "pending_files": left,
            "note": st.get("note", ""), "checked": st.get("t")}


def ensure() -> dict:
    """เรียกตอนเปิดโปรแกรม ก่อนเปิดฐานข้อมูล: เข้ารหัสโฟลเดอร์ข้อมูลถ้ายังไม่ได้ทำ ล้มเหลวก็ใช้งานต่อได้ (บันทึกเหตุไว้)"""
    if not enabled():
        return status()
    root = config.DATA_DIR
    root.mkdir(parents=True, exist_ok=True)
    note = ""
    if not is_encrypted(root) or _unencrypted(root):
        try:
            r = subprocess.run(["cipher", "/e", "/s:" + str(root)], capture_output=True, text=True, timeout=600,
                               creationflags=NO_WINDOW)
            if not is_encrypted(root):
                low = (r.stdout + r.stderr).lower()
                note = ("Windows รุ่นนี้ไม่รองรับ EFS (เช่น Windows Home) ข้อมูลยังไม่เข้ารหัส แนะนำเปิด BitLocker/Device Encryption"
                        if "not supported" in low or "ไม่สนับสนุน" in low or r.returncode else "เข้ารหัสไม่สำเร็จ")
        except Exception as e:
            note = f"เข้ารหัสไม่สำเร็จ ({type(e).__name__})"
    try:
        _state_path().write_text(json.dumps({"t": int(time.time()), "note": note}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return status()


def backup_cert(pfx_path: str) -> dict:
    """สำรองใบรับรอง EFS (cipher /x) — Windows จะถามรหัสผ่านสำหรับไฟล์สำรองเองในหน้าต่างของ Windows"""
    if sys.platform != "win32":
        raise RuntimeError("ใช้ได้เฉพาะ Windows")
    base = pfx_path[:-4] if pfx_path.lower().endswith(".pfx") else pfx_path
    subprocess.Popen(["cmd", "/c", "start", "Aetium - สำรองใบรับรอง EFS", "cmd", "/k", "cipher", "/x", base])
    return {"ok": True, "note": f"เปิดหน้าต่างสำรองแล้ว ตั้งรหัสผ่านของไฟล์สำรองในหน้าต่างนั้น ไฟล์จะอยู่ที่ {base}.pfx เก็บไว้นอกเครื่อง (เช่น USB)"}
