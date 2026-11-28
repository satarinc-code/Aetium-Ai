"""ตัวเชื่อม Ollama: ให้ Aetium ใช้โมเดลโอเพนซอร์ส (Qwen, Llama, Gemma ฯลฯ) ที่รันบนเซิร์ฟเวอร์เอง แทน Claude

แปลงคำขอรูปแบบ Claude (system/messages/tools) -> Ollama /api/chat แล้วแปลงคำตอบกลับเป็นรูปแบบเดียวกับ Claude
agent.py จึงใช้ลูปเดิมได้ทั้งหมด (เครื่องมือ การอนุมัติ ประวัติ โควตา)

ลดระดับอัตโนมัติสำหรับโมเดลเล็ก:
- โมเดลที่ไม่รองรับ tools -> ตอบแบบข้อความอย่างเดียว (จำไว้ ไม่ลองซ้ำ)
- โมเดลที่อ่านรูปไม่ได้ -> แจ้งในข้อความว่ามีรูปแนบแต่อ่านไม่ได้
- PDF -> ดึงข้อความด้วย pypdf ก่อนส่ง
- ตัด <think>…</think> ออกจากคำตอบ
"""
from __future__ import annotations

import base64
import io
import json
import re
import uuid
from types import SimpleNamespace

import httpx

import config
import hwtune

_no_tools: set[str] = set()      # โมเดลที่ทดลองแล้วไม่รองรับ tools
_no_vision: set[str] = set()


class OllamaError(Exception):
    pass


def _post(payload: dict) -> dict:
    try:
        r = httpx.post(f"{config.OLLAMA_URL}/api/chat", json=payload, timeout=config.OLLAMA_TIMEOUT)
    except httpx.HTTPError as e:
        raise OllamaError(f"เชื่อมต่อ Ollama ที่ {config.OLLAMA_URL} ไม่ได้ ({e.__class__.__name__})") from e
    if r.status_code >= 400:
        try:
            msg = r.json().get("error", r.text)
        except ValueError:
            msg = r.text
        raise OllamaError(msg[:500])
    return r.json()


def _pdf_text(b64: str) -> str:
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(base64.b64decode(b64)))
        return "\n".join((p.extract_text() or "") for p in reader.pages)[:60000]
    except Exception as e:
        return f"(อ่าน PDF ไม่ได้: {e})"


def _tool_text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content or [] if b.get("type") == "text")


def to_ollama_messages(system: list | str, messages: list, vision: bool) -> list[dict]:
    sys_text = system if isinstance(system, str) else "\n\n".join(b.get("text", "") for b in system)
    out = [{"role": "system", "content": sys_text}]
    names: dict[str, str] = {}  # tool_use_id -> ชื่อเครื่องมือ
    for m in messages:
        content = m["content"]
        if isinstance(content, str):
            out.append({"role": m["role"], "content": content})
            continue
        if m["role"] == "assistant":
            text, calls = [], []
            for b in content:
                if b.get("type") == "text":
                    text.append(b["text"])
                elif b.get("type") == "tool_use":
                    names[b["id"]] = b["name"]
                    calls.append({"function": {"name": b["name"], "arguments": b.get("input") or {}}})
            msg = {"role": "assistant", "content": "\n\n".join(text)}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
            continue
        # role user: tool_result -> role tool, ที่เหลือรวมเป็นข้อความผู้ใช้
        text, images = [], []
        for b in content:
            t = b.get("type")
            if t == "tool_result":
                body = _tool_text(b.get("content"))
                if b.get("is_error"):
                    body = "ERROR: " + body
                out.append({"role": "tool", "tool_name": names.get(b.get("tool_use_id"), ""), "content": body})
            elif t == "text":
                text.append(b["text"])
            elif t == "image":
                if vision:
                    images.append(b["source"]["data"])
                else:
                    text.append("(ผู้ใช้แนบรูปภาพมา แต่โมเดลที่ใช้อยู่อ่านรูปไม่ได้ ให้แจ้งผู้ใช้)")
            elif t == "document":
                text.append(f"<ไฟล์แนบ ชื่อ=\"{b.get('title', 'PDF')}\">\n{_pdf_text(b['source']['data'])}\n</ไฟล์แนบ>")
        if text or images:
            msg = {"role": "user", "content": "\n\n".join(text)}
            if images:
                msg["images"] = images
            out.append(msg)
    return out


def to_ollama_tools(tools: list[dict]) -> list[dict]:
    # ข้ามเครื่องมือที่ Anthropic รันให้ (ค้นเว็บ) เพราะไม่มีในโหมดนี้
    return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                              "parameters": t.get("input_schema") or {"type": "object", "properties": {}}}}
            for t in tools if "input_schema" in t]


