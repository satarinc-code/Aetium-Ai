"""ส่งออกข้อมูลทั้งหมดของฉัน / ลบข้อมูลทั้งหมดของฉัน"""
from __future__ import annotations

import io
import json
import zipfile

import db

# ตารางที่มีคอลัมน์ user_id
USER_TABLES = ["conversations", "memories", "archive", "files", "usage", "skills", "audit", "feedback", "traces", "schedules",
               "notifications", "tasks", "agent_profiles", "events"]


def _rows(c, table: str, uid: int) -> list[dict]:
    try:
        return [dict(r) for r in c.execute(f"SELECT * FROM {table} WHERE user_id=?", (uid,))]
    except Exception:
        return []


def export_user(uid: int) -> bytes:
    """ZIP: data.json (ทุกตาราง ยกเว้นรหัสผ่าน) + files/ (ไฟล์ที่อัปโหลดและที่ Aetium สร้าง)"""
    buf = io.BytesIO()
    with db.conn() as c:
        user = dict(c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
        user.pop("password_hash", None)
        user.pop("password", None)
        data = {"user": user, "exported_at": db.now_iso()}
        for t in USER_TABLES:
            data[t] = _rows(c, t, uid)
    for conv in data.get("conversations", []):
        try:
            conv["history"] = json.loads(conv.get("history") or "[]")
        except ValueError:
            pass
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("data.json", json.dumps(data, ensure_ascii=False, indent=1, default=str))
        z.writestr("README.txt", "ข้อมูลทั้งหมดของคุณใน Aetium\n- data.json: แชต ความจำ ทักษะ งานตามเวลา บันทึกการทำงาน ฯลฯ\n"
                                 "- files/: ไฟล์ที่อัปโหลดและไฟล์ที่ Aetium สร้าง\n")
        for f in data.get("files", []):
            p = db.file_path(f["id"])
            if p.is_file():
                z.write(p, f"files/{f['id'][:8]}_{f['name']}")
    return buf.getvalue()


def delete_user_data(uid: int) -> dict:
    """ลบข้อมูลทุกอย่างของผู้ใช้ (แชต ความจำ ทักษะ ไฟล์ ฯลฯ) แต่เก็บบัญชีไว้ให้เข้าระบบได้ต่อ"""
    counts = {}
    with db.conn() as c:
        fids = [r["id"] for r in c.execute("SELECT id FROM files WHERE user_id=?", (uid,))]
        mids = [r["id"] for r in c.execute("SELECT id FROM memories WHERE user_id=?", (uid,))]
        sids = [r["id"] for r in c.execute("SELECT id FROM skills WHERE user_id=?", (uid,))]
        for mid in mids:
            c.execute("DELETE FROM memories_fts WHERE rowid=?", (mid,))
            c.execute("DELETE FROM embeddings WHERE kind='memory' AND ref_id=?", (str(mid),))
        for sid in sids:
            c.execute("DELETE FROM skills_fts WHERE rowid=?", (sid,))
        c.execute("DELETE FROM doc_chunks WHERE user_id=?", (uid,))
        for t in USER_TABLES:
            if t == "audit":
                continue   # เก็บ audit ไว้ (หลักฐานการทำงานของระบบ) แต่ไม่มีเนื้อหาแชต
            try:
                counts[t] = c.execute(f"DELETE FROM {t} WHERE user_id=?", (uid,)).rowcount
            except Exception:
                pass
        c.execute("UPDATE users SET profile='' WHERE id=?", (uid,))
    for fid in fids:
        try:
            db.file_path(fid).unlink(missing_ok=True)
        except OSError:
            pass
    db.audit(uid, "delete_all_data", json.dumps(counts))
    return counts
