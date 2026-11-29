"""เกราะป้องกันของ Aetium (defense in depth) — สรุปสถานะทุกชั้นในที่เดียว"""
from __future__ import annotations

import os
import sys

import config


def layers(user: dict | None = None) -> list[dict]:
    out = []

    def add(n, name, on, detail, fix=""):
        out.append({"layer": n, "name": name, "on": bool(on), "detail": detail, **({"fix": fix} if fix and not on else {})})

    local = config.LOCAL_ONLY
    add(1, "เครือข่าย", local or not sys.platform == "win32",
        "เซิร์ฟเวอร์รับเฉพาะเครื่องนี้ (127.0.0.1) ตรวจ Host กัน DNS rebinding และบล็อกคำขอข้ามเว็บ (CSRF)"
        if local else "โหมดเซิร์ฟเวอร์: ตรวจ Origin กัน CSRF ควรวางหลัง HTTPS + ไฟร์วอลล์")
    hashed = (user or {}).get("pw_hash", "")
    add(2, "การเข้าสู่ระบบ", True,
        "รหัสผ่านเก็บเป็น scrypt แบบหนัก (64 MB ต่อครั้ง) ไม่มีรหัสจริงในไฟล์ใด · ผิด 5 ครั้งล็อก 15 นาทีและแจ้งเตือน · cookie แบบ HttpOnly"
        + ("" if not hashed or hashed.startswith("scrypt2$") else " (hash ของคุณจะอัปเกรดอัตโนมัติตอน login ครั้งถัดไป)"))
    add(3, "กันการชักนำ AI (prompt injection)", True,
        "เนื้อหาจากเว็บ/ไฟล์/อีเมล/MCP ถูกห่อเป็นข้อมูลไม่น่าไว้ใจ · กฎ Rule of Two · งานเสี่ยงต้องให้คุณกดยืนยันทุกครั้ง")
    try:
        import isolate
        d = isolate.detect()
        iso = d["choice"] != "builtin"
        add(4, "แยกรันสคริปต์ไม่น่าไว้ใจ", iso,
            {"windows_sandbox": "Windows Sandbox (ตัดเน็ต)", "agent_account": "บัญชีสิทธิ์ต่ำ AetiumAgent"}.get(d["choice"],
                                                                                                    "แซนด์บ็อกซ์ในตัว (ตัดเน็ต จำกัดไฟล์) แต่ยังอยู่ในบัญชีคุณ"),
            d.get("hint") or "")
    except Exception:
        add(4, "แยกรันสคริปต์ไม่น่าไว้ใจ", False, "ตรวจไม่ได้")
    try:
        import atrest
        st = atrest.status()
        add(5, "เข้ารหัสข้อมูลในเครื่อง", st["on"],
            ("ข้อมูล แชต ความจำ ไฟล์ เข้ารหัสด้วย Windows EFS (เปิดได้เฉพาะบัญชี Windows ของคุณ) · รหัสลับเข้ารหัส DPAPI อีกชั้น"
             if st["on"] else (st.get("note") or "ยังไม่ได้เข้ารหัส")),
            "เปิด Aetium ใหม่ (จะเข้ารหัสให้เองก่อนเปิดฐานข้อมูล) หรือเปิด BitLocker ถ้าเป็น Windows Home")
    except Exception:
        add(5, "เข้ารหัสข้อมูลในเครื่อง", False, "ตรวจไม่ได้")
    url = os.getenv("UPDATE_URL", "")
    add(6, "อัปเดตปลอดภัย", url.startswith("https://") or not url,
        "อัปเดตผ่าน HTTPS ตรวจ sha256 ก่อนติดตั้ง สำรองของเดิมและย้อนกลับเองถ้าพัง ไม่แตะข้อมูลและ .env")
    add(7, "บันทึกและแจ้งเตือน", True, "ทุกการใช้เครื่องมือ การ login และคำขอที่ถูกบล็อก ถูกบันทึก (audit log) และแจ้งเตือนเมื่อมีคนพยายามเข้าบัญชี")
    return out


def summary(user: dict | None = None) -> dict:
    ls = layers(user)
    return {"on": sum(x["on"] for x in ls), "total": len(ls), "layers": ls}
