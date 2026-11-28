"""ต่อเครื่องมือภายนอกผ่าน MCP (Model Context Protocol) — ไม่บังคับ: pip install -r requirements-mcp.txt

ผู้ดูแลเพิ่มเซิร์ฟเวอร์ MCP ในหน้า /admin (แบบ stdio = คำสั่งรันโปรแกรมบนเครื่องเซิร์ฟเวอร์ หรือ http = URL)
กด "อ่านรายการเครื่องมือ" แล้วเปิดใช้ เครื่องมือจะชื่อ mcp__<เซิร์ฟเวอร์>__<เครื่องมือ>
ความปลอดภัย: ผลจาก MCP ถือเป็นข้อมูลภายนอกเสมอ (ห่อกันคำสั่งแฝง) และค่าเริ่มต้นต้องให้ผู้ใช้อนุมัติทุกครั้ง (policy=ask)
ตั้ง policy=auto ได้เฉพาะเซิร์ฟเวอร์ที่อ่านอย่างเดียวและไว้ใจได้
"""
from __future__ import annotations

import json
import logging
import re
import shlex

import config
import db

log = logging.getLogger("aetium.mcp")
TIMEOUT = 60


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", s)[:28]


def _params(server: dict):
    from mcp import StdioServerParameters
    parts = shlex.split(server["target"], posix=True)
    if not parts:
        raise ValueError("ไม่ได้ระบุคำสั่ง")
    import os
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "HOME", "USERPROFILE", "APPDATA", "TEMP")}
    import vault
    # ค่าแบบ vault:ชื่อ = อ่านจากคลังรหัสลับที่เข้ารหัส (ไม่ต้องเก็บ token เป็นข้อความล้วน)
    env.update({k: (vault.get(v[6:]) if str(v).startswith("vault:") else v) for k, v in (server.get("env") or {}).items()})
    return StdioServerParameters(command=parts[0], args=parts[1:], env=env)


async def _with_session(server: dict, fn):
    from mcp import ClientSession
    if server["kind"] == "http":
        from mcp.client.streamable_http import streamable_http_client
        transport = streamable_http_client(server["target"])
    else:
        from mcp.client.stdio import stdio_client
        transport = stdio_client(_params(server))
    async with transport as streams:
        read, write = streams[0], streams[1]
        async with ClientSession(read, write, read_timeout_seconds=TIMEOUT) as s:
            await s.initialize()
            return await fn(s)


def _run(server: dict, fn):
    import anyio
    return anyio.run(_with_session, server, fn)


def refresh(name: str) -> list[dict]:
    """อ่านรายการเครื่องมือจากเซิร์ฟเวอร์ แล้วเก็บไว้ (ไม่ต้องต่อทุกครั้งที่แชต)"""
    server = next((s for s in db.mcp_servers() if s["name"] == name), None)
    if not server:
        raise ValueError("ไม่พบเซิร์ฟเวอร์ MCP")

    async def ls(s):
        return (await s.list_tools()).tools
    tools = [{"name": t.name, "description": (t.description or "")[:800],
              "input_schema": t.input_schema or {"type": "object", "properties": {}}} for t in _run(server, ls)]
    db.update_mcp_server(name, tools=tools)
    return tools


def tool_defs() -> list[dict]:
    if not config.MCP_ENABLED:
        return []
    out = []
    for s in db.mcp_servers(enabled_only=True):
        for t in s["tools"][:40]:
            out.append({"name": f"mcp__{_safe(s['name'])}__{_safe(t['name'])}"[:64],
                        "description": f"[MCP {s['name']}] {t['description']}"[:1000],
                        "input_schema": t["input_schema"]})
    return out


def _find(tool_name: str) -> tuple[dict, str]:
    for s in db.mcp_servers(enabled_only=True):
        for t in s["tools"]:
            if f"mcp__{_safe(s['name'])}__{_safe(t['name'])}"[:64] == tool_name:
                return s, t["name"]
    raise ValueError(f"ไม่พบเครื่องมือ {tool_name} (เซิร์ฟเวอร์อาจถูกปิด)")


def policy_for(tool_name: str) -> str:
    try:
        return _find(tool_name)[0].get("policy") or "ask"
    except ValueError:
        return "ask"


def call(tool_name: str, args: dict) -> tuple[str, bool]:
    """เรียกเครื่องมือ MCP คืน (ข้อความผล, เป็นข้อผิดพลาดหรือไม่)"""
    try:
        server, real = _find(tool_name)

        async def go(s):
            return await s.call_tool(real, args or {})
        r = _run(server, go)
        parts = []
        for c in getattr(r, "content", None) or []:
            if getattr(c, "type", "") == "text":
                parts.append(c.text)
            else:
                parts.append(f"[{getattr(c, 'type', 'ข้อมูล')}]")
        if not parts and getattr(r, "structured_content", None):
            parts.append(json.dumps(r.structured_content, ensure_ascii=False))
        return "\n".join(parts)[:60000] or "(ไม่มีผล)", bool(getattr(r, "is_error", False))
    except Exception as e:  # เซิร์ฟเวอร์ล่ม/หมดเวลา: แจ้งโมเดล ไม่ให้แชตล้ม
        log.warning("mcp call %s failed: %s", tool_name, e)
        return f"เรียก MCP ไม่สำเร็จ: {type(e).__name__}: {e}", True
