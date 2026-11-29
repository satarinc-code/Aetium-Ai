"""C2: รันสคริปต์ที่ไม่น่าไว้ใจ "นอกบัญชีผู้ใช้" (ธง A ของ Rule of Two: ไฟล์ดาวน์โหลด หรือโค้ดที่มาจากเว็บ/ไฟล์/MCP)

ลำดับที่เลือกใช้ (detect):
1. Windows Sandbox (.wsb) — VM ใช้แล้วทิ้ง: map เฉพาะโฟลเดอร์งาน (อ่านอย่างเดียว) + โฟลเดอร์ผลลัพธ์, ปิดเครือข่าย/คลิปบอร์ด/
   ไมค์/กล้อง/เครื่องพิมพ์ ต้องเป็น Windows 11/10 Pro/Enterprise และเปิดฟีเจอร์ Containers-DisposableClientVM แล้ว
2. บัญชีสิทธิ์ต่ำ "AetiumAgent" — รันด้วยบัญชีแยก (ไม่ใช่ผู้ดูแล ซ่อนจากหน้าล็อกอิน) อ่านไฟล์ของผู้ใช้ไม่ได้
   สร้างบัญชีต้องให้ผู้ใช้ยืนยันก่อนเสมอ (setup_agent_account ต้องอนุมัติ)
3. ถ้าไม่มีทั้งสองอย่าง: แซนด์บ็อกซ์ในตัว (sandbox.py) พร้อมหมายเหตุชัดเจนว่ายังรันในบัญชีผู้ใช้

ไม่มีส่วนไหนลดการป้องกันของเครื่อง: ไม่ปิด Defender/UAC ไม่ให้สิทธิ์ผู้ดูแลกับบัญชี AetiumAgent
"""
from __future__ import annotations

import base64
import os
import secrets
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from xml.sax.saxutils import escape

import config

AGENT_USER = "AetiumAgent"
WSB_EXE = Path(os.getenv("WINDIR", r"C:\Windows")) / "System32" / "WindowsSandbox.exe"
SB_PROCS = ("WindowsSandbox.exe", "WindowsSandboxClient.exe", "WindowsSandboxRemoteSession.exe", "WindowsSandboxServer.exe")
RUNNABLE = {".py": "python", ".ps1": "powershell", ".bat": "cmd", ".cmd": "cmd"}
BOOT_SECS = 150   # เวลาเปิด VM ของ Windows Sandbox
NO_WINDOW = 0x08000000
BUILTIN_NOTE = ("รันในแซนด์บ็อกซ์ในตัวของ Aetium (ตัดเน็ต จำกัดไฟล์/เวลา/หน่วยความจำ) แต่ยังอยู่ในบัญชีของคุณ "
                "ถ้าต้องการแยกจริง เปิด Windows Sandbox หรือสร้างบัญชี AetiumAgent ที่ ฟังก์ชัน > Security")


def _ps(cmd: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True,
                          text=True, timeout=timeout, creationflags=NO_WINDOW if sys.platform == "win32" else 0)


def _root() -> Path:
    d = config.DATA_DIR / "isolate"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------- ตรวจว่ามีอะไรใช้ได้ ----------------
def sandbox_feature() -> str:
    """enabled / disabled / unsupported"""
    if sys.platform != "win32":
        return "unsupported"
    if WSB_EXE.exists():
        return "enabled"
    try:
        r = _ps("(Get-CimInstance Win32_OptionalFeature -Filter \"Name='Containers-DisposableClientVM'\").InstallState", 30)
        return "disabled" if r.stdout.strip() in ("2", "3") else "unsupported"
    except Exception:
        return "unsupported"


def agent_exists() -> bool:
    if sys.platform != "win32":
        return False
    try:
        r = _ps(f"if (Get-LocalUser -Name '{AGENT_USER}' -ErrorAction SilentlyContinue) {{ 'yes' }}", 30)
        return r.stdout.strip() == "yes" and _cred_path().exists()
    except Exception:
        return False


_DET: dict = {"t": 0.0, "v": None}


def detect(fresh: bool = False) -> dict:
    if not fresh and _DET["v"] and time.time() - _DET["t"] < 60:
        return _DET["v"]
    _DET.update(t=time.time(), v=_detect())
    return _DET["v"]


