"""สร้างรูปภาพในเครื่อง ฟรี (ไม่ส่งข้อความออกนอกเครื่อง)

ตัวสร้างที่รองรับ (IMAGE_PROVIDER=auto เลือกตัวที่เปิดอยู่เอง):
  - sdwebui : Stable Diffusion WebUI / Forge (เปิดด้วย --api) ที่ IMAGE_SD_URL (ค่าเริ่มต้น http://127.0.0.1:7860)
  - ollama  : โมเดลสร้างภาพของ Ollama (IMAGE_OLLAMA_MODEL เช่น x/z-image-turbo) ใน Ollama รุ่นที่รองรับ
ไม่มีตัวไหนพร้อม: คืนคำแนะนำวิธีติดตั้ง (โปรแกรมไม่ดาวน์โหลดเอง เพราะไฟล์ใหญ่หลาย GB)
"""
from __future__ import annotations

import base64
import os

import httpx

import config

SD_URL = os.getenv("IMAGE_SD_URL", "http://127.0.0.1:7860").rstrip("/")
OLLAMA_IMG = os.getenv("IMAGE_OLLAMA_MODEL", "")
PROVIDER = os.getenv("IMAGE_PROVIDER", "auto").lower()
SIZES = {"square": (768, 768), "landscape": (1024, 576), "portrait": (576, 1024)}
NEGATIVE = "lowres, blurry, bad anatomy, extra fingers, watermark, text, nsfw"


def _sd_up() -> bool:
    try:
        return httpx.get(f"{SD_URL}/sdapi/v1/sd-models", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def _ollama_image_model() -> str:
    if OLLAMA_IMG:
        return OLLAMA_IMG
    try:
        tags = httpx.get(f"{config.OLLAMA_URL}/api/tags", timeout=3).json().get("models") or []
    except (httpx.HTTPError, ValueError):
        return ""
    for m in tags:
        name = m.get("name", "")
        if any(k in name.lower() for k in ("z-image", "flux", "stable-diffusion", "sdxl", "imagegen")):
            return name
    return ""


def available() -> dict:
    sd, om = _sd_up(), _ollama_image_model()
    pick = PROVIDER if PROVIDER != "auto" else ("sdwebui" if sd else "ollama" if om else "")
    return {"provider": pick, "sdwebui": sd, "ollama_model": om}


def _sd(prompt: str, w: int, h: int, steps: int) -> bytes:
    r = httpx.post(f"{SD_URL}/sdapi/v1/txt2img", timeout=600, json={
        "prompt": prompt, "negative_prompt": NEGATIVE, "width": w, "height": h, "steps": steps, "cfg_scale": 6})
    r.raise_for_status()
    return base64.b64decode(r.json()["images"][0])


def _ollama(model: str, prompt: str, w: int, h: int) -> bytes:
    r = httpx.post(f"{config.OLLAMA_URL}/api/generate", timeout=900,
                   json={"model": model, "prompt": prompt, "stream": False, "width": w, "height": h})
    r.raise_for_status()
    d = r.json()
    img = d.get("image") or (d.get("images") or [None])[0]
    if not img:
        raise RuntimeError("Ollama รุ่นนี้ยังสร้างภาพไม่ได้ (ต้องเป็นรุ่นที่รองรับโมเดลสร้างภาพ)")
    return base64.b64decode(img)


HOWTO = ("ยังไม่มีตัวสร้างภาพในเครื่อง ติดตั้งอย่างใดอย่างหนึ่ง (ฟรี ภาพไม่ออกนอกเครื่อง):\n"
         "1) Stable Diffusion WebUI Forge (เหมาะกับการ์ดจอ 4 GB ขึ้นไป) เปิดด้วยตัวเลือก --api แล้ว Aetium จะเจอเอง\n"
         "2) ถ้า Ollama ในเครื่องรองรับโมเดลสร้างภาพ: ollama pull x/z-image-turbo (ต้องการการ์ดจอ/หน่วยความจำมาก)\n"
         "ตั้งค่าเพิ่มใน .env: IMAGE_PROVIDER, IMAGE_SD_URL, IMAGE_OLLAMA_MODEL")


def generate(prompt: str, shape: str = "square", steps: int = 20) -> tuple[bytes, str]:
    av = available()
    w, h = SIZES.get(shape, SIZES["square"])
    if av["provider"] == "sdwebui":
        return _sd(prompt, w, h, max(4, min(int(steps or 20), 40))), "Stable Diffusion WebUI"
    if av["provider"] == "ollama" and av["ollama_model"]:
        return _ollama(av["ollama_model"], prompt, w, h), av["ollama_model"]
    raise RuntimeError(HOWTO)
