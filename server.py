"""เว็บเซิร์ฟเวอร์ Aetium (FastAPI)

    /            แอปแชต Aetium (ต้องล็อกอิน)
    /admin       ผู้ดูแล: จัดการผู้ใช้ ดูการใช้งาน audit log สำรองข้อมูล

รัน:  uvicorn server:app --host 0.0.0.0 --port 8000   (ใช้ 1 worker: ประวัติแชตล็อกต่อห้องในโปรเซส)
"""
from __future__ import annotations

import importlib.util
import logging
import mimetypes
import os
import json
import re
import tempfile
import threading
import time
import uuid
import httpx
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

import anthropic
from fastapi import Depends, FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

import agent
import auth
import config
import context
import db
import llm_ollama
import memory
import security
from tools import Ctx

log = logging.getLogger("aetium")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def _file_log():
    """บันทึกข้อผิดพลาดลงไฟล์ด้วย (โปรแกรมบน PC รันแบบไม่มีหน้าต่าง stderr จึงหายไป) data/logs/aetium.log สูงสุด 3x1MB"""
    from logging.handlers import RotatingFileHandler
    try:
        d = config.DATA_DIR / "logs"
        d.mkdir(parents=True, exist_ok=True)
        root = logging.getLogger()
        if any(isinstance(h, RotatingFileHandler) for h in root.handlers):
            return
        h = RotatingFileHandler(d / "aetium.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        h.setLevel(logging.WARNING)
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(h)
    except OSError:
        pass


_file_log()


@asynccontextmanager
async def _lifespan(_app):
    import scheduler
    scheduler.start()   # งานตามเวลาที่ผู้ใช้ตั้ง
    try:
        import tasks
        tasks.recover()   # งานเบื้องหลังที่ค้างตอนปิดโปรแกรม ทำต่อจากจุดพัก
    except Exception as e:
        log.warning("task recovery failed: %s", e)
    if config.LLM_PROVIDER == "ollama" and config.OLLAMA_WARMUP:  # โหลดโมเดลล่วงหน้า ข้อความแรกไม่ต้องรอ
        def _tune_and_warm():
            try:
                import hwtune
                hwtune.tune()   # ปรับ context/การ์ดจอตามเครื่องก่อนโหลดโมเดล
            except Exception as e:
                log.warning("auto tune failed: %s", e)
            llm_ollama.warmup()
        threading.Thread(target=_tune_and_warm, daemon=True).start()
    try:
        import drivesync
        drivesync.start_loop()   # ซิงก์ความจำ/ทักษะข้ามเครื่อง (เฉพาะเมื่อผู้ใช้ตั้งค่าไว้)
    except Exception as e:
        log.warning("sync start failed: %s", e)
    yield


app = FastAPI(title="Aetium", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)
STATIC = Path(__file__).resolve().parent / "static"
_conv_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)


# ---------------- ความปลอดภัยพื้นฐาน ----------------
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", "testserver"}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    # ชั้นเครือข่าย: เมื่อรันในเครื่อง (Desktop) รับเฉพาะ Host ของเครื่องนี้ กัน DNS rebinding จากเว็บอันตราย
    # และคำขอที่เปลี่ยนข้อมูลต้องมาจากหน้าของ Aetium เอง (Origin ตรงกัน) กันเว็บอื่นยิงคำสั่งเข้ามา (CSRF)
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].lower()
    if config.LOCAL_ONLY and host not in LOCAL_HOSTS:
        return Response("forbidden host", status_code=403)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin") or ""
        if origin and origin != "null":
            from urllib.parse import urlparse
            if urlparse(origin).netloc.lower() != (request.headers.get("host") or "").lower():
                db.audit(None, "blocked_cross_origin", origin[:200], True)
                return Response("cross-origin request blocked", status_code=403)
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Content-Security-Policy",
                            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                            "img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'")
    if config.COOKIE_SECURE:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return resp


def client_ip(request: Request) -> str:
    if config.TRUST_PROXY and request.headers.get("x-forwarded-for"):
        return request.headers["x-forwarded-for"].split(",")[0].strip()
    return request.client.host if request.client else "?"


def _token(request: Request) -> str | None:
    h = request.headers.get("authorization", "")
    return h[7:].strip() if h.lower().startswith("bearer ") else request.cookies.get(auth.COOKIE)


def current_user(request: Request) -> dict:
    u = auth.user_from_token(_token(request))
    if not u:
        raise HTTPException(401, "กรุณาเข้าสู่ระบบ")
    return u


