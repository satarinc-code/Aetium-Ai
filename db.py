"""ฐานข้อมูลหลักของ Aetium (SQLite): ผู้ใช้ การล็อกอิน แชต ความจำ ไฟล์ การใช้งาน และ audit log"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import config

TZ = ZoneInfo("Asia/Bangkok")
_lock = threading.RLock()

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, display_name TEXT,
  pw_hash TEXT NOT NULL, role TEXT DEFAULT 'user', active INT DEFAULT 1, daily_limit INT, profile TEXT DEFAULT '',
  created_at TEXT, last_login TEXT);
CREATE TABLE IF NOT EXISTS auth_tokens (token_hash TEXT PRIMARY KEY, user_id INT, expires REAL, created_at TEXT, agent TEXT);
CREATE TABLE IF NOT EXISTS conversations (id TEXT PRIMARY KEY, user_id INT, title TEXT, history TEXT DEFAULT '[]',
  created REAL, updated REAL);
CREATE INDEX IF NOT EXISTS ix_conv_user ON conversations(user_id, updated);
CREATE TABLE IF NOT EXISTS memories (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INT, category TEXT, fact TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS files (id TEXT PRIMARY KEY, user_id INT, name TEXT, mime TEXT, size INT, kind TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS usage (user_id INT, day TEXT, input_tokens INT DEFAULT 0, output_tokens INT DEFAULT 0,
  cache_read INT DEFAULT 0, requests INT DEFAULT 0, PRIMARY KEY(user_id, day));
CREATE TABLE IF NOT EXISTS skills (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INT, name TEXT, when_to_use TEXT, steps TEXT,
  version INT DEFAULT 1, uses INT DEFAULT 0, source TEXT DEFAULT 'chat', created_at TEXT, updated_at TEXT, UNIQUE(user_id, name));
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, user_id INT, action TEXT, detail TEXT, error INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS feedback (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INT, conv_id TEXT, msg_index INT,
  rating INT, note TEXT DEFAULT '', question TEXT DEFAULT '', answer TEXT DEFAULT '', tools TEXT DEFAULT '[]',
  learned INT DEFAULT 0, created_at TEXT, UNIQUE(user_id, conv_id, msg_index));
CREATE TABLE IF NOT EXISTS traces (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INT, conv_id TEXT, at REAL, kind TEXT,
  name TEXT, input TEXT, output TEXT, ms INT, tokens_in INT DEFAULT 0, tokens_out INT DEFAULT 0, error INT DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_traces ON traces(user_id, conv_id, id);
CREATE TABLE IF NOT EXISTS schedules (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INT, title TEXT, prompt TEXT, spec TEXT,
  next_run REAL, enabled INT DEFAULT 1, last_run REAL, last_conv TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS notifications (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INT, at TEXT, title TEXT, body TEXT,
  conv_id TEXT, read INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS mcp_servers (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, kind TEXT, target TEXT,
  env TEXT DEFAULT '{}', enabled INT DEFAULT 0, policy TEXT DEFAULT 'ask', tools TEXT DEFAULT '[]', created_at TEXT);
CREATE TABLE IF NOT EXISTS embeddings (kind TEXT, ref_id TEXT, model TEXT, vec TEXT, PRIMARY KEY(kind, ref_id));
CREATE TABLE IF NOT EXISTS secrets (name TEXT PRIMARY KEY, blob TEXT, method TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, user_id INT, title TEXT, prompt TEXT, kind TEXT DEFAULT 'chat',
  status TEXT DEFAULT 'queued', conv_id TEXT, progress TEXT DEFAULT '', result TEXT DEFAULT '', error TEXT DEFAULT '',
  checkpoint TEXT DEFAULT '{}', created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS agent_profiles (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INT, name TEXT, instructions TEXT,
  tools TEXT DEFAULT '[]', provider TEXT DEFAULT '', status TEXT DEFAULT 'active', created_at TEXT, UNIQUE(user_id, name));
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INT, title TEXT, start TEXT, end_at TEXT,
  location TEXT DEFAULT '', note TEXT DEFAULT '', uid TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS archive (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INT, kind TEXT, title TEXT, data TEXT,
  reason TEXT DEFAULT '', at REAL);
CREATE INDEX IF NOT EXISTS ix_archive ON archive(user_id, kind, at);
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(text, tokenize='trigram');
CREATE VIRTUAL TABLE IF NOT EXISTS skills_fts USING fts5(text, tokenize='trigram');
CREATE VIRTUAL TABLE IF NOT EXISTS doc_chunks USING fts5(text, file_id UNINDEXED, user_id UNINDEXED, pos UNINDEXED,
  label UNINDEXED, tokenize='trigram');
"""