def _detect() -> dict:
    sb = sandbox_feature()
    ag = agent_exists()
    choice = "windows_sandbox" if sb == "enabled" else "agent_account" if ag else "builtin"
    hint = ""
    if choice == "builtin":
        hint = ("เครื่องนี้เปิด Windows Sandbox ได้ (ต้องยืนยันสิทธิ์ผู้ดูแลและรีสตาร์ท 1 ครั้ง) ใช้ setup_isolation method=windows_sandbox"
                if sb == "disabled" else "สร้างบัญชีสิทธิ์ต่ำ AetiumAgent ได้ด้วย setup_isolation method=agent_account (ต้องยืนยัน)"
                if sys.platform == "win32" else "นอก Windows ใช้แซนด์บ็อกซ์ในตัว")
    return {"windows_sandbox": sb, "agent_account": ag, "choice": choice, "hint": hint}


# ---------------- เตรียมงาน ----------------
def _prepare(script_name: str, script: bytes, inputs: dict[str, bytes] | None) -> tuple[Path, Path, Path]:
    task = _root() / "tasks" / uuid.uuid4().hex[:12]
    src, out = task / "in", task / "out"
    (src / "files").mkdir(parents=True)
    out.mkdir(parents=True)
    for n, data in (inputs or {}).items():
        (src / "files" / Path(n).name).write_bytes(data)
    (src / Path(script_name).name).write_bytes(script)
    return task, src, out


def _python_dirs() -> tuple[Path, Path]:
    base = Path(sys.base_prefix)
    site = Path(sys.prefix) / "Lib" / "site-packages"
    return base, site


def _runner_cmd(script_name: str, timeout: int) -> str:
    """คำสั่งที่รันใน Windows Sandbox: คัดลอกไฟล์งานไป C:\\work (ในเครื่องเสมือน) รัน แล้วคัดลอกผลกลับ C:\\out"""
    ext = Path(script_name).suffix.lower()
    run = {"python": f'C:\\py\\python.exe -X utf8 "C:\\task\\{script_name}"',
           "powershell": f'powershell -NoProfile -ExecutionPolicy Bypass -File "C:\\task\\{script_name}"',
           "cmd": f'cmd /c "C:\\task\\{script_name}"'}[RUNNABLE[ext]]
    return "\r\n".join([
        "@echo off", "mkdir C:\\work", "xcopy C:\\task\\files C:\\work\\ /E /I /Q /Y >nul", "cd /d C:\\work",
        "set PYTHONPATH=C:\\site", "set PYTHONIOENCODING=utf-8",
        f"{run} > C:\\out\\stdout.txt 2> C:\\out\\stderr.txt",
        "echo %ERRORLEVEL% > C:\\out\\exit.tmp",
        "mkdir C:\\out\\files", "xcopy C:\\work C:\\out\\files\\ /E /I /Q /Y >nul",
        "move /y C:\\out\\exit.tmp C:\\out\\exit.txt >nul", "shutdown /s /t 1", ""])


def wsb_config(src: Path, out: Path, py: Path | None = None, site: Path | None = None, network: bool = False) -> str:
    maps = [(src, "C:\\task", True), (out, "C:\\out", False)]
    if py:
        maps.append((py, "C:\\py", True))
    if site and site.exists():
        maps.append((site, "C:\\site", True))
    folders = "".join(f"<MappedFolder><HostFolder>{escape(str(h))}</HostFolder><SandboxFolder>{s}</SandboxFolder>"
                      f"<ReadOnly>{'true' if ro else 'false'}</ReadOnly></MappedFolder>" for h, s, ro in maps)
    return ("<Configuration>"
            f"<Networking>{'Enable' if network else 'Disable'}</Networking><vGPU>Disable</vGPU>"
            "<ClipboardRedirection>Disable</ClipboardRedirection><PrinterRedirection>Disable</PrinterRedirection>"
            "<AudioInput>Disable</AudioInput><VideoInput>Disable</VideoInput><ProtectedClient>Enable</ProtectedClient>"
            f"<MappedFolders>{folders}</MappedFolders>"
            "<LogonCommand><Command>cmd /c C:\\task\\_aetium_run.cmd</Command></LogonCommand>"
            "<MemoryInMB>2048</MemoryInMB></Configuration>")