def admin_user(user: dict = Depends(current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "สำหรับผู้ดูแลระบบเท่านั้น")
    return user


def _ai_errors(fn):
    """แปลง error ของ API ให้เป็นข้อความที่ผู้ใช้เข้าใจ (และย้อนประวัติไม่ให้ค้าง)"""
    try:
        return fn()
    except agent.QuotaExceeded as e:
        raise HTTPException(429, str(e))
    except llm_ollama.OllamaError as e:
        log.warning("ollama: %s", e)
        raise HTTPException(502, f"โมเดล AI ในเครื่องเซิร์ฟเวอร์ทำงานไม่ได้: {e}")
    except anthropic.RateLimitError:
        raise HTTPException(429, "ระบบ AI มีผู้ใช้งานมาก กรุณาลองใหม่ในอีกสักครู่")
    except anthropic.AuthenticationError:
        raise HTTPException(500, "API key ไม่ถูกต้อง แจ้งผู้ดูแลระบบให้ตรวจสอบ ANTHROPIC_API_KEY")
    except anthropic.BadRequestError as e:
        log.warning("bad request: %s", e)
        raise HTTPException(400, "คำขอนี้ส่งให้ AI ไม่ได้ (ไฟล์อาจใหญ่เกินหรือบทสนทนายาวเกิน) ลองเริ่มแชตใหม่")
    except anthropic.APIConnectionError:
        raise HTTPException(502, "เซิร์ฟเวอร์เชื่อมต่ออินเทอร์เน็ต/AI ไม่ได้ แจ้งผู้ดูแลระบบ")
    except anthropic.APIError as e:
        log.exception("api error")
        raise HTTPException(502, f"เรียก AI ไม่สำเร็จ ({e.__class__.__name__}) ลองใหม่อีกครั้ง")
    except TypeError as e:
        if "authentication" in str(e).lower():
            raise HTTPException(503, "ผู้ดูแลยังไม่ได้ตั้ง ANTHROPIC_API_KEY บนเซิร์ฟเวอร์")
        raise


# ---------------- หน้าเว็บ ----------------
@app.get("/")
def page_app():
    return FileResponse(STATIC / "app.html")


@app.get("/admin")
def page_admin():
    return FileResponse(STATIC / "admin.html")


@app.get("/static/{name}")
def static_file(name: str):
    p = STATIC / Path(name).name
    if not p.is_file():
        raise HTTPException(404)
    return FileResponse(p)


@app.get("/health")
def health():
    import updater
    import netstate
    return {"ok": True, "provider": config.LLM_PROVIDER, "version": updater.current_version(),
            "online": netstate.online(), "offline_mode": netstate.mode()}



# ---------------- ล็อกอิน ----------------
class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


@app.post("/api/login")
def login(body: LoginIn, request: Request, response: Response):
    key = f"{body.username.lower()}|{client_ip(request)}"
    if auth.too_many_failures(key):
        raise HTTPException(429, "ใส่รหัสผิดหลายครั้ง กรุณารอ 15 นาที")
    u = db.user_by_name(body.username)
    if not u or not u["active"] or not auth.verify_password(body.password, u["pw_hash"]):
        auth.record_failure(key)
        db.audit(u["id"] if u else None, "login_failed", f"{body.username} from {client_ip(request)}", True)
        if u and auth.too_many_failures(key):   # แจ้งเตือนเจ้าของบัญชีเมื่อถูกล็อก
            db.notify(u["id"], "🛡 มีคนพยายามเข้าสู่ระบบ", f"ใส่รหัสผิด 5 ครั้งจาก {client_ip(request)} บัญชีถูกล็อก 15 นาที "
                      "ถ้าไม่ใช่คุณ ให้เปลี่ยนรหัสผ่านที่ ตั้งค่า > โปรไฟล์")
        raise HTTPException(401, "ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง")
    auth.clear_failures(key)
    if auth.needs_rehash(u["pw_hash"]):   # อัปเกรดเป็น hash แบบหนักขึ้นอัตโนมัติ (ผู้ใช้ไม่ต้องทำอะไร)
        db.update_user(u["id"], pw_hash=auth.hash_password(body.password))
    token = auth.new_session(u["id"], request.headers.get("user-agent", ""))
    db.update_user(u["id"], last_login=db.now_iso())
    db.audit(u["id"], "login", client_ip(request))
    response.set_cookie(auth.COOKIE, token, max_age=config.SESSION_DAYS * 86400, httponly=True,
                        samesite="lax", secure=config.COOKIE_SECURE)
    return {"ok": True, "token": token if request.headers.get("x-aetium-desktop") else None}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    auth.end_session(_token(request))
    response.delete_cookie(auth.COOKIE)
    return {"ok": True}


def _me(u: dict) -> dict:
    limit = config.DAILY_TOKEN_LIMIT if u.get("daily_limit") is None else u["daily_limit"]
    return {"id": u["id"], "username": u["username"], "display_name": u["display_name"], "role": u["role"],
            "profile": u.get("profile") or "", "tokens_today": db.tokens_today(u["id"]), "daily_limit": limit,
            "org": config.ORG_NAME,
            "provider": config.LLM_PROVIDER, "model": config.OLLAMA_MODEL if config.IS_FREE else config.MODEL,
            "version": __import__("updater").current_version(),
            "features": {"hybrid": agent._hybrid_ok(Ctx(user=u)),
                         "voice": config.VOICE and importlib.util.find_spec("faster_whisper") is not None,
                         "scheduler": config.SCHEDULER}}


@app.get("/api/me")
def me(user: dict = Depends(current_user)):
    return _me(user)


class ProfileIn(BaseModel):
    display_name: str | None = Field(None, max_length=100)
    profile: str | None = Field(None, max_length=2000)
    old_password: str | None = None
    new_password: str | None = None


@app.post("/api/me")
def update_me(body: ProfileIn, user: dict = Depends(current_user)):
    fields = {}
    if body.display_name is not None:
        fields["display_name"] = " ".join(body.display_name.split()) or user["username"]
    if body.profile is not None:
        fields["profile"] = body.profile
    if body.new_password:
        if not auth.verify_password(body.old_password or "", user["pw_hash"]):
            raise HTTPException(400, "รหัสผ่านเดิมไม่ถูกต้อง")
        if err := auth.check_password_policy(body.new_password):
            raise HTTPException(400, err)
        fields["pw_hash"] = auth.hash_password(body.new_password)
        db.audit(user["id"], "password_changed")
    return _me(db.update_user(user["id"], **fields))


# ---------------- แชต ----------------
class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=50000)
    conversation_id: str | None = None
    file_ids: list[str] = []
    use_claude: bool = False   # โหมดผสม: ผู้ใช้กด "ให้ Claude ช่วย" (ข้อความรอบนี้ส่งออกนอกเครื่อง)
    profile_id: int | None = None   # โปรไฟล์ agent เฉพาะทาง (ไม่ส่ง = ใช้ของแชตนี้เดิม)
    new_id: str | None = Field(None, pattern=r"^[0-9a-f]{32}$")   # แชตใหม่: เบราว์เซอร์ตั้ง id เอง จะได้เปลี่ยนแชตแล้วกลับมาดูได้
    run_tool: dict | None = None    # ปุ่มคุณหมอPC: {"name": "pc_diagnose", "input": {"area": "printer"}} ตรวจทันที


class ClientResult(BaseModel):
    output: str
    is_error: bool = False


class ApproveIn(BaseModel):
    conversation_id: str
    decisions: dict[str, bool] = {}
    client_results: dict[str, ClientResult] = {}   # ผลที่ Aetium Desktop รันบน PC


POSITIVE = re.compile(r"ใช้ได้|ถูกต้อง|ดีมาก|เยี่ยม|ขอบคุณ|ตามนี้|โอเค|ok\b|perfect|great|thanks", re.I)


def _after_run(user: dict, conv_id: str, title: str, history: list, checkpoint: int, result: dict) -> None:
    """หลังตอบเสร็จ: บันทึกเหตุการณ์ (ความจำแบบ episode) และสรุปแชตยาวเบื้องหลัง"""
    try:
        used, files = [], []
        for m in history[checkpoint:]:
            if m["role"] == "assistant" and isinstance(m["content"], list):
                used += [b["name"] for b in m["content"] if b.get("type") == "tool_use"]
            elif m["role"] == "user" and isinstance(m["content"], list):
                for b in m["content"]:
                    if b.get("type") == "tool_result" and isinstance(b.get("content"), str):
                        files += re.findall(r'"filename":\s*"([^"]+)"', b["content"])
        if result.get("reply") and used:
            memory.add_episode(user["id"], title, used, files)
        context.compact_later(user, conv_id)
    except Exception as e:  # งานเสริม ล้มได้โดยไม่กระทบคำตอบ
        log.warning("after_run failed: %s", e)


# แชตที่กำลังทำงาน / รอผู้ใช้อนุมัติหรือรอ PC รันเครื่องมือ (ผู้ใช้เปลี่ยนไปแชตอื่นแล้วกลับมาดูได้)
_running: dict[str, float] = {}
_inbox: dict[str, list] = defaultdict(list)   # ข้อความที่ผู้ใช้พิมพ์เพิ่มระหว่างที่แชตนั้นกำลังทำงาน
_inbox_lock = threading.Lock()
_waiting: dict[str, dict] = {}


def save_started(conv_id: str, user: dict, title: str, history: list) -> None:
    """บันทึกข้อความผู้ใช้ทันทีที่เริ่มงาน: เปลี่ยนแชต/ปิดหน้าต่างระหว่างรอ คำสั่งไม่หาย"""
    db.save_conversation(conv_id, user["id"], title, history)


def _run(conv_id: str, user: dict, title: str, history: list, fn, provider: str = "") -> dict:
    checkpoint = len(history)
    steps: list = []
    _running[conv_id] = time.time()
    _waiting.pop(conv_id, None)
    try:
        out = _run_inner(conv_id, user, title, history, fn, provider, checkpoint, steps)
    finally:
        with _inbox_lock:
            _running.pop(conv_id, None)
            _inbox.pop(conv_id, None)   # ที่ยังไม่ได้รวม: หน้าเว็บส่งใหม่เองตามรายการ absorbed
    if out.get("pending"):
        _waiting[conv_id] = out
    return out


