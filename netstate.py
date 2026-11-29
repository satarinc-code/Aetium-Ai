"""ตรวจว่าเครื่องออนไลน์ไหม เพื่อให้ Aetium ใช้งานแบบ offline ได้ราบรื่น

OFFLINE_MODE=auto (ค่าเริ่มต้น) ตรวจเองทุก 30 วินาที / on = บังคับออฟไลน์ / off = ถือว่าออนไลน์เสมอ
เมื่อออฟไลน์: ซ่อนเครื่องมือที่ต้องใช้เน็ต (ค้นเว็บ อ่านเว็บ ค้นคว้าเชิงลึก) บอกโมเดลว่าออฟไลน์อยู่
และให้ตอบจากความรู้/ไฟล์/ความจำในเครื่อง ส่วนอื่น (แชตกับ Ollama, ไฟล์, คุณหมอPC, Aetium_da vinci, PoE2 จากแคช) ใช้ได้ปกติ
"""
from __future__ import annotations

import os
import socket
import threading
import time

TTL = 30
PROBES = [("1.1.1.1", 443), ("8.8.8.8", 53), ("208.67.222.222", 443)]
NET_TOOLS = {"search_web", "read_webpage", "deep_research", "delegate_research", "browse_page", "web_search", "web_fetch"}
_state = {"t": 0.0, "online": True}
_lock = threading.Lock()


def mode() -> str:
    m = os.getenv("OFFLINE_MODE", "auto").strip().lower()
    return m if m in ("auto", "on", "off") else "auto"


def _probe(timeout: float = 1.2) -> bool:
    for host, port in PROBES:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def online(force: bool = False) -> bool:
    m = mode()
    if m == "on":
        return False
    if m == "off":
        return True
    with _lock:
        if force or time.time() - _state["t"] > TTL:
            _state["online"] = _probe()
            _state["t"] = time.time()
        return _state["online"]


def set_state(is_online: bool) -> None:   # สำหรับทดสอบ
    _state.update(online=is_online, t=time.time())


def note() -> str:
    return ("\n\n(ตอนนี้เครื่องออฟไลน์ ไม่มีอินเทอร์เน็ต: ค้นเว็บ/อ่านเว็บไม่ได้ ให้ตอบจากความรู้ของคุณ ไฟล์และความจำในเครื่อง "
            "ถ้าข้อมูลอาจล้าสมัยให้บอกผู้ใช้ตรงๆ)")