# คอลัมน์ที่เพิ่มภายหลัง (อัปเกรดฐานข้อมูลเดิมอัตโนมัติ)
_MIGRATIONS = {
    "users": {"last_learned": "REAL DEFAULT 0"},
    "files": {"status": "TEXT DEFAULT 'clean'", "scan_note": "TEXT DEFAULT ''", "indexed": "INT DEFAULT 0"},
    "memories": {"importance": "INT DEFAULT 1", "uses": "INT DEFAULT 0", "last_used": "REAL DEFAULT 0",
                 "kind": "TEXT DEFAULT 'fact'"},
    "skills": {"success": "INT DEFAULT 0", "fail": "INT DEFAULT 0", "last_used": "REAL DEFAULT 0",
               "status": "TEXT DEFAULT 'active'", "script": "TEXT DEFAULT ''"},
    "conversations": {"summary": "TEXT DEFAULT ''", "summary_upto": "INT DEFAULT 0", "plan": "TEXT DEFAULT '[]'",
                      "skills_used": "TEXT DEFAULT '[]'", "profile_id": "INT DEFAULT 0"},
}


def now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def today() -> str:
    return datetime.now(TZ).date().isoformat()


@contextmanager
def conn():
    with _lock:
        c = sqlite3.connect(config.DB_PATH, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        try:
            yield c
            c.commit()
        finally:
            c.close()


def init() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with conn() as c:
        c.executescript(SCHEMA)
        for table, add in _MIGRATIONS.items():
            cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
            for col, decl in add.items():
                if col not in cols:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        # สร้างดัชนีค้นหาให้ข้อมูลเดิมที่ยังไม่มี
        if not c.execute("SELECT 1 FROM memories_fts LIMIT 1").fetchone():
            c.execute("INSERT INTO memories_fts(rowid, text) SELECT id, category || ' ' || fact FROM memories")
        if not c.execute("SELECT 1 FROM skills_fts LIMIT 1").fetchone():
            c.execute("INSERT INTO skills_fts(rowid, text) SELECT id, name || ' ' || when_to_use FROM skills")


# ---------- ผู้ใช้ ----------
def user_by_name(username: str) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM users WHERE username=?", (username.strip().lower(),)).fetchone()
    return dict(r) if r else None


def user_by_id(uid: int) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    return dict(r) if r else None


def create_user(username: str, display_name: str, pw_hash: str, role: str = "user") -> dict:
    with conn() as c:
        c.execute("INSERT INTO users(username,display_name,pw_hash,role,created_at) VALUES (?,?,?,?,?)",
                  (username.strip().lower(), display_name.strip() or username, pw_hash, role, now_iso()))
    return user_by_name(username)


def update_user(uid: int, **fields) -> dict:
    allowed = {"display_name", "pw_hash", "role", "active", "daily_limit", "profile", "last_login", "last_learned"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if sets:
        with conn() as c:
            c.execute(f"UPDATE users SET {', '.join(k + '=?' for k in sets)} WHERE id=?", (*sets.values(), uid))
    return user_by_id(uid)


def list_users() -> list[dict]:
    with conn() as c:
        rows = c.execute("SELECT u.id,u.username,u.display_name,u.role,u.active,u.daily_limit,u.created_at,u.last_login, "
                         "COALESCE(g.input_tokens+g.output_tokens,0) AS tokens_today FROM users u "
                         "LEFT JOIN usage g ON g.user_id=u.id AND g.day=? ORDER BY u.id", (today(),)).fetchall()
    return [dict(r) for r in rows]


def count_users() -> int:
    with conn() as c:
        return c.execute("SELECT COUNT(*) FROM users").fetchone()[0]


# ---------- token ล็อกอิน ----------
def save_token(token_hash: str, uid: int, expires: float, agent: str) -> None:
    with conn() as c:
        c.execute("INSERT INTO auth_tokens VALUES (?,?,?,?,?)", (token_hash, uid, expires, now_iso(), agent[:200]))
        c.execute("DELETE FROM auth_tokens WHERE expires<?", (time.time(),))


def token_user(token_hash: str) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT u.* FROM auth_tokens t JOIN users u ON u.id=t.user_id WHERE t.token_hash=? AND t.expires>? "
                      "AND u.active=1", (token_hash, time.time())).fetchone()
    return dict(r) if r else None


def delete_token(token_hash: str) -> None:
    with conn() as c:
        c.execute("DELETE FROM auth_tokens WHERE token_hash=?", (token_hash,))


def delete_user_tokens(uid: int) -> None:
    with conn() as c:
        c.execute("DELETE FROM auth_tokens WHERE user_id=?", (uid,))


# ---------- แชต ----------
def list_conversations(uid: int, limit: int = 200) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT id,title,updated FROM conversations WHERE user_id=? "
                                           "ORDER BY updated DESC LIMIT ?", (uid, limit))]