def _run_inner(conv_id, user, title, history, fn, provider, checkpoint, steps) -> dict:
    ctx = Ctx(user=user, conversation_id=conv_id, provider=provider)

    def take():
        with _inbox_lock:
            return _inbox.pop(conv_id, [])
    ctx.inbox = take
    try:
        import api2
        ctx.profile = api2.profile_for_conv(user["id"], conv_id)
    except Exception as e:
        log.info("profile lookup failed: %s", e)
    try:
        result = _ai_errors(lambda: fn(history, ctx, lambda n, i, r, e: steps.append({"tool": n, "error": e})))
    except HTTPException:
        del history[checkpoint:]
        if history or db.get_conversation(conv_id, user["id"]):
            db.save_conversation(conv_id, user["id"], title, history)   # เอาข้อความที่บันทึกไว้ก่อนออก (ทำไม่สำเร็จ)
        raise
    db.save_conversation(conv_id, user["id"], title, history)
    _after_run(user, conv_id, title, history, checkpoint, result)
    meta = db.conv_meta(conv_id, user["id"])
    return {"conversation_id": conv_id, "title": title, **result, "steps": steps, "plan": meta.get("plan") or [],
            "absorbed": ctx.absorbed}


_chat_hits: dict[int, list[float]] = defaultdict(list)


def _rate_limit(uid: int) -> None:
    """กันสคริปต์/ผู้ไม่หวังดียิงข้อความถี่ๆ จนเปลืองโควตาหรือเครื่องค้าง"""
    if not config.CHAT_PER_MINUTE:
        return
    now = time.time()
    hits = [t for t in _chat_hits[uid] if now - t < 60]
    if len(hits) >= config.CHAT_PER_MINUTE:
        raise HTTPException(429, "ส่งข้อความถี่เกินไป รอสักครู่แล้วลองใหม่")
    hits.append(now)
    _chat_hits[uid] = hits


@app.post("/api/chat")
def api_chat(body: ChatIn, user: dict = Depends(current_user)):
    _rate_limit(user["id"])
    conv = db.get_conversation(body.conversation_id, user["id"]) if body.conversation_id else None
    conv_id = conv["id"] if conv else (body.new_id if body.new_id and not db.conversation_exists(body.new_id) else uuid.uuid4().hex)
    title = conv["title"] if conv else (body.message.strip().splitlines()[0][:60] or "แชตใหม่")
    files = []
    for fid in body.file_ids[:10]:
        f = db.get_file(fid, user["id"])
        if not f:
            raise HTTPException(404, "ไม่พบไฟล์แนบ")
        if f.get("status") == "quarantined":
            raise HTTPException(423, f"ไฟล์ {f['name']} ถูกกักกันเพราะน่าสงสัย จึงยังแนบไม่ได้")
        files.append(f)
    provider = ""
    if body.use_claude:
        if not agent._hybrid_ok(Ctx(user=user)):
            raise HTTPException(400, "ยังไม่ได้เปิดโหมดผสม (ตั้ง HYBRID=true และ ANTHROPIC_API_KEY ใน .env)")
        provider = "claude"
    with _conv_locks[conv_id]:
        history = (db.get_conversation(conv_id, user["id"]) or {"history": []})["history"]
        if body.profile_id is not None:
            db.set_conv_meta(conv_id, user["id"], profile_id=int(body.profile_id))
        if len(history) >= config.MAX_HISTORY_MESSAGES and not config.CONTEXT_BUDGET:
            raise HTTPException(400, "บทสนทนานี้ยาวมากแล้ว กรุณาเริ่มแชตใหม่ (Aetium ยังจำสิ่งที่เรียนรู้ไว้)")
        if conv and POSITIVE.search(body.message):  # ผู้ใช้บอกว่าใช้ได้: ทักษะร่างที่ใช้ในแชตนี้กลายเป็นใช้งาน
            used = db.conv_meta(conv_id, user["id"]).get("skills_used") or []
            if used:
                db.skill_result(user["id"], used, True)
        content = agent.user_content(body.message, files)
        first = None
        if body.run_tool:
            try:
                first = agent.direct_call(str(body.run_tool.get("name", "")), body.run_tool.get("input") or {})
            except ValueError as e:
                raise HTTPException(400, str(e))
        else:   # สั่งถอดเสียงไฟล์ที่แนบ: ให้ตัวถอดเสียงทำเลย ไม่ให้โมเดลแชตตอบแทน
            first = agent.audio_call(body.message, files, history)

        def go(h, ctx, on_tool):
            agent.add_user_message(h, content)
            save_started(conv_id, user, title, h)
            return agent.chat(h, ctx, on_tool, first_call=first)
        return _run(conv_id, user, title, history, go, provider)


class FollowIn(BaseModel):
    id: str = Field(..., pattern=r"^[0-9a-zA-Z_-]{1,40}$")
    message: str = Field(..., min_length=1, max_length=8000)


@app.post("/api/chat/{cid}/followup")
def api_followup(cid: str, body: FollowIn, user: dict = Depends(current_user)):
    """พิมพ์เพิ่มระหว่างที่ AI กำลังคิด: ถ้าแชตนั้นยังทำงานอยู่ ฝากข้อความไว้ให้รวมในรอบถัดไป ไม่งั้นให้หน้าเว็บส่งเป็นข้อความปกติ"""
    if not db.get_conversation(cid, user["id"]):
        raise HTTPException(404, "ไม่พบบทสนทนา")
    with _inbox_lock:
        if cid not in _running:
            return {"accepted": False}
        _inbox[cid].append((body.id, body.message.strip()))
    return {"accepted": True}


@app.post("/api/approve")
def api_approve(body: ApproveIn, user: dict = Depends(current_user)):
    conv = db.get_conversation(body.conversation_id, user["id"])
    if not conv:
        raise HTTPException(404, "ไม่พบบทสนทนา")
    results = {k: v.model_dump() for k, v in body.client_results.items()}
    with _conv_locks[conv["id"]]:
        history = db.get_conversation(conv["id"], user["id"])["history"]
        return _run(conv["id"], user, conv["title"], history,
                    lambda h, ctx, t: agent.resume(h, ctx, body.decisions, results, t))


@app.get("/api/conversations")
def conversations(user: dict = Depends(current_user)):
    return [{**c, "running": c["id"] in _running, "waiting": c["id"] in _waiting} for c in db.list_conversations(user["id"])]


@app.get("/api/conversations/{cid}")
def conversation(cid: str, user: dict = Depends(current_user)):
    c = db.get_conversation(cid, user["id"])
    if not c:
        raise HTTPException(404, "ไม่พบบทสนทนา")
    meta = db.conv_meta(cid, user["id"])
    return {"id": c["id"], "title": c["title"], "messages": agent.display_messages(c["history"]),
            "plan": meta.get("plan") or [], "feedback": db.feedback_for_conv(user["id"], cid),
            "summarized": bool(meta.get("summary")), "running": cid in _running,
            "pending": _waiting.get(cid) if cid not in _running and agent._pending_tool_uses(c["history"]) else None}


class FeedbackIn(BaseModel):
    index: int = Field(ge=0)              # ลำดับข้อความในหน้าจอ (จาก messages)
    rating: int = Field(ge=-1, le=1)      # 1 = 👍, -1 = 👎
    note: str = Field("", max_length=1000)
    add_eval: bool = False                # เก็บเป็นข้อทดสอบ (evals/user_cases.jsonl)


