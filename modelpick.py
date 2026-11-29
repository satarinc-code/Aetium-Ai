"""เลือกโมเดล AI ให้เหมาะกับเครื่องที่เปิดใช้อยู่ อัตโนมัติทุกครั้งที่เปิดโปรแกรม (AUTO_MODEL=true ค่าเริ่มต้น)

ตัวติดตั้งลงโมเดลตัวที่ดีที่สุดก่อนเสมอ แล้วลงตัวเล็กกว่าไว้สำรอง (ดู LADDER) จากนั้นทุกครั้งที่เปิด Aetium
- อ่านสเปกเครื่องนี้ (การ์ดจอ NVIDIA / RAM) จาก hwtune.detect()
- เลือกโมเดลที่ดีที่สุดที่ "ลงไว้แล้ว" และ "เครื่องนี้รันไหว" (วางบนการ์ดจอได้ทั้งก้อน หรือ RAM พอสำหรับรันบน CPU)
- เครื่องอ่อนกว่า: ลดลงเป็นโมเดลเล็กเอง ไม่ค้าง ไม่ต้องตั้งค่า / เสียบ External Harddisk กับเครื่องแรงกว่า: ใช้ตัวใหญ่เอง
ผลเก็บที่ DATA_DIR/model.json (เปลี่ยนเครื่องแล้วโมเดลเปลี่ยน จะแจ้งเตือนผู้ใช้)
ตั้งเองแทน: AUTO_MODEL=false แล้วใช้ OLLAMA_MODEL ใน .env
"""
from __future__ import annotations

import json
import logging
import os
import time

import httpx

import config

log = logging.getLogger("aetium.modelpick")

# ดีที่สุด -> เล็กที่สุด: (ชื่อ, ขนาดไฟล์ GB, การ์ดจอขั้นต่ำ MB เพื่อวางทั้งก้อน, RAM ขั้นต่ำ GB ถ้ารันบน CPU อย่างเดียว (0=ไม่แนะนำ), เป็นแบบคิดได้ (ปิดการคิดให้เอง))
LADDER = (
    ("qwen3:14b", 9.3, 11000, 0, True),
    ("qwen3:8b", 5.2, 6500, 30, True),
    ("qwen3:4b-instruct", 2.5, 3500, 7, False),
    ("qwen3:1.7b", 1.4, 0, 0, True),
)
LADDER_NAMES = [m[0] for m in LADDER]
BIG = {"qwen3:14b", "qwen3:8b"}
TOTAL_GB = round(sum(m[1] for m in LADDER), 1)
_choice: dict | None = None


def installed() -> list[str] | None:
    """ชื่อโมเดลที่ลงใน Ollama แล้ว (None = ติดต่อ Ollama ไม่ได้)"""
    try:
        tags = httpx.get(f"{config.OLLAMA_URL}/api/tags", timeout=5).json().get("models") or []
    except (httpx.HTTPError, ValueError):
        return None
    out = []
    for m in tags:
        for k in ("name", "model"):
            n = m.get(k) or ""
            out.append(n)
            if n.endswith(":latest"):
                out.append(n[:-7])
    return out


def fits(spec: tuple, hw: dict) -> tuple[bool, str]:
    """เครื่องนี้รันโมเดลนี้ไหวไหม (คำนวณล้วน ทดสอบได้)"""
    _name, _size, vram_need, cpu_ram, _think = spec
    vram = max((g["vram_mb"] for g in hw.get("gpus") or []), default=0)
    ram = hw.get("ram_gb") or 0
    if not vram_need:
        return True, "โมเดลเล็กสุด รันได้ทุกเครื่อง"
    if vram >= vram_need:
        return True, f"วางบนการ์ดจอได้ทั้งก้อน ({vram / 1024:.0f} GB)"
    if vram >= vram_need * 0.8 and ram >= 15:   # ขาดนิดเดียว: แบ่งไม่กี่ชั้นไป CPU ยังเร็วพอ
        return True, f"แบ่งการ์ดจอ {vram / 1024:.0f} GB กับ RAM {ram:.0f} GB"
    if cpu_ram and ram >= cpu_ram:
        return True, f"รันบน CPU ด้วย RAM {ram:.0f} GB"
    return False, ""


