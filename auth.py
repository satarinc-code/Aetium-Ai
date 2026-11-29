"""รหัสผ่าน (scrypt) และ token ล็อกอิน (เก็บเฉพาะ hash ในฐานข้อมูล)"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time

import config
import db

COOKIE = "aetium_session"


# scrypt แบบหนัก (N=2^16 ใช้หน่วยความจำ 64 MB ต่อครั้ง) เดารหัสด้วย GPU ได้ช้ามาก
# รูปแบบใหม่ "scrypt2$N$r$p$salt$hash" / แบบเดิม "scrypt$salt$hash" (N=2^14) ยังตรวจได้ และถูกอัปเกรดตอน login สำเร็จ
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 16, 8, 1


def _scrypt(pw: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(pw.encode(), salt=salt, n=n, r=r, p=p, maxmem=256 * 1024 * 1024, dklen=32 if n > 2 ** 14 else 64)


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    h = _scrypt(pw, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return f"scrypt2${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${h.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        parts = stored.split("$")
        if parts[0] == "scrypt2":
            n, r, p, salt, h = int(parts[1]), int(parts[2]), int(parts[3]), parts[4], parts[5]
            if n > 2 ** 20 or r > 16 or p > 4:
                return False
        else:
            _, salt, h = parts
            n, r, p = 2 ** 14, 8, 1
        calc = _scrypt(pw, bytes.fromhex(salt), n, r, p) if parts[0] == "scrypt2" else \
            hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=n, r=r, p=p)
        return hmac.compare_digest(calc.hex(), h)
    except Exception:
        return False


def needs_rehash(stored: str) -> bool:
    return not stored.startswith(f"scrypt2${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}$")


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