@app.post("/api/conversations/{cid}/feedback")
def feedback(cid: str, body: FeedbackIn, user: dict = Depends(current_user)):
    """👍/👎 ต่อคำตอบ: 👍 = ทักษะที่ใช้ในแชตนี้สำเร็จ, 👎 = ล้มเหลว + บทเรียนให้การเรียนรู้เองครั้งถัดไป"""
    c = db.get_conversation(cid, user["id"])
    if not c:
        raise HTTPException(404, "ไม่พบบทสนทนา")
    msgs = agent.display_messages(c["history"])
    if body.index >= len(msgs) or msgs[body.index]["role"] != "assistant":
        raise HTTPException(400, "เลือกได้เฉพาะคำตอบของ Aetium")
    question = next((m["text"] for m in reversed(msgs[:body.index]) if m["role"] == "user"), "")
    ans = msgs[body.index]
    fid = db.add_feedback(user["id"], cid, body.index, body.rating, body.note, question, ans["text"], ans.get("tools", []))
    used = db.conv_meta(cid, user["id"]).get("skills_used") or []
    changed = db.skill_result(user["id"], used, body.rating > 0) if used and body.rating else []
    if body.add_eval and question:
        import json as _json
        path = Path(config.DATA_DIR) / "evals" / "user_cases.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        case = {"id": f"user-{fid}", "prompt": question, "expect_tools": sorted(set(ans.get("tools", []))),
                "good": body.rating > 0, "note": body.note, "reference": ans["text"][:2000] if body.rating > 0 else ""}
        with path.open("a", encoding="utf-8") as fh:
            fh.write(_json.dumps(case, ensure_ascii=False) + "\n")
    return {"ok": True, "id": fid, "skills_changed": changed}


# ---------------- บันทึกการทำงาน (traces) ----------------
@app.get("/api/traces")
def traces(conversation_id: str | None = None, user: dict = Depends(current_user)):
    return db.traces(user["id"], conversation_id)


@app.get("/api/traces/stats")
def trace_stats(days: int = 30, user: dict = Depends(current_user)):
    return {"tools": db.tool_stats(user["id"], days), "claude_tokens_today": agent.claude_tokens_today(user["id"])}


class RenameIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)


@app.post("/api/conversations/{cid}/rename")
def rename(cid: str, body: RenameIn, user: dict = Depends(current_user)):
    db.rename_conversation(cid, user["id"], body.title)
    return {"ok": True}


@app.delete("/api/conversations/{cid}")
def delete_conversation(cid: str, user: dict = Depends(current_user)):
    return {"ok": db.delete_conversation(cid, user["id"])}


# ---------------- ไฟล์ ----------------
@app.post("/api/files")
async def upload(f: UploadFile, user: dict = Depends(current_user)):
    import meeting
    # อัปโหลดทั้งโฟลเดอร์: เก็บโฟลเดอร์ย่อยไว้ในชื่อ (ไม่เกิน 3 ชั้น) ไฟล์จริงเก็บตาม id จึงไม่มีปัญหา path
    parts = [x for x in (f.filename or "file").replace("\\", "/").split("/") if x not in ("", ".", "..")]
    name = "/".join(parts[-3:])[-200:] or "file"
    media = name.lower().endswith(meeting.AUDIO_EXT)
    mb = config.MAX_MEDIA_MB if media else config.MAX_UPLOAD_MB
    limit = mb * 1024 * 1024
    mime = f.content_type if f.content_type not in (None, "application/octet-stream") else \
        (mimetypes.guess_type(name)[0] or "application/octet-stream")
    fid = uuid.uuid4().hex
    size = 0
    with open(db.file_path(fid), "wb") as out_f:   # เขียนทีละ 1 MB ไม่โหลดวิดีโอทั้งไฟล์เข้าหน่วยความจำ
        while chunk := await f.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                out_f.close()
                db.file_path(fid).unlink(missing_ok=True)
                raise HTTPException(413, f"ไฟล์ใหญ่เกิน {mb} MB" + ("" if media else " (ไฟล์เสียง/วิดีโอได้ถึง "
                                                                         f"{config.MAX_MEDIA_MB} MB)"))
            out_f.write(chunk)
    # สแกนกันโทรจัน: ไฟล์น่าสงสัยถูกกักกัน (ไม่ลบ) ผู้ใช้เลือกเองว่าจะปล่อยใช้งานหรือลบ
    scan = security.scan_file(db.file_path(fid), name)
    status = "clean" if scan["verdict"] == "clean" else "quarantined"
    note = "; ".join(scan["reasons"] or scan["engines"])[:1000]
    db.audit(user["id"], "upload", f"{name} ({size} bytes) scan={scan['verdict']}")
    out = db.add_file(fid, user["id"], name, mime, size, "upload", status, note)
    out["scan"] = scan
    if status == "clean" and not media:  # ทำดัชนีค้นหาเอกสาร (search_my_files) เบื้องหลัง
        import tools as _tools
        threading.Thread(target=_tools.index_file, args=(user["id"], out), daemon=True).start()
    return out


@app.get("/api/files")
def files(user: dict = Depends(current_user)):
    return db.list_files(user["id"])


@app.get("/api/files/{fid}")
def download(fid: str, user: dict = Depends(current_user)):
    f = db.get_file(fid, user["id"])
    if not f or not db.file_path(fid).is_file():
        raise HTTPException(404, "ไม่พบไฟล์")
    if f.get("status") == "quarantined":
        raise HTTPException(423, "ไฟล์นี้ถูกกักกันเพราะน่าสงสัย กดปล่อยใช้งานก่อนถ้าคุณมั่นใจว่าปลอดภัย")
    return FileResponse(db.file_path(fid), filename=f["name"], media_type=f["mime"])


@app.post("/api/files/{fid}/release")
def release_file(fid: str, user: dict = Depends(current_user)):
    """ผู้ใช้ยืนยันเองว่าไฟล์ที่ถูกกักกันปลอดภัย (เช่น ตั้งใจใช้โปรแกรมนี้)"""
    f = db.get_file(fid, user["id"])
    if not f:
        raise HTTPException(404, "ไม่พบไฟล์")
    db.set_file_status(fid, user["id"], "released")
    db.audit(user["id"], "release_file", f["name"])
    import tools as _tools
    threading.Thread(target=_tools.index_file, args=(user["id"], f), daemon=True).start()
    return {"ok": True}


@app.post("/api/files/{fid}/rescan")
def rescan_file(fid: str, user: dict = Depends(current_user)):
    f = db.get_file(fid, user["id"])
    if not f or not db.file_path(fid).is_file():
        raise HTTPException(404, "ไม่พบไฟล์")
    scan = security.scan_file(db.file_path(fid), f["name"])
    status = "clean" if scan["verdict"] == "clean" else "quarantined"
    db.set_file_status(fid, user["id"], status, "; ".join(scan["reasons"] or scan["engines"])[:1000])
    return {"status": status, "scan": scan}


@app.delete("/api/files/{fid}")
def delete_file(fid: str, user: dict = Depends(current_user)):
    ok = db.delete_file(fid, user["id"])
    if ok:
        db.file_path(fid).unlink(missing_ok=True)
    return {"ok": ok}


# ---------------- ความจำ ----------------
# ---------------- เรียนรู้ด้วยตนเอง / ทักษะ ----------------
class LearnIn(BaseModel):
    auto: bool = False