def _trim(msgs: list[dict], keep: int) -> list[dict]:
    """เครื่องสเปกต่ำ: ส่งแค่ system + ข้อความล่าสุด ~keep ข้อความ โดยเริ่มที่ข้อความผู้ใช้ (ไม่ตัดกลางคู่เครื่องมือ)"""
    if keep <= 0 or len(msgs) - 1 <= keep:
        return msgs
    tail = msgs[-keep:]
    start = next((i for i, m in enumerate(tail) if m["role"] == "user"), None)
    if start is None:  # ไม่มีข้อความผู้ใช้ในช่วงท้าย: ย้อนหาข้อความผู้ใช้ล่าสุด
        idx = max(i for i, m in enumerate(msgs) if m["role"] == "user")
        return [msgs[0]] + msgs[idx:]
    return [msgs[0]] + tail[start:]


_THINK = re.compile(r"<think>.*?</think>\s*", re.S)
_caps_cache: dict[str, set] = {}


def _caps(model: str) -> set:
    """ความสามารถของโมเดลจาก Ollama (tools / thinking / vision) — ถามครั้งเดียวต่อโมเดล"""
    if model not in _caps_cache:
        try:
            r = httpx.post(f"{config.OLLAMA_URL}/api/show", json={"model": model}, timeout=10)
            _caps_cache[model] = set(r.json().get("capabilities") or []) if r.status_code < 400 else set()
        except (httpx.HTTPError, ValueError):
            return set()
    return _caps_cache[model]


_TOOL_CALL_TAG = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)


def _balanced(text: str, start: int) -> int | None:
    """หาตำแหน่งวงเล็บปิดที่คู่กับวงเล็บเปิดที่ start (ข้ามวงเล็บในสตริง)"""
    depth, quote, i = 0, None, start
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def text_tool_calls(text: str, names: set) -> tuple[str, list[dict]]:
    """โมเดลเล็กบางครั้ง 'พิมพ์' การเรียกเครื่องมือเป็นข้อความ เช่น remember(fact="...")
    หรือ <tool_call>{...}</tool_call> แทนการเรียกจริง: แปลงเป็นการเรียกเครื่องมือ และตัดออกจากคำตอบ"""
    import ast
    calls = []
    for m in list(_TOOL_CALL_TAG.finditer(text)):
        try:
            obj = json.loads(m.group(1))
        except ValueError:
            continue
        if obj.get("name") in names:
            args = obj.get("arguments") or {}
            calls.append({"name": obj["name"], "input": args if isinstance(args, dict) else {}})
            text = text.replace(m.group(0), "")
    if names:
        pat = re.compile(r"`{0,3}\b(" + "|".join(map(re.escape, sorted(names))) + r")\(")
        pos = 0
        while (m := pat.search(text, pos)):
            end = _balanced(text, m.end() - 1)
            if end is None:
                break
            expr = text[m.start(1):end + 1]
            try:
                node = ast.parse(expr, mode="eval").body
                if not isinstance(node, ast.Call):
                    raise ValueError
                if node.args:   # search_web({"query": "..."}) = อาร์กิวเมนต์เป็น dict ก้อนเดียว
                    first = ast.literal_eval(node.args[0]) if len(node.args) == 1 and not node.keywords else None
                    if not isinstance(first, dict):
                        raise ValueError
                    args = first
                else:
                    args = {k.arg: ast.literal_eval(k.value) for k in node.keywords if k.arg}
            except (SyntaxError, ValueError):
                pos = m.end()
                continue
            calls.append({"name": m.group(1), "input": args})
            text = text[:m.start()] + text[end + 1:].lstrip("`")
            pos = m.start()
    return text.strip(), calls


def clean_text(text: str) -> str:
    """ตัดความคิดภายในของโมเดลออก ทั้งแบบมี <think>…</think> และแบบหลุดมาแค่ </think>"""
    text = _THINK.sub("", text or "")
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1]
    return text.strip()


