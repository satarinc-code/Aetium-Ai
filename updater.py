"""อัปเดต Aetium อัตโนมัติ

ตั้ง UPDATE_URL ใน .env ให้ชี้ไปที่ไฟล์ latest.json (https://... หรือโฟลเดอร์แชร์ \\\\server\\aetium\\latest.json)
    {"version": "2.1.0", "url": "aetium-2.1.0.zip", "sha256": "...", "notes": "สิ่งที่เปลี่ยน"}
url เป็นที่อยู่เต็มหรือชื่อไฟล์ข้าง latest.json ก็ได้ Aetium Desktop ตรวจตอนเปิดโปรแกรม (เบื้องหลัง) ถ้ามีเวอร์ชันใหม่:
ดาวน์โหลด -> ตรวจ sha256 -> สำรองของเดิมไว้ที่ app.bak -> แทนที่ไฟล์โปรแกรม (ไม่แตะ .env, .venv, ข้อมูล)
-> ติดตั้งแพ็กเกจที่เพิ่ม -> แจ้งให้เปิดโปรแกรมใหม่ ถ้าล้มเหลวจะคืนของเดิมให้
ปิดได้ด้วย AUTO_UPDATE=false · สั่งเอง: python manage.py update
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import urljoin, urlparse

log = logging.getLogger("aetium.update")
APP_DIR = Path(__file__).resolve().parent
KEEP = {".env", ".venv", "data", "app.bak", "__pycache__"}   # ไม่แทนที่/ไม่ลบตอนอัปเดต


def current_version() -> str:
    try:
        return (APP_DIR / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "0"


def _v(s: str) -> tuple:
    return tuple(int(x) if x.isdigit() else 0 for x in str(s).strip().lstrip("v").split("."))


def _read(src: str, limit: int = 300 * 1024 * 1024) -> bytes:
    p = urlparse(src)
    if p.scheme in ("http", "https"):
        if p.scheme == "http" and p.hostname not in ("127.0.0.1", "localhost"):
            raise ValueError("UPDATE_URL ต้องเป็น https (หรือโฟลเดอร์แชร์)")
        import httpx
        r = httpx.get(src, timeout=120, follow_redirects=True)
        r.raise_for_status()
        if len(r.content) > limit:
            raise ValueError("ไฟล์อัปเดตใหญ่ผิดปกติ")
        return r.content
    path = Path(p.path if p.scheme == "file" else src)
    return path.read_bytes()


def _join(base: str, ref: str) -> str:
    if "://" in ref or ref.startswith("\\\\") or Path(ref).is_absolute():
        return ref
    if "://" in base:
        return urljoin(base, ref)
    return str(Path(base).parent / ref)


def check(url: str | None = None) -> dict:
    """คืน {"current", "latest", "available", "notes"} (ไม่ดาวน์โหลดตัวโปรแกรม)"""
    url = (url or os.getenv("UPDATE_URL", "")).strip()
    cur = current_version()
    if not url:
        return {"current": cur, "available": False, "note": "ยังไม่ได้ตั้ง UPDATE_URL"}
    m = json.loads(_read(url, 1024 * 1024).decode("utf-8-sig"))
    latest = str(m.get("version", "0"))
    return {"current": cur, "latest": latest, "available": _v(latest) > _v(cur), "notes": m.get("notes", ""),
            "manifest": m, "url": url}


def _safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    root = dest.resolve()
    for info in zf.infolist():
        target = (dest / info.filename).resolve()
        if target != root and root not in target.parents:
            raise ValueError(f"ไฟล์อัปเดตมี path ไม่ปลอดภัย: {info.filename}")
    zf.extractall(dest)


def apply(url: str | None = None, pip: bool = True) -> dict:
    info = check(url)
    if not info.get("available"):
        return {"updated": False, **{k: v for k, v in info.items() if k != "manifest"}}
    m = info["manifest"]
    data = _read(_join(info["url"], m["url"]))
    digest = hashlib.sha256(data).hexdigest()
    if not m.get("sha256") or digest.lower() != str(m["sha256"]).lower():
        raise ValueError("ไฟล์อัปเดตไม่ตรงกับ sha256 ใน latest.json (ไม่ติดตั้ง)")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "u.zip").write_bytes(data)
        with zipfile.ZipFile(tmp / "u.zip") as zf:
            _safe_extract(zf, tmp / "x")
        new = tmp / "x"
        subs = [p for p in new.iterdir() if p.is_dir()]
        if not (new / "server.py").exists() and len(subs) == 1:
            new = subs[0]
        if not (new / "server.py").exists() or not (new / "VERSION").exists():
            raise ValueError("ไฟล์อัปเดตไม่ใช่โปรแกรม Aetium")
        bak = APP_DIR / "app.bak"
        shutil.rmtree(bak, ignore_errors=True)
        bak.mkdir()
        old_req = (APP_DIR / "requirements.txt").read_text(encoding="utf-8") if (APP_DIR / "requirements.txt").exists() else ""
        try:
            for item in APP_DIR.iterdir():
                if item.name not in KEEP:
                    shutil.move(str(item), str(bak / item.name))
            for item in new.iterdir():
                if item.name in KEEP:
                    continue
                (shutil.copytree if item.is_dir() else shutil.copy2)(item, APP_DIR / item.name)
        except Exception:
            # คืนของเดิม
            for item in bak.iterdir():
                dest = APP_DIR / item.name
                if dest.exists():
                    shutil.rmtree(dest) if dest.is_dir() else dest.unlink()
                shutil.move(str(item), str(dest))
            raise
    if pip and (APP_DIR / "requirements.txt").read_text(encoding="utf-8") != old_req:
        _pip_install()
    log.info("updated %s -> %s", info["current"], info["latest"])
    return {"updated": True, "from": info["current"], "to": info["latest"], "notes": info.get("notes", "")}


def _pip_install() -> None:
    reqs = [r for r in ("requirements.txt", "requirements-desktop.txt", "requirements-mcp.txt", "requirements-extra.txt")
            if (APP_DIR / r).exists()]
    args = [sys.executable.replace("pythonw.exe", "python.exe"), "-m", "pip", "install", "-q"]
    for r in reqs:
        args += ["-r", str(APP_DIR / r)]
    flags = 0x08000000 if sys.platform == "win32" else 0   # ไม่เปิดหน้าต่างดำ
    subprocess.run(args, cwd=APP_DIR, timeout=1800, creationflags=flags, check=False)


def auto(on_done=None) -> None:
    """เรียกตอนเปิดโปรแกรม: ตรวจและอัปเดตเบื้องหลัง ล้มเหลวก็เงียบ (ใช้เวอร์ชันเดิมต่อ)"""
    if os.getenv("AUTO_UPDATE", "true").lower() != "true" or not os.getenv("UPDATE_URL", "").strip():
        return
    try:
        import netstate
        if not netstate.online(force=True):   # ออฟไลน์: ไม่ต้องรออัปเดต ใช้เวอร์ชันเดิม
            return
        r = apply()
        if r.get("updated") and on_done:
            on_done(r)
    except Exception as e:  # ออฟไลน์/เซิร์ฟเวอร์อัปเดตล่ม: ไม่กระทบการใช้งาน
        log.warning("auto update failed: %s", e)
