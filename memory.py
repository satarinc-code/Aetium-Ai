"""ความจำของ Aetium แบบ 2 ชั้น + ค้นตามความเกี่ยวข้อง

- ความจำหลัก (core): ข้อมูลสำคัญไม่เกิน CORE_LIMIT ข้อ (ความชอบ ข้อมูลงาน หรือที่ให้ความสำคัญสูง) ใส่ทุกครั้ง
- ความจำอื่น: ค้นด้วยข้อความล่าสุดของผู้ใช้ แล้วใส่เฉพาะที่เกี่ยวข้อง (โหมดเล็ก 5 ข้อ / Claude 15 ข้อ)
- ค้นแบบ trigram ใน SQLite FTS5 (ภาษาไทยไม่มีเว้นวรรค tokenizer ปกติตัดคำไม่ได้)
  ถ้าตั้ง EMBED_MODEL จะค้นด้วยเวกเตอร์จาก Ollama ด้วย แล้วรวมผลแบบ Reciprocal Rank Fusion
- ก่อนจำใหม่ ตรวจความจำที่คล้ายกัน: ซ้ำ = ข้าม, เรื่องเดียวกันแต่ข้อมูลใหม่ = แทนที่ (แนวทาง Mem0)
- ความจำเหตุการณ์ (episode): บันทึกสั้นๆ ว่าทำงานอะไรให้ผู้ใช้เมื่อไร ใช้ตอบ "ครั้งก่อนทำอะไรไป"
"""
from __future__ import annotations

import logging
import math
import re
import time

import config
import db

log = logging.getLogger("aetium.memory")
CORE_CATS = {"ความชอบ", "ข้อมูลงาน"}
CORE_LIMIT = 12


def _grams(text: str) -> set[str]:
    t = re.sub(r"\s+", " ", (text or "").lower())
    return {t[i:i + 3] for i in range(max(len(t) - 2, 0))}


def similarity(a: str, b: str) -> float:
    ga, gb = _grams(a), _grams(b)
    return len(ga & gb) / len(ga | gb) if ga and gb else 0.0


# ---------------- เวกเตอร์ (ไม่บังคับ) ----------------
def _embed(text: str) -> list[float] | None:
    if not config.EMBED_MODEL:
        return None
    try:
        import httpx
        r = httpx.post(f"{config.OLLAMA_URL}/api/embed", json={"model": config.EMBED_MODEL, "input": text[:2000]},
                       timeout=60)
        vecs = r.json().get("embeddings") or []
        return vecs[0] if vecs else None
    except Exception as e:  # ไม่มีโมเดล/ต่อไม่ได้: ใช้ trigram อย่างเดียว
        log.info("embed failed: %s", e)
        return None


