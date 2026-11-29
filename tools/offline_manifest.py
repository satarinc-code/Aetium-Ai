"""สร้างไฟล์ Aetium-Offline-<ver>.json จากชุดฐาน (Python + ตัวรัน AI + โมเดล) + โปรแกรมเวอร์ชันนั้น (aetium-<ver>.zip)

python tools/offline_manifest.py <ชุดฐาน.json> <aetium-ver.zip> <เวอร์ชัน> <ลิงก์หน้าดาวน์โหลดชุดฐาน> <โฟลเดอร์ผลลัพธ์>
ชุดฐานสร้างใหม่เฉพาะเมื่อโมเดล/ตัวรัน AI/Python/แพ็กเกจเปลี่ยน ผู้ใช้ดาวน์โหลดไฟล์ใหญ่ครั้งเดียว เวอร์ชันถัดไปโหลดแค่ไฟล์เล็ก
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path


def build(base_json: str, app_zip: str, ver: str, base_url: str, out: str) -> Path:
    base = json.loads(Path(base_json).read_text(encoding="utf-8"))
    z = Path(app_zip)
    h = hashlib.sha256()
    with z.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    man = {**base, "version": ver, "base_version": base.get("version"), "base_url": base_url,
           "app": {"name": z.name, "size": z.stat().st_size, "sha256": h.hexdigest()}}
    p = Path(out) / f"Aetium-Offline-{ver}.json"
    p.write_text(json.dumps(man, indent=1), encoding="utf-8")
    return p


if __name__ == "__main__":
    print(build(*sys.argv[1:6]))