def _collect(out: Path, secs: float, how: str, timed_out: bool, skip: set | None = None) -> dict:
    rd = lambda n: (out / n).read_text("utf-8", errors="replace")[:20000] if (out / n).exists() else ""  # noqa: E731
    files = []
    fdir = out / "files"
    if fdir.exists():
        for f in sorted(fdir.rglob("*")):
            if f.is_file() and f.name not in (skip or set()) and len(files) < 10 and f.stat().st_size < 20_000_000:
                files.append((f.name, f.read_bytes()))
    code = rd("exit.txt").strip()
    return {"stdout": rd("stdout.txt"), "stderr": rd("stderr.txt"), "ok": code == "0" and not timed_out,
            "exit_code": code, "secs": round(secs, 1), "timed_out": timed_out, "files": files, "isolation": how}


def _sandbox_running() -> bool:
    try:
        r = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=20,
                           creationflags=NO_WINDOW)
        return any(p.lower() in r.stdout.lower() for p in SB_PROCS)
    except Exception:
        return False


def _kill_sandbox() -> None:
    for p in SB_PROCS:
        subprocess.run(["taskkill", "/f", "/im", p], capture_output=True, creationflags=NO_WINDOW)


def run_windows_sandbox(script_name: str, script: bytes, inputs: dict | None = None, timeout: int = 120,
                        network: bool = False) -> dict:
    if _sandbox_running():
        raise RuntimeError("มี Windows Sandbox เปิดอยู่แล้ว (เปิดได้ทีละหน้าต่าง) ปิดก่อนแล้วลองใหม่")
    task, src, out = _prepare(script_name, script, inputs)
    py, site = _python_dirs()
    (src / "_aetium_run.cmd").write_text(_runner_cmd(Path(script_name).name, timeout), encoding="utf-8")
    wsb = task / "task.wsb"
    wsb.write_text(wsb_config(src, out, py, site, network), encoding="utf-8")
    t0 = time.time()
    subprocess.Popen([str(WSB_EXE), str(wsb)], creationflags=NO_WINDOW)
    deadline = t0 + BOOT_SECS + timeout
    while time.time() < deadline and not (out / "exit.txt").exists():
        time.sleep(1.5)
    timed_out = not (out / "exit.txt").exists()
    if timed_out:
        _kill_sandbox()
    r = _collect(out, time.time() - t0, "windows_sandbox", timed_out, {Path(n).name for n in inputs or {}})
    shutil.rmtree(task, ignore_errors=True)
    return r


# ---------------- บัญชี AetiumAgent ----------------
def _cred_path() -> Path:
    return _root() / "agent.cred"


def _dpapi(data: bytes, protect: bool) -> bytes:
    """เข้ารหัสด้วย Windows DPAPI (ถอดได้เฉพาะบัญชีผู้ใช้นี้บนเครื่องนี้) ไม่เก็บรหัสเป็นข้อความธรรมดา"""
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(data, len(data))
    inp, outb = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), BLOB()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    args = (ctypes.byref(inp), "Aetium" if protect else None, None, None, None, 0x1, ctypes.byref(outb)) if protect \
        else (ctypes.byref(inp), None, None, None, None, 0x1, ctypes.byref(outb))
    if not fn(*args):
        raise OSError("DPAPI ใช้ไม่ได้")
    res = ctypes.string_at(outb.pbData, outb.cbData)
    ctypes.windll.kernel32.LocalFree(outb.pbData)
    return res


def agent_dir() -> Path:
    return Path(os.getenv("ProgramData", r"C:\ProgramData")) / "AetiumAgent"


def setup_script(password: str, py: Path, site: Path, user: str) -> str:
    """สคริปต์ (รันแบบผู้ดูแลหลังผู้ใช้ยืนยัน): สร้างบัญชีมาตรฐาน ซ่อนจากหน้าล็อกอิน ให้สิทธิ์อ่าน Python อย่างเดียว"""
    d = agent_dir()
    return "\n".join([
        "$ErrorActionPreference='Stop'",
        f"$pw = ConvertTo-SecureString '{password}' -AsPlainText -Force",
        f"if (-not (Get-LocalUser -Name '{AGENT_USER}' -ErrorAction SilentlyContinue)) {{",
        f"  New-LocalUser -Name '{AGENT_USER}' -Password $pw -Description 'Aetium: run untrusted scripts' "
        "-AccountNeverExpires -UserMayNotChangePassword | Out-Null",
        f"}} else {{ Set-LocalUser -Name '{AGENT_USER}' -Password $pw }}",
        f"Set-LocalUser -Name '{AGENT_USER}' -PasswordNeverExpires $true",
        "$k='HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\Winlogon\\SpecialAccounts\\UserList'",
        "New-Item -Path $k -Force | Out-Null",
        f"New-ItemProperty -Path $k -Name '{AGENT_USER}' -Value 0 -PropertyType DWord -Force | Out-Null",
        f"New-Item -ItemType Directory -Force -Path '{d}\\tasks' | Out-Null",
        f"icacls '{d}' /inheritance:r /grant:r 'SYSTEM:(OI)(CI)F' 'Administrators:(OI)(CI)F' '{user}:(OI)(CI)F' "
        f"'{AGENT_USER}:(OI)(CI)M' | Out-Null",
        f"icacls '{py}' /grant '{AGENT_USER}:(OI)(CI)RX' | Out-Null",
        f"icacls '{site}' /grant '{AGENT_USER}:(OI)(CI)RX' | Out-Null",
    ])


