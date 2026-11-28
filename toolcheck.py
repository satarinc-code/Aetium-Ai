"""ตรวจและซ่อมการเรียกเครื่องมือ (โมเดลเล็กมักเรียกถูกเรื่องแต่รูปแบบผิด)

ซ่อมเองก่อน: ชื่อเครื่องมือสะกดใกล้เคียง, อาร์กิวเมนต์เป็นสตริง JSON / JSON ปิดไม่ครบ, ตัวเลข/จริงเท็จที่ส่งเป็นข้อความ,
ชื่อพารามิเตอร์ใกล้เคียง ถ้าซ่อมไม่ได้ (เช่น ขาดค่าที่จำเป็น) ส่งข้อความผิดพลาดภาษาง่ายพร้อมตัวอย่างที่ถูกกลับไปให้ลองใหม่
"""
from __future__ import annotations

import difflib
import json
import re

ALIASES = {"text": "content", "body": "content", "q": "query", "search": "query", "keyword": "query", "url_link": "url",
           "link": "url", "file": "file_id", "id": "file_id", "name": "filename", "file_name": "filename",
           "note": "fact", "memory": "fact", "info": "fact", "cmd": "command"}


def _repair_json(s: str):
    s = s.strip()
    s = re.sub(r"^```(?:json)?|```$", "", s).strip()
    for attempt in (s, s + "}", s + '"}', s + "]}", s + '"]}'):
        try:
            return json.loads(attempt)
        except ValueError:
            continue
    try:  # รูปแบบ Python dict
        import ast
        v = ast.literal_eval(s)
        return v if isinstance(v, dict) else None
    except (ValueError, SyntaxError):
        return None


def _coerce(value, schema: dict):
    t = schema.get("type")
    types = t if isinstance(t, list) else [t]
    if "enum" in schema and isinstance(value, str) and value not in schema["enum"]:
        m = difflib.get_close_matches(value, schema["enum"], 1, 0.4)
        if not m:  # ชื่อหมวดที่อยู่ในค่าที่ถูก เช่น "ชอบ" -> "ความชอบ"
            m = [e for e in schema["enum"] if value and value in e] or [schema["enum"][-1]]
        return m[0]
    if value is None or "string" in types and isinstance(value, str):
        return value
    if "integer" in types and isinstance(value, str) and re.fullmatch(r"\s*-?\d+\s*", value):
        return int(value)
    if "number" in types and isinstance(value, str) and re.fullmatch(r"\s*-?\d+(\.\d+)?\s*", value):
        return float(value)
    if "boolean" in types and isinstance(value, str):
        low = value.strip().lower()
        if low in {"true", "yes", "1", "ใช่", "จริง"}:
            return True
        if low in {"false", "no", "0", "ไม่", "เท็จ"}:
            return False
    if "array" in types and isinstance(value, str):
        parsed = _repair_json(value) if value.strip().startswith("[") else None
        return parsed if isinstance(parsed, list) else [x.strip() for x in value.split(",") if x.strip()]
    if "object" in types and isinstance(value, str):
        parsed = _repair_json(value)
        return parsed if isinstance(parsed, dict) else value
    if "string" in types and isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if "string" in types and isinstance(value, (list, dict)) and "array" not in types:
        return value if "object" in types else "\n".join(map(str, value)) if isinstance(value, list) else json.dumps(value, ensure_ascii=False)
    return value


def example(tool: dict) -> str:
    props = tool.get("input_schema", {}).get("properties", {})
    req = tool.get("input_schema", {}).get("required", [])
    ex = {}
    for k in req or list(props)[:2]:
        p = props.get(k, {})
        t = p.get("type")
        ex[k] = (p.get("enum") or ["..."])[0] if t == "string" or "enum" in p else \
            1 if t == "integer" else [] if t == "array" else {} if t == "object" else True if t == "boolean" else "..."
    return f'{tool["name"]}({json.dumps(ex, ensure_ascii=False)})'


def check(name: str, inp, tools: list[dict]) -> tuple[str, dict, str | None, list[str]]:
    """คืน (ชื่อที่ถูก, อาร์กิวเมนต์ที่ซ่อมแล้ว, ข้อความผิดพลาดหรือ None, รายการที่ซ่อม)"""
    fixes: list[str] = []
    by = {t["name"]: t for t in tools}
    if name not in by:
        m = difflib.get_close_matches(name, list(by), 1, 0.75)
        if not m:
            return name, inp if isinstance(inp, dict) else {}, None, fixes  # ให้ agent ตอบว่าใช้ไม่ได้ตามเดิม
        fixes.append(f"ชื่อ {name} -> {m[0]}")
        name = m[0]
    tool = by[name]
    if "input_schema" not in tool:  # เครื่องมือฝั่งเซิร์ฟเวอร์ของ Anthropic
        return name, inp if isinstance(inp, dict) else {}, None, fixes
    if isinstance(inp, str):
        parsed = _repair_json(inp)
        if isinstance(parsed, dict):
            fixes.append("แปลงสตริง JSON")
            inp = parsed
        else:
            inp = {}
    inp = dict(inp or {})
    schema = tool["input_schema"]
    props, required = schema.get("properties", {}), schema.get("required", [])
    if len(required) == 1 and len(inp) == 1 and next(iter(inp)) not in props:
        # ส่งค่ามาค่าเดียวแต่ชื่อพารามิเตอร์ผิด: ใช้เป็นค่าที่จำเป็น
        only = next(iter(inp))
        if not ALIASES.get(only.lower()) in props and not difflib.get_close_matches(only, list(props), 1, 0.7):
            inp = {required[0]: inp[only]}
            fixes.append(f"พารามิเตอร์ {only} -> {required[0]}")
    dropped: list = []
    if props:
        for k in list(inp):
            if k in props:
                continue
            target = ALIASES.get(k.lower()) if ALIASES.get(k.lower()) in props else None
            target = target or next(iter(difflib.get_close_matches(k, list(props), 1, 0.7)), None)
            if target and target not in inp:
                inp[target] = inp.pop(k)
                fixes.append(f"พารามิเตอร์ {k} -> {target}")
            elif len(props) > 0:
                dropped.append((k, inp.pop(k)))
                fixes.append(f"ตัด {k}")
        # ค่าที่ชื่อพารามิเตอร์ผิดและขาดค่าที่จำเป็นอยู่: ใช้แทนตามลำดับ
        for req in [r for r in required if r not in inp]:
            if not dropped:
                break
            k, v = dropped.pop(0)
            inp[req] = v
            fixes.append(f"พารามิเตอร์ {k} -> {req}")
        for k, v in list(inp.items()):
            nv = _coerce(v, props.get(k, {}))
            if nv is not v and nv != v:
                inp[k] = nv
                fixes.append(f"แปลงชนิด {k}")
    missing = [k for k in required if inp.get(k) in (None, "")]
    if missing:
        return name, inp, (f"เรียก {name} ไม่ครบ: ขาด {', '.join(missing)} "
                           f"ลองใหม่ตามตัวอย่าง: {example(tool)}"), fixes
    return name, inp, None, fixes
