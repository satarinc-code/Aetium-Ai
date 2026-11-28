"""ตัวเชื่อมโมเดลแบบ OpenAI-compatible: LM Studio, llama.cpp server, AMD Lemonade (NPU/iGPU), Microsoft Foundry Local,
vLLM, Jan, LocalAI หรือบริการคลาวด์ที่ใช้ API /v1/chat/completions แบบเดียวกัน

ตั้ง LLM_PROVIDER=openai_compat, OPENAI_BASE_URL (เช่น http://localhost:1234/v1), OPENAI_MODEL, OPENAI_API_KEY (ถ้ามี)
ใช้ตัวแปลงข้อความ/เครื่องมือเดียวกับ Ollama แล้วแปลงคำตอบกลับเป็นรูปแบบ Claude ให้ลูปของ agent ใช้ได้เหมือนเดิม
"""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import httpx

import config
from llm_ollama import clean_text, text_tool_calls, to_ollama_messages, to_ollama_tools


class OpenAICompatError(Exception):
    pass


def _key() -> str:
    if config.OPENAI_API_KEY:
        return config.OPENAI_API_KEY
    try:
        import vault
        return vault.get("openai_api_key")
    except Exception:
        return ""


def to_openai_messages(system, messages: list) -> list[dict]:
    """ข้อความรูปแบบ Ollama -> OpenAI (tool_calls ต้องมี id และ arguments เป็นสตริง, ผลเครื่องมือต้องอ้าง tool_call_id)"""
    out, pending = [], []
    for m in to_ollama_messages(system, messages, vision=False):
        if m["role"] == "assistant" and m.get("tool_calls"):
            calls = []
            for c in m["tool_calls"]:
                cid = "call_" + uuid.uuid4().hex[:16]
                pending.append(cid)
                calls.append({"id": cid, "type": "function", "function": {
                    "name": c["function"]["name"], "arguments": json.dumps(c["function"]["arguments"], ensure_ascii=False)}})
            out.append({"role": "assistant", "content": m.get("content") or None, "tool_calls": calls})
        elif m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": pending.pop(0) if pending else "call_x", "content": m["content"]})
        else:
            out.append({"role": m["role"], "content": m.get("content", "")})
    return out


def create(model: str, max_tokens: int, system, messages: list, tools: list[dict], fmt: dict | None = None):
    model = model or config.OPENAI_MODEL
    payload: dict = {"model": model, "messages": to_openai_messages(system, messages),
                     "max_tokens": min(max_tokens, config.OLLAMA_MAX_OUTPUT), "stream": False}
    if tools and not fmt:
        payload["tools"] = to_ollama_tools(tools)
    if fmt:
        payload["response_format"] = {"type": "json_schema", "json_schema": {"name": "out", "schema": fmt}}
    headers = {"Authorization": f"Bearer {_key()}"} if _key() else {}
    try:
        r = httpx.post(f"{config.OPENAI_BASE_URL}/chat/completions", json=payload, headers=headers,
                       timeout=config.OLLAMA_TIMEOUT)
    except httpx.HTTPError as e:
        raise OpenAICompatError(f"เชื่อมต่อ {config.OPENAI_BASE_URL} ไม่ได้ ({e.__class__.__name__})") from e
    if r.status_code == 400 and fmt and "response_format" in r.text:
        return create(model, max_tokens, system, messages, tools, None)   # บาง runtime ไม่รองรับ json_schema
    if r.status_code >= 400:
        raise OpenAICompatError(r.text[:500])
    data = r.json()
    ch = (data.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    blocks: list[dict] = []
    text = clean_text(msg.get("content") or "")
    if tools and not msg.get("tool_calls"):
        text, typed = text_tool_calls(text, {t["name"] for t in tools})
        blocks += [{"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex[:20], "name": c["name"], "input": c["input"]}
                   for c in typed]
    if text:
        blocks.insert(0, {"type": "text", "text": text})
    for call in msg.get("tool_calls") or []:
        fn = call.get("function") or {}
        args = fn.get("arguments") or {}
        if isinstance(args, str):
            import toolcheck
            args = toolcheck._repair_json(args) or {}
        blocks.append({"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex[:20], "name": fn.get("name", ""),
                       "input": args if isinstance(args, dict) else {}})
    stop = "tool_use" if any(b["type"] == "tool_use" for b in blocks) else (
        "max_tokens" if ch.get("finish_reason") == "length" else "end_turn")
    u = data.get("usage") or {}
    usage = SimpleNamespace(input_tokens=u.get("prompt_tokens", 0) or 0, output_tokens=u.get("completion_tokens", 0) or 0,
                            cache_creation_input_tokens=0, cache_read_input_tokens=0)
    return SimpleNamespace(content=blocks, stop_reason=stop, usage=usage)


def status() -> dict:
    headers = {"Authorization": f"Bearer {_key()}"} if _key() else {}
    try:
        r = httpx.get(f"{config.OPENAI_BASE_URL}/models", headers=headers, timeout=5)
        names = [m.get("id") for m in r.json().get("data", [])]
    except Exception as e:
        return {"ok": False, "error": f"เชื่อมต่อ {config.OPENAI_BASE_URL} ไม่ได้: {e.__class__.__name__}"}
    return {"ok": not config.OPENAI_MODEL or config.OPENAI_MODEL in names, "models": names}