def create(model: str, max_tokens: int, system, messages: list, tools: list[dict], fmt: dict | None = None) -> SimpleNamespace:
    """เรียก Ollama แล้วคืนผลหน้าตาเหมือน anthropic Message (content, stop_reason, usage)
    fmt = JSON schema บังคับรูปแบบคำตอบ (ใช้กับงานเบื้องหลังเท่านั้น งานที่ต้องเลือกเรียกเครื่องมือไม่บังคับ
    เพราะการบังคับรูปแบบทำให้โมเดลเปิดเรียกเครื่องมือน้อยลง)"""
    use_tools = config.OLLAMA_TOOLS and model not in _no_tools and bool(tools) and not fmt
    vision = config.OLLAMA_VISION and model not in _no_vision
    sys_blocks = system
    if not use_tools and tools:
        note = ("\n\n(หมายเหตุระบบ: โหมดนี้ไม่มีเครื่องมือ ห้ามอ้างว่าได้บันทึก ส่ง จอง หรือสร้างไฟล์แล้ว "
                "ให้ตอบเป็นข้อความ และถ้างานต้องใช้เครื่องมือ ให้บอกขั้นตอนให้ผู้ใช้ทำเอง)")
        sys_blocks = (system if isinstance(system, str) else "\n\n".join(b.get("text", "") for b in system)) + note
    msgs = _trim(to_ollama_messages(sys_blocks, messages, vision), config.OLLAMA_MAX_MESSAGES)
    payload = {"model": model, "stream": False, "messages": msgs,
               "options": {**hwtune.options(), "num_predict": min(max_tokens, config.OLLAMA_MAX_OUTPUT)},
               "keep_alive": config.OLLAMA_KEEP_ALIVE}
    if fmt:
        payload["format"] = fmt
    if use_tools:
        payload["tools"] = to_ollama_tools(tools)
    # ส่ง think เฉพาะโมเดลที่คิดได้ (โมเดลที่คิดไม่ได้จะ error) — ความคิดจะแยกไปอยู่ใน message.thinking ไม่ปนคำตอบ
    if config.OLLAMA_THINK in ("true", "false") and "thinking" in _caps(model):
        payload["think"] = config.OLLAMA_THINK == "true"
    try:
        data = _post(payload)
    except OllamaError as e:
        msg = str(e).lower()
        if use_tools and "does not support tools" in msg:
            _no_tools.add(model)
            return create(model, max_tokens, system, messages, tools)
        if vision and ("image" in msg or "vision" in msg):
            _no_vision.add(model)
            return create(model, max_tokens, system, messages, tools)
        if "not found" in msg and "model" in msg:
            raise OllamaError(f"ยังไม่ได้ดาวน์โหลดโมเดล {model} (สั่ง: ollama pull {model})") from e
        raise
    m = data.get("message") or {}
    blocks: list[dict] = []
    text = clean_text(m.get("content") or "")
    if use_tools and not m.get("tool_calls"):
        text, typed = text_tool_calls(text, {t["name"] for t in tools})
        for c in typed:
            blocks.append({"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex[:20], "name": c["name"], "input": c["input"]})
    if text:
        blocks.insert(0, {"type": "text", "text": text})
    for call in m.get("tool_calls") or []:
        fn = call.get("function") or {}
        args = fn.get("arguments") or {}
        if isinstance(args, str):  # บางโมเดลส่งเป็นสตริง JSON (บางครั้งปิดวงเล็บไม่ครบ)
            import toolcheck
            args = toolcheck._repair_json(args) or {}
        blocks.append({"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex[:20], "name": fn.get("name", ""),
                       "input": args if isinstance(args, dict) else {}})
    if any(b["type"] == "tool_use" for b in blocks):
        stop = "tool_use"
    elif data.get("done_reason") == "length":
        stop = "max_tokens"
    else:
        stop = "end_turn"
    usage = SimpleNamespace(input_tokens=data.get("prompt_eval_count", 0) or 0,
                            output_tokens=data.get("eval_count", 0) or 0,
                            cache_creation_input_tokens=0, cache_read_input_tokens=0)
    return SimpleNamespace(content=blocks, stop_reason=stop, usage=usage)


def vision(model: str, prompt: str, image: bytes) -> str:
    """ถามโมเดลที่อ่านรูปได้ (ใช้กับ OCR เอกสารสแกน)"""
    data = _post({"model": model, "stream": False, "keep_alive": config.OLLAMA_KEEP_ALIVE,
                  "messages": [{"role": "user", "content": prompt, "images": [base64.b64encode(image).decode()]}],
                  "options": {"num_ctx": 8192, "num_predict": 4000}})   # โมเดลอ่านรูปเป็นคนละตัว
    return clean_text((data.get("message") or {}).get("content") or "")


def warmup(model: str | None = None) -> bool:
    """โหลดโมเดลเข้าหน่วยความจำล่วงหน้า ข้อความแรกของผู้ใช้จะไม่ต้องรอโหลดโมเดล"""
    try:
        r = httpx.post(f"{config.OLLAMA_URL}/api/generate", json={"model": model or config.OLLAMA_MODEL, "prompt": "",
                                                                   "keep_alive": config.OLLAMA_KEEP_ALIVE,
                                                                   # options เดียวกับตอนแชต ไม่งั้นข้อความแรกต้องโหลดโมเดลใหม่
                                                                   "options": hwtune.options()}, timeout=300)
        return r.status_code < 400
    except httpx.HTTPError:
        return False


def status() -> dict:
    """ตรวจว่า Ollama ทำงานและมีโมเดลที่ตั้งไว้หรือยัง (ใช้ในหน้าแอดมิน/health)"""
    try:
        r = httpx.get(f"{config.OLLAMA_URL}/api/tags", timeout=5)
        names = [m["name"] for m in r.json().get("models", [])]
    except Exception as e:
        return {"ok": False, "error": f"เชื่อมต่อ Ollama ไม่ได้: {e.__class__.__name__}"}
    want = {config.OLLAMA_MODEL}
    missing = [w for w in want if w not in names and f"{w}:latest" not in names]
    return {"ok": not missing, "models": names, "missing": missing}