@app.post("/api/learn")
def api_learn(body: LearnIn | None = None, user: dict = Depends(current_user)):
    """auto=true: หน้าเว็บเรียกตอนเปิดโปรแกรม (ทำตามรอบ LEARN_EVERY_HOURS) / false: ผู้ใช้กด "เรียนรู้ตอนนี้" """
    import learning
    r = learning.learn(db.user_by_id(user["id"]), force=not (body and body.auto))
    if r.get("error") and not (body and body.auto):
        raise HTTPException(502, "เรียนรู้ไม่สำเร็จ: " + r["error"])
    return r


@app.get("/api/skills")
def skills(user: dict = Depends(current_user)):
    return db.list_skills(user["id"])


@app.delete("/api/skills/{sid}")
def delete_skill(sid: int, user: dict = Depends(current_user)):
    if not db.delete_skill(user["id"], sid):
        raise HTTPException(404, "ไม่พบทักษะ")
    return {"ok": True}


class SkillStatusIn(BaseModel):
    status: str = Field(pattern="^(draft|active|retired)$")


@app.post("/api/skills/{sid}/status")
def skill_status(sid: int, body: SkillStatusIn, user: dict = Depends(current_user)):
    """เปิดใช้ทักษะร่าง / เลิกใช้ / กลับเป็นร่าง"""
    if not db.skill_by_id(user["id"], sid):
        raise HTTPException(404, "ไม่พบทักษะ")
    db.set_skill(user["id"], sid, status=body.status, **({"fail": 0} if body.status == "active" else {}))
    return db.skill_by_id(user["id"], sid)


def _skill_md(k: dict) -> str:
    md = (f"---\nname: {k['name']}\ndescription: {k['when_to_use']}\nversion: {k.get('version', 1)}\n---\n\n"
          f"{k['steps'].strip()}\n")
    if k.get("script"):
        md += f"\n## script\n\n```powershell\n{k['script'].strip()}\n```\n"
    return md


@app.get("/api/skills/{sid}/export")
def export_skill(sid: int, user: dict = Depends(current_user)):
    """ส่งออกเป็น SKILL.md (รูปแบบ Agent Skills ใช้กับเครื่องมือ AI อื่นได้)"""
    k = db.skill_by_id(user["id"], sid)
    if not k:
        raise HTTPException(404, "ไม่พบทักษะ")
    safe = re.sub(r"[^\w-]+", "-", k["name"]).strip("-") or "skill"
    return Response(_skill_md(k), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(safe)}.md"})


class SkillImportIn(BaseModel):
    text: str = Field(min_length=10, max_length=20000)


def parse_skill_md(text: str) -> dict:
    m = re.match(r"\s*---\s*\n(.*?)\n---\s*\n(.*)", text, re.S)
    if not m:
        raise ValueError("ไม่ใช่ SKILL.md (ต้องขึ้นต้นด้วย --- name: ... description: ... ---)")
    head = dict(re.findall(r"^(\w+):\s*(.+?)\s*$", m[1], re.M))
    body = m[2].strip()
    script = ""
    sm = re.search(r"\n## script\s*\n+```(?:powershell|ps1)?\n(.*?)```", "\n" + body, re.S)
    if sm:
        script = sm[1].strip()
        body = body.replace(sm[0].strip(), "").strip()
    if not head.get("name") or not body:
        raise ValueError("SKILL.md ต้องมี name และเนื้อหาขั้นตอน")
    return {"name": head["name"].strip("\"'"), "when": head.get("description", "").strip("\"'"), "steps": body,
            "script": script}


@app.post("/api/skills/import")
def import_skill(body: SkillImportIn, user: dict = Depends(current_user)):
    """นำเข้า SKILL.md: ตรวจคำสั่งแฝงก่อน และเริ่มเป็น "ร่าง" เสมอ (ผู้ใช้เปิดใช้เองหลังอ่านแล้ว)"""
    try:
        k = parse_skill_md(body.text)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if signs := security.injection_signs(body.text):
        raise HTTPException(400, "ไม่นำเข้า: พบข้อความที่อาจเป็นคำสั่งแฝง " + ", ".join(signs))
    if k["script"] and __import__("pc_tools").DANGEROUS.search(k["script"]):
        k["warning"] = "สคริปต์มีคำสั่งที่อาจอันตราย ตอนรันเครื่องจะถามยืนยันทุกครั้ง"
    saved = db.save_skill(user["id"], k["name"], k["when"], k["steps"], "import", "draft", k["script"])
    db.set_skill(user["id"], saved["id"], status="draft")
    db.audit(user["id"], "skill_import", k["name"])
    return {**db.skill_by_id(user["id"], saved["id"]), **({"warning": k["warning"]} if k.get("warning") else {})}


class PhotoIn(BaseModel):
    file_id: str = Field(min_length=8, max_length=64)
    preset: str | None = None
    steps: list = Field(default_factory=list, max_length=12)


@app.post("/api/photocraft")
def photocraft_edit(body: PhotoIn, user: dict = Depends(current_user)):
    """หน้า Aetium_da vinci (เดิม Photocraft): แต่งภาพทันทีโดยไม่ต้องผ่าน AI (กดปุ่มแล้วได้ผลเลย)"""
    from tools import run_tool
    out, err = run_tool("photo_edit", body.model_dump(exclude_none=True), Ctx(user=user))
    if err:
        raise HTTPException(400, out)
    return json.loads(out)


class GenIn(BaseModel):
    prompt: str = Field(min_length=2, max_length=1500)
    shape: str = "square"


@app.post("/api/photocraft/generate")
def photocraft_generate(body: GenIn, user: dict = Depends(current_user)):
    from tools import run_tool
    out, err = run_tool("generate_image", body.model_dump(), Ctx(user=user))
    if err:
        raise HTTPException(400, out)
    return json.loads(out)


@app.get("/api/shield")
def shield_status(user: dict = Depends(current_user)):
    import shield
    return shield.summary(user)


GAME_SLUGS = {"poe2"}


@app.get("/api/games/icon/{slug}")
def game_icon(slug: str, user: dict = Depends(current_user)):
    """ไอคอนเกมที่ผู้ใช้ตั้งเอง (เก็บในเครื่องผู้ใช้เท่านั้น ไม่รวมในโปรแกรมที่เผยแพร่)"""
    p = config.DATA_DIR / "games" / f"{slug}.png"
    if slug not in GAME_SLUGS or not p.is_file():
        raise HTTPException(404)
    return FileResponse(p, media_type="image/png", headers={"Cache-Control": "no-cache"})


@app.post("/api/games/icon/{slug}")
async def set_game_icon(slug: str, f: UploadFile, user: dict = Depends(current_user)):
    if slug not in GAME_SLUGS:
        raise HTTPException(404)
    data = await f.read()
    if len(data) > 5_000_000:
        raise HTTPException(400, "ไฟล์ใหญ่เกิน 5 MB")
    import io
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(data)).convert("RGBA")
    except Exception:
        raise HTTPException(400, "ไม่ใช่ไฟล์รูปภาพ")
    im.thumbnail((512, 512))
    d = config.DATA_DIR / "games"
    d.mkdir(parents=True, exist_ok=True)
    im.save(d / f"{slug}.png")
    return {"ok": True}


@app.delete("/api/games/icon/{slug}")
def reset_game_icon(slug: str, user: dict = Depends(current_user)):
    """กลับไปใช้ตราเดิมของ Aetium (ลบเฉพาะไอคอนที่ผู้ใช้ตั้งเอง)"""
    if slug not in GAME_SLUGS:
        raise HTTPException(404)
    (config.DATA_DIR / "games" / f"{slug}.png").unlink(missing_ok=True)
    return {"ok": True}


class PoeIn(BaseModel):
    build: str = ""
    code: str = ""
    league: str = ""