def get_conversation(cid: str, uid: int) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM conversations WHERE id=? AND user_id=?", (cid, uid)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["history"] = json.loads(d["history"])
    return d


def save_conversation(cid: str, uid: int, title: str, history: list) -> None:
    now = time.time()
    with conn() as c:
        c.execute("INSERT INTO conversations(id,user_id,title,history,created,updated) VALUES (?,?,?,?,?,?) "
                  "ON CONFLICT(id) DO UPDATE SET history=excluded.history, title=excluded.title, updated=excluded.updated",
                  (cid, uid, title, json.dumps(history, ensure_ascii=False), now, now))


def rename_conversation(cid: str, uid: int, title: str) -> None:
    with conn() as c:
        c.execute("UPDATE conversations SET title=? WHERE id=? AND user_id=?", (title[:120], cid, uid))


def conversation_exists(cid: str) -> bool:
    """มี id นี้แล้วหรือยัง (ของผู้ใช้คนไหนก็ตาม) กันแชตใหม่ทับของคนอื่น"""
    with conn() as c:
        return c.execute("SELECT 1 FROM conversations WHERE id=?", (cid,)).fetchone() is not None


def delete_conversation(cid: str, uid: int) -> bool:
    with conn() as c:
        old = c.execute("SELECT id,title,history,created,updated FROM conversations WHERE id=? AND user_id=?", (cid, uid)).fetchone()
        if old:
            _archive(c, uid, "conversation", old["title"] or "", dict(old), "ลบ")
        return c.execute("DELETE FROM conversations WHERE id=? AND user_id=?", (cid, uid)).rowcount > 0


# ---------- ความจำ ----------
def memories(uid: int, limit: int = 300) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM memories WHERE user_id=? ORDER BY id DESC LIMIT ?", (uid, limit))]


def add_memory(uid: int, category: str, fact: str, importance: int = 1, kind: str = "fact") -> int | None:
    with conn() as c:
        if c.execute("SELECT 1 FROM memories WHERE user_id=? AND fact=?", (uid, fact)).fetchone():
            return None
        mid = c.execute("INSERT INTO memories(user_id,category,fact,created_at,importance,kind,last_used) VALUES (?,?,?,?,?,?,?)",
                        (uid, category, fact, now_iso(), importance, kind, time.time())).lastrowid
        c.execute("INSERT INTO memories_fts(rowid, text) VALUES (?,?)", (mid, f"{category} {fact}"))
        return mid


def update_memory(uid: int, mid: int, fact: str, category: str | None = None) -> bool:
    with conn() as c:
        r = c.execute("SELECT category FROM memories WHERE user_id=? AND id=?", (uid, mid)).fetchone()
        if not r:
            return False
        cat = category or r[0]
        old = c.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
        if old["fact"] != fact:
            _archive(c, uid, "memory", old["fact"], dict(old), "แก้ไขเป็นข้อมูลใหม่")
        c.execute("UPDATE memories SET fact=?, category=?, last_used=? WHERE id=?", (fact, cat, time.time(), mid))
        c.execute("DELETE FROM memories_fts WHERE rowid=?", (mid,))
        c.execute("INSERT INTO memories_fts(rowid, text) VALUES (?,?)", (mid, f"{cat} {fact}"))
        return True


def get_memories(uid: int, ids: list[int]) -> list[dict]:
    if not ids:
        return []
    with conn() as c:
        rows = c.execute(f"SELECT * FROM memories WHERE user_id=? AND id IN ({','.join('?' * len(ids))})",
                         (uid, *ids)).fetchall()
    by = {r["id"]: dict(r) for r in rows}
    return [by[i] for i in ids if i in by]


def touch_memories(ids: list[int]) -> None:
    if ids:
        with conn() as c:
            c.execute(f"UPDATE memories SET uses=uses+1, last_used=? WHERE id IN ({','.join('?' * len(ids))})",
                      (time.time(), *ids))


# ---------- คลังเก็บถาวร: สิ่งที่ถูกลืม/ลบ/แก้ ย้ายมาเก็บแทนการลบทิ้ง (AI ไม่หยิบมาใช้ แต่ดูและกู้คืนได้) ----------
def _archive(c, uid: int, kind: str, title: str, data: dict, reason: str) -> None:
    if config.ARCHIVE:
        c.execute("INSERT INTO archive(user_id,kind,title,data,reason,at) VALUES (?,?,?,?,?,?)",
                  (uid, kind, (title or "")[:200], json.dumps(data, ensure_ascii=False), reason, time.time()))


