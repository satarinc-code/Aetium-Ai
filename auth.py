"""รหัสผ่าน (scrypt) และ token ล็อกอิน (เก็บเฉพาะ hash ในฐานข้อมูล)"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time

import config
import db

COOKIE = "aetium_session"


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1)
    return f"scrypt${salt.hex()}${h.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        _, salt, h = stored.split("$")
        calc = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1)
        return hmac.compare_digest(calc.hex(), h)
    except Exception:
        return False


def check_password_policy(pw: str) -> str | None:
    if len(pw) < 10:
        return "รหัสผ่านต้องยาวอย่างน้อย 10 ตัวอักษร"
    return None


def _th(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_session(uid: int, agent: str = "") -> str:
    token = secrets.token_urlsafe(32)
    db.save_token(_th(token), uid, time.time() + config.SESSION_DAYS * 86400, agent)
    return token


def user_from_token(token: str | None) -> dict | None:
    return db.token_user(_th(token)) if token else None


def end_session(token: str | None) -> None:
    if token:
        db.delete_token(_th(token))


# กันเดารหัสผ่าน: ล็อกชั่วคราวหลังผิด 5 ครั้งใน 15 นาที (ต่อ ชื่อผู้ใช้+IP)
_fails: dict[str, list[float]] = {}


def too_many_failures(key: str) -> bool:
    now = time.time()
    _fails[key] = [t for t in _fails.get(key, []) if now - t < 900]
    return len(_fails[key]) >= 5


def record_failure(key: str) -> None:
    _fails.setdefault(key, []).append(time.time())


def clear_failures(key: str) -> None:
    _fails.pop(key, None)