@app.get("/api/poe2/status")
def poe2_status(user: dict = Depends(current_user)):
    import poe2
    return poe2.status()


@app.get("/api/poe2/meta")
def poe2_meta_api(league: str = "", user: dict = Depends(current_user)):
    import poe2
    try:
        return poe2.ninja_meta(league)
    except Exception as e:
        raise HTTPException(502, str(e))


@app.post("/api/poe2/plan")
def poe2_plan_api(body: PoeIn, user: dict = Depends(current_user)):
    import poe2
    try:
        return poe2.plan(name=body.build, code=body.code, league=body.league)
    except (FileNotFoundError, ValueError) as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(400, f"อ่าน build ไม่สำเร็จ: {e}")


def _bundled() -> dict[str, dict]:
    """ชุดทักษะที่มากับโปรแกรม (โฟลเดอร์ skills/) เขียนและตรวจโดยผู้พัฒนา"""
    out = {}
    for f in sorted((config.BASE_DIR / "skills").glob("*.md")):
        try:
            text = f.read_text(encoding="utf-8")
            k = parse_skill_md(text)
            k["pack"] = (re.search(r"^pack:\s*(.+)$", text, re.M) or [None, "อื่นๆ"])[1].strip()
            out[f.stem] = k
        except (OSError, ValueError):
            continue
    return out


@app.get("/api/skills/bundled")
def bundled_skills(user: dict = Depends(current_user)):
    have = {k["name"] for k in db.list_skills(user["id"])}
    return [{"slug": slug, "name": k["name"], "when": k["when"], "pack": k["pack"], "installed": k["name"] in have}
            for slug, k in _bundled().items()]


@app.post("/api/skills/bundled/{slug}")
def install_bundled(slug: str, user: dict = Depends(current_user)):
    k = _bundled().get(slug)
    if not k:
        raise HTTPException(404, "ไม่พบทักษะนี้")
    saved = db.save_skill(user["id"], k["name"], k["when"], k["steps"], "bundled", "active", k["script"])
    db.set_skill(user["id"], saved["id"], status="active")
    db.audit(user["id"], "skill_bundled", k["name"])
    return db.skill_by_id(user["id"], saved["id"])


# ---------------- งานตามเวลา + การแจ้งเตือน ----------------
def _sched_view(x: dict) -> dict:
    from datetime import datetime
    return {**x, "next_run_text": datetime.fromtimestamp(x["next_run"], db.TZ).strftime("%Y-%m-%d %H:%M")
            if x.get("next_run") else ""}


@app.get("/api/schedules")
def schedules(user: dict = Depends(current_user)):
    return [_sched_view(x) for x in db.list_schedules(user["id"])]


class ScheduleIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    prompt: str = Field(min_length=1, max_length=4000)
    when: str = Field(min_length=3, max_length=60)


@app.post("/api/schedules")
def add_schedule(body: ScheduleIn, user: dict = Depends(current_user)):
    import scheduler
    try:
        nxt = scheduler.next_run(body.when)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _sched_view(db.add_schedule(user["id"], body.title, body.prompt, " ".join(body.when.lower().split()), nxt))


class ScheduleEditIn(BaseModel):
    enabled: bool


@app.post("/api/schedules/{sid}")
def edit_schedule(sid: int, body: ScheduleEditIn, user: dict = Depends(current_user)):
    import scheduler
    sch = next((x for x in db.list_schedules(user["id"]) if x["id"] == sid), None)
    if not sch:
        raise HTTPException(404, "ไม่พบงานตามเวลา")
    fields: dict = {"enabled": int(body.enabled)}
    if body.enabled:
        try:
            fields["next_run"] = scheduler.next_run(sch["spec"])
        except ValueError as e:
            raise HTTPException(400, str(e))
    db.update_schedule(sid, **fields)
    return {"ok": True}


@app.post("/api/schedules/{sid}/run")
def run_schedule_now(sid: int, user: dict = Depends(current_user)):
    import scheduler
    sch = next((x for x in db.list_schedules(user["id"]) if x["id"] == sid), None)
    if not sch:
        raise HTTPException(404, "ไม่พบงานตามเวลา")
    return _ai_errors(lambda: scheduler.run_one({**sch, "spec": sch["spec"]}))


@app.delete("/api/schedules/{sid}")
def delete_schedule(sid: int, user: dict = Depends(current_user)):
    return {"ok": db.delete_schedule(user["id"], sid)}


@app.get("/api/notifications")
def notifications(user: dict = Depends(current_user)):
    return db.notifications(user["id"])


class ReadIn(BaseModel):
    ids: list[int] = []


@app.post("/api/notifications/read")
def read_notifications(body: ReadIn, user: dict = Depends(current_user)):
    db.mark_notifications_read(user["id"], body.ids[:200])
    return {"ok": True}


# ---------------- พูดสั่งงาน ----------------
_whisper = None
_whisper_lock = threading.Lock()


def _transcribe(path: str) -> str:
    global _whisper
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise HTTPException(501, "ยังไม่ได้ติดตั้งระบบฟังเสียง: pip install -r requirements-voice.txt")
    with _whisper_lock:
        if _whisper is None:
            _whisper = WhisperModel(config.WHISPER_MODEL, device="auto", compute_type="int8")
        import meeting
        segs, _ = _whisper.transcribe(meeting.decode(path), language="th", vad_filter=True)
        return " ".join(s.text.strip() for s in segs).strip()


@app.post("/api/voice")
async def voice(f: UploadFile, user: dict = Depends(current_user)):
    """แปลงเสียงเป็นข้อความบนเครื่องนี้ (faster-whisper ไม่ส่งเสียงออกนอกเครื่อง)"""
    if not config.VOICE:
        raise HTTPException(403, "ผู้ดูแลปิดการพูดสั่งงาน (VOICE=false)")
    data = await f.read(25 * 1024 * 1024 + 1)
    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(413, "ไฟล์เสียงยาวเกินไป")
    suffix = Path(f.filename or "a.webm").suffix or ".webm"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(data)
    try:
        text = _transcribe(tmp.name)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    return {"text": text}


@app.get("/api/memories")
def memories(user: dict = Depends(current_user)):
    return db.memories(user["id"])


class MemoryIn(BaseModel):
    fact: str = Field(min_length=1, max_length=500)
    category: str = "อื่นๆ"


@app.post("/api/memories")
def add_memory(body: MemoryIn, user: dict = Depends(current_user)):
    return {"ok": True, "id": db.add_memory(user["id"], body.category, body.fact)}


@app.delete("/api/memories/{mid}")
def delete_memory(mid: int, user: dict = Depends(current_user)):
    return {"ok": db.delete_memory(user["id"], mid)}


# ---------------- ผู้ดูแลระบบ ----------------
class NewUserIn(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9._@-]+$")
    display_name: str = ""
    password: str
    role: str = Field("user", pattern="^(user|admin)$")


class EditUserIn(BaseModel):
    display_name: str | None = Field(None, max_length=100)
    password: str | None = None
    role: str | None = Field(None, pattern="^(user|admin)$")
    active: bool | None = None
    daily_limit: int | None = Field(None, ge=-1)   # -1 = ใช้ค่ากลาง


@app.get("/api/admin/users")
def admin_users(_: dict = Depends(admin_user)):
    return db.list_users()


