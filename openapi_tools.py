"""แปลง OpenAPI (Swagger) ของ API ใดก็ได้เป็นเครื่องมือของ Aetium (แนว AWS AgentCore Gateway)

ผู้ดูแลวางไฟล์ OpenAPI 3 (JSON) ผ่านหน้าผู้ดูแล -> เก็บใน DATA_DIR/apis/<ชื่อ>.json
แต่ละ operation กลายเป็นเครื่องมือ api__<ชื่อ>__<operationId>
- GET ทำได้เลย, POST/PUT/PATCH/DELETE ต้องให้ผู้ใช้ยืนยันทุกครั้ง (และนับเป็นธง C ของ Rule of Two)
- ผลลัพธ์ถือเป็นข้อมูลภายนอก (ห่อ + ตรวจคำสั่งแฝง)
- token ของ API อ่านจากคลังรหัสลับ ชื่อ api_<ชื่อ> (ส่งเป็น Authorization: Bearer)
- เปิดได้เฉพาะ https (หรือ localhost) ตามที่ระบุใน servers
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import quote, urlparse

import httpx

import config

METHODS = ("get", "post", "put", "patch", "delete")
_index: dict[str, dict] = {}


def folder() -> Path:
    p = config.DATA_DIR / "apis"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _slug(s: str, n: int = 24) -> str:
    return re.sub(r"[^a-zA-Z0-9_]+", "_", s).strip("_")[:n] or "op"


def add(name: str, spec: dict) -> list[str]:
    name = _slug(name, 20).lower()
    if not isinstance(spec, dict) or "paths" not in spec:
        raise ValueError("ไม่ใช่ไฟล์ OpenAPI (ไม่มี paths)")
    base = (spec.get("servers") or [{}])[0].get("url", "")
    u = urlparse(base)
    if u.scheme != "https" and u.hostname not in ("localhost", "127.0.0.1"):
        raise ValueError("servers[0].url ต้องเป็น https (หรือ localhost)")
    (folder() / f"{name}.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    _index.clear()
    return [t["name"] for t in tool_defs() if t["name"].startswith(f"api__{name}__")]


def remove(name: str) -> bool:
    p = folder() / f"{_slug(name, 20).lower()}.json"
    _index.clear()
    if p.exists():
        p.unlink()
        return True
    return False


def apis() -> list[str]:
    return sorted(p.stem for p in folder().glob("*.json"))


def _schema_of(op: dict, path_item: dict) -> tuple[dict, list[str], list[dict]]:
    props, required, params = {}, [], []
    for p in (path_item.get("parameters") or []) + (op.get("parameters") or []):
        if "$ref" in p or p.get("in") not in ("path", "query"):
            continue
        sch = p.get("schema") or {"type": "string"}
        props[p["name"]] = {"type": sch.get("type", "string") if sch.get("type") in
                            ("string", "integer", "number", "boolean") else "string",
                            "description": (p.get("description") or "")[:200]}
        if p.get("required") or p.get("in") == "path":
            required.append(p["name"])
        params.append({"name": p["name"], "in": p["in"]})
    body = (((op.get("requestBody") or {}).get("content") or {}).get("application/json") or {}).get("schema")
    if body:
        props["body"] = {"type": "object", "description": "ข้อมูล JSON ที่ส่งไป"}
        if (op.get("requestBody") or {}).get("required"):
            required.append("body")
    return props, required, params


def _build() -> dict[str, dict]:
    if _index:
        return _index
    for f in folder().glob("*.json"):
        try:
            spec = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        base = (spec.get("servers") or [{}])[0].get("url", "").rstrip("/")
        for path, item in (spec.get("paths") or {}).items():
            for m in METHODS:
                op = item.get(m)
                if not op:
                    continue
                oid = _slug(op.get("operationId") or f"{m}_{path}", 30)
                tname = f"api__{f.stem}__{oid}"[:64]
                props, req, params = _schema_of(op, item)
                desc = (op.get("summary") or op.get("description") or f"{m.upper()} {path}")[:300]
                _index[tname] = {"api": f.stem, "method": m.upper(), "url": base + path, "params": params,
                                 "def": {"name": tname, "description": f"[API {f.stem}] {desc}" +
                                         ("" if m == "get" else " (ผู้ใช้ต้องยืนยันก่อน)"),
                                         "input_schema": {"type": "object", "properties": props, "required": req}}}
    return _index


def tool_defs() -> list[dict]:
    return [v["def"] for v in _build().values()]


def method_of(name: str) -> str:
    return (_build().get(name) or {}).get("method", "")


def call(name: str, args: dict) -> tuple[str, bool]:
    import security
    import vault
    op = _build().get(name)
    if not op:
        return f"ไม่รู้จัก {name}", True
    url, query = op["url"], {}
    for p in op["params"]:
        if p["name"] not in args:
            continue
        if p["in"] == "path":
            url = url.replace("{" + p["name"] + "}", quote(str(args[p["name"]]), safe=""))
        else:
            query[p["name"]] = args[p["name"]]
    headers = {"Accept": "application/json"}
    token = vault.get(f"api_{op['api']}")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        r = httpx.request(op["method"], url, params=query, json=args.get("body") if op["method"] != "GET" else None,
                          headers=headers, timeout=30, follow_redirects=False)
        text = r.text[:20000]
        out = f"HTTP {r.status_code}\n{text}"
        return security.wrap_untrusted(out, f"API {op['api']}"), r.status_code >= 400
    except Exception as e:
        return f"เรียก API ไม่สำเร็จ: {e}", True