def archive_list(uid: int, kind: str | None = None, limit: int = 500) -> list[dict]:
    q = "SELECT id,kind,title,reason,at FROM archive WHERE user_id=?" + (" AND kind=?" if kind else "") + " ORDER BY id DESC LIMIT ?"
    with conn() as c:
        return [dict(r) for r in c.execute(q, (uid, kind, limit) if kind else (uid, limit))]


def archive_all(uid: int) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT kind,title,data,reason,at FROM archive WHERE user_id=?", (uid,))]


def archive_restore(uid: int, aid: int) -> dict:
    with conn() as c:
        r = c.execute("SELECT * FROM archive WHERE id=? AND user_id=?", (aid, uid)).fetchone()
    if not r:
        raise ValueError("ไม่พบรายการนี้ในคลัง")
    d = json.loads(r["data"])
    if r["kind"] == "memory":
        add_memory(uid, d.get("category") or "", d["fact"], int(d.get("importance") or 1), d.get("kind") or "fact")
    elif r["kind"] == "skill":
        if not get_skill(uid, d["name"]):
            save_skill(uid, d["name"], d.get("when_to_use") or "", d.get("steps") or "", d.get("source") or "chat",
                       d.get("status") or "draft", d.get("script") or "")
    elif r["kind"] == "conversation":
        with conn() as c:
            c.execute("INSERT OR IGNORE INTO conversations(id,user_id,title,history,created,updated) VALUES (?,?,?,?,?,?)",
                      (d["id"], uid, d.get("title"), d.get("history") or "[]", d.get("created"), time.time()))
    with conn() as c:
        c.execute("DELETE FROM archive WHERE id=?", (aid,))
    return {"kind": r["kind"], "title": r["title"]}


def archive_purge(uid: int, aid: int) -> bool:
    with conn() as c:
        return c.execute("DELETE FROM archive WHERE id=? AND user_id=?", (aid, uid)).rowcount > 0


def delete_memory(uid: int, mid: int, reason: str = "ลบ") -> bool:
    with conn() as c:
        old = c.execute("SELECT * FROM memories WHERE user_id=? AND id=?", (uid, mid)).fetchone()
        if old:
            _archive(c, uid, "memory", old["fact"], dict(old), reason)
        ok = c.execute("DELETE FROM memories WHERE user_id=? AND id=?", (uid, mid)).rowcount > 0
        if ok:
            c.execute("DELETE FROM memories_fts WHERE rowid=?", (mid,))
        return ok


def fts_search(table: str, query: str, ids_sql: str, params: tuple, limit: int = 10) -> list[tuple[int, float]]:
    """ค้นแบบ trigram (ภาษาไทยไม่มีเว้นวรรค จึงค้นด้วยชิ้นละ 3 ตัวอักษร) คืน [(rowid, คะแนน)] เรียงจากตรงที่สุด"""
    grams = fts_query(query)
    if not grams:
        return []
    with conn() as c:
        rows = c.execute(f"SELECT rowid, bm25({table}) AS score FROM {table} WHERE {table} MATCH ? "
                         f"AND rowid IN ({ids_sql}) ORDER BY score LIMIT ?", (grams, *params, limit)).fetchall()
    return [(r[0], -r[1]) for r in rows]


def fts_query(text: str, max_grams: int = 60) -> str:
    import re as _re
    words = [w for w in _re.split(r"[\s\W_]+", (text or "").lower()) if w]
    grams: list[str] = []
    for w in words:
        if len(w) < 3:
            continue
        for i in range(len(w) - 2):
            g = w[i:i + 3]
            if g not in grams:
                grams.append(g)
    return " OR ".join('"' + g.replace('"', '') + '"' for g in grams[:max_grams])


# ---------- ไฟล์ ----------
def add_file(fid: str, uid: int, name: str, mime: str, size: int, kind: str,
             status: str = "clean", scan_note: str = "") -> dict:
    with conn() as c:
        c.execute("INSERT INTO files (id, user_id, name, mime, size, kind, created_at, status, scan_note) "
                  "VALUES (?,?,?,?,?,?,?,?,?)", (fid, uid, name, mime, size, kind, now_iso(), status, scan_note))
    return get_file(fid, uid)