@app.post("/api/admin/users")
def admin_create_user(body: NewUserIn, admin: dict = Depends(admin_user)):
    if db.user_by_name(body.username):
        raise HTTPException(400, "มีชื่อผู้ใช้นี้แล้ว")
    if err := auth.check_password_policy(body.password):
        raise HTTPException(400, err)
    u = db.create_user(body.username, body.display_name, auth.hash_password(body.password), body.role)
    db.audit(admin["id"], "user_created", f"{u['username']} ({body.role})")
    return {"ok": True, "id": u["id"]}


@app.post("/api/admin/users/{uid}")
def admin_edit_user(uid: int, body: EditUserIn, admin: dict = Depends(admin_user)):
    u = db.user_by_id(uid)
    if not u:
        raise HTTPException(404, "ไม่พบผู้ใช้")
    fields = {}
    if body.display_name is not None:
        fields["display_name"] = " ".join(body.display_name.split()) or u["username"]
    if body.role is not None:
        if uid == admin["id"] and body.role != "admin":
            raise HTTPException(400, "ลดสิทธิ์ตัวเองไม่ได้")
        fields["role"] = body.role
    if body.active is not None:
        if uid == admin["id"] and not body.active:
            raise HTTPException(400, "ปิดบัญชีตัวเองไม่ได้")
        fields["active"] = int(body.active)
        if not body.active:
            db.delete_user_tokens(uid)
    if body.daily_limit is not None:
        fields["daily_limit"] = None if body.daily_limit < 0 else body.daily_limit
    if body.password:
        if err := auth.check_password_policy(body.password):
            raise HTTPException(400, err)
        fields["pw_hash"] = auth.hash_password(body.password)
        db.delete_user_tokens(uid)
    db.update_user(uid, **fields)
    db.audit(admin["id"], "user_updated", f"{u['username']}: {', '.join(k for k in fields if k != 'pw_hash')}"
             + (" +password" if body.password else ""))
    return {"ok": True}


@app.get("/api/admin/usage")
def admin_usage(days: int = 30, _: dict = Depends(admin_user)):
    return db.usage_report(min(max(days, 1), 365))


@app.get("/api/admin/audit")
def admin_audit(_: dict = Depends(admin_user)):
    return db.audit_list()


class SyncSetupIn(BaseModel):
    passphrase: str
    mode: str = "gdrive"
    folder: str = ""
    escrow: bool = False


@app.get("/api/sync")
def sync_status(user: dict = Depends(current_user)):
    import drivesync
    return drivesync.status(user)


@app.post("/api/sync/google")
def sync_google_connect(user: dict = Depends(current_user)):
    """เปิดหน้าเข้าสู่ระบบ Google ในเบราว์เซอร์ (ผู้ใช้ล็อกอินเอง) สิทธิ์เฉพาะไฟล์ที่ Aetium สร้าง"""
    import gdrive
    try:
        url = gdrive.start_auth(user["id"])
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    opened = False
    if os.getenv("AETIUM_DESKTOP"):   # Google ไม่ให้ล็อกอินในหน้าต่างฝัง ต้องเปิดเบราว์เซอร์จริงของเครื่อง
        try:
            import webbrowser
            opened = webbrowser.open(url)
        except Exception:
            pass
    db.audit(user["id"], "gdrive_connect", "")
    return {"url": url, "opened": opened}


@app.post("/api/sync/google/disconnect")
def sync_google_disconnect(user: dict = Depends(current_user)):
    import drivesync
    import gdrive
    if (drivesync._cfg().get("users", {}).get(str(user["id"])) or {}).get("mode") == "gdrive":
        drivesync.disable(user)
    gdrive.disconnect(user["id"])
    db.audit(user["id"], "gdrive_disconnect", "")
    return {"ok": True}


@app.post("/api/sync/setup")
def sync_setup(body: SyncSetupIn, user: dict = Depends(current_user)):
    import drivesync
    try:
        r = drivesync.setup(user, body.passphrase, body.mode, body.folder, body.escrow)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except httpx.HTTPError as e:
        raise HTTPException(502, f"ติดต่อ Google Drive ไม่ได้: {e}") from e
    db.audit(user["id"], "sync_setup", body.mode)   # ไม่บันทึกรหัสซิงก์
    return r


@app.post("/api/sync/now")
def sync_now(user: dict = Depends(current_user)):
    import drivesync
    try:
        return drivesync.sync(user, force=True)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        raise HTTPException(502, f"ซิงก์ไม่สำเร็จ: {e}") from e


@app.post("/api/sync/off")
def sync_off(user: dict = Depends(current_user)):
    import drivesync
    drivesync.disable(user)
    db.audit(user["id"], "sync_off", "")
    return {"ok": True}


class RecoverIn(BaseModel):
    recovery_key: str = ""
    new_passphrase: str
    mode: str = "gdrive"
    folder: str = ""


class PassIn(BaseModel):
    passphrase: str


@app.post("/api/sync/recover")
def sync_recover(body: RecoverIn, user: dict = Depends(current_user)):
    """ลืมรหัสซิงก์: ใช้กุญแจกู้คืนตั้งรหัสใหม่ (ไม่บันทึกกุญแจ/รหัสใน log)"""
    import drivesync
    try:
        r = drivesync.recover(user, body.recovery_key, body.new_passphrase, body.mode, body.folder)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        raise HTTPException(502, f"กู้คืนรหัสไม่สำเร็จ: {e}") from e
    db.audit(user["id"], "sync_recover", body.mode)
    return r


@app.post("/api/sync/recovery-key")
def sync_new_recovery(body: PassIn, user: dict = Depends(current_user)):
    import drivesync
    try:
        code = drivesync.make_recovery(user, body.passphrase)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    db.audit(user["id"], "sync_recovery_key", "")
    return {"recovery_key": code}


class EscrowIn(BaseModel):
    passphrase: str
    on: bool


@app.post("/api/sync/escrow")
def sync_escrow(body: EscrowIn, user: dict = Depends(current_user)):
    """เปิด/ปิดการเก็บสำรองกุญแจกู้คืนไว้ใน Drive (ไม่บันทึกกุญแจ/รหัสใน log)"""
    import drivesync
    try:
        r = drivesync.set_escrow(user, body.passphrase, body.on)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        raise HTTPException(502, f"ตั้งค่าไม่สำเร็จ: {e}") from e
    db.audit(user["id"], "sync_escrow", "on" if body.on else "off")
    return r


class RestoreIn(BaseModel):
    name: str


@app.get("/api/sync/backups")
def sync_backups(user: dict = Depends(current_user)):
    import drivesync
    if str(user["id"]) not in drivesync._cfg().get("users", {}):   # ยังไม่เปิดซิงก์: ไม่ใช่ข้อผิดพลาด แค่ยังไม่มีไฟล์สำรอง
        return {"backups": [], "last": None, "enabled": False}
    try:
        return {"backups": drivesync.list_backups(user), "last": drivesync._state(user["id"]).get("backup_last")}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        raise HTTPException(502, f"อ่านรายการสำรองไม่ได้: {e}") from e


@app.post("/api/sync/backup")
def sync_backup_now(user: dict = Depends(current_user)):
    import drivesync
    try:
        r = drivesync.backup(user, force=True)
    except Exception as e:
        raise HTTPException(502, f"สำรองไม่สำเร็จ: {e}") from e
    if r is None:
        raise HTTPException(400, "เปิดซิงก์ก่อน (ต้องมีรหัสซิงก์)")
    db.audit(user["id"], "backup", r.get("name") or "")
    return r