def choose(hw: dict, have: list[str] | None) -> dict:
    """เลือกตัวที่ดีที่สุดที่ลงไว้และเครื่องรันไหว (have=None: ไม่รู้ว่ามีตัวไหน เลือกตามสเปกอย่างเดียว)"""
    best_fit = None
    for spec in LADDER:
        ok, why = fits(spec, hw)
        if not ok:
            continue
        best_fit = best_fit or spec[0]
        if have is None or spec[0] in have:
            return {"model": spec[0], "why": why, "think": spec[4], "best_for_pc": best_fit,
                    "missing_better": best_fit != spec[0]}
    if have:   # เครื่องอ่อนมาก หรือมีแค่โมเดลนอกรายการ: ใช้ตัวเล็กสุดที่มี
        for name in reversed(LADDER_NAMES):
            if name in have:
                return {"model": name, "why": "ใช้ตัวที่มีอยู่", "think": dict((m[0], m[4]) for m in LADDER)[name],
                        "best_for_pc": best_fit}
    return {"model": config.OLLAMA_MODEL, "why": "ไม่พบโมเดลในรายการ ใช้ค่าใน .env", "think": False, "best_for_pc": best_fit}


def _state_path():
    return config.DATA_DIR / "model.json"


def ensure(hw: dict | None = None) -> dict:
    """เรียกครั้งแรกก่อนปรับการ์ดจอ/โหลดโมเดล: ตั้ง config.OLLAMA_MODEL ให้เหมาะกับเครื่องนี้"""
    global _choice
    if _choice is not None:
        return _choice
    if not config.AUTO_MODEL or config.LLM_PROVIDER != "ollama":
        _choice = {"auto": False, "model": config.OLLAMA_MODEL}
        return _choice
    if hw is None:
        import hwtune
        hw = hwtune.detect()
    have = installed()
    if have is None:
        return {"auto": True, "model": config.OLLAMA_MODEL, "why": "ยังติดต่อ Ollama ไม่ได้"}   # ไม่จำ ลองใหม่รอบหน้า
    env_model = os.getenv("OLLAMA_MODEL", "")
    if env_model and env_model not in LADDER_NAMES and env_model in have:
        _choice = {"auto": False, "model": env_model, "why": "ใช้โมเดลที่ตั้งเองใน .env"}   # ผู้ใช้เลือกโมเดลอื่นเอง ไม่แตะ
        return _choice
    c = choose(hw, have)
    prev = {}
    try:
        prev = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    config.OLLAMA_MODEL = c["model"]
    if not os.getenv("OLLAMA_THINK") and c.get("think"):
        config.OLLAMA_THINK = "false"   # qwen3 แบบคิดได้: ปิดการคิดนาน ตอบเร็วและเรียกเครื่องมือแม่นกว่า (ตั้ง OLLAMA_THINK=true เพื่อเปิด)
    if c["model"] in BIG:   # เครื่องแรงพอสำหรับตัวใหญ่: เปิดโหมดเต็ม (เครื่องมือครบ อ่านยาว ตอบยาว) แทนโหมดสเปกต่ำ
        config.LOW_SPEC = config.LITE = False
        config.OLLAMA_MAX_OUTPUT = max(config.OLLAMA_MAX_OUTPUT, 4096)
        if not os.getenv("READ_LIMIT"):
            config.READ_LIMIT = max(config.READ_LIMIT, 20000)
    _choice = {"auto": True, **c, "hardware": {"ram_gb": hw.get("ram_gb"), "gpus": [g["name"] for g in hw.get("gpus") or []]},
               "installed": [n for n in LADDER_NAMES if n in have], "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    if prev.get("model") and prev["model"] != c["model"]:
        _choice["changed_from"] = prev["model"]
        log.info("model %s -> %s (%s)", prev["model"], c["model"], c["why"])
        _notify(prev["model"], c)
    try:
        _state_path().write_text(json.dumps(_choice, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    return _choice


def _notify(old: str, c: dict) -> None:
    try:
        import db
        for u in db.list_users():
            db.notify(u["id"], "ปรับโมเดล AI ตามเครื่องนี้",
                      f"เปลี่ยนจาก {old} เป็น {c['model']} ให้เหมาะกับเครื่องที่เปิดใช้อยู่ ({c['why']})")
    except Exception as e:  # noqa: BLE001 แจ้งเตือนไม่ได้ก็ใช้งานต่อได้
        log.info("notify failed: %s", e)


def current() -> dict:
    return _choice or {"auto": bool(config.AUTO_MODEL), "model": config.OLLAMA_MODEL}