def setup_agent_account() -> dict:
    """สร้าง/ซ่อมบัญชี AetiumAgent — เรียกหลังผู้ใช้กดยืนยันเท่านั้น (เครื่องมือ setup_isolation ต้องอนุมัติ)"""
    if sys.platform != "win32":
        raise RuntimeError("ใช้ได้เฉพาะ Windows")
    pw = secrets.token_urlsafe(24) + "aA1!"
    py, site = _python_dirs()
    user = os.getenv("USERNAME", "")
    enc = base64.b64encode(setup_script(pw, py, site, user).encode("utf-16-le")).decode()
    r = _ps("$p = Start-Process powershell -Verb RunAs -WindowStyle Hidden -Wait -PassThru -ArgumentList "
            f"'-NoProfile','-EncodedCommand','{enc}'; exit $p.ExitCode", 300)
    if r.returncode != 0:
        raise RuntimeError("สร้างบัญชีไม่สำเร็จ (ผู้ใช้ไม่อนุมัติสิทธิ์ผู้ดูแล หรือ Windows ไม่อนุญาต)")
    _cred_path().write_bytes(_dpapi(pw.encode(), True))
    _DET["v"] = None
    return {"ok": True, "account": AGENT_USER, "folder": str(agent_dir()),
            "note": "สร้างบัญชีสิทธิ์ต่ำแล้ว (ไม่ใช่ผู้ดูแล ซ่อนจากหน้าล็อกอิน) รหัสผ่านสุ่มเก็บแบบเข้ารหัส DPAPI"}


def run_as_agent(script_name: str, script: bytes, inputs: dict | None = None, timeout: int = 120) -> dict:
    pw = _dpapi(_cred_path().read_bytes(), False).decode()
    task = agent_dir() / "tasks" / uuid.uuid4().hex[:12]
    (task / "work").mkdir(parents=True)
    for n, data in (inputs or {}).items():
        (task / "work" / Path(n).name).write_bytes(data)
    name = Path(script_name).name
    py, site = _python_dirs()
    kind = RUNNABLE[Path(name).suffix.lower()]
    if kind == "python":   # ชั้นป้องกันเพิ่ม: ใส่ตัวกันเน็ต/ไฟล์ของแซนด์บ็อกซ์ในตัวด้วย (บัญชีนี้ยังเข้าเน็ตได้)
        import sandbox
        (task / "work" / "_aetium_code.py").write_bytes(script)
        (task / "work" / "_aetium_main.py").write_text(
            f"import sys\nsys.path[:0] = {[str(site)]!r}\n" + sandbox.PRELUDE +
            "\n_src = _open('_aetium_code.py', encoding='utf-8').read()\n"
            "exec(compile(_src, 'code', 'exec'), {'__name__': '__main__'})\n", encoding="utf-8")
        target = task / "work" / "_aetium_main.py"
    else:
        (task / name).write_bytes(script)
        target = task / name
    exe, args = {"python": (str(py / "python.exe"), f"-X utf8 \"{target}\""),
                 "powershell": ("powershell.exe", f"-NoProfile -ExecutionPolicy Bypass -File \"{target}\""),
                 "cmd": ("cmd.exe", f"/c \"{target}\"")}[kind]
    ps = "\n".join([
        "$pw = ConvertTo-SecureString $env:AETIUM_AGENT_PW -AsPlainText -Force; Remove-Item Env:AETIUM_AGENT_PW",
        f"$c = New-Object System.Management.Automation.PSCredential('.\\{AGENT_USER}', $pw)",
        f"$env:PYTHONPATH='{site}'; $env:PYTHONIOENCODING='utf-8'",
        f"$p = Start-Process -FilePath '{exe}' -ArgumentList '{args.replace(chr(39), chr(39) * 2)}' -WorkingDirectory '{task / 'work'}' "
        f"-Credential $c -LoadUserProfile -WindowStyle Hidden -PassThru "
        f"-RedirectStandardOutput '{task / 'stdout.txt'}' -RedirectStandardError '{task / 'stderr.txt'}'",
        f"if (-not $p.WaitForExit({timeout * 1000})) {{ Stop-Process -Id $p.Id -Force; 'TIMEOUT' }} else {{ 'EXIT=' + $p.ExitCode }}"])
    t0 = time.time()
    env = {**os.environ, "AETIUM_AGENT_PW": pw}
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True,
                       env=env, timeout=timeout + 60, creationflags=NO_WINDOW)
    timed_out = "TIMEOUT" in r.stdout
    out = task / "_out"
    out.mkdir()
    for n in ("stdout.txt", "stderr.txt"):
        if (task / n).exists():
            shutil.copy(task / n, out / n)
    code = r.stdout.split("EXIT=")[-1].strip() if "EXIT=" in r.stdout else ""
    (out / "exit.txt").write_text(code or "1")
    shutil.copytree(task / "work", out / "files")
    for n in [*(inputs or {}), "_aetium_code.py", "_aetium_main.py"]:   # ไม่ส่งไฟล์ input/ตัวรันกลับเป็นผลลัพธ์
        (out / "files" / Path(n).name).unlink(missing_ok=True)
    res = _collect(out, time.time() - t0, "agent_account", timed_out)
    if r.stderr.strip() and not res["stderr"]:
        res["stderr"] = r.stderr[-2000:]
    shutil.rmtree(task, ignore_errors=True)
    return res


