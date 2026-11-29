"""ซิงก์สิ่งที่ Aetium เรียนรู้ข้ามเครื่อง: Google Drive ในตัว (ไม่ต้องลงแอป Google Drive) หรือโฟลเดอร์ซิงก์ใดก็ได้

ซิงก์: ความจำ · ทักษะ · ประวัติแชต · การให้คะแนน 👍/👎 (ข้อมูลฝึก) ไม่ซิงก์: โมเดล (แต่ละเครื่องเลือกตัวที่เหมาะเอง) ไฟล์ รหัสลับ บัญชี
- เปิด Aetium (ในเครื่องหรือ External Harddisk) แล้วซิงก์ทันที จากนั้นทุก 30 วินาทีขณะใช้งาน / 1 นาทีเมื่อว่าง
  รอบที่ไม่มีอะไรเปลี่ยนทั้งสองฝั่งไม่ส่งข้อมูล (ดูแค่รายชื่อไฟล์)
- ไม่วางฐานข้อมูลตัวจริงใน Drive (เปิด 2 เครื่องพร้อมกันแล้วไฟล์พัง) แต่ละเครื่องเขียนไฟล์ของตัวเอง <รหัสเครื่อง>.aesync
  แล้วอ่านของเครื่องอื่นมารวม ไม่มีใครเขียนทับไฟล์ของกัน
- ลบที่เครื่องหนึ่ง (ความจำ/ทักษะ/แชต) เครื่องอื่นลบตามด้วย (เก็บรายการที่ลบไว้ 180 วัน)
- เข้ารหัสก่อนออกจากเครื่องด้วยรหัสซิงก์ที่ผู้ใช้ตั้ง (scrypt -> กุญแจ 64 ไบต์) ใช้ไลบรารีมาตรฐานของ Python เท่านั้น:
  เข้ารหัสแบบ stream (keyed BLAKE2b ในโหมด counter) + ตรวจความถูกต้องด้วย keyed BLAKE2b (encrypt-then-MAC)
  Google หรือใครที่เปิด Drive ได้ อ่าน/แก้ไฟล์ไม่ได้ ไฟล์ที่ถูกแก้จะถูกปฏิเสธ
- กุญแจเก็บในคลังรหัสลับของเครื่อง (Windows DPAPI) ไม่เก็บรหัสซิงก์ตัวจริง
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import socket
import threading
import time
import zlib
from pathlib import Path

import config
import db

log = logging.getLogger("aetium.sync")
MAGIC = b"AESY1"
TOMB_DAYS = 180
_lock = threading.Lock()


# ---------------- เข้ารหัส (stdlib เท่านั้น ใช้ได้ทั้ง Python ฝังในตัวบน Windows) ----------------
def derive(passphrase: str, salt: bytes) -> bytes:
    return hashlib.scrypt(passphrase.encode("utf-8"), salt=salt, n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=64)


def _stream(key: bytes, nonce: bytes, n: int) -> bytes:
    out = bytearray()
    i = 0
    while len(out) < n:
        out += hashlib.blake2b(nonce + i.to_bytes(8, "big"), key=key, digest_size=64).digest()
        i += 1
    return bytes(out[:n])


def _xor(a: bytes, b: bytes) -> bytes:
    return (int.from_bytes(a, "big") ^ int.from_bytes(b, "big")).to_bytes(len(a), "big") if a else b""


def _tag(key: bytes, data: bytes) -> bytes:
    return hashlib.blake2b(data, key=key, digest_size=32).digest()


def seal(key: bytes, obj: dict) -> bytes:
    raw = zlib.compress(json.dumps(obj, ensure_ascii=False).encode("utf-8"), 6)
    nonce = secrets.token_bytes(16)
    ct = _xor(raw, _stream(key[:32], nonce, len(raw)))
    body = MAGIC + nonce + ct
    return body + _tag(key[32:], body)


def open_sealed(key: bytes, blob: bytes) -> dict:
    if len(blob) < len(MAGIC) + 48 or not blob.startswith(MAGIC):
        raise ValueError("ไม่ใช่ไฟล์ซิงก์ของ Aetium")
    body, tag = blob[:-32], blob[-32:]
    if not hmac.compare_digest(_tag(key[32:], body), tag):
        raise ValueError("รหัสซิงก์ไม่ตรง หรือไฟล์ถูกแก้ไข")
    nonce, ct = body[len(MAGIC):len(MAGIC) + 16], body[len(MAGIC) + 16:]
    return json.loads(zlib.decompress(_xor(ct, _stream(key[:32], nonce, len(ct)))).decode("utf-8"))


def _check(key: bytes) -> str:
    return _tag(key[32:], b"aetium-sync-check").hex()


# ---------------- รหัสซิงก์ + กุญแจกู้คืน ----------------
_REC_ALPHA = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def new_recovery_code() -> str:
    """กุญแจกู้คืน 30 ตัวอักษร (~150 บิต) เช่น K7QX2-...  ใช้แทนรหัสซิงก์ได้เมื่อลืม"""
    raw = "".join(secrets.choice(_REC_ALPHA) for _ in range(30))
    return "-".join(raw[i:i + 5] for i in range(0, 30, 5))


def _norm_rec(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (code or "").upper())


def _wrap(master: bytes, slot: str, secret: str) -> dict:
    salt = secrets.token_bytes(16)
    kek = derive(_norm_rec(secret) if slot == "rec" else secret, salt)
    import base64
    return {f"salt_{slot}": salt.hex(), f"wrap_{slot}": base64.b64encode(seal(kek, {"k": master.hex()})).decode()}


def _unwrap(meta: dict, slot: str, secret: str) -> bytes | None:
    import base64
    if not meta.get(f"wrap_{slot}"):
        return None
    kek = derive(_norm_rec(secret) if slot == "rec" else secret, bytes.fromhex(meta[f"salt_{slot}"]))
    try:
        return bytes.fromhex(open_sealed(kek, base64.b64decode(meta[f"wrap_{slot}"]))["k"])
    except ValueError:
        return None


def unlock(meta: dict, passphrase: str) -> bytes:
    """คืนกุญแจหลักจากรหัสซิงก์ (รองรับแบบเดิม v1 ที่กุญแจคือรหัสที่แปลงแล้วโดยตรง)"""
    if meta.get("v", 1) >= 2:
        key = _unwrap(meta, "pass", passphrase)
    else:
        key = derive(passphrase, bytes.fromhex(meta["salt"]))
    if not key or not hmac.compare_digest(_check(key), meta.get("check", "")):
        raise ValueError("รหัสซิงก์ไม่ตรงกับที่ตั้งไว้บนเครื่องแรก")
    return key


# ---------------- สำรองกุญแจกู้คืนไว้ใน Drive (ผู้ใช้เลือกเปิดเอง) ----------------
# เก็บในโฟลเดอร์ซ่อนของแอป (appDataFolder) ซึ่งเปิดได้เฉพาะ Aetium ที่ล็อกอินบัญชี Google นั้น
# ข้อแลกเปลี่ยน: ใครเข้าบัญชี Google ของคุณได้ + มีเครื่องที่ติดตั้ง Aetium จะตั้งรหัสซิงก์ใหม่ได้
ESCROW = "recovery.key"


def escrow_get(st) -> str:
    try:
        return (st.read(ESCROW) or b"").decode("utf-8").strip()
    except FileNotFoundError:
        return ""


def _escrow_set(uid: int, st, code: str) -> None:
    st.write(ESCROW, code.encode("utf-8"))
    s = _state(uid)
    s["escrow"] = bool(code)
    _state_path(uid).write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")


def make_recovery(user: dict, passphrase: str, escrow: bool | None = None) -> str:
    """สร้างกุญแจกู้คืนใหม่ (ซิงก์ที่ตั้งก่อนมีกุญแจกู้คืน หรือทำกุญแจเดิมหาย) ต้องใส่รหัสซิงก์ยืนยัน
    escrow: True เก็บสำรองใน Drive · False ลบสำรอง · None คงตามเดิม (ถ้าเคยเก็บไว้ จะอัปเดตเป็นกุญแจใหม่)"""
    st = store_for(user)
    meta = st.get_meta()
    if not meta:
        raise ValueError("ยังไม่ได้ตั้งค่าซิงก์")
    key = unlock(meta, passphrase)
    if escrow is None:
        escrow = bool(escrow_get(st))
    code = new_recovery_code()
    st.put_meta({"v": 2, "check": meta["check"], "created": meta.get("created", db.now_iso()),
                 **_wrap(key, "pass", passphrase), **_wrap(key, "rec", code)})
    if escrow or escrow_get(st):
        _escrow_set(user["id"], st, code if escrow else "")
    return code


def set_escrow(user: dict, passphrase: str, on: bool) -> dict:
    """เปิด: สร้างกุญแจกู้คืนใหม่และเก็บสำรองใน Drive · ปิด: ลบสำรอง (กุญแจที่จดไว้ยังใช้ได้)"""
    if on:
        return {"escrow": True, "recovery_key": make_recovery(user, passphrase, escrow=True)}
    st = store_for(user)
    unlock(st.get_meta() or {}, passphrase)
    _escrow_set(user["id"], st, "")
    return {"escrow": False}


def recover(user: dict, recovery_key: str, new_passphrase: str, mode: str = "gdrive", folder: str = "") -> dict:
    """ลืมรหัสซิงก์: ใช้กุญแจกู้คืนตั้งรหัสใหม่ ข้อมูลใน Drive และเครื่องอื่นใช้ต่อได้ (กุญแจหลักไม่เปลี่ยน)"""
    if len(new_passphrase or "") < 8:
        raise ValueError("รหัสซิงก์ใหม่ต้องยาวอย่างน้อย 8 ตัว")
    if mode == "gdrive":
        st = gdrive.Store(user["id"], _safe(user["username"]))
    else:
        st = FolderStore(folder, user["username"])
    meta = st.get_meta()
    if not meta:
        raise ValueError("ไม่พบข้อมูลซิงก์ในที่นี้")
    if not (recovery_key or "").strip():   # ไม่ได้จดไว้: ใช้กุญแจที่สำรองไว้ใน Drive (ถ้าเปิดไว้)
        recovery_key = escrow_get(st)
        if not recovery_key:
            raise ValueError("ไม่ได้เก็บสำรองกุญแจไว้ใน Drive ต้องใส่กุญแจกู้คืนที่จดไว้")
    key = _unwrap(meta, "rec", recovery_key)
    if not key or not hmac.compare_digest(_check(key), meta.get("check", "")):
        raise ValueError("กุญแจกู้คืนไม่ถูกต้อง")
    st.put_meta({**meta, **_wrap(key, "pass", new_passphrase)})
    return setup(user, new_passphrase, mode, folder)


# ---------------- ตั้งค่า ----------------
def _cfg_path() -> Path:
    return config.DATA_DIR / "sync.json"


def _cfg() -> dict:
    try:
        return json.loads(_cfg_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_cfg(c: dict) -> None:
    _cfg_path().write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")


def device_id() -> str:
    c = _cfg()
    if not c.get("device"):
        c["device"] = secrets.token_hex(6)
        _save_cfg(c)
    return c["device"]


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.\-]", "_", name)[:64] or "user"


def _key(uid: int) -> bytes | None:
    import vault
    h = vault.get(f"sync_key_{uid}")
    try:
        return bytes.fromhex(h) if h else None
    except ValueError:
        return None


def find_drive_folders() -> list[str]:
    """โฟลเดอร์ซิงก์ในเครื่อง (ถ้ามี Google Drive for desktop / OneDrive) ใช้แทนการเชื่อม Google Drive ในตัวได้"""
    out = []
    if os.name == "nt":
        for letter in "GHIJKLMNOPQRSTUVWXYZDEF":
            for n in ("My Drive", "ไดรฟ์ของฉัน"):
                p = Path(f"{letter}:\\{n}")
                try:
                    if p.is_dir():
                        out.append(str(p))
                except OSError:
                    pass
    home = Path.home()
    for p in [home / "Google Drive" / "My Drive", home / "My Drive", Path(os.getenv("OneDrive", "") or home / "OneDrive")]:
        try:
            if p.is_dir() and str(p) not in out:
                out.append(str(p))
        except OSError:
            pass
    return out


# ---------------- ที่เก็บ: โฟลเดอร์ในเครื่อง หรือ Google Drive ในตัว (ไม่ต้องลงแอป Google Drive) ----------------
class FolderStore:
    """โฟลเดอร์ที่โปรแกรมซิงก์อื่นดูแล: <folder>/Aetium-Sync/<user>/"""

    def __init__(self, folder: str, username: str):
        self.d = Path(folder) / "Aetium-Sync" / _safe(username)

    def ready(self) -> None:
        if not self.d.parent.parent.is_dir():
            raise ValueError(f"ไม่พบโฟลเดอร์ {self.d.parent.parent}")
        self.d.mkdir(parents=True, exist_ok=True)

    def list_ext(self, ext: str) -> dict[str, str]:
        """{ชื่อไฟล์ไม่รวมนามสกุล: เวอร์ชัน} เวอร์ชันเปลี่ยนเมื่อไฟล์เปลี่ยน"""
        out = {}
        for p in self.d.glob(f"*{ext}"):
            st = p.stat()
            out[p.name[:-len(ext)]] = f"{st.st_mtime_ns}:{st.st_size}"
        return out

    def read(self, fname: str) -> bytes:
        return (self.d / fname).read_bytes()

    def write(self, fname: str, blob: bytes) -> None:
        tmp = self.d / f".{fname}.tmp"   # เขียนไฟล์ชั่วคราวแล้วสลับ ไม่ให้โปรแกรมซิงก์ส่งไฟล์ครึ่งๆ กลางๆ
        tmp.write_bytes(blob)
        os.replace(tmp, self.d / fname)

    def list(self) -> dict[str, str]:
        return self.list_ext(".aesync")

    def get(self, dev: str) -> bytes:
        return self.read(f"{dev}.aesync")

    def put(self, dev: str, blob: bytes) -> None:
        self.write(f"{dev}.aesync", blob)

    def put_backup(self, name: str, blob: bytes) -> None:
        b = self.d / "backups"
        b.mkdir(exist_ok=True)
        tmp = b / f".{name}.tmp"
        tmp.write_bytes(blob)
        os.replace(tmp, b / f"{name}.aebak")

    def list_backups(self) -> list[dict]:
        b = self.d / "backups"
        return [{"name": p.stem, "size": p.stat().st_size} for p in b.glob("*.aebak")] if b.is_dir() else []

    def get_backup(self, name: str) -> bytes:
        return (self.d / "backups" / f"{name}.aebak").read_bytes()

    def delete_backup(self, name: str) -> None:
        (self.d / "backups" / f"{name}.aebak").unlink(missing_ok=True)

    def get_meta(self) -> dict | None:
        p = self.d / "sync-meta.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def put_meta(self, meta: dict) -> None:
        (self.d / "sync-meta.json").write_text(json.dumps(meta), encoding="utf-8")


import gdrive  # noqa: E402


def store_for(user: dict) -> FolderStore | gdrive.Store:
    u = _cfg().get("users", {}).get(str(user["id"])) or {}
    if u.get("mode") == "gdrive":
        return gdrive.Store(user["id"], _safe(user["username"]))
    if not u.get("folder"):
        raise ValueError("ยังไม่ได้ตั้งค่าซิงก์")
    return FolderStore(u["folder"], user["username"])


def setup(user: dict, passphrase: str, mode: str = "gdrive", folder: str = "", escrow: bool = False) -> dict:
    """เครื่องแรก: สร้างรหัสซิงก์ · เครื่องถัดไป: ใช้รหัสเดิม (ตรวจว่าตรงกับที่ตั้งไว้)"""
    import vault
    if len(passphrase or "") < 8:
        raise ValueError("รหัสซิงก์ต้องยาวอย่างน้อย 8 ตัว (ใช้รหัสเดียวกันทุกเครื่อง)")
    if mode == "gdrive":
        if not gdrive.connected(user["id"]):
            raise ValueError("ยังไม่ได้เชื่อม Google Drive กดปุ่มเชื่อม Google Drive ก่อน")
        st = gdrive.Store(user["id"], _safe(user["username"]))
    elif mode == "folder":
        folder = (folder or "").strip().strip('"')
        if not folder or not Path(folder).is_dir():
            raise ValueError("ไม่พบโฟลเดอร์นี้")
        st = FolderStore(folder, user["username"])
    else:
        raise ValueError("mode ต้องเป็น gdrive หรือ folder")
    st.ready()
    meta = st.get_meta()
    recovery = None
    if meta:
        key = unlock(meta, passphrase)
    else:   # เครื่องแรก: กุญแจหลักสุ่ม ห่อด้วยรหัสซิงก์ และด้วยกุญแจกู้คืน (เผื่อลืมรหัส)
        key = secrets.token_bytes(64)
        recovery = new_recovery_code()
        st.put_meta({"v": 2, "check": _check(key), "created": db.now_iso(), **_wrap(key, "pass", passphrase),
                     **_wrap(key, "rec", recovery)})
    vault.put(f"sync_key_{user['id']}", key.hex())
    device_id()
    c = _cfg()
    c.setdefault("users", {})[str(user["id"])] = {"mode": mode, "folder": folder if mode == "folder" else ""}
    _save_cfg(c)
    _state_path(user["id"]).unlink(missing_ok=True)
    r = sync(user, force=True)
    r["joined"] = bool(meta)
    if recovery:
        r["recovery_key"] = recovery   # แสดงครั้งเดียว ให้ผู้ใช้จดหรือพิมพ์เก็บไว้
        if escrow:                     # ผู้ใช้เลือกเก็บสำรองไว้ใน Drive ด้วย
            _escrow_set(user["id"], st, recovery)
        r["escrow"] = bool(escrow)
    elif meta:
        s2 = _state(user["id"])
        s2["escrow"] = bool(escrow_get(st))
        _state_path(user["id"]).write_text(json.dumps(s2, ensure_ascii=False), encoding="utf-8")
    start_loop()
    return r


def disable(user: dict) -> None:
    import vault
    c = _cfg()
    c.get("users", {}).pop(str(user["id"]), None)
    _save_cfg(c)
    vault.delete(f"sync_key_{user['id']}")


def status(user: dict) -> dict:
    u = _cfg().get("users", {}).get(str(user["id"]))
    st = _state(user["id"])
    out = {"enabled": bool(u), "mode": (u or {}).get("mode", ""), "folder": (u or {}).get("folder", ""),
           "device": device_id(), "device_name": socket.gethostname(), "folders": find_drive_folders(),
           "gdrive": gdrive.status(user["id"]), "last": st.get("last"), "last_error": st.get("last_error", ""),
           "devices": st.get("devices", []), "last_got": st.get("last_got", {}), "interval": [FAST, SLOW],
           "escrow": bool(st.get("escrow"))}
    if u and not _key(user["id"]):
        out["need_passphrase"] = True   # เช่น เปิดจาก External Harddisk บนเครื่องอื่น: ใส่รหัสซิงก์อีกครั้ง
    return out


# ---------------- สถานะในเครื่อง (รายการที่รู้จัก/ที่ถูกลบ) ----------------
def _state_path(uid: int) -> Path:
    return config.DATA_DIR / f"sync-state-{uid}.json"


def _state(uid: int) -> dict:
    try:
        return json.loads(_state_path(uid).read_text(encoding="utf-8"))
    except Exception:
        return {}


def _mkey(fact: str) -> str:
    return hashlib.sha1(" ".join(fact.split()).lower().encode("utf-8")).hexdigest()[:20]


def snapshot(uid: int) -> dict:
    with db.conn() as c:
        mem = [dict(r) for r in c.execute("SELECT category,fact,importance,kind,created_at FROM memories WHERE user_id=?", (uid,))]
        sk = [dict(r) for r in c.execute("SELECT name,when_to_use,steps,version,uses,source,created_at,updated_at,status,"
                                         "script,success,fail FROM skills WHERE user_id=?", (uid,))]
        fb = [dict(r) for r in c.execute("SELECT conv_id,msg_index,rating,note,question,answer,tools,created_at FROM feedback "
                                         "WHERE user_id=?", (uid,))]
    for m in mem:
        m["k"] = _mkey(m["fact"])
    return {"memories": mem, "skills": sk, "feedback": fb}   # แชตแยกไฟล์เป็นกลุ่ม (_conv_buckets)


def _keys(s: dict, uid: int) -> dict:
    with db.conn() as c:
        convs = [r[0] for r in c.execute("SELECT id FROM conversations WHERE user_id=?", (uid,))]
    return {"mem": [m["k"] for m in s["memories"]], "skill": [x["name"] for x in s["skills"]], "conv": convs}


# ---------------- รวมข้อมูลจากเครื่องอื่น ----------------
def _apply_tombs(uid: int, tomb: dict) -> int:
    n = 0
    with db.conn() as c:
        gone = set(tomb.get("mem", {}))
        if gone:
            for r in c.execute("SELECT id,fact FROM memories WHERE user_id=?", (uid,)).fetchall():
                if _mkey(r["fact"]) in gone:
                    c.execute("DELETE FROM memories WHERE id=?", (r["id"],))
                    c.execute("DELETE FROM memories_fts WHERE rowid=?", (r["id"],))
                    n += 1
        for name, t in tomb.get("skill", {}).items():
            r = c.execute("SELECT id,updated_at FROM skills WHERE user_id=? AND name=?", (uid, name)).fetchone()
            if r and (r["updated_at"] or "") <= _iso(t):
                c.execute("DELETE FROM skills WHERE id=?", (r["id"],))
                c.execute("DELETE FROM skills_fts WHERE rowid=?", (r["id"],))
                n += 1
        for cid, t in tomb.get("conv", {}).items():
            n += c.execute("DELETE FROM conversations WHERE id=? AND user_id=? AND updated<=?", (cid, uid, t)).rowcount
    return n


def _iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t))


def _merge(uid: int, peer: dict, tomb: dict) -> dict:
    got = {"memories": 0, "skills": 0, "convs": 0, "feedback": 0}
    for m in peer.get("memories", []):
        if m.get("k") in tomb.get("mem", {}):
            continue
        if db.add_memory(uid, m.get("category") or "", m["fact"], int(m.get("importance") or 1), m.get("kind") or "fact"):
            got["memories"] += 1
    with db.conn() as c:
        for s in peer.get("skills", []):
            if s["name"] in tomb.get("skill", {}) and (s.get("updated_at") or "") <= _iso(tomb["skill"][s["name"]]):
                continue
            r = c.execute("SELECT id,updated_at,version FROM skills WHERE user_id=? AND name=?", (uid, s["name"])).fetchone()
            cols = ("when_to_use", "steps", "source", "updated_at", "status", "script", "success", "fail")
            if r and ((r["updated_at"] or ""), r["version"] or 1) >= ((s.get("updated_at") or ""), s.get("version") or 1):
                continue
            if r:
                c.execute(f"UPDATE skills SET {', '.join(k + '=?' for k in cols)}, version=? WHERE id=?",
                          (*[s.get(k) for k in cols], max(r["version"] or 1, s.get("version") or 1), r["id"]))
                sid = r["id"]
            else:
                sid = c.execute("INSERT INTO skills(user_id,name,version,created_at," + ",".join(cols) + ") VALUES (?,?,?,?,"
                                + ",".join("?" * len(cols)) + ")",
                                (uid, s["name"], s.get("version") or 1, s.get("created_at"), *[s.get(k) for k in cols])).lastrowid
            c.execute("DELETE FROM skills_fts WHERE rowid=?", (sid,))
            c.execute("INSERT INTO skills_fts(rowid, text) VALUES (?,?)", (sid, f"{s['name']} {s.get('when_to_use') or ''}"))
            got["skills"] += 1
        for v in peer.get("convs", []):
            if not re.fullmatch(r"[0-9a-f]{8,64}", str(v.get("id", ""))):
                continue
            if v["id"] in tomb.get("conv", {}) and v["updated"] <= tomb["conv"][v["id"]]:
                continue
            r = c.execute("SELECT user_id,updated FROM conversations WHERE id=?", (v["id"],)).fetchone()
            if r and (r["user_id"] != uid or r["updated"] >= v["updated"]):
                continue
            c.execute("INSERT INTO conversations(id,user_id,title,history,created,updated,summary,summary_upto) "
                      "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title, history=excluded.history, "
                      "updated=excluded.updated, summary=excluded.summary, summary_upto=excluded.summary_upto",
                      (v["id"], uid, v.get("title"), v.get("history") or "[]", v.get("created"), v["updated"],
                       v.get("summary") or "", v.get("summary_upto") or 0))
            got["convs"] += 1
        for f in peer.get("feedback", []):
            # learned=1: เครื่องที่ได้คะแนนนี้เรียนรู้ไปแล้ว ผลการเรียนรู้ (ความจำ/ทักษะ) ซิงก์มาเอง ไม่ต้องเรียนซ้ำ
            got["feedback"] += c.execute(
                "INSERT OR IGNORE INTO feedback(user_id,conv_id,msg_index,rating,note,question,answer,tools,learned,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,1,?)", (uid, f["conv_id"], f["msg_index"], f["rating"], f.get("note") or "",
                                                 f.get("question") or "", f.get("answer") or "", f.get("tools") or "[]",
                                                 f.get("created_at"))).rowcount
    return got


def local_sig(uid: int) -> str:
    """ลายเซ็นการเปลี่ยนแปลงในเครื่องแบบเร็ว (ไม่ต้องอ่านข้อมูลทั้งหมด)"""
    with db.conn() as c:
        q = [("SELECT count(*), max(id), sum(length(fact)) FROM memories WHERE user_id=?"),
             ("SELECT count(*), max(updated_at), sum(version) FROM skills WHERE user_id=?"),
             ("SELECT count(*), max(updated) FROM conversations WHERE user_id=?"),
             ("SELECT count(*), max(id), sum(rating) FROM feedback WHERE user_id=?")]
        return "|".join(str(tuple(c.execute(x, (uid,)).fetchone())) for x in q)


def _bucket(cid: str) -> str:
    return cid[:1].lower() if cid[:1].lower() in "0123456789abcdef" else "x"


def _conv_buckets(uid: int) -> dict[str, list[dict]]:
    """แชตแยกเป็น 16 กลุ่มตามรหัสแชต แชตหนึ่งเปลี่ยน ส่งแค่กลุ่มเดียว (~1/16) ไม่ต้องส่งแชตทั้งหมด"""
    out: dict[str, list[dict]] = {}
    with db.conn() as c:
        for r in c.execute("SELECT id,title,history,created,updated,summary,summary_upto FROM conversations WHERE user_id=?", (uid,)):
            out.setdefault(_bucket(r["id"]), []).append(dict(r))
    return out


def _bucket_sigs(uid: int) -> dict[str, str]:
    sig: dict[str, list] = {}
    with db.conn() as c:
        for r in c.execute("SELECT id, updated, length(history) FROM conversations WHERE user_id=? ORDER BY id", (uid,)):
            sig.setdefault(_bucket(r[0]), []).append(f"{r[0]}:{r[1]}:{r[2]}")
    return {b: hashlib.sha1("|".join(v).encode()).hexdigest()[:16] for b, v in sig.items()}


def _is_me(name: str, me: str) -> bool:
    return name.split(" ")[0].split("(")[0].split("~")[0] == me   # รวมสำเนาที่ Drive สร้างตอนชนกัน


def sync(user: dict, force: bool = False) -> dict:
    """รวมของเครื่องอื่นเข้าเครื่องนี้ แล้วเขียนของเครื่องนี้ขึ้นไป · ไม่มีอะไรเปลี่ยนทั้งสองฝั่ง = ไม่ทำอะไร (ดูแค่รายชื่อไฟล์)
    ไฟล์ของแต่ละเครื่อง: <เครื่อง>.aesync (ความจำ ทักษะ คะแนน รายการที่ลบ) + <เครื่อง>~<กลุ่ม>.aescv (แชต 16 กลุ่ม)"""
    uid = user["id"]
    if not _cfg().get("users", {}).get(str(uid)):
        raise ValueError("ยังไม่ได้ตั้งค่าซิงก์")
    key = _key(uid)
    if not key:
        raise ValueError("ใส่รหัสซิงก์อีกครั้งในหน้าตั้งค่า (เครื่องนี้ยังไม่มีกุญแจ)")
    store = store_for(user)
    me = device_id()
    with _lock:
        st = _state(uid)
        remote = store.list()
        remote_cv = store.list_ext(".aescv")
        peers = {d: v for d, v in remote.items() if not _is_me(d, me)}
        peers_cv = {d: v for d, v in remote_cv.items() if not _is_me(d, me)}
        sig, bsig = local_sig(uid), _bucket_sigs(uid)
        if (not force and sig == st.get("sig") and peers == st.get("peers") and peers_cv == st.get("peers_cv")
                and me in remote and bsig == st.get("bsig")):
            return {"ok": True, "skipped": True}
        now = time.time()
        tomb = {k: dict((st.get("tomb") or {}).get(k, {})) for k in ("mem", "skill", "conv")}
        revived = {k: dict((st.get("revived") or {}).get(k, {})) for k in ("mem", "skill", "conv")}
        # 1) ที่หายไปจากเครื่องนี้ตั้งแต่ซิงก์ครั้งก่อน = ผู้ใช้ลบ/แก้ -> บอกเครื่องอื่นให้ลบด้วย
        before, cur = st.get("known") or {}, _keys(snapshot(uid), uid)
        for k in ("mem", "skill", "conv"):
            for gone in set(before.get(k, [])) - set(cur[k]):
                tomb[k].setdefault(gone, now)
            for back in set(cur[k]) & set(tomb[k]):   # กู้คืนจากคลัง/สำรอง: ยกเลิกการลบ แล้วบอกเครื่องอื่น
                tomb[k].pop(back)
                revived[k][back] = now
        # 2) รวมของเครื่องอื่น (อ่านเฉพาะไฟล์ที่เปลี่ยน)
        got = {"memories": 0, "skills": 0, "convs": 0, "feedback": 0, "removed": 0}
        devices = {d["device"]: d for d in st.get("devices", []) if d.get("device")}
        errors = []
        for dev, ver in sorted(peers.items()):
            if not force and (st.get("peers") or {}).get(dev) == ver:
                continue
            try:
                peer = open_sealed(key, store.get(dev))
            except Exception as e:
                errors.append(f"{dev}: {e}")
                continue
            ptomb = {}
            for k in ("mem", "skill", "conv"):
                for x, t in (peer.get("revived") or {}).get(k, {}).items():
                    if t > tomb[k].get(x, 0):
                        tomb[k].pop(x, None)
                        revived[k][x] = max(revived[k].get(x, 0), t)
                ptomb[k] = {x: t for x, t in (peer.get("tomb") or {}).get(k, {}).items() if t > revived[k].get(x, 0)}
                for x, t in ptomb[k].items():
                    tomb[k][x] = max(tomb[k].get(x, 0), t)
            got["removed"] += _apply_tombs(uid, ptomb)
            for k, n in _merge(uid, peer, tomb).items():
                got[k] += n
            devices[peer.get("device") or dev] = {"device": peer.get("device"), "name": peer.get("name"), "at": peer.get("at")}
        # เครื่องที่ไฟล์ถูกลบออกจาก Drive แล้ว (เลิกใช้/เครื่องทดสอบ) ไม่ต้องแสดงในรายชื่อเครื่อง
        alive = {d.split(" ")[0].split("(")[0].split("~")[0] for d in peers}
        devices = {k: v for k, v in devices.items() if k in alive}
        for name, ver in sorted(peers_cv.items()):
            if not force and (st.get("peers_cv") or {}).get(name) == ver:
                continue
            try:
                part = open_sealed(key, store.read(f"{name}.aescv"))
            except Exception as e:
                errors.append(f"{name}: {e}")
                continue
            got["convs"] += _merge(uid, {"convs": part.get("convs", [])}, tomb)["convs"]
        # 3) เขียนของเครื่องนี้ เฉพาะส่วนที่เปลี่ยน
        cut = now - TOMB_DAYS * 86400
        tomb = {k: {x: t for x, t in v.items() if t > cut} for k, v in tomb.items()}
        revived = {k: {x: t for x, t in v.items() if t > cut} for k, v in revived.items()}
        snap = snapshot(uid)
        new_sig, new_bsig = local_sig(uid), _bucket_sigs(uid)
        size = 0
        if force or new_sig != st.get("sig") or me not in remote or tomb != st.get("tomb") or revived != st.get("revived"):
            blob = seal(key, {"v": 2, "device": me, "name": socket.gethostname(), "at": now, **snap, "tomb": tomb,
                              "revived": revived})
            store.put(me, blob)
            size += len(blob)
        old_b = st.get("bsig") or {}
        changed = [b for b in set(new_bsig) | set(old_b)
                   if force or new_bsig.get(b) != old_b.get(b) or f"{me}~{b}" not in remote_cv]
        if changed:
            groups = _conv_buckets(uid)
            for b in sorted(changed):
                if b not in new_bsig and f"{me}~{b}" not in remote_cv:
                    continue
                blob = seal(key, {"v": 2, "device": me, "bucket": b, "convs": groups.get(b, [])})
                store.write(f"{me}~{b}.aescv", blob)
                size += len(blob)
        active = now if (size or any(got.values())) else st.get("active_at", 0)
        st = {"known": _keys(snap, uid), "tomb": tomb, "revived": revived, "last": now, "sig": new_sig, "bsig": new_bsig,
              "peers": peers, "peers_cv": peers_cv, "active_at": active,
              "devices": list(devices.values()), "last_error": "; ".join(errors)[:500],
              "last_got": got if any(got.values()) else st.get("last_got", {}),
              **{k: v for k, v in st.items() if k.startswith("backup_") or k == "escrow"}}
        _state_path(uid).write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    if got["memories"] or got["skills"]:
        db.notify(uid, "ซิงก์แล้ว", f"ได้จากเครื่องอื่น: ความจำ {got['memories']} · ทักษะ {got['skills']} · แชต {got['convs']}")
    return {"ok": True, "got": got, "devices": list(devices.values()), "errors": errors, "size_kb": round(size / 1024, 1)}


# ---------------- สำรองความรู้ถาวร (ไม่ลบของเก่า) ----------------
# ชื่อไฟล์: YYYY-MM-DD-F = สำรองเต็ม (อย่างน้อยสัปดาห์ละครั้ง) · YYYY-MM-DD-I = เฉพาะที่เปลี่ยนนับจากไฟล์เต็มล่าสุด
# (กดสำรองเองซ้ำในวันเดียวกันได้ไฟล์ YYYY-MM-DD-HHMMSS-F/I) ชื่อแบบเก่า YYYY-MM-DD ถือเป็นไฟล์เต็ม
FULL_EVERY_DAYS = 7
# เก็บไฟล์สำรองครบทุกวันภายใน KEEP_DAYS วัน เก่ากว่านั้นรวบเหลือไฟล์เต็มเดือนละ 1 ไฟล์ (0 = เก็บทุกไฟล์ตลอดไป)
KEEP_DAYS = int(os.getenv("BACKUP_KEEP_DAYS", "365"))
_BK_RE = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})(-[0-9]{6})?(-[FI])?")


def _bk_info(name: str) -> tuple[str, bool] | None:
    m = _BK_RE.fullmatch(name or "")
    return (m.group(1), m.group(3) != "-I") if m else None


def _day_ts(day: str) -> float:
    return time.mktime(time.strptime(day, "%Y-%m-%d"))


def full_snapshot(uid: int, since: float = 0) -> dict:
    """ความจำ ทักษะ คะแนน (ทั้งหมด เล็ก) + แชตและคลังเก็บถาวร (ทั้งหมด หรือเฉพาะที่เปลี่ยนหลัง since)"""
    s = snapshot(uid)
    with db.conn() as c:
        s["convs"] = [dict(r) for r in c.execute("SELECT id,title,history,created,updated,summary,summary_upto FROM conversations "
                                                 "WHERE user_id=? AND updated>=?", (uid, since))]
    s["archive"] = [a for a in db.archive_all(uid) if (a["at"] or 0) >= since]
    return s


def backup(user: dict, force: bool = False) -> dict | None:
    """สำรองวันละ 1 ไฟล์ เฉพาะวันที่มีอะไรเปลี่ยน ไฟล์เก่าเก็บไว้ตลอด (ย้อนกลับไปวันไหนก็ได้)
    ไฟล์เต็มสัปดาห์ละครั้ง วันอื่นเก็บเฉพาะแชต/คลังที่เปลี่ยน ประหยัดพื้นที่ Drive"""
    uid = user["id"]
    key = _key(uid)
    if not key:
        return None
    st = _state(uid)
    today = time.strftime("%Y-%m-%d")
    sig = local_sig(uid) + "|" + str(len(db.archive_list(uid, limit=100000)))
    if not force and (st.get("backup_day") == today or st.get("backup_sig") == sig):
        return None
    store = store_for(user)
    have = [b["name"] for b in store.list_backups()]
    fulls = sorted(n for n in have if (_bk_info(n) or ("", False))[1])
    base = fulls[-1] if fulls else None
    need_full = not base or _day_ts(today) - _day_ts(_bk_info(base)[0]) >= FULL_EVERY_DAYS * 86400
    suffix = "-F" if need_full else "-I"
    if not any(n.startswith(today) for n in have):
        name = today + suffix
    elif force:   # กดสำรองเองซ้ำในวันเดียวกัน: เพิ่มไฟล์ใหม่ ไม่ทับของเดิม
        name = time.strftime("%Y-%m-%d-%H%M%S") + suffix
    else:
        name = None   # เครื่องอื่นสำรองของวันนี้ไปแล้ว
    size = 0
    if name:
        since = 0 if need_full else _day_ts(_bk_info(base)[0]) - 86400   # เผื่อเวลาซ้อน 1 วัน
        blob = seal(key, {"v": 2, "kind": "full" if need_full else "inc", "base": None if need_full else base,
                          "device": device_id(), "name": socket.gethostname(), "at": time.time(), **full_snapshot(uid, since)})
        store.put_backup(name, blob)
        size = len(blob)
    if name:
        try:
            prune_backups(user)
        except Exception as e:   # รวบไม่สำเร็จไม่กระทบการสำรอง ลองใหม่วันหน้า
            log.info("prune backups skipped: %s", e)
    st = _state(uid)
    st.update(backup_day=today, backup_sig=sig, backup_last=time.time())
    _state_path(uid).write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    return {"name": name, "full": need_full, "size_kb": round(size / 1024, 1)}


def prune_plan(names: list[str], today: str, keep_days: int | None = None) -> list[str]:
    """ไฟล์สำรองที่ลบได้: เก่ากว่า keep_days วัน ยกเว้นไฟล์เต็มตัวสุดท้ายของแต่ละเดือน
    และไฟล์เต็มตัวล่าสุดก่อนเส้นตัด (ไฟล์เพิ่มเติมในช่วงที่เก็บไว้ยังต้องใช้เป็นฐาน)"""
    keep_days = KEEP_DAYS if keep_days is None else keep_days
    if keep_days <= 0:
        return []
    cutoff = _day_ts(today) - keep_days * 86400
    old = sorted(n for n in names if _bk_info(n) and _day_ts(_bk_info(n)[0]) < cutoff)
    fulls = [n for n in old if _bk_info(n)[1]]
    keep = {n for n in fulls if n == max((f for f in fulls if _bk_info(f)[0][:7] == _bk_info(n)[0][:7]))}
    if fulls:
        keep.add(fulls[-1])
    return [n for n in old if n not in keep]


def prune_backups(user: dict) -> list[str]:
    store = store_for(user)
    gone = prune_plan([b["name"] for b in store.list_backups()], time.strftime("%Y-%m-%d"))
    for n in gone:
        store.delete_backup(n)
    return gone


def list_backups(user: dict) -> list[dict]:
    out = []
    for b in store_for(user).list_backups():
        info = _bk_info(b["name"])
        if info:
            out.append({**b, "day": info[0], "full": info[1]})
    return sorted(out, key=lambda b: b["name"], reverse=True)


def _restore_data(uid: int, data: dict) -> dict:
    got = _merge(uid, data, {})
    n = 0
    have = {(a["kind"], a["data"]) for a in db.archive_all(uid)}
    with db.conn() as c:
        for a in data.get("archive", []):
            if (a["kind"], a["data"]) not in have:
                c.execute("INSERT INTO archive(user_id,kind,title,data,reason,at) VALUES (?,?,?,?,?,?)",
                          (uid, a["kind"], a["title"], a["data"], a["reason"], a["at"]))
                n += 1
    got["archive"] = n
    return got


def restore_backup(user: dict, name: str) -> dict:
    """รวมข้อมูลจากไฟล์สำรองเข้าเครื่องนี้ (เพิ่มสิ่งที่ขาด ไม่ลบอะไรในเครื่อง) แล้วซิงก์ให้เครื่องอื่นได้ด้วย
    ไฟล์แบบเฉพาะส่วนที่เปลี่ยน: กู้ไฟล์เต็มที่อ้างถึงก่อน แล้วตามด้วยไฟล์นี้"""
    if not _bk_info(name):
        raise ValueError("ชื่อไฟล์สำรองไม่ถูกต้อง")
    key = _key(user["id"])
    if not key:
        raise ValueError("ใส่รหัสซิงก์ก่อน")
    store = store_for(user)
    data = open_sealed(key, store.get_backup(name))
    chain = [data]
    if data.get("kind") == "inc" and data.get("base"):
        if not _bk_info(data["base"]):
            raise ValueError("ไฟล์สำรองอ้างถึงไฟล์เต็มที่ไม่ถูกต้อง")
        chain.insert(0, open_sealed(key, store.get_backup(data["base"])))
    total = {"memories": 0, "skills": 0, "convs": 0, "feedback": 0, "archive": 0}
    with _lock:
        for d in chain:
            for k, v in _restore_data(user["id"], d).items():
                total[k] = total.get(k, 0) + v
    try:
        sync(user, force=True)
    except Exception as e:
        log.info("sync after restore: %s", e)
    return total


# ---------------- ซิงก์อัตโนมัติขณะเปิด Aetium ----------------
FAST = int(os.getenv("SYNC_FAST_SEC", "30"))    # มีการใช้งานใน 10 นาทีล่าสุด
SLOW = int(os.getenv("SYNC_SLOW_SEC", "60"))    # ไม่ได้ใช้งาน
_loop_started = False


_fails = 0


def tick() -> int:
    """ซิงก์ทุกผู้ใช้ที่ตั้งค่าแล้ว คืนจำนวนวินาทีก่อนรอบถัดไป (มีการเปลี่ยนแปลงใน 10 นาทีล่าสุด = เร็ว)"""
    global _fails
    busy = False
    failed = False
    for uid in list(_cfg().get("users", {})):
        u = db.user_by_id(int(uid))
        if not u:
            continue
        try:
            sync(u)
            backup(u)
        except Exception as e:
            log.info("sync skipped for %s: %s", uid, e)
            failed = True
            st = _state(int(uid))
            st["last_error"] = str(e)[:300]
            try:
                _state_path(int(uid)).write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
        busy = busy or time.time() - _state(int(uid)).get("active_at", 0) < 600
    # เน็ตหลุด/Drive ล่ม: เว้นนานขึ้นทีละเท่า (1, 2, 4 … สูงสุด 10 นาที) ไม่ยิงซ้ำทุก 30 วินาที
    _fails = _fails + 1 if failed else 0
    if _fails:
        return min(600, SLOW * 2 ** (_fails - 1))
    return FAST if busy else SLOW


def start_loop() -> None:
    """เปิด Aetium (ในเครื่องหรือ External Harddisk) แล้วซิงก์ทันที จากนั้นทุก 30 วินาทีถ้ากำลังใช้งาน / 1 นาทีถ้าว่าง"""
    global _loop_started
    if _loop_started or not _cfg().get("users") or os.getenv("SYNC_LOOP", "true").lower() == "false":
        return
    _loop_started = True

    def loop():
        while True:
            try:
                wait = tick()
            except Exception as e:
                log.warning("sync loop: %s", e)
                wait = SLOW
            time.sleep(wait)
    threading.Thread(target=loop, daemon=True, name="aetium-sync").start()
