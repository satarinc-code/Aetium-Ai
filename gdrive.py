"""Google Drive ในตัว Aetium (ไม่ต้องติดตั้งแอป Google Drive ในเครื่อง)

- ใช้สิทธิ์ drive.appdata เท่านั้น: เห็นแค่โฟลเดอร์ซ่อนของ Aetium เอง (App Data) อ่าน/แก้ไฟล์อื่นใน Drive ของคุณไม่ได้
  และเป็นสิทธิ์ระดับ non-sensitive ของ Google
- เข้าสู่ระบบ: เปิดหน้า Google ในเบราว์เซอร์ ผู้ใช้ล็อกอินเอง (Aetium ไม่เห็นรหัส Google) แล้ว Google ส่งรหัสกลับมาที่
  http://127.0.0.1:<พอร์ตสุ่ม>/ ในเครื่องนี้ (OAuth แบบแอปเดสก์ท็อป + PKCE)
- เก็บแค่ refresh token ในคลังรหัสลับของเครื่อง (Windows DPAPI) ยกเลิกได้ที่ myaccount.google.com/permissions
- ต้องมี OAuth Client ID แบบ Desktop app: ฝังมากับตัวติดตั้ง (google_oauth.json จาก GitHub secrets)
  หรือตั้ง GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET ใน .env
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import secrets
import threading
import time
import urllib.parse
from pathlib import Path

import httpx

import config

SCOPE = "https://www.googleapis.com/auth/drive.appdata"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
_tokens: dict[int, tuple[str, float]] = {}
_pending: dict[int, dict] = {}


def client() -> tuple[str, str]:
    cid, sec = os.getenv("GOOGLE_CLIENT_ID", ""), os.getenv("GOOGLE_CLIENT_SECRET", "")
    if not cid:
        p = Path(config.BASE_DIR) / "google_oauth.json"
        try:
            d = json.loads(p.read_text(encoding="utf-8-sig"))
            d = d.get("installed", d)
            cid, sec = d.get("client_id", ""), d.get("client_secret", "")
        except Exception:
            pass
    return cid, sec


def available() -> bool:
    return bool(client()[0])


def _refresh_name(uid: int) -> str:
    return f"gdrive_refresh_{uid}"


def connected(uid: int) -> bool:
    import vault
    return bool(vault.get(_refresh_name(uid)))


def status(uid: int) -> dict:
    p = _pending.get(uid) or {}
    return {"available": available(), "connected": connected(uid), "email": _email(uid),
            "pending": bool(p) and time.time() < p.get("until", 0), "error": p.get("error", "")}


def _email(uid: int) -> str:
    try:
        return json.loads((config.DATA_DIR / "gdrive.json").read_text(encoding="utf-8")).get(str(uid), "")
    except Exception:
        return ""


def _set_email(uid: int, email: str) -> None:
    p = config.DATA_DIR / "gdrive.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        d = {}
    d[str(uid)] = email
    p.write_text(json.dumps(d), encoding="utf-8")


# ---------------- เข้าสู่ระบบ (loopback + PKCE) ----------------
_DONE_HTML = ("<!doctype html><meta charset=utf-8><title>Aetium</title><body style='font-family:sans-serif;background:#0b1020;"
              "color:#cfe;display:grid;place-items:center;height:90vh'><div style='text-align:center'><h2>{t}</h2><p>{m}</p></div>")


def start_auth(uid: int) -> str:
    """คืน URL หน้า Google ให้เปิดในเบราว์เซอร์ แล้วรอรหัสกลับมาที่พอร์ตในเครื่อง (5 นาที)"""
    cid, sec = client()
    if not cid:
        raise ValueError("ตัวติดตั้งนี้ยังไม่มี Google Client ID (ดูวิธีตั้งใน README หัวข้อซิงก์ Google Drive)")
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    box: dict = {}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            ok = q.get("state", [""])[0] == state and "code" in q
            if ok:
                box["code"] = q["code"][0]
            elif "error" in q or q.get("state"):
                box["error"] = q.get("error", ["state ไม่ตรง"])[0]
            else:
                self.send_response(404)
                self.end_headers()
                return
            body = _DONE_HTML.format(t="เชื่อม Google Drive แล้ว" if ok else "เชื่อมไม่สำเร็จ",
                                     m="กลับไปที่ Aetium ได้เลย ปิดแท็บนี้ได้" if ok else box.get("error", ""))
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    srv.timeout = 1
    redirect = f"http://127.0.0.1:{srv.server_port}/"
    _pending[uid] = {"until": time.time() + 300, "error": ""}

    def wait():
        try:
            while time.time() < _pending[uid]["until"] and not box:
                srv.handle_request()
            if "code" not in box:
                _pending[uid]["error"] = box.get("error", "หมดเวลา ลองกดเชื่อมใหม่")
                return
            r = httpx.post(TOKEN_URL, data={"code": box["code"], "client_id": cid, "client_secret": sec,
                                            "redirect_uri": redirect, "grant_type": "authorization_code",
                                            "code_verifier": verifier}, timeout=30)
            r.raise_for_status()
            tok = r.json()
            if not tok.get("refresh_token"):
                raise ValueError("Google ไม่ส่ง refresh token")
            import vault
            vault.put(_refresh_name(uid), tok["refresh_token"])
            _tokens[uid] = (tok["access_token"], time.time() + int(tok.get("expires_in", 3600)) - 60)
            try:   # อีเมลไว้แสดงว่าเชื่อมบัญชีไหน (ไม่ขอสิทธิ์เพิ่ม: ใช้ข้อมูลจาก about ของ Drive)
                a = httpx.get("https://www.googleapis.com/drive/v3/about", params={"fields": "user(emailAddress)"},
                              headers={"Authorization": f"Bearer {tok['access_token']}"}, timeout=20)
                _set_email(uid, a.json().get("user", {}).get("emailAddress", ""))
            except Exception:
                pass
            _pending.pop(uid, None)
        except Exception as e:
            _pending[uid]["error"] = f"เชื่อมไม่สำเร็จ: {e}"[:300]
        finally:
            srv.server_close()
            if uid in _pending and not _pending[uid]["error"]:
                _pending.pop(uid, None)

    threading.Thread(target=wait, daemon=True, name="gdrive-auth").start()
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": SCOPE, "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent"})


def disconnect(uid: int) -> None:
    import vault
    rt = vault.get(_refresh_name(uid))
    if rt:
        try:
            httpx.post("https://oauth2.googleapis.com/revoke", data={"token": rt}, timeout=15)
        except Exception:
            pass
    vault.delete(_refresh_name(uid))
    _tokens.pop(uid, None)
    _set_email(uid, "")


def _access(uid: int) -> str:
    t = _tokens.get(uid)
    if t and t[1] > time.time():
        return t[0]
    import vault
    rt = vault.get(_refresh_name(uid))
    if not rt:
        raise ValueError("ยังไม่ได้เชื่อม Google Drive (หรือเปิดจากเครื่องอื่น ต้องเชื่อมใหม่ 1 ครั้ง)")
    cid, sec = client()
    r = httpx.post(TOKEN_URL, data={"client_id": cid, "client_secret": sec, "refresh_token": rt,
                                    "grant_type": "refresh_token"}, timeout=30)
    if r.status_code in (400, 401):
        raise ValueError("Google Drive หลุดการเชื่อมต่อ กดเชื่อม Google Drive ใหม่")
    r.raise_for_status()
    tok = r.json()
    _tokens[uid] = (tok["access_token"], time.time() + int(tok.get("expires_in", 3600)) - 60)
    return tok["access_token"]


# ---------------- ที่เก็บไฟล์ซิงก์ใน App Data ----------------
class Store:
    """ไฟล์ <user>__<เครื่อง>.aesync และ <user>__sync-meta.json ในโฟลเดอร์ซ่อนของ Aetium"""

    def __init__(self, uid: int, user: str):
        self.uid, self.p = uid, f"{user}__"
        self._ids: dict[str, str] = {}

    def _h(self) -> dict:
        return {"Authorization": f"Bearer {_access(self.uid)}"}

    def ready(self) -> None:
        self.list()

    def _files(self, also: str = "") -> list[dict]:
        out, page = [], None
        while True:
            params = {"spaces": "appDataFolder", "pageSize": 1000, "fields": "nextPageToken,files(id,name,modifiedTime,size)",
                      "q": f"name contains '{self.p}' and trashed = false" + (f" and name contains '{also}'" if also else "")}
            if page:
                params["pageToken"] = page
            r = httpx.get(API, params=params, headers=self._h(), timeout=30)
            r.raise_for_status()
            d = r.json()
            out += [f for f in d.get("files", []) if f["name"].startswith(self.p)]
            page = d.get("nextPageToken")
            if not page:
                return out

    def list_ext(self, ext: str) -> dict[str, str]:
        out = {}
        for f in self._files(ext):
            self._ids[f["name"]] = f["id"]
            if f["name"].endswith(ext):
                out[f["name"][len(self.p):-len(ext)]] = f"{f.get('modifiedTime')}:{f.get('size')}"
        return out

    def list(self) -> dict[str, str]:
        return self.list_ext(".aesync")

    def read(self, fname: str) -> bytes:
        b = self._get(self.p + fname)
        if b is None:
            raise FileNotFoundError(fname)
        return b

    def write(self, fname: str, blob: bytes) -> None:
        self._put(self.p + fname, blob, "application/octet-stream")

    def _get(self, name: str) -> bytes | None:
        if name not in self._ids:
            for f in self._files(name[len(self.p):]):
                self._ids[f["name"]] = f["id"]
        fid = self._ids.get(name)
        if not fid:
            return None
        r = httpx.get(f"{API}/{fid}", params={"alt": "media"}, headers=self._h(), timeout=120)
        r.raise_for_status()
        return r.content

    def _put(self, name: str, data: bytes, mime: str) -> None:
        if name not in self._ids:
            for f in self._files(name[len(self.p):]):
                self._ids[f["name"]] = f["id"]
        fid = self._ids.get(name)
        if fid:
            r = httpx.patch(f"{UPLOAD}/{fid}", params={"uploadType": "media"}, content=data,
                            headers={**self._h(), "Content-Type": mime}, timeout=300)
        else:
            boundary = "aetium" + secrets.token_hex(8)
            meta = json.dumps({"name": name, "parents": ["appDataFolder"]})
            body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{meta}\r\n"
                    f"--{boundary}\r\nContent-Type: {mime}\r\n\r\n").encode() + data + f"\r\n--{boundary}--".encode()
            r = httpx.post(UPLOAD, params={"uploadType": "multipart", "fields": "id"}, content=body,
                           headers={**self._h(), "Content-Type": f"multipart/related; boundary={boundary}"}, timeout=300)
        r.raise_for_status()
        if not fid:
            self._ids[name] = r.json()["id"]

    def get(self, dev: str) -> bytes:
        b = self._get(f"{self.p}{dev}.aesync")
        if b is None:
            raise FileNotFoundError(dev)
        return b

    def put(self, dev: str, blob: bytes) -> None:
        self._put(f"{self.p}{dev}.aesync", blob, "application/octet-stream")

    def put_backup(self, name: str, blob: bytes) -> None:
        self._put(f"{self.p}backup-{name}.aebak", blob, "application/octet-stream")

    def list_backups(self) -> list[dict]:
        pre = f"{self.p}backup-"
        out = []
        for f in self._files("backup-"):
            self._ids[f["name"]] = f["id"]
            if f["name"].startswith(pre) and f["name"].endswith(".aebak"):
                out.append({"name": f["name"][len(pre):-6], "size": int(f.get("size") or 0)})
        return out

    def get_backup(self, name: str) -> bytes:
        b = self._get(f"{self.p}backup-{name}.aebak")
        if b is None:
            raise FileNotFoundError(name)
        return b

    def get_meta(self) -> dict | None:
        b = self._get(f"{self.p}sync-meta.json")
        return json.loads(b) if b else None

    def put_meta(self, meta: dict) -> None:
        self._put(f"{self.p}sync-meta.json", json.dumps(meta).encode(), "application/json")
