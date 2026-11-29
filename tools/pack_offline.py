"""แพ็กชุดออฟไลน์ (ทุกอย่างฝังในตัว) เป็นไฟล์ tar แบ่งเป็นส่วนละไม่เกิน 1.9 GB (GitHub รับไฟล์ละไม่เกิน 2 GB)

python tools/pack_offline.py <โฟลเดอร์ที่มี Aetium\\> <โฟลเดอร์ผลลัพธ์> <เวอร์ชัน> [โมเดล,โมเดล] [ชื่อชุด]
PACK_SKIP_APP=1: ไม่ใส่ Aetium\app (ชุดฐาน = Python + ตัวรัน AI + โมเดล สร้างครั้งเดียว ใช้ซ้ำทุกเวอร์ชัน
โปรแกรมแต่ละเวอร์ชันมาจาก aetium-<ver>.zip ไฟล์เล็ก ดู tools/offline_manifest.py)
ได้ Aetium-Offline-<ver>.part01.. + Aetium-Offline-<ver>.json (ขนาดและ sha256 ของแต่ละส่วน) ให้ windows/offline.ps1 ตรวจตอนแตกไฟล์
ไม่ใส่: data/ .env __pycache__ (สร้างใหม่ที่เครื่องปลายทาง) รูปแบบ GNU (tar.exe ของ Windows อ่านชื่อไฟล์ไทยได้ แต่ PAX อ่านไม่ได้) ไม่บีบอัด เพราะไฟล์โมเดลบีบอัดแทบไม่ได้แต่ทำให้แตกไฟล์ช้า
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tarfile
from pathlib import Path

PART = 1900 * 1024 * 1024
SKIP_DIRS = {"__pycache__", ".pytest_cache", "app.bak"}


class Chunks:
    """file-like ที่เขียนต่อเนื่องแล้วตัดเป็นไฟล์ส่วนๆ เอง (ไม่ต้องมีไฟล์ tar ก้อนใหญ่ชั่วคราว)"""

    def __init__(self, out: Path, prefix: str, size: int = PART):
        self.out, self.prefix, self.size = out, prefix, size
        self.parts: list[dict] = []
        self.f = None
        self._new()

    def _new(self):
        self._close()
        name = f"{self.prefix}.part{len(self.parts) + 1:02d}"
        self.f, self.h, self.n = open(self.out / name, "wb"), hashlib.sha256(), 0
        self.parts.append({"name": name})

    def _close(self):
        if self.f:
            self.f.close()
            self.parts[-1].update(size=self.n, sha256=self.h.hexdigest())
            self.f = None

    def write(self, b) -> int:
        mv, total = memoryview(b), len(b)
        while mv:
            if self.n >= self.size:
                self._new()
            k = min(len(mv), self.size - self.n)
            self.f.write(mv[:k])
            self.h.update(mv[:k])
            self.n += k
            mv = mv[k:]
        return total

    def close(self):
        self._close()


def skip(rel: Path, skip_app: bool = False) -> bool:
    parts = rel.parts
    if skip_app and len(parts) >= 2 and parts[0] == "Aetium" and parts[1] == "app":
        return True
    if any(p in SKIP_DIRS for p in parts):
        return True
    if len(parts) >= 2 and parts[0] == "Aetium" and parts[1] in ("data", "workspace", "mode.txt"):
        return True
    return rel.name == ".env" or rel.suffix == ".pyc"


def main(src: str, out: str, ver: str, models: str = "", prefix: str = "", consume: bool = False,
         skip_app: bool = False) -> None:
    src_p, out_p = Path(src), Path(out)
    out_p.mkdir(parents=True, exist_ok=True)
    prefix = prefix or f"Aetium-Offline-{ver}"
    ch = Chunks(out_p, prefix)
    with tarfile.open(fileobj=ch, mode="w|", format=tarfile.GNU_FORMAT, encoding="utf-8") as tar:
        root = src_p / "Aetium"
        for p in sorted(root.rglob("*")):
            rel = p.relative_to(src_p)
            if skip(rel, skip_app) or p.is_dir() or p.is_symlink():
                continue
            tar.add(p, arcname=rel.as_posix(), recursive=False)
            if consume:   # CI: ลบต้นฉบับทันทีที่แพ็กแล้ว ใช้ดิสก์สูงสุดแค่ขนาดชุดเดียว
                p.unlink()
    ch.close()
    total = sum(x["size"] for x in ch.parts)
    man = {"version": ver, "total": total, "parts": ch.parts, "has_app": not skip_app,
           "models": [m for m in models.split(",") if m]}
    (out_p / f"{prefix}.json").write_text(json.dumps(man, indent=1), encoding="utf-8")
    print(f"OK {len(ch.parts)} parts, {total / 2**30:.2f} GB")


if __name__ == "__main__":
    main(*sys.argv[1:6], consume=os.getenv("PACK_CONSUME") == "1", skip_app=os.getenv("PACK_SKIP_APP") == "1")