def enable_windows_sandbox() -> dict:
    """เปิดฟีเจอร์ Windows Sandbox (ต้องยืนยัน + สิทธิ์ผู้ดูแล + รีสตาร์ท) ไม่รีสตาร์ทให้เอง"""
    cmd = "Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All -NoRestart | Out-Null"
    enc = base64.b64encode(cmd.encode("utf-16-le")).decode()
    r = _ps("$p = Start-Process powershell -Verb RunAs -WindowStyle Hidden -Wait -PassThru -ArgumentList "
            f"'-NoProfile','-EncodedCommand','{enc}'; exit $p.ExitCode", 900)
    if r.returncode not in (0, 3010):
        raise RuntimeError("เปิด Windows Sandbox ไม่สำเร็จ (ไม่ได้อนุมัติสิทธิ์ผู้ดูแล หรือเครื่องไม่รองรับ virtualization)")
    return {"ok": True, "restart_needed": True,
            "note": "เปิด Windows Sandbox แล้ว ต้องรีสตาร์ทเครื่อง 1 ครั้งจึงจะใช้ได้ (Aetium ไม่รีสตาร์ทให้เอง บันทึกงานก่อนรีสตาร์ท)"}


# ---------------- ทางเข้า ----------------
def run(script_name: str, script: bytes, inputs: dict | None = None, timeout: int | None = None,
        prefer: str = "") -> dict:
    """รันสคริปต์ไม่น่าไว้ใจด้วยวิธีที่แยกได้ดีที่สุดที่เครื่องมี"""
    ext = Path(script_name).suffix.lower()
    if ext not in RUNNABLE:
        raise ValueError(f"รันได้เฉพาะ {', '.join(sorted(RUNNABLE))}")
    timeout = timeout or config.PYTHON_TIMEOUT
    d = detect()
    how = prefer or d["choice"]
    if how == "windows_sandbox" and d["windows_sandbox"] == "enabled":
        return run_windows_sandbox(script_name, script, inputs, timeout)
    if how in ("windows_sandbox", "agent_account") and d["agent_account"]:
        return run_as_agent(script_name, script, inputs, timeout)
    if ext != ".py":
        raise PermissionError("สคริปต์ .ps1/.bat/.cmd ที่ไม่น่าไว้ใจต้องรันใน Windows Sandbox หรือบัญชี AetiumAgent เท่านั้น "
                              + (d["hint"] or ""))
    import sandbox
    r = sandbox.run(script.decode("utf-8", errors="replace"), inputs, timeout)
    r["isolation"] = "builtin"
    r["note"] = BUILTIN_NOTE + (f" ({d['hint']})" if d["hint"] else "")
    return r
