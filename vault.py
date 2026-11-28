"""คลังรหัสลับที่เข้ารหัส: รหัส SMTP/IMAP, token ของ MCP/API, คีย์อื่นๆ

Windows: เข้ารหัสด้วย DPAPI ของบัญชีผู้ใช้ Windows (ถอดได้เฉพาะผู้ใช้คนนี้บนเครื่องนี้) ไม่ต้องติดตั้งอะไรเพิ่ม
เครื่องอื่น: เข้ารหัสด้วย Fernet (AES) โดยกุญแจเก็บใน DATA_DIR/vault.key (สิทธิ์ 600) หรือ AETIUM_VAULT_KEY
ค่าที่เก็บไม่ถูกเขียนลง log/trace และหน้าเว็บแสดงแค่ชื่อ
การอ่านค่า: get("smtp_password") -> คืน env เดิม (SMTP_PASSWORD) ถ้ามี ไม่งั้นอ่านจากคลัง
"""
from __future__ import annotations

import base64
import os
import sys

import config
import db

NAME_OK = __import__("re").compile(r"^[a-z0-9_.\-]{2,64}$")


# ---------------- Windows DPAPI (ctypes ไม่ต้องใช้ pywin32) ----------------
def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    inp = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = BLOB()
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(inp), None, None, None, None, 0x1, ctypes.byref(out))  # 0x1 = UI_FORBIDDEN
    if not ok:
        raise OSError("DPAPI ล้มเหลว")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def _fernet():
    from cryptography.fernet import Fernet
    key = os.getenv("AETIUM_VAULT_KEY", "").encode()
    if not key:
        p = config.DATA_DIR / "vault.key"
        if not p.exists():
            p.write_bytes(Fernet.generate_key())
            try:
                os.chmod(p, 0o600)
            except OSError:
                pass
        key = p.read_bytes().strip()
    return Fernet(key)


def method() -> str:
    return "dpapi" if sys.platform == "win32" else "fernet"


def _encrypt(value: str) -> tuple[str, str]:
    m = method()
    raw = value.encode("utf-8")
    if m == "dpapi":
        return base64.b64encode(_dpapi(raw, True)).decode(), m
    return _fernet().encrypt(raw).decode(), m


def _decrypt(blob: str, m: str) -> str:
    if m == "dpapi":
        return _dpapi(base64.b64decode(blob), False).decode("utf-8")
    return _fernet().decrypt(blob.encode()).decode("utf-8")


def put(name: str, value: str) -> None:
    name = name.strip().lower()
    if not NAME_OK.match(name):
        raise ValueError("ชื่อรหัสลับใช้ได้เฉพาะ a-z 0-9 _ . - (2–64 ตัว)")
    blob, m = _encrypt(value)
    with db.conn() as c:
        c.execute("INSERT INTO secrets(name, blob, method, updated_at) VALUES (?,?,?,?) "
                  "ON CONFLICT(name) DO UPDATE SET blob=excluded.blob, method=excluded.method, updated_at=excluded.updated_at",
                  (name, blob, m, db.now_iso()))


def get(name: str, default: str = "") -> str:
    """env (ชื่อตัวพิมพ์ใหญ่) ชนะ ถ้าไม่มีอ่านจากคลัง"""
    env = os.getenv(name.upper(), "")
    if env:
        return env
    with db.conn() as c:
        r = c.execute("SELECT blob, method FROM secrets WHERE name=?", (name.lower(),)).fetchone()
    if not r:
        return default
    try:
        return _decrypt(r["blob"], r["method"])
    except Exception:
        return default


def names() -> list[dict]:
    with db.conn() as c:
        return [{"name": r["name"], "method": r["method"], "updated_at": r["updated_at"]}
                for r in c.execute("SELECT name, method, updated_at FROM secrets ORDER BY name")]


def delete(name: str) -> bool:
    with db.conn() as c:
        return c.execute("DELETE FROM secrets WHERE name=?", (name.lower(),)).rowcount > 0
