"""กรองข้อมูลส่วนตัวก่อนส่งออกนอกเครื่อง (PII guard)

ใช้กับทุกอย่างที่ออกจากเครื่อง: คำค้นเว็บ, URL ที่จะเปิด, ข้อความที่ส่งให้ Claude ในโหมดผสม, อาร์กิวเมนต์ของ MCP/API ภายนอก
PII_GUARD = mask (ค่าเริ่มต้น: ปิดบังเป็น [เลขบัตรประชาชน-1]) / ask (ถามก่อน) / off
"""
from __future__ import annotations

import re

import config

PATTERNS: list[tuple[str, re.Pattern, object]] = []


def _thai_id_ok(d: str) -> bool:
    if len(d) != 13 or d[0] == "0":
        return False
    s = sum(int(d[i]) * (13 - i) for i in range(12))
    return (11 - s % 11) % 10 == int(d[12])


def _luhn(d: str) -> bool:
    total, alt = 0, False
    for ch in reversed(d):
        n = int(ch)
        if alt:
            n = n * 2 - 9 if n * 2 > 9 else n * 2
        total += n
        alt = not alt
    return len(d) >= 13 and total % 10 == 0


PATTERNS = [
    ("รหัสผ่าน", re.compile(r"(?i)(?:password|passwd|pwd|รหัสผ่าน|รหัส wifi|pin)\s*(?:คือ|=|:)?\s*([^\s,;\"']{4,})"), None),
    ("คีย์", re.compile(r"\b(?:sk-(?:ant-)?[A-Za-z0-9_\-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b"), None),
    ("เลขบัตรประชาชน", re.compile(r"(?<!\d)(\d[ -]?\d{4}[ -]?\d{5}[ -]?\d{2}[ -]?\d)(?!\d)"),
     lambda m: _thai_id_ok(re.sub(r"\D", "", m))),
    ("เลขบัตร", re.compile(r"(?<!\d)(\d(?:[ -]?\d){12,18})(?!\d)"), lambda m: _luhn(re.sub(r"\D", "", m))),
    ("เลขบัญชี", re.compile(r"(?i)(?:บัญชี|account|acc\.?|a/c)\s*(?:เลขที่|no\.?|#)?\s*:?\s*(\d{3}[ -]?\d[ -]?\d{5}[ -]?\d|\d{10,12})"), None),
    ("อีเมล", re.compile(r"\b([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})\b"), None),
    ("เบอร์โทร", re.compile(r"(?<!\d)((?:\+66[ -]?|0)(?:[689]\d[ -]?\d{3}[ -]?\d{4}|2[ -]?\d{3}[ -]?\d{4}))(?!\d)"), None),
]


def find(text: str) -> list[tuple[str, str]]:
    """คืนรายการ (ชนิด, ค่า) ที่พบ"""
    out, taken = [], []
    for kind, rx, check in PATTERNS:
        for m in rx.finditer(text or ""):
            val = m.group(1)
            span = m.span(1)
            if any(a < span[1] and span[0] < b for a, b in taken):
                continue
            if check and not check(val):
                continue
            taken.append(span)
            out.append((kind, val))
    return out


def mask(text: str, allow: set[str] | None = None) -> tuple[str, list[str]]:
    """ปิดบังข้อมูลส่วนตัว คืน (ข้อความใหม่, ชนิดที่ปิด) allow = ค่าที่ผู้ใช้อนุญาตให้ส่ง (เช่น อีเมลผู้รับ)"""
    found = [(k, v) for k, v in find(text) if not (allow and v in allow)]
    count: dict[str, int] = {}
    kinds = []
    for kind, val in found:
        count[kind] = count.get(kind, 0) + 1
        text = text.replace(val, f"[{kind}-{count[kind]}]")
        kinds.append(kind)
    return text, kinds


def mode() -> str:
    return (config.PII_GUARD or "mask").lower()


def guard_outgoing(text: str, allow: set[str] | None = None) -> tuple[str, list[str]]:
    """ใช้ก่อนส่งข้อความออก: โหมด mask = ปิดบัง, ask/off = ส่งเดิม (ask ให้ผู้เรียกตัดสินใจจากชนิดที่คืน)"""
    if mode() == "off" or not text:
        return text, []
    if mode() == "ask":
        return text, [k for k, v in find(text) if not (allow and v in allow)]
    return mask(text, allow)


def guard_args(args: dict, allow: set[str] | None = None) -> tuple[dict, list[str]]:
    """ปิดบังค่าข้อความในอาร์กิวเมนต์ (ก่อนส่งให้บริการภายนอก)"""
    if mode() == "off":
        return args, []
    kinds: list[str] = []
    out = {}
    for k, v in (args or {}).items():
        if isinstance(v, str):
            nv, ks = guard_outgoing(v, allow)
            out[k] = nv if mode() == "mask" else v
            kinds += ks
        else:
            out[k] = v
    return out, kinds


def guard_messages(messages: list) -> tuple[list, list[str]]:
    """ปิดบังข้อความของผู้ใช้ก่อนส่งให้ Claude (โหมดผสม) เฉพาะข้อความตัวอักษร ไม่แตะรูป/PDF"""
    if mode() != "mask":
        return messages, []
    kinds: list[str] = []
    out = []
    for m in messages:
        c = m.get("content")
        if isinstance(c, str):
            t, ks = mask(c)
            kinds += ks
            out.append({**m, "content": t})
        elif isinstance(c, list):
            nb = []
            for b in c:
                if b.get("type") == "text":
                    t, ks = mask(b["text"])
                    kinds += ks
                    nb.append({**b, "text": t})
                elif b.get("type") == "tool_result" and isinstance(b.get("content"), str):
                    t, ks = mask(b["content"])
                    kinds += ks
                    nb.append({**b, "content": t})
                else:
                    nb.append(b)
            out.append({**m, "content": nb})
        else:
            out.append(m)
    return out, kinds