def set_file_status(fid: str, uid: int, status: str, note: str | None = None) -> bool:
    with conn() as c:
        if note is None:
            return c.execute("UPDATE files SET status=? WHERE id=? AND user_id=?", (status, fid, uid)).rowcount > 0
        return c.execute("UPDATE files SET status=?, scan_note=? WHERE id=? AND user_id=?",
                         (status, note, fid, uid)).rowcount > 0


def get_file(fid: str, uid: int) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM files WHERE id=? AND user_id=?", (fid, uid)).fetchone()
    return dict(r) if r else None


def list_files(uid: int) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM files WHERE user_id=? ORDER BY created_at DESC LIMIT 500", (uid,))]


def delete_file(fid: str, uid: int) -> bool:
    with conn() as c:
        ok = c.execute("DELETE FROM files WHERE id=? AND user_id=?", (fid, uid)).rowcount > 0
        if ok:
            c.execute("DELETE FROM doc_chunks WHERE file_id=?", (fid,))
        return ok


def file_path(fid: str) -> Path:
    return config.FILES_DIR / fid


# ---------- การใช้งานและ audit ----------
def add_usage(uid: int, usage) -> None:
    def g(k):
        return int(getattr(usage, k, 0) or (usage.get(k, 0) if isinstance(usage, dict) else 0) or 0)
    with conn() as c:
        c.execute("INSERT INTO usage(user_id,day,input_tokens,output_tokens,cache_read,requests) VALUES (?,?,?,?,?,1) "
                  "ON CONFLICT(user_id,day) DO UPDATE SET input_tokens=input_tokens+excluded.input_tokens, "
                  "output_tokens=output_tokens+excluded.output_tokens, cache_read=cache_read+excluded.cache_read, "
                  "requests=requests+1",
                  (uid, today(), g("input_tokens") + g("cache_creation_input_tokens"), g("output_tokens"),
                   g("cache_read_input_tokens")))


def tokens_today(uid: int) -> int:
    with conn() as c:
        r = c.execute("SELECT input_tokens+output_tokens FROM usage WHERE user_id=? AND day=?", (uid, today())).fetchone()
    return r[0] if r else 0


def usage_report(days: int = 30) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT g.day,u.username,g.input_tokens,g.output_tokens,g.cache_read,g.requests FROM usage g "
            "JOIN users u ON u.id=g.user_id WHERE g.day>=date(?, ?) ORDER BY g.day DESC, u.username",
            (today(), f"-{days} days"))]


def audit(uid: int | None, action: str, detail: str = "", error: bool = False) -> None:
    with conn() as c:
        c.execute("INSERT INTO audit(at,user_id,action,detail,error) VALUES (?,?,?,?,?)",
                  (now_iso(), uid, action, detail[:2000], int(error)))


def audit_list(limit: int = 500) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT a.*, u.username FROM audit a LEFT JOIN users u ON u.id=a.user_id "
                                           "ORDER BY a.id DESC LIMIT ?", (limit,))]


# ---------- ทักษะที่ Aetium เรียนรู้เอง ----------
def save_skill(uid: int, name: str, when: str, steps: str, source: str = "chat", status: str = "draft",
               script: str = "") -> dict:
    """บันทึก/ปรับปรุงทักษะ ทักษะใหม่เริ่มเป็น 'ร่าง' จนกว่าผู้ใช้ยืนยัน (👍 หรือบอกว่าใช้ได้) จึงเป็น 'ใช้งาน'
    ทักษะที่ใช้งานอยู่แล้ว เมื่อถูกปรับปรุงจะยังใช้งานต่อ"""
    name = " ".join(name.split())[:80]
    with conn() as c:
        c.execute("INSERT INTO skills(user_id,name,when_to_use,steps,source,created_at,updated_at,status,script) "
                  "VALUES (?,?,?,?,?,?,?,?,?) "
                  "ON CONFLICT(user_id,name) DO UPDATE SET when_to_use=excluded.when_to_use, steps=excluded.steps, "
                  "version=version+1, updated_at=excluded.updated_at, script=CASE WHEN excluded.script!='' "
                  "THEN excluded.script ELSE skills.script END, "
                  "status=CASE WHEN skills.status='retired' THEN 'draft' ELSE skills.status END",
                  (uid, name, when.strip()[:300], steps.strip()[:8000], source, now_iso(), now_iso(), status,
                   (script or "").strip()[:8000]))
        sid = c.execute("SELECT id FROM skills WHERE user_id=? AND name=?", (uid, name)).fetchone()[0]
        c.execute("DELETE FROM skills_fts WHERE rowid=?", (sid,))
        c.execute("INSERT INTO skills_fts(rowid, text) VALUES (?,?)", (sid, f"{name} {when}"))
    return get_skill(uid, name)


