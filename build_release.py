"""สร้างไฟล์แจกจ่าย (รันบนเครื่องนักพัฒนา): python build_release.py [โฟลเดอร์ผลลัพธ์]

ได้ 3 ไฟล์ใน dist/:
  Aetium-Setup-<ver>.cmd   ตัวติดตั้งคลิกเดียว (ไฟล์เดียว มีโปรแกรมฝังอยู่) แจกให้เครื่องอื่นได้
  aetium-<ver>.zip         ไฟล์อัปเดต (ไม่มีบัญชีเริ่มต้น) วางคู่กับ latest.json ที่ UPDATE_URL
  latest.json              {"version","url","sha256","notes"}
บัญชีเริ่มต้นของตัวติดตั้ง: ตั้ง AETIUM_INSTALL_USER และ AETIUM_INSTALL_HASH (scrypt hash จาก auth.hash_password)
เป็นตัวแปรสภาพแวดล้อมตอน build เท่านั้น ห้ามใส่รหัสผ่านจริงในโค้ด/ไฟล์ใดๆ
ตั้ง AETIUM_UPDATE_URL ให้เครื่องที่ติดตั้งรู้ว่าจะตรวจอัปเดตที่ไหน และ AETIUM_NOTES เป็นข้อความสิ่งที่เปลี่ยน
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SKIP_DIRS = {"data", "__pycache__", ".pytest_cache", ".venv", "dist", "app.bak", ".git", "results"}
SKIP_FILES = {".env", "eval-live.log", "eval-live.err"}

CMD_HEAD = r"""@echo off
chcp 65001 >nul
title Aetium __TITLE__
set "AETIUM_SETUP=%~f0"
echo Aetium __TITLE__ __VERSION__ - installing, please wait...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$f=$env:AETIUM_SETUP; $s=[IO.File]::ReadAllText($f,[Text.Encoding]::UTF8); $a=$s.IndexOf('##'+'PS-BEGIN'); $b=$s.IndexOf('##'+'PS-END'); $c=$s.IndexOf('##'+'PAYLOAD'); $t=Join-Path $env:TEMP ('aetium-setup-'+[guid]::NewGuid().ToString('N')); New-Item -ItemType Directory -Path $t | Out-Null; [IO.File]::WriteAllText((Join-Path $t 'install.ps1'),$s.Substring($a,$b-$a),(New-Object Text.UTF8Encoding $true)); [IO.File]::WriteAllBytes((Join-Path $t 'app.zip'),[Convert]::FromBase64String(($s.Substring($c+9) -replace '[^A-Za-z0-9+/=]',''))); Expand-Archive (Join-Path $t 'app.zip') (Join-Path $t 'src') -Force; & (Join-Path $t 'install.ps1') -Source (Join-Path $t 'src\aetium'); $code=$LASTEXITCODE; Set-Location $env:TEMP; Remove-Item $t -Recurse -Force -ErrorAction SilentlyContinue; exit $code"
if errorlevel 1 (echo. & echo Setup failed - see %USERPROFILE%\Aetium\install.log & pause & exit /b 1)
timeout /t 5 >nul
exit /b 0
"""


def app_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(ROOT.rglob("*")):
            rel = p.relative_to(ROOT)
            if any(part in SKIP_DIRS for part in rel.parts) or p.name in SKIP_FILES or p.is_dir():
                continue
            data = p.read_bytes()
            if p.suffix.lower() in (".bat", ".cmd"):   # Windows ต้องการ CRLF
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            z.writestr(str(Path("aetium") / rel).replace("\\", "/"), data)
    return buf.getvalue()


def main(out: str = "dist") -> None:
    ver = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    user = os.getenv("AETIUM_INSTALL_USER", "").strip()
    h = os.getenv("AETIUM_INSTALL_HASH", "").strip()
    if h and not h.startswith(("scrypt$", "scrypt2$")):
        sys.exit("AETIUM_INSTALL_HASH ต้องเป็น scrypt hash (ห้ามใส่รหัสผ่านจริง)")
    upd = os.getenv("AETIUM_UPDATE_URL", "").strip()
    out_dir = Path(out)
    out_dir.mkdir(parents=True, exist_ok=True)
    z = app_zip()
    zname = f"aetium-{ver}.zip"
    (out_dir / zname).write_bytes(z)
    (out_dir / "latest.json").write_text(json.dumps({"version": ver, "url": zname, "sha256": hashlib.sha256(z).hexdigest(),
                                                     "notes": os.getenv("AETIUM_NOTES", "")}, ensure_ascii=False, indent=1),
                                         encoding="utf-8")
    b64 = base64.b64encode(z).decode()
    payload = "\r\n".join(b64[i:i + 76] for i in range(0, len(b64), 76))
    made = []
    # ตัวติดตั้งปกติ + ตัวติดตั้งแบบพกพา (External Harddisk) ใช้ไฟล์โปรแกรมชุดเดียวกัน
    for script, title, name in (("install.ps1", "Setup", f"Aetium-Setup-{ver}.cmd"),
                                ("portable.ps1", "Portable", f"Aetium-Portable-{ver}.cmd"),
                                ("offline.ps1", "Offline Setup", f"Aetium-Offline-Setup-{ver}.cmd")):
        ps = (ROOT / "windows" / script).read_text(encoding="utf-8-sig")
        ps = ps.replace("__ADMIN_USER__", user or "aetium").replace("__ADMIN_HASH__", h).replace("__UPDATE_URL__", upd)
        body = CMD_HEAD.replace("__VERSION__", ver).replace("__TITLE__", title).replace("\n", "\r\n") + "##PS-BEGIN\r\n" + \
            ps.replace("\r\n", "\n").replace("\n", "\r\n") + "\r\n##PS-END\r\n##PAYLOAD\r\n" + payload + "\r\n"
        out_file = out_dir / name
        out_file.write_bytes(body.replace("\r\r\n", "\r\n").encode("utf-8"))
        made.append(out_file)
    setup = made[0]
    print(f"✓ {setup} ({setup.stat().st_size // 1024} KB)\n✓ {made[1]}\n✓ {made[2]}\n✓ {out_dir / zname}\n✓ {out_dir / 'latest.json'}"
          + ("" if h else "\n! ไม่มีบัญชีเริ่มต้น (ไม่ได้ตั้ง AETIUM_INSTALL_HASH)"))


if __name__ == "__main__":
    main(*sys.argv[1:2])