def _cos(a: list[float], b: list[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else 0.0


def index_embedding(kind: str, ref_id, text: str) -> None:
    vec = _embed(text)
    if vec:
        db.save_embedding(kind, ref_id, config.EMBED_MODEL, vec)


def _vector_rank(kind: str, query: str, allowed: set[str], k: int) -> list[str]:
    if not config.EMBED_MODEL:
        return []
    qv = _embed(query)
    if not qv:
        return []
    scored = [(rid, _cos(qv, v)) for rid, v in db.embeddings(kind, config.EMBED_MODEL).items() if rid in allowed]
    return [rid for rid, s in sorted(scored, key=lambda x: -x[1])[:k] if s > 0.3]


def rrf(*rankings: list, k: int = 60) -> list:
    """รวมผลจากหลายวิธีค้น (Reciprocal Rank Fusion)"""
    score: dict = {}
    for ranking in rankings:
        for i, item in enumerate(ranking):
            score[item] = score.get(item, 0.0) + 1.0 / (k + i + 1)
    return [x for x, _ in sorted(score.items(), key=lambda kv: -kv[1])]


# ---------------- ความจำ ----------------
def core_memories(uid: int) -> list[dict]:
    mems = [m for m in db.memories(uid, 400) if m.get("kind", "fact") == "fact"]
    core = [m for m in mems if m["category"] in CORE_CATS or (m.get("importance") or 1) >= 3]
    core.sort(key=lambda m: (-(m.get("importance") or 1), -(m.get("uses") or 0), -m["id"]))
    return core[:CORE_LIMIT]


def relevant_memories(uid: int, query: str, k: int | None = None) -> tuple[list[dict], list[dict]]:
    """คืน (ความจำหลัก, ความจำที่เกี่ยวกับข้อความนี้)"""
    k = k or (5 if config.LITE else 15)
    core = core_memories(uid)
    core_ids = {m["id"] for m in core}
    allowed = "SELECT id FROM memories WHERE user_id=?"
    fts = [rid for rid, _ in db.fts_search("memories_fts", query, allowed, (uid,), k * 2) if rid not in core_ids]
    vec = [int(x) for x in _vector_rank("memory", query, {str(m["id"]) for m in db.memories(uid, 400)}, k * 2)
           if int(x) not in core_ids]
    ids = rrf(fts, vec)[:k] if vec else fts[:k]
    found = db.get_memories(uid, ids)
    if not found and not core:  # ผู้ใช้ใหม่/คำถามสั้น: ใส่ความจำล่าสุดเล็กน้อย
        found = db.memories(uid, min(k, 5))
    db.touch_memories([m["id"] for m in found])
    return core, found


def upsert(uid: int, category: str, fact: str, importance: int = 1, kind: str = "fact") -> dict:
    """จำแบบไม่ซ้ำ: ถ้ามีเรื่องเดียวกันอยู่แล้วให้แทนที่ด้วยข้อมูลใหม่ ถ้าเหมือนเดิมให้ข้าม"""
    allowed = "SELECT id FROM memories WHERE user_id=?"
    cands = db.get_memories(uid, [rid for rid, _ in db.fts_search("memories_fts", fact, allowed, (uid,), 8)])
    nums = re.findall(r"\d+", fact)
    for m in cands:
        sim = similarity(m["fact"], fact)
        if sim >= 0.85 and re.findall(r"\d+", m["fact"]) == nums:  # ตัวเลขต่าง = ข้อมูลใหม่ ไม่ใช่ซ้ำ
            return {"action": "exists", "memory_id": m["id"]}
        if sim >= 0.5 and m["category"] == category and kind == "fact":
            db.update_memory(uid, m["id"], fact, category)
            index_embedding("memory", m["id"], f"{category} {fact}")
            return {"action": "updated", "memory_id": m["id"], "old": m["fact"]}
    mid = db.add_memory(uid, category, fact, importance, kind)
    if mid:
        index_embedding("memory", mid, f"{category} {fact}")
        return {"action": "added", "memory_id": mid}
    return {"action": "exists"}


def add_episode(uid: int, title: str, tools_used: list[str], files: list[str]) -> None:
    """เก็บเหตุการณ์สั้นๆ หลังทำงานที่มีผลจริง (สร้างไฟล์ ส่งอีเมล ใช้ทักษะ ฯลฯ)"""
    useful = [t for t in tools_used if t not in {"get_current_datetime", "remember", "forget", "update_plan"}]
    if not useful:
        return
    when = time.strftime("%Y-%m-%d")
    text = f"{when}: {title[:80]} (ใช้ {', '.join(dict.fromkeys(useful))}" + (
        f"; ไฟล์ {', '.join(files[:3])}" if files else "") + ")"
    db.add_memory(uid, "เหตุการณ์", text[:400], 1, "episode")


def forget_candidates(uid: int, days: int = 120) -> list[dict]:
    """ความจำที่ไม่สำคัญและไม่ได้ใช้นาน: ให้การเรียนรู้เองพิจารณาลบ"""
    cutoff = time.time() - days * 86400
    return [m for m in db.memories(uid, 400)
            if (m.get("importance") or 1) <= 1 and (m.get("uses") or 0) <= 1 and (m.get("last_used") or 0) < cutoff]


# ---------------- ทักษะ ----------------
def relevant_skills(uid: int, query: str, k: int | None = None) -> list[dict]:
    """ทักษะที่ใช้งานได้ (ไม่ใช่ร่าง/เลิกใช้) และเกี่ยวกับงานนี้ ทักษะที่ไม่ได้ใช้ 90 วันจะไม่ถูกเสนอ"""
    k = k or (3 if config.LITE else 6)
    stale = time.time() - 90 * 86400
    active = [s for s in db.list_skills(uid) if s.get("status", "active") == "active"
              and not ((s.get("last_used") or 0) and s["last_used"] < stale)]
    if len(active) <= k:
        return active
    ids = {s["id"] for s in active}
    allowed = "SELECT id FROM skills WHERE user_id=? AND status='active'"
    ranked = [rid for rid, _ in db.fts_search("skills_fts", query, allowed, (uid,), k) if rid in ids]
    by = {s["id"]: s for s in active}
    return [by[i] for i in ranked]
