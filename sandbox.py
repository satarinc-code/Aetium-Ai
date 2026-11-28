"""รันโค้ด Python ในแซนด์บ็อกซ์ (code interpreter) สำหรับคำนวณ วิเคราะห์ Excel/CSV ทำกราฟ และแปลงไฟล์

ชั้นป้องกัน (ลดความเสี่ยง ไม่ใช่การันตี เหมือนแซนด์บ็อกซ์ทั่วไปที่ไม่ใช้ VM):
- process แยก (python -I: ไม่อ่านตัวแปรสภาพแวดล้อม/โฟลเดอร์ผู้ใช้) ในโฟลเดอร์ชั่วคราวต่องาน ลบทิ้งเมื่อเสร็จ
- จำกัดเวลา (PYTHON_TIMEOUT) และหน่วยความจำ (PYTHON_MEMORY_MB: Windows ใช้ Job Object, Linux ใช้ RLIMIT_AS)
- ตัดเครือข่าย: socket ใช้ไม่ได้
- เปิดไฟล์ได้เฉพาะในโฟลเดอร์งาน + ไลบรารีของ Python, ห้ามรันโปรแกรมอื่น (subprocess/os.system)
- environment ว่าง ไม่มีคีย์ API
ไฟล์ที่โค้ดสร้างในโฟลเดอร์งานถูกเก็บเป็นไฟล์ให้ผู้ใช้ดาวน์โหลด รูป .png แสดงในแชต
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import config

MAX_OUT = 20000
MAX_FILES = 10

# โค้ดที่รันก่อนโค้ดของผู้ใช้ในแซนด์บ็อกซ์
PRELUDE = r'''
import builtins, io, os, sys, socket, pathlib
_WORK = os.path.realpath(os.getcwd())
_ALLOWED_READ = [os.path.realpath(p) for p in sys.path if p] + [os.path.realpath(sys.prefix), os.path.realpath(sys.base_prefix)]
def _ok(path, write):
    try:
        p = os.path.realpath(os.fspath(path))
    except TypeError:
        return True   # file descriptor
    if p == _WORK or p.startswith(_WORK + os.sep):
        return True
    if not write and any(p == a or p.startswith(a + os.sep) for a in _ALLOWED_READ):
        return True
    return False
_open = builtins.open
def _guard_open(file, mode="r", *a, **k):
    if not isinstance(file, int) and not _ok(file, any(c in mode for c in "wax+")):
        raise PermissionError(f"แซนด์บ็อกซ์: เข้าถึงได้เฉพาะไฟล์ในโฟลเดอร์งาน ({file})")
    return _open(file, mode, *a, **k)
builtins.open = _guard_open
io.open = _guard_open
def _blocked(*a, **k):
    raise PermissionError("แซนด์บ็อกซ์: ไม่อนุญาตให้ใช้เครือข่ายหรือรันโปรแกรมอื่น")
class _NoSocket(socket.socket):
    def __init__(self, *a, **k):
        _blocked()
socket.socket = _NoSocket
socket.create_connection = _blocked
socket.getaddrinfo = _blocked
for _n in ("system", "popen", "execv", "execve", "execl", "execlp", "execvp", "spawnl", "spawnv", "spawnve", "startfile",
           "fork", "kill", "remove", "unlink", "rmdir", "removedirs", "rename", "replace", "chmod", "chdir"):
    if hasattr(os, _n):
        _orig = getattr(os, _n)
        if _n in ("remove", "unlink", "rename", "replace", "chmod"):
            def _wrap(*a, _o=_orig, _name=_n, **k):
                for x in a[:2]:
                    if isinstance(x, (str, bytes, os.PathLike)) and not _ok(x, True):
                        raise PermissionError(f"แซนด์บ็อกซ์: {_name} ได้เฉพาะไฟล์ในโฟลเดอร์งาน")
                return _o(*a, **k)
            setattr(os, _n, _wrap)
        else:
            setattr(os, _n, _blocked)
import subprocess as _sp
_sp.Popen = _blocked; _sp.run = _blocked; _sp.call = _blocked; _sp.check_output = _blocked; _sp.check_call = _blocked
try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as _plt
    from matplotlib import font_manager as _fm
    for _f in ("Leelawadee UI", "Tahoma", "TH Sarabun New", "Noto Sans Thai", "Loma", "Garuda"):
        if any(_f == x.name for x in _fm.fontManager.ttflist):
            matplotlib.rcParams["font.family"] = _f
            break
except Exception:
    pass
del _n
'''


def _limit_linux(mb: int):
    def fn():
        import resource
        b = mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (b, b))
        resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))
    return fn


def _job_windows(proc: subprocess.Popen, mb: int) -> None:
    """ผูก process กับ Job Object จำกัดหน่วยความจำ และปิดทั้งต้นไม้เมื่อจบ"""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.windll.kernel32

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in ("r", "w", "o", "rb", "wb", "ob")]

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class EXT(ctypes.Structure):
        _fields_ = [("Basic", BASIC), ("Io", IO_COUNTERS), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    job = k32.CreateJobObjectW(None, None)
    info = EXT()
    # JOB_OBJECT_LIMIT_PROCESS_MEMORY | ACTIVE_PROCESS | KILL_ON_JOB_CLOSE
    info.Basic.LimitFlags = 0x100 | 0x8 | 0x2000
    info.Basic.ActiveProcessLimit = 1
    info.ProcessMemoryLimit = mb * 1024 * 1024
    k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
    h = k32.OpenProcess(0x1F0FFF, False, proc.pid)
    k32.AssignProcessToJobObject(job, h)
    k32.CloseHandle(h)
    proc._aetium_job = job   # ปิดเมื่อ process ถูกเก็บ


def _interpreter() -> tuple[str, list[str]]:
    """Windows: python.exe ใน venv เป็นตัวเรียกต่อ (สร้าง process ลูก) ซึ่ง Job Object ที่จำกัด 1 process จะบล็อก
    จึงเรียก Python ตัวจริงตรงๆ แล้วเพิ่ม site-packages ของ venv ให้เอง (-I ไม่อ่าน PYTHONPATH)"""
    import site
    exe = sys.executable
    if sys.platform == "win32":
        exe = getattr(sys, "_base_executable", None) or exe
        if exe.lower().endswith("pythonw.exe") and Path(exe[:-5] + ".exe").exists():
            exe = exe[:-5] + ".exe"
    paths = [p for p in site.getsitepackages() if Path(p).is_dir() and "site-packages" in p.replace("\\", "/")]
    return exe, paths


def run(code: str, inputs: dict[str, bytes] | None = None, timeout: int | None = None,
        memory_mb: int | None = None) -> dict:
    """คืน {stdout, stderr, ok, secs, files: [(name, bytes)], timed_out}"""
    timeout = timeout or config.PYTHON_TIMEOUT
    memory_mb = memory_mb or config.PYTHON_MEMORY_MB
    with tempfile.TemporaryDirectory(prefix="aetium-py-") as work:
        wd = Path(work)
        for name, data in (inputs or {}).items():
            (wd / Path(name).name).write_bytes(data)
        before = {p.name for p in wd.iterdir()}
        (wd / "_aetium_code.py").write_text(code, encoding="utf-8")
        exe, paths = _interpreter()
        (wd / "_aetium_main.py").write_text(
            f"import sys\nsys.path[:0] = {paths!r}\n" + PRELUDE + "\n_src = _open('_aetium_code.py', encoding='utf-8').read()\nos.unlink('_aetium_code.py')\n"
            "import ast as _ast\n_t = _ast.parse(_src, 'code')\n_g = {'__name__': '__main__'}\n"
            "_last = _t.body.pop() if _t.body and isinstance(_t.body[-1], _ast.Expr) else None\n"
            "exec(compile(_t, 'code', 'exec'), _g)\n"
            "if _last is not None:\n"   # บรรทัดสุดท้ายเป็นนิพจน์ (ลืม print): แสดงผลแบบ Jupyter
            "    _v = eval(compile(_ast.Expression(_last.value), 'code', 'eval'), _g)\n"
            "    if _v is not None: print(repr(_v))\n", encoding="utf-8")
        env = {"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "MPLBACKEND": "Agg", "MPLCONFIGDIR": str(wd / "_aetium_mpl")}
        for k in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH"):
            if os.getenv(k):
                env[k] = os.environ[k] if k != "TEMP" and k != "TMP" else work
        kw: dict = {}
        if sys.platform != "win32":
            kw["preexec_fn"] = _limit_linux(memory_mb)
        else:
            kw["creationflags"] = 0x08000000   # CREATE_NO_WINDOW
        t0 = time.time()
        proc = subprocess.Popen([exe, "-I", "-X", "utf8", "_aetium_main.py"], cwd=work, env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
        if sys.platform == "win32":
            try:
                _job_windows(proc, memory_mb)
            except Exception:
                pass
        timed_out = False
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
            timed_out = True
        files = []
        for p in sorted(wd.iterdir()):
            if p.name in before or p.name.startswith("_aetium_") or not p.is_file():
                continue
            if len(files) < MAX_FILES and p.stat().st_size <= 20 * 1024 * 1024:
                files.append((p.name, p.read_bytes()))
        err_text = err.decode("utf-8", "replace")
        err_text = err_text.replace(str(wd), ".")
        lines = err_text.splitlines()
        if "Traceback" in err_text:   # ตัดบรรทัดของตัวห่อออก ให้เห็นเฉพาะโค้ดของผู้ใช้
            keep, skip = [], False
            for ln in lines:
                if "_aetium_main.py" in ln:
                    skip = True
                    continue
                if skip and ln.startswith("    "):
                    continue
                skip = False
                keep.append(ln)
            err_text = "\n".join(keep)
        return {"ok": proc.returncode == 0 and not timed_out, "secs": round(time.time() - t0, 2),
                "stdout": out.decode("utf-8", "replace")[-MAX_OUT:], "stderr": err_text[-6000:],
                "timed_out": timed_out, "files": files}


def summarize(r: dict) -> dict:
    out = {"ok": r["ok"], "secs": r["secs"], "stdout": r["stdout"]}
    if r["stderr"].strip():
        out["stderr"] = r["stderr"]
    if r["ok"] and not r["stdout"].strip() and not r["files"]:
        out["note"] = "โค้ดรันสำเร็จแต่ไม่มีผลลัพธ์ ต้อง print() ค่าที่ต้องการแล้วรันใหม่ ห้ามเดาผลเอง"
    if r["timed_out"]:
        out["error"] = f"เกินเวลา {config.PYTHON_TIMEOUT} วินาที"
    return out


__all__ = ["run", "summarize", "json"]
