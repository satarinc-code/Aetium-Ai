"""Google Drive ในตัว Aetium (ไม่ต้องติดตั้งแอป Google Drive ในเครื่อง)

- ใช้สิทธิ์ drive.file + drive.appdata: เห็นเฉพาะไฟล์/โฟลเดอร์ที่ Aetium สร้างเอง (โฟลเดอร์ "Aetium" ใน My Drive
  แยก ซิงก์ / สำรอง) กับโฟลเดอร์ซ่อนของแอป อ่าน/แก้ไฟล์อื่นใน Drive ของคุณไม่ได้ ทั้งสองเป็นสิทธิ์ระดับ non-sensitive
- เวอร์ชันก่อน 2.6.22 เก็บในโฟลเดอร์ซ่อน: พออนุญาตใหม่ ระบบคัดลอกไปโฟลเดอร์ที่มองเห็นได้ให้เอง (ไม่ลบของเดิม)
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

SCOPE_APPDATA = "https://www.googleapis.com/auth/drive.appdata"
SCOPE_FILE = "https://www.googleapis.com/auth/drive.file"
SCOPE = f"{SCOPE_FILE} {SCOPE_APPDATA}"
FOLDER_MIME = "application/vnd.google-apps.folder"
ROOT_NAME = "Aetium"
SUB = {"sync": "ซิงก์", "backup": "สำรอง"}
HIDDEN = ("recovery.key", "moved.json")   # ไฟล์ที่เก็บในโฟลเดอร์ซ่อนเสมอ (กุญแจสำรอง, ป้ายว่าย้ายแล้ว)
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
    con = connected(uid)
    return {"available": available(), "connected": con, "email": _email(uid),
            "pending": bool(p) and time.time() < p.get("until", 0), "error": p.get("error", ""),
            # เชื่อมไว้ก่อน 2.6.22 (สิทธิ์แค่โฟลเดอร์ซ่อน): ต้องกดอนุญาตใหม่ 1 ครั้งเพื่อใช้โฟลเดอร์ Aetium ใน Drive
            "need_upgrade": con and _info(uid).get("scope") is not None and not has_file_scope(uid)}


def _info(uid: int) -> dict:
    try:
        v = json.loads((config.DATA_DIR / "gdrive.json").read_text(encoding="utf-8")).get(str(uid), {})
    except Exception:
        v = {}
    return v if isinstance(v, dict) else {"email": v}   # รูปแบบเดิม {uid: email}


def _set_info(uid: int, **kw) -> None:
    p = config.DATA_DIR / "gdrive.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        d = {}
    cur = d.get(str(uid), {})
    cur = cur if isinstance(cur, dict) else {"email": cur}
    cur.update(kw)
    d[str(uid)] = cur
    p.write_text(json.dumps(d), encoding="utf-8")


def _email(uid: int) -> str:
    return _info(uid).get("email", "")


def _set_email(uid: int, email: str) -> None:
    _set_info(uid, email=email)


def has_file_scope(uid: int) -> bool:
    return SCOPE_FILE in (_info(uid).get("scope") or "")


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
            _set_info(uid, scope=tok.get("scope", ""))
            _folder_ids.pop(uid, None)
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
    _folder_ids.pop(uid, None)
    _set_info(uid, email="", scope=None)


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
    if "scope" in tok and tok["scope"] != _info(uid).get("scope"):
        _set_info(uid, scope=tok["scope"])
    _tokens[uid] = (tok["access_token"], time.time() + int(tok.get("expires_in", 3600)) - 60)
    return tok["access_token"]


# ---------------- ที่เก็บไฟล์ซิงก์: โฟลเดอร์ Aetium ใน My Drive (หรือโฟลเดอร์ซ่อนแบบเดิม) ----------------
_folder_ids: dict[int, dict] = {}


class Store:
    """ไฟล์ <user>__<เครื่อง>.aesync, <user>__sync-meta.json ฯลฯ
    มีสิทธิ์ drive.file: เก็บใน My Drive/Aetium/ซิงก์ และ My Drive/Aetium/สำรอง (มองเห็นได้ แต่เข้ารหัสทั้งหมด)
    ยังไม่มี: ใช้โฟลเดอร์ซ่อนของแอปแบบเดิม (ถ้าเครื่องอื่นย้ายไปแล้ว จะแจ้งให้กดอนุญาตใหม่ ไม่ซิงก์แยกกัน)"""

    def __init__(self, uid: int, user: str):
        self.uid, self.p = uid, f"{user}__"
        self._ids: dict[str, str] = {}
        self._fold: dict | None = None

    def _h(self) -> dict:
        return {"Authorization": f"Bearer {_access(self.uid)}"}

    def ready(self) -> None:
        self.list()

    # ----- โฟลเดอร์ -----
    def _folder(self, name: str, parent: str) -> str:
        q = f"name = '{name}' and mimeType = '{FOLDER_MIME}' and '{parent}' in parents and trashed = false"
        # orderBy createdTime: ถ้าเคยมีโฟลเดอร์ชื่อซ้ำ (2 เครื่องสร้างพร้อมกัน) ทุกเครื่องเลือกอันที่เก่าที่สุดอันเดียวกัน
        r = httpx.get(API, params={"q": q, "spaces": "drive", "fields": "files(id)", "pageSize": 10, "orderBy": "createdTime"},
                      headers=self._h(), timeout=30)
        r.raise_for_status()
        f = r.json().get("files", [])
        if f:
            return f[0]["id"]
        r = httpx.post(API, params={"fields": "id"}, json={"name": name, "mimeType": FOLDER_MIME, "parents": [parent]},
                       headers=self._h(), timeout=30)
        r.raise_for_status()
        return r.json()["id"]

    def _mode(self) -> dict:
        """{} = โฟลเดอร์ซ่อนแบบเดิม · {"sync": id, "backup": id} = โฟลเดอร์ Aetium ใน My Drive"""
        if self._fold is not None:
            return self._fold
        _access(self.uid)   # ต่ออายุ token และอัปเดตรายการสิทธิ์ที่ได้รับ
        if not has_file_scope(self.uid):
            if self._list("appDataFolder", "appDataFolder", "moved.json"):
                raise ValueError("ข้อมูลซิงก์ย้ายไปโฟลเดอร์ Aetium ใน Google Drive แล้ว กดอนุญาต Google ใหม่ 1 ครั้งที่ ข้อมูลของฉัน")
            self._fold = {}
            return self._fold
        f = _folder_ids.get(self.uid)
        if not f:
            root = self._folder(ROOT_NAME, "root")
            f = {"root": root, "sync": self._folder(SUB["sync"], root), "backup": self._folder(SUB["backup"], root)}
            _folder_ids[self.uid] = f
        self._fold = f
        self._migrate()
        return f

    def _where(self, name: str) -> tuple[str, str]:
        f = self._mode()
        if not f or name.endswith(HIDDEN):
            return "appDataFolder", "appDataFolder"
        return "drive", f["backup" if name[len(self.p):].startswith("backup-") else "sync"]

    def _migrate(self) -> None:
        """ย้ายจากโฟลเดอร์ซ่อน (ก่อน 2.6.22) มาโฟลเดอร์ที่มองเห็นได้ ครั้งเดียว: คัดลอก ไม่ลบของเดิม
        คัดลอก sync-meta เป็นไฟล์สุดท้าย ถ้าค้างกลางทางจะทำต่อรอบหน้า"""
        f = self._fold
        meta = f"{self.p}sync-meta.json"
        if self._list("drive", f["sync"], "sync-meta.json"):
            return
        old = [x for x in self._list("appDataFolder", "appDataFolder") if not x["name"].endswith(HIDDEN)]
        if not old:
            return
        have = {x["name"] for x in self._list("drive", f["sync"]) + self._list("drive", f["backup"])}
        for x in sorted(old, key=lambda x: x["name"] == meta):
            if x["name"] in have and x["name"] != meta:
                continue
            data = self._media(x["id"])
            sp, parent = self._where(x["name"])
            self._create(x["name"], data, "application/json" if x["name"] == meta else "application/octet-stream", parent)
        self._create(f"{self.p}moved.json", json.dumps({"at": time.time(), "to": "My Drive/Aetium"}).encode(),
                     "application/json", "appDataFolder")

    # ----- รายการ/อ่าน/เขียน -----
    def _list(self, space: str, parent: str, also: str = "") -> list[dict]:
        out, page = [], None
        while True:
            q = f"name contains '{self.p}' and trashed = false and '{parent}' in parents" + (f" and name contains '{also}'" if also else "")
            params = {"spaces": space, "pageSize": 1000, "fields": "nextPageToken,files(id,name,modifiedTime,size)", "q": q}
            if page:
                params["pageToken"] = page
            r = httpx.get(API, params=params, headers=self._h(), timeout=30)
            r.raise_for_status()
            d = r.json()
            out += [x for x in d.get("files", []) if x["name"].startswith(self.p)]
            page = d.get("nextPageToken")
            if not page:
                return self._dedupe(out)

    def _dedupe(self, files: list[dict]) -> list[dict]:
        """Drive ยอมให้มีชื่อซ้ำได้ (เช่น 2 เครื่อง/2 โปรเซสสร้างพร้อมกัน): เก็บไฟล์ที่แก้ล่าสุด ลบสำเนาซ้ำที่ Aetium สร้างเอง"""
        best: dict[str, dict] = {}
        extra: list[dict] = []
        for x in files:
            cur = best.get(x["name"])
            if cur is None:
                best[x["name"]] = x
                continue
            keep, drop = (x, cur) if (x.get("modifiedTime") or "") > (cur.get("modifiedTime") or "") else (cur, x)
            best[x["name"]] = keep
            extra.append(drop)
        for x in extra:
            try:
                httpx.delete(f"{API}/{x['id']}", headers=self._h(), timeout=30)
            except Exception:
                pass
            if self._ids.get(x["name"]) == x["id"]:
                self._ids[x["name"]] = best[x["name"]]["id"]
        return list(best.values())

    def _files(self, also: str = "", kind: str = "sync") -> list[dict]:
        f = self._mode()
        if not f:
            return self._list("appDataFolder", "appDataFolder", also)
        return self._list("drive", f[kind], also)

    def _media(self, fid: str) -> bytes:
        r = httpx.get(f"{API}/{fid}", params={"alt": "media"}, headers=self._h(), timeout=120)
        r.raise_for_status()
        return r.content

    def _create(self, name: str, data: bytes, mime: str, parent: str) -> str:
        boundary = "aetium" + secrets.token_hex(8)
        meta = json.dumps({"name": name, "parents": [parent]})
        body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{meta}\r\n"
                f"--{boundary}\r\nContent-Type: {mime}\r\n\r\n").encode() + data + f"\r\n--{boundary}--".encode()
        r = httpx.post(UPLOAD, params={"uploadType": "multipart", "fields": "id"}, content=body,
                       headers={**self._h(), "Content-Type": f"multipart/related; boundary={boundary}"}, timeout=300)
        r.raise_for_status()
        return r.json()["id"]

    def _lookup(self, name: str) -> str | None:
        if name not in self._ids:
            sp, parent = self._where(name)
            for x in self._list(sp, parent, name[len(self.p):]):
                self._ids[x["name"]] = x["id"]
        return self._ids.get(name)

    def list_ext(self, ext: str) -> dict[str, str]:
        out = {}
        for x in self._files(ext):
            self._ids[x["name"]] = x["id"]
            if x["name"].endswith(ext):
                out[x["name"][len(self.p):-len(ext)]] = f"{x.get('modifiedTime')}:{x.get('size')}"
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
        fid = self._lookup(name)
        return self._media(fid) if fid else None

    def _put(self, name: str, data: bytes, mime: str) -> None:
        fid = self._lookup(name)
        if fid:
            r = httpx.patch(f"{UPLOAD}/{fid}", params={"uploadType": "media"}, content=data,
                            headers={**self._h(), "Content-Type": mime}, timeout=300)
            r.raise_for_status()
        else:
            self._ids[name] = self._create(name, data, mime, self._where(name)[1])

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
        for x in self._files("backup-", "backup"):
            self._ids[x["name"]] = x["id"]
            if x["name"].startswith(pre) and x["name"].endswith(".aebak"):
                out.append({"name": x["name"][len(pre):-6], "size": int(x.get("size") or 0)})
        return out

    def get_backup(self, name: str) -> bytes:
        b = self._get(f"{self.p}backup-{name}.aebak")
        if b is None:
            raise FileNotFoundError(name)
        return b

    def delete_backup(self, name: str) -> None:
        fid = self._lookup(f"{self.p}backup-{name}.aebak")
        if fid:
            r = httpx.delete(f"{API}/{fid}", headers=self._h(), timeout=30)
            if r.status_code not in (200, 204, 404):
                r.raise_for_status()
            self._ids.pop(f"{self.p}backup-{name}.aebak", None)

    def get_meta(self) -> dict | None:
        b = self._get(f"{self.p}sync-meta.json")
        return json.loads(b) if b else None

    def put_meta(self, meta: dict) -> None:
        self._put(f"{self.p}sync-meta.json", json.dumps(meta).encode(), "application/json")
