"""อ่านกล่องอีเมลผ่าน IMAP (อ่านอย่างเดียว ไม่ลบ ไม่ย้าย ไม่ทำเครื่องหมายว่าอ่านแล้ว)

ตั้งค่า IMAP_HOST / IMAP_USER ใน .env และเก็บรหัสผ่าน (app password) ในคลังรหัสลับ:
    python manage.py secret set imap_password
อีเมลขาเข้าเป็นข้อมูลไม่น่าเชื่อถือเสมอ (ธง A ของ Rule of Two) เนื้อหาถูกห่อและตรวจคำสั่งแฝงก่อนให้ AI อ่าน
"""
from __future__ import annotations

import email
import imaplib
import re
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime

import config


def _connect():
    import vault
    if not (config.IMAP_HOST and config.IMAP_USER):
        raise RuntimeError("ยังไม่ได้ตั้งค่าอีเมลขาเข้า (IMAP_HOST, IMAP_USER ใน .env และรหัสใน คลังรหัสลับ ชื่อ imap_password)")
    pw = vault.get("imap_password")
    if not pw:
        raise RuntimeError("ยังไม่มีรหัสผ่าน IMAP ในคลังรหัสลับ (python manage.py secret set imap_password)")
    m = imaplib.IMAP4_SSL(config.IMAP_HOST, config.IMAP_PORT, timeout=30)
    m.login(config.IMAP_USER, pw)
    m.select("INBOX", readonly=True)
    return m


def _h(v) -> str:
    try:
        return str(make_header(decode_header(v or "")))
    except Exception:
        return str(v or "")


def _body(msg) -> str:
    parts = []
    for part in (msg.walk() if msg.is_multipart() else [msg]):
        ctype = part.get_content_type()
        if part.get_content_disposition() == "attachment":
            parts.append(f"[ไฟล์แนบ: {_h(part.get_filename())}]")
            continue
        if ctype in ("text/plain", "text/html"):
            try:
                text = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
            except Exception:
                continue
            if ctype == "text/html":
                text = re.sub(r"<(script|style)[\s\S]*?</\1>", "", text, flags=re.I)
                text = re.sub(r"<[^>]+>", " ", text)
            parts.append(re.sub(r"[ \t]+", " ", text))
            if ctype == "text/plain":
                break
    return re.sub(r"\n\s*\n+", "\n\n", "\n".join(parts)).strip()


def list_inbox(limit: int = 15, unread_only: bool = False, since_days: int = 0) -> list[dict]:
    m = _connect()
    try:
        crit = ["UNSEEN"] if unread_only else ["ALL"]
        if since_days:
            from datetime import datetime, timedelta
            crit += ["SINCE", (datetime.now() - timedelta(days=since_days)).strftime("%d-%b-%Y")]
        _, data = m.uid("search", None, *crit)
        uids = (data[0] or b"").split()[-limit:]
        out = []
        for uid in reversed(uids):
            _, d = m.uid("fetch", uid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)] FLAGS)")
            raw = next((x[1] for x in d if isinstance(x, tuple)), b"")
            h = email.message_from_bytes(raw)
            try:
                date = parsedate_to_datetime(h["Date"]).isoformat(timespec="minutes")
            except Exception:
                date = h["Date"] or ""
            out.append({"id": uid.decode(), "from": _h(h["From"]), "subject": _h(h["Subject"]), "date": date})
        return out
    finally:
        m.logout()


def read_email(uid: str, max_chars: int = 8000) -> dict:
    if not re.fullmatch(r"\d+", str(uid)):
        raise ValueError("รหัสอีเมลไม่ถูกต้อง")
    m = _connect()
    try:
        _, d = m.uid("fetch", str(uid), "(BODY.PEEK[])")
        raw = next((x[1] for x in d if isinstance(x, tuple)), None)
        if not raw:
            raise FileNotFoundError("ไม่พบอีเมล")
        msg = email.message_from_bytes(raw)
        return {"from": _h(msg["From"]), "to": _h(msg["To"]), "subject": _h(msg["Subject"]), "date": msg["Date"],
                "body": _body(msg)[:max_chars]}
    finally:
        m.logout()