@app.post("/api/sync/restore")
def sync_restore(body: RestoreIn, user: dict = Depends(current_user)):
    import drivesync
    try:
        r = drivesync.restore_backup(user, body.name)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        raise HTTPException(502, f"กู้คืนไม่สำเร็จ: {e}") from e
    db.audit(user["id"], "restore_backup", body.name)
    return r


@app.get("/api/archive")
def archive_list(kind: str = "", user: dict = Depends(current_user)):
    return db.archive_list(user["id"], kind or None)


@app.post("/api/archive/{aid}/restore")
def archive_restore(aid: int, user: dict = Depends(current_user)):
    try:
        return db.archive_restore(user["id"], aid)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e


@app.delete("/api/archive/{aid}")
def archive_purge(aid: int, user: dict = Depends(current_user)):
    """ลบถาวรจากคลัง (ย้อนกลับไม่ได้ ยกเว้นจากไฟล์สำรองใน Drive) หน้าเว็บถามยืนยันก่อน"""
    if not db.archive_purge(user["id"], aid):
        raise HTTPException(404, "ไม่พบรายการนี้")
    db.audit(user["id"], "archive_purge", str(aid))
    return {"ok": True}


class ModelPickIn(BaseModel):
    model: str


@app.get("/api/models")
def models_list(_: dict = Depends(current_user)):
    """ตัวเลือกโมเดลข้างช่องพิมพ์ (อัตโนมัติ = เลือกตัวที่ดีที่สุดที่เครื่องนี้รันไหว)"""
    import modelpick
    if config.LLM_PROVIDER != "ollama":
        return {"enabled": False}
    return modelpick.choices()


@app.post("/api/models")
def models_pick(body: ModelPickIn, user: dict = Depends(current_user)):
    import modelpick
    if config.LLM_PROVIDER != "ollama":
        raise HTTPException(400, "ใช้ได้เฉพาะโหมด AI ในเครื่อง")
    try:
        r = modelpick.set_pick(body.model)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    db.audit(user["id"], "model_pick", body.model)
    return r


@app.get("/api/admin/ai-status")
def admin_ai_status(_: dict = Depends(admin_user)):
    if config.LLM_PROVIDER == "openai_compat":
        import llm_openai
        return {"provider": "openai_compat", "model": config.OPENAI_MODEL, "url": config.OPENAI_BASE_URL,
                **llm_openai.status()}
    if config.IS_FREE:
        import hwtune
        t = hwtune.current()
        return {"provider": "ollama", "model": config.OLLAMA_MODEL, "url": config.OLLAMA_URL, "low_spec": config.LOW_SPEC,
                "tune": {k: t.get(k) for k in ("auto", "num_ctx", "num_gpu", "on_gpu", "why", "hardware")},
                "model_pick": __import__("modelpick").current(),
                **llm_ollama.status()}
    return {"provider": "claude", "model": config.MODEL, "ok": bool(__import__("os").getenv("ANTHROPIC_API_KEY"))}


# ---------------- MCP (ผู้ดูแลเท่านั้น: stdio คือการรันโปรแกรมบนเซิร์ฟเวอร์) ----------------
class McpIn(BaseModel):
    name: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")
    kind: str = Field(pattern="^(stdio|http)$")
    target: str = Field(min_length=1, max_length=1000)
    env: dict[str, str] = {}


class McpEditIn(BaseModel):
    enabled: bool | None = None
    policy: str | None = Field(None, pattern="^(ask|auto)$")


def _mcp_view(x: dict) -> dict:
    return {**x, "env": {k: "***" for k in x.get("env", {})}, "tools": [t["name"] for t in x.get("tools", [])]}


@app.get("/api/admin/mcp")
def admin_mcp(_: dict = Depends(admin_user)):
    return [_mcp_view(x) for x in db.mcp_servers()]


@app.post("/api/admin/mcp")
def admin_mcp_add(body: McpIn, admin: dict = Depends(admin_user)):
    if body.kind == "http" and not body.target.startswith(("https://", "http://127.0.0.1", "http://localhost")):
        raise HTTPException(400, "MCP แบบ http ต้องเป็น https (หรือ localhost)")
    db.save_mcp_server(body.name, body.kind, body.target, body.env)
    db.audit(admin["id"], "mcp_add", f"{body.name} {body.kind} {body.target[:200]}")
    return {"ok": True}


@app.post("/api/admin/mcp/{name}/refresh")
def admin_mcp_refresh(name: str, admin: dict = Depends(admin_user)):
    try:
        import mcp_client
        tools = mcp_client.refresh(name)
    except ImportError:
        raise HTTPException(501, "ยังไม่ได้ติดตั้ง MCP: pip install -r requirements-mcp.txt")
    except Exception as e:
        raise HTTPException(502, f"ต่อ MCP ไม่สำเร็จ: {e}")
    return {"tools": [{"name": t["name"], "description": t["description"][:200]} for t in tools]}


@app.post("/api/admin/mcp/{name}")
def admin_mcp_edit(name: str, body: McpEditIn, admin: dict = Depends(admin_user)):
    fields = {k: v for k, v in {"enabled": None if body.enabled is None else int(body.enabled),
                                "policy": body.policy}.items() if v is not None}
    db.update_mcp_server(name, **fields)
    db.audit(admin["id"], "mcp_edit", f"{name} {fields}")
    return {"ok": True}


@app.delete("/api/admin/mcp/{name}")
def admin_mcp_delete(name: str, admin: dict = Depends(admin_user)):
    db.audit(admin["id"], "mcp_delete", name)
    return {"ok": db.delete_mcp_server(name)}


@app.get("/api/admin/tool-stats")
def admin_tool_stats(days: int = 30, _: dict = Depends(admin_user)):
    return db.tool_stats(None, days)


@app.get("/api/admin/update")
def admin_update_check(_: dict = Depends(admin_user)):
    import updater
    try:
        r = updater.check()
    except Exception as e:
        raise HTTPException(502, f"ตรวจอัปเดตไม่สำเร็จ: {e}")
    return {k: v for k, v in r.items() if k != "manifest"}


@app.post("/api/admin/update")
def admin_update_apply(admin: dict = Depends(admin_user)):
    import updater
    try:
        r = updater.apply()
    except Exception as e:
        raise HTTPException(502, f"อัปเดตไม่สำเร็จ: {e}")
    db.audit(admin["id"], "update", str({k: v for k, v in r.items() if k != "manifest"}))
    return r


@app.get("/api/admin/backup")
def admin_backup(admin: dict = Depends(admin_user)):
    """ดาวน์โหลดสำเนาฐานข้อมูล (ไม่รวมไฟล์แนบ — ไฟล์อยู่ใน DATA_DIR/files)"""
    tmp = Path(tempfile.mkdtemp()) / f"aetium-backup-{time.strftime('%Y%m%d-%H%M')}.db"
    db.backup_to(tmp)
    db.audit(admin["id"], "backup_downloaded")
    return FileResponse(tmp, filename=tmp.name, background=BackgroundTask(tmp.unlink, missing_ok=True))


import api2  # noqa: E402  (endpoint รอบ 2: โปรไฟล์ งานเบื้องหลัง นโยบาย คลังรหัสลับ ปฏิทิน ฯลฯ)

app.include_router(api2.router)


@app.exception_handler(500)
async def on_500(request: Request, exc: Exception):
    log.exception("unhandled", exc_info=exc)
    return JSONResponse({"detail": "เกิดข้อผิดพลาดภายในระบบ แจ้งผู้ดูแลระบบ"}, status_code=500)