def set_skill(uid: int, sid: int, **fields) -> bool:
    allowed = {"status", "success", "fail"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if not sets:
        return False
    with conn() as c:
        return c.execute(f"UPDATE skills SET {', '.join(k + '=?' for k in sets)} WHERE id=? AND user_id=?",
                         (*sets.values(), sid, uid)).rowcount > 0


def skill_result(uid: int, names: list[str], ok: bool) -> list[str]:
    """บันทึกผลการใช้ทักษะ: สำเร็จ (ทักษะร่างกลายเป็นใช้งาน) / ล้มเหลว (ล้มเหลวบ่อยจะถูกเลิกใช้)"""
    changed = []
    with conn() as c:
        for n in names:
            r = c.execute("SELECT * FROM skills WHERE user_id=? AND name=?", (uid, n)).fetchone()
            if not r:
                continue
            if ok:
                c.execute("UPDATE skills SET success=success+1, status=CASE WHEN status='draft' THEN 'active' "
                          "ELSE status END WHERE id=?", (r["id"],))
            else:
                fail = r["fail"] + 1
                retire = fail >= 3 and fail > r["success"]
                c.execute("UPDATE skills SET fail=?, status=? WHERE id=?",
                          (fail, "retired" if retire else r["status"], r["id"]))
            changed.append(n)
    return changed


def get_skill(uid: int, name: str) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM skills WHERE user_id=? AND lower(name)=lower(?)", (uid, " ".join(name.split()))).fetchone()
    return dict(r) if r else None


def list_skills(uid: int) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM skills WHERE user_id=? ORDER BY uses DESC, updated_at DESC", (uid,))]


def touch_skill(sid: int) -> None:
    with conn() as c:
        c.execute("UPDATE skills SET uses=uses+1, last_used=? WHERE id=?", (time.time(), sid))


def skill_by_id(uid: int, sid: int) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM skills WHERE id=? AND user_id=?", (sid, uid)).fetchone()
    return dict(r) if r else None


def delete_skill(uid: int, sid: int) -> bool:
    with conn() as c:
        old = c.execute("SELECT * FROM skills WHERE id=? AND user_id=?", (sid, uid)).fetchone()
        if old:
            _archive(c, uid, "skill", old["name"], dict(old), "ลบ")
        ok = c.execute("DELETE FROM skills WHERE id=? AND user_id=?", (sid, uid)).rowcount > 0
        if ok:
            c.execute("DELETE FROM skills_fts WHERE rowid=?", (sid,))
        return ok


def conversations_since(uid: int, since: float, limit: int = 10) -> list[dict]:
    with conn() as c:
        rows = c.execute("SELECT id,title,history,updated FROM conversations WHERE user_id=? AND updated>? "
                         "ORDER BY updated DESC LIMIT ?", (uid, since, limit)).fetchall()
    return [{**dict(r), "history": json.loads(r["history"] or "[]")} for r in rows]


# ---------- ข้อมูลประกอบแชต: สรุป แผนงาน ทักษะที่ใช้ ----------
def conv_meta(cid: str, uid: int) -> dict:
    with conn() as c:
        r = c.execute("SELECT summary, summary_upto, plan, skills_used, profile_id FROM conversations WHERE id=? AND user_id=?",
                      (cid, uid)).fetchone()
    if not r:
        return {"summary": "", "summary_upto": 0, "plan": [], "skills_used": [], "profile_id": 0}
    return {"summary": r["summary"] or "", "summary_upto": r["summary_upto"] or 0,
            "plan": json.loads(r["plan"] or "[]"), "skills_used": json.loads(r["skills_used"] or "[]"),
            "profile_id": r["profile_id"] or 0}


def set_conv_meta(cid: str, uid: int, **fields) -> None:
    vals = {}
    for k, v in fields.items():
        if k in ("plan", "skills_used"):
            vals[k] = json.dumps(v, ensure_ascii=False)
        elif k in ("summary", "summary_upto", "profile_id"):
            vals[k] = v
    if vals:
        with conn() as c:
            # แชตใหม่ยังไม่ถูกบันทึก (บันทึกหลังตอบเสร็จ): สร้างแถวไว้ก่อน
            c.execute("INSERT OR IGNORE INTO conversations(id,user_id,title,history,created,updated) VALUES (?,?,?,?,?,?)",
                      (cid, uid, "แชตใหม่", "[]", time.time(), time.time()))
            c.execute(f"UPDATE conversations SET {', '.join(k + '=?' for k in vals)} WHERE id=? AND user_id=?",
                      (*vals.values(), cid, uid))


# ---------- 👍/👎 ----------
def add_feedback(uid: int, conv_id: str, msg_index: int, rating: int, note: str, question: str, answer: str,
                 tools: list) -> int:
    with conn() as c:
        c.execute("INSERT INTO feedback(user_id,conv_id,msg_index,rating,note,question,answer,tools,created_at) "
                  "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id,conv_id,msg_index) DO UPDATE SET rating=excluded.rating, "
                  "note=excluded.note, learned=0",
                  (uid, conv_id, msg_index, rating, note[:1000], question[:4000], answer[:8000],
                   json.dumps(tools, ensure_ascii=False), now_iso()))
        return c.execute("SELECT id FROM feedback WHERE user_id=? AND conv_id=? AND msg_index=?",
                         (uid, conv_id, msg_index)).fetchone()[0]


def feedback_list(uid: int, only_new: bool = False, limit: int = 200) -> list[dict]:
    with conn() as c:
        q = "SELECT * FROM feedback WHERE user_id=?" + (" AND learned=0" if only_new else "") + " ORDER BY id DESC LIMIT ?"
        return [dict(r) for r in c.execute(q, (uid, limit))]


def feedback_for_conv(uid: int, conv_id: str) -> dict[int, int]:
    with conn() as c:
        return {r[0]: r[1] for r in c.execute("SELECT msg_index, rating FROM feedback WHERE user_id=? AND conv_id=?",
                                              (uid, conv_id))}


def mark_feedback_learned(ids: list[int]) -> None:
    if ids:
        with conn() as c:
            c.execute(f"UPDATE feedback SET learned=1 WHERE id IN ({','.join('?' * len(ids))})", ids)


# ---------- บันทึกการทำงานทีละขั้น (trace) ----------
def add_trace(uid: int, conv_id: str, kind: str, name: str, inp: str, out: str, ms: int,
              tokens_in: int = 0, tokens_out: int = 0, error: bool = False) -> None:
    with conn() as c:
        c.execute("INSERT INTO traces(user_id,conv_id,at,kind,name,input,output,ms,tokens_in,tokens_out,error) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (uid, conv_id, time.time(), kind, name, inp[:4000], out[:4000], ms, tokens_in, tokens_out, int(error)))
        c.execute("DELETE FROM traces WHERE user_id=? AND id < (SELECT MAX(id) - 20000 FROM traces WHERE user_id=?)",
                  (uid, uid))


def traces(uid: int, conv_id: str | None = None, limit: int = 300) -> list[dict]:
    with conn() as c:
        if conv_id:
            rows = c.execute("SELECT * FROM traces WHERE user_id=? AND conv_id=? ORDER BY id DESC LIMIT ?",
                             (uid, conv_id, limit))
        else:
            rows = c.execute("SELECT * FROM traces WHERE user_id=? ORDER BY id DESC LIMIT ?", (uid, limit))
        return [dict(r) for r in rows]


def tool_stats(uid: int | None = None, days: int = 30) -> list[dict]:
    since = time.time() - days * 86400
    with conn() as c:
        q = ("SELECT name, COUNT(*) AS calls, SUM(error) AS errors, CAST(AVG(ms) AS INT) AS avg_ms FROM traces "
             "WHERE kind='tool' AND at>?" + (" AND user_id=?" if uid else "") + " GROUP BY name ORDER BY calls DESC")
        return [dict(r) for r in c.execute(q, (since, uid) if uid else (since,))]


# ---------- งานตามเวลา และการแจ้งเตือน ----------
def add_schedule(uid: int, title: str, prompt: str, spec: str, next_run: float) -> dict:
    with conn() as c:
        sid = c.execute("INSERT INTO schedules(user_id,title,prompt,spec,next_run,created_at) VALUES (?,?,?,?,?,?)",
                        (uid, title[:120], prompt[:4000], spec, next_run, now_iso())).lastrowid
        return dict(c.execute("SELECT * FROM schedules WHERE id=?", (sid,)).fetchone())


def list_schedules(uid: int) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM schedules WHERE user_id=? ORDER BY next_run", (uid,))]


def due_schedules(now: float) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM schedules WHERE enabled=1 AND next_run<=?", (now,))]


def update_schedule(sid: int, **fields) -> None:
    allowed = {"next_run", "enabled", "last_run", "last_conv"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if sets:
        with conn() as c:
            c.execute(f"UPDATE schedules SET {', '.join(k + '=?' for k in sets)} WHERE id=?", (*sets.values(), sid))


def delete_schedule(uid: int, sid: int) -> bool:
    with conn() as c:
        return c.execute("DELETE FROM schedules WHERE id=? AND user_id=?", (sid, uid)).rowcount > 0


def notify(uid: int, title: str, body: str, conv_id: str = "") -> None:
    with conn() as c:
        c.execute("INSERT INTO notifications(user_id,at,title,body,conv_id) VALUES (?,?,?,?,?)",
                  (uid, now_iso(), title[:200], body[:2000], conv_id))


def notifications(uid: int, unread_only: bool = True) -> list[dict]:
    with conn() as c:
        q = "SELECT * FROM notifications WHERE user_id=?" + (" AND read=0" if unread_only else "") + " ORDER BY id DESC LIMIT 50"
        return [dict(r) for r in c.execute(q, (uid,))]


def mark_notifications_read(uid: int, ids: list[int]) -> None:
    if ids:
        with conn() as c:
            c.execute(f"UPDATE notifications SET read=1 WHERE user_id=? AND id IN ({','.join('?' * len(ids))})",
                      (uid, *ids))


# ---------- MCP servers ----------
def mcp_servers(enabled_only: bool = False) -> list[dict]:
    with conn() as c:
        q = "SELECT * FROM mcp_servers" + (" WHERE enabled=1" if enabled_only else "") + " ORDER BY name"
        out = []
        for r in c.execute(q):
            d = dict(r)
            d["env"], d["tools"] = json.loads(d["env"] or "{}"), json.loads(d["tools"] or "[]")
            out.append(d)
        return out


def save_mcp_server(name: str, kind: str, target: str, env: dict) -> None:
    with conn() as c:
        c.execute("INSERT INTO mcp_servers(name,kind,target,env,created_at) VALUES (?,?,?,?,?) ON CONFLICT(name) DO UPDATE "
                  "SET kind=excluded.kind, target=excluded.target, env=excluded.env, enabled=0, tools='[]'",
                  (name, kind, target, json.dumps(env), now_iso()))


def update_mcp_server(name: str, **fields) -> None:
    vals = {k: (json.dumps(v, ensure_ascii=False) if k == "tools" else v) for k, v in fields.items()
            if k in ("enabled", "policy", "tools")}
    if vals:
        with conn() as c:
            c.execute(f"UPDATE mcp_servers SET {', '.join(k + '=?' for k in vals)} WHERE name=?", (*vals.values(), name))


def delete_mcp_server(name: str) -> bool:
    with conn() as c:
        return c.execute("DELETE FROM mcp_servers WHERE name=?", (name,)).rowcount > 0


# ---------- คลังเอกสารส่วนตัว (ค้นในไฟล์) ----------
def index_chunks(uid: int, file_id: str, chunks: list[tuple[str, str]]) -> None:
    with conn() as c:
        c.execute("DELETE FROM doc_chunks WHERE file_id=?", (file_id,))
        c.executemany("INSERT INTO doc_chunks(text,file_id,user_id,pos,label) VALUES (?,?,?,?,?)",
                      [(t, file_id, uid, i, label) for i, (label, t) in enumerate(chunks)])
        c.execute("UPDATE files SET indexed=1 WHERE id=?", (file_id,))


def search_chunks(uid: int, query: str, limit: int = 6, file_id: str | None = None) -> list[dict]:
    grams = fts_query(query)
    if not grams:
        return []
    sql = ("SELECT d.text, d.file_id, d.pos, d.label, f.name, bm25(doc_chunks) AS score FROM doc_chunks d "
           "JOIN files f ON f.id=d.file_id WHERE doc_chunks MATCH ? AND d.user_id=? AND f.status!='quarantined'")
    params: list = [grams, uid]
    if file_id:
        sql += " AND d.file_id=?"
        params.append(file_id)
    with conn() as c:
        return [dict(r) for r in c.execute(sql + " ORDER BY score LIMIT ?", (*params, limit))]


def drop_chunks(file_id: str) -> None:
    with conn() as c:
        c.execute("DELETE FROM doc_chunks WHERE file_id=?", (file_id,))


# ---------- เวกเตอร์ (เลือกเปิดได้) ----------
def save_embedding(kind: str, ref_id, model: str, vec: list[float]) -> None:
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO embeddings VALUES (?,?,?,?)", (kind, str(ref_id), model, json.dumps(vec)))


def embeddings(kind: str, model: str) -> dict[str, list[float]]:
    with conn() as c:
        return {r[0]: json.loads(r[1]) for r in c.execute("SELECT ref_id, vec FROM embeddings WHERE kind=? AND model=?",
                                                          (kind, model))}


def backup_to(path: Path) -> Path:
    with conn() as c:
        dst = sqlite3.connect(path)
        c.backup(dst)
        dst.close()
    return path


init()
