"""ปรับ Aetium ให้เข้ากับเครื่องอัตโนมัติ (AUTO_TUNE=true ค่าเริ่มต้น)

ตรวจ RAM / การ์ดจอ (NVIDIA ผ่าน nvidia-smi) / ขนาดโมเดลใน Ollama แล้วเลือก
  - num_ctx: ยาวที่สุดที่ยังวางโมเดล + KV cache ไว้บนการ์ดจอได้ทั้งก้อน (เร็วกว่าแบ่งกับ CPU หลายเท่า)
  - num_gpu: บังคับใส่ทุกชั้นลงการ์ดจอเมื่อพอดี (Ollama เผื่อที่ว่างไว้มากจนวางได้แค่บางส่วน)
            ถ้าไม่พอ คำนวณจำนวนชั้นที่ใส่ได้เอง
ทำทุกครั้งที่เปิดโปรแกรม (ใช้เวลาไม่ถึง 1 วินาที) ผลเก็บที่ DATA_DIR/hardware.json เปลี่ยนเครื่อง/การ์ดจอ/โมเดลก็ปรับตามเอง
ตั้งค่าเองแทน: AUTO_TUNE=false แล้วใช้ OLLAMA_NUM_CTX / OLLAMA_NUM_GPU ใน .env
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import time

import httpx

import config

log = logging.getLogger("aetium.hwtune")
CTX_CHOICES = (8192, 6144, 4096)
COMPUTE_MB = 160     # บัฟเฟอร์คำนวณของ llama.cpp (วัดจริงบน GTX 1650 + qwen3:4b ≈ 90-130 MB)
MARGIN_MB = 200      # เผื่อหน้าจอ/เบราว์เซอร์ใช้การ์ดจอเพิ่มระหว่างใช้งาน
_plan: dict | None = None


def _ram_gb() -> float:
    try:
        if sys.platform == "win32":
            import ctypes

            class M(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("a", ctypes.c_ulonglong * 6)]
            m = M()
            m.l = ctypes.sizeof(M)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.total / 2**30
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    except Exception:
        return 0.0


def _nvidia() -> list[dict]:
    exe = shutil.which("nvidia-smi")
    if not exe and sys.platform == "win32":
        p = r"C:\Windows\System32\nvidia-smi.exe"
        exe = p if os.path.exists(p) else None
    if not exe:
        return []
    try:
        out = subprocess.run([exe, "--query-gpu=name,memory.total,memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10,
                             creationflags=0x08000000 if sys.platform == "win32" else 0).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    gpus = []
    for line in out.strip().splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) == 3 and parts[1].isdigit():
            gpus.append({"name": parts[0], "vram_mb": int(parts[1]), "used_mb": int(parts[2]) if parts[2].isdigit() else 0})
    return gpus


def detect() -> dict:
    return {"ram_gb": round(_ram_gb(), 1), "cpu_threads": os.cpu_count() or 0, "gpus": _nvidia()}


def model_info(model: str) -> dict | None:
    """ขนาดไฟล์โมเดล + โครงสร้าง (จำนวนชั้น, KV heads, ขนาด head) จาก Ollama"""
    try:
        tags = httpx.get(f"{config.OLLAMA_URL}/api/tags", timeout=5).json().get("models") or []
        size = next((m["size"] for m in tags if m["name"] == model or m["model"] == model), 0)
        show = httpx.post(f"{config.OLLAMA_URL}/api/show", json={"model": model}, timeout=10).json()
        loaded = httpx.get(f"{config.OLLAMA_URL}/api/ps", timeout=5).json().get("models") or []
    except (httpx.HTTPError, ValueError):
        return None
    mi = show.get("model_info") or {}
    arch = mi.get("general.architecture", "")

    def g(key, default=0):
        return mi.get(f"{arch}.{key}", default)
    layers = int(g("block_count"))
    heads = int(g("attention.head_count", 0) or 0)
    kv_heads = int(g("attention.head_count_kv", heads) or heads)
    head_dim = int(g("attention.key_length", 0) or ((g("embedding_length") // heads) if heads else 0))
    if not (size and layers and kv_heads and head_dim):
        return None
    return {"model": model, "size_mb": size / 2**20, "layers": layers, "kv_bytes_per_token": 2 * layers * kv_heads * head_dim * 2,
            "loaded_vram_mb": sum((m.get("size_vram") or 0) for m in loaded) / 2**20}


def plan(hw: dict, info: dict | None, ram_ctx_cap: int | None = None) -> dict:
    """เลือก num_ctx / num_gpu (คำนวณล้วน ไม่เรียกอะไรภายนอก ทดสอบได้)"""
    base_ctx = 8192 if hw["ram_gb"] >= 12 else 4096
    gpu = max(hw["gpus"], key=lambda x: x["vram_mb"]) if hw["gpus"] else None
    if not gpu or not info:
        why = "ไม่พบการ์ดจอ NVIDIA ใช้ CPU" if not gpu else "อ่านข้อมูลโมเดลจาก Ollama ไม่ได้"
        return {"num_ctx": base_ctx, "num_gpu": None, "on_gpu": "cpu" if not gpu else "auto", "why": why}
    # การ์ดจอที่โปรแกรมอื่นใช้อยู่ (ไม่นับโมเดลของ Ollama ที่โหลดค้างไว้)
    others = max(0, gpu["used_mb"] - info["loaded_vram_mb"])
    budget = gpu["vram_mb"] - others - MARGIN_MB
    kv_mb = lambda ctx: ctx * info["kv_bytes_per_token"] / 2**20  # noqa: E731
    for ctx in CTX_CHOICES:
        if ram_ctx_cap and ctx > ram_ctx_cap:
            continue
        need = info["size_mb"] + kv_mb(ctx) + COMPUTE_MB
        if need <= budget:
            return {"num_ctx": ctx, "num_gpu": 999, "on_gpu": "all", "need_mb": round(need), "budget_mb": round(budget),
                    "why": f"วางโมเดลทั้งหมดบน {gpu['name']} ได้ (ใช้ {need / 1024:.1f} จาก {budget / 1024:.1f} GB)"}
    # ใส่ได้บางส่วน: context 4096 แล้วคำนวณจำนวนชั้นเอง
    ctx = 4096
    per_layer = info["size_mb"] / (info["layers"] + 1) + kv_mb(ctx) / info["layers"]
    n = int((budget - COMPUTE_MB) // per_layer) if per_layer else 0
    n = max(0, min(info["layers"], n))
    return {"num_ctx": ctx, "num_gpu": n or None, "on_gpu": f"{n}/{info['layers'] + 1}", "budget_mb": round(budget),
            "why": f"การ์ดจอ {gpu['name']} เล็กกว่าโมเดล แบ่งใส่ {n} ชั้น ที่เหลือใช้ CPU"}


def _state_path():
    return config.DATA_DIR / "hardware.json"


def tune(force: bool = False) -> dict:
    """ตรวจเครื่อง เลือกค่า แล้วใช้กับ config ทันที คืนผลที่เลือก"""
    global _plan
    if not config.AUTO_TUNE or config.LLM_PROVIDER != "ollama":
        try:
            import modelpick
            modelpick.ensure()
        except Exception:
            pass
        return {"auto": False}
    if _plan is not None and not force:
        return _plan
    hw = detect()
    try:   # เลือกโมเดลให้เหมาะกับเครื่องนี้ก่อน แล้วค่อยปรับ context/การ์ดจอให้โมเดลนั้น
        import modelpick
        modelpick.ensure(hw)
    except Exception as e:
        log.info("model pick skipped: %s", e)
    info = model_info(config.OLLAMA_MODEL)
    p = plan(hw, info)
    fingerprint = json.dumps([hw["ram_gb"] // 1, [(g["name"], g["vram_mb"]) for g in hw["gpus"]], config.OLLAMA_MODEL])
    try:
        old = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    if old.get("fingerprint") != fingerprint:
        log.info("hardware/model changed -> retune: %s", p["why"])
    _plan = {"auto": True, **p, "hardware": hw, "model": config.OLLAMA_MODEL, "fingerprint": fingerprint,
             "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        _state_path().write_text(json.dumps(_plan, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    apply(p)
    return _plan


def apply(p: dict) -> None:
    config.OLLAMA_NUM_CTX = p["num_ctx"]
    config.OLLAMA_NUM_GPU = p.get("num_gpu")
    if not os.getenv("CONTEXT_BUDGET"):
        config.CONTEXT_BUDGET = int(p["num_ctx"] * 0.55)


def options() -> dict:
    """ค่า options ที่ส่งให้ Ollama ทุกครั้ง (ต้องเหมือนกันทุกคำขอ ไม่งั้น Ollama โหลดโมเดลใหม่)"""
    if _plan is None and not config.AUTO_TUNE and config.LLM_PROVIDER == "ollama":
        try:
            import modelpick
            modelpick.ensure()
        except Exception as e:
            log.info("model pick skipped: %s", e)
    if _plan is None and config.AUTO_TUNE and config.LLM_PROVIDER == "ollama":
        try:
            tune()   # ครั้งแรก (เช่น eval หรือปิด warmup ไว้)
        except Exception as e:
            log.info("auto tune skipped: %s", e)
    o = {"num_ctx": config.OLLAMA_NUM_CTX}
    if config.OLLAMA_NUM_GPU is not None:
        o["num_gpu"] = config.OLLAMA_NUM_GPU
    return o


def current() -> dict:
    return _plan or {"auto": bool(config.AUTO_TUNE), "num_ctx": config.OLLAMA_NUM_CTX, "num_gpu": config.OLLAMA_NUM_GPU}
