"""Aetium_da vinci (เดิมชื่อ Aetium Photocraft): แต่งภาพในตัว Aetium (ไม่ต้องติดตั้งโปรแกรมอื่น ใช้ Pillow)

ปรับแสง สี ขาวดำ คม เบลอ ภาพสีน้ำมัน โมเสก หมุน ย่อ/ขยาย ตัด ใส่ข้อความ ลบพื้นหลัง (พื้นเรียบ)
แนวคิด "ขั้นตอนเป็นรายการคำสั่ง + preset" และชื่อคำสั่งได้แรงบันดาลใจจาก PhotoCraft ของ ArtCraft
(github.com/storytold/photocraft, Apache-2.0 / MIT) ไม่ได้ใช้โค้ดของโปรแกรมนั้น
"""
from __future__ import annotations

import tempfile
from pathlib import Path

# ขั้นตอนที่รองรับ: ชื่อ -> (คำสั่ง PhotoCraft, ค่าเริ่มต้น)
OPS = {
    "auto": ("image.autoTone", {}),
    "auto_contrast": ("image.autoContrast", {}),
    "auto_color": ("image.autoColor", {}),
    "brightness": ("image.adjustments.brightnessContrast", {"brightness": 30}),
    "contrast": ("image.adjustments.brightnessContrast", {"contrast": 30}),
    "saturation": ("image.adjustments.hueSaturation", {"saturation": 30}),
    "hue": ("image.adjustments.hueSaturation", {"hue": 30}),
    "vibrance": ("image.adjustments.vibrance", {"vibrance": 40}),
    "bw": ("image.adjustments.blackWhite", {}),
    "invert": ("image.adjustments.invert", {}),
    "sharpen": ("filter.sharpen.unsharpMask", {"amount": 120, "radius": 1.5, "threshold": 3}),
    "blur": ("filter.blur.gaussianBlur", {"radius": 3}),
    "oil_paint": ("filter.stylize.oilPaint", {}),
    "mosaic": ("filter.pixelate.mosaic", {}),
    "emboss": ("filter.stylize.emboss", {}),
    "remove_background": ("layer.removeBackground", {}),
    "resize": ("image.imageSize", {"percent": 50}),
    "crop": ("image.crop", {}),
    "rotate_cw": ("edit.transform.rotate90Cw", {}),
    "rotate_ccw": ("edit.transform.rotate90Ccw", {}),
    "rotate_180": ("edit.transform.rotate180", {}),
    "flip": ("image.imageRotation.flipCanvasHorizontal", {}),
    "text": ("type.create", {"text": "Aetium", "size": 40, "x": 20, "y": 60, "color": "#ffffff"}),
}
PRESETS = {
    "enhance": [("auto", {}), ("vibrance", {"vibrance": 25}), ("sharpen", {"amount": 80, "radius": 1, "threshold": 2})],
    "vivid": [("vibrance", {"vibrance": 50}), ("contrast", {"contrast": 20})],
    "bw": [("bw", {}), ("contrast", {"contrast": 25})],
    "soft": [("blur", {"radius": 1.2}), ("brightness", {"brightness": 15})],
    "painting": [("oil_paint", {})],
    "cutout": [("remove_background", {})],
}
PRESET_TH = {"enhance": "ปรับภาพอัตโนมัติ", "vivid": "สีสด", "bw": "ขาวดำ", "soft": "นุ่มนวล", "painting": "ภาพสีน้ำมัน",
             "cutout": "ลบพื้นหลัง"}
def steps_from(preset: str | None, steps: list | None) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = []
    if preset:
        if preset not in PRESETS:
            raise ValueError(f"ไม่รู้จัก preset {preset} ใช้ได้: {', '.join(PRESETS)}")
        out += PRESETS[preset]
    for s in steps or []:
        if isinstance(s, str):
            s = {"op": s}
        op = s.get("op") or s.get("name")
        if op not in OPS:
            raise ValueError(f"ไม่รู้จักขั้นตอน {op} ใช้ได้: {', '.join(OPS)}")
        out.append((op, {k: v for k, v in (s.get("params") or {k: v for k, v in s.items() if k not in ("op", "name")}).items()}))
    if not out:
        raise ValueError("ต้องระบุ preset หรือ steps อย่างน้อยหนึ่งอย่าง")
    if len(out) > 12:
        raise ValueError("ขั้นตอนมากเกินไป (สูงสุด 12)")
    return out


def _pillow(src: Path, plan: list[tuple[str, dict]], out: Path) -> list[str]:
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps
    im = Image.open(src)
    im = ImageOps.exif_transpose(im).convert("RGBA")
    skipped = []
    for op, params in plan:
        p = {**OPS[op][1], **params}
        rgb = im.convert("RGB")
        if op in ("auto", "auto_contrast"):
            im = ImageOps.autocontrast(rgb, cutoff=1).convert("RGBA")
        elif op == "auto_color":
            im = ImageOps.equalize(rgb).convert("RGBA")
        elif op == "brightness":
            im = ImageEnhance.Brightness(im).enhance(1 + float(p.get("brightness", 30)) / 100)
        elif op == "contrast":
            im = ImageEnhance.Contrast(im).enhance(1 + float(p.get("contrast", 30)) / 100)
        elif op in ("saturation", "vibrance"):
            im = ImageEnhance.Color(im).enhance(1 + float(p.get("saturation", p.get("vibrance", 30))) / 100)
        elif op == "bw":
            im = ImageOps.grayscale(rgb).convert("RGBA")
        elif op == "invert":
            im = ImageOps.invert(rgb).convert("RGBA")
        elif op == "sharpen":
            im = im.filter(ImageFilter.UnsharpMask(radius=float(p.get("radius", 1.5)), percent=int(p.get("amount", 120)),
                                                   threshold=int(p.get("threshold", 3))))
        elif op == "blur":
            im = im.filter(ImageFilter.GaussianBlur(float(p.get("radius", 3))))
        elif op == "oil_paint":
            # ภาพสีน้ำมันแบบง่าย: ลดรายละเอียดด้วย mode filter แล้วเพิ่มขอบและสี
            base = rgb.filter(ImageFilter.ModeFilter(int(p.get("brush", 7)))).filter(ImageFilter.SMOOTH_MORE)
            im = ImageEnhance.Color(base.filter(ImageFilter.EDGE_ENHANCE)).enhance(1.25).convert("RGBA")
        elif op == "remove_background":
            im = _cutout(im, int(p.get("tolerance", 40)))
        elif op == "emboss":
            im = rgb.filter(ImageFilter.EMBOSS).convert("RGBA")
        elif op == "mosaic":
            w, h = im.size
            n = max(2, int(p.get("cellSize", 12)))
            im = im.resize((max(1, w // n), max(1, h // n)), Image.NEAREST).resize((w, h), Image.NEAREST)
        elif op == "resize":
            w, h = im.size
            if p.get("width"):
                nw = int(p["width"])
                nh = int(p.get("height") or round(h * nw / w))
            else:
                nw, nh = round(w * float(p.get("percent", 50)) / 100), round(h * float(p.get("percent", 50)) / 100)
            im = im.resize((max(1, nw), max(1, nh)), Image.LANCZOS)
        elif op == "crop" and p.get("width"):
            x, y = int(p.get("x", 0)), int(p.get("y", 0))
            im = im.crop((x, y, x + int(p["width"]), y + int(p["height"])))
        elif op == "rotate_cw":
            im = im.transpose(Image.ROTATE_270)
        elif op == "rotate_ccw":
            im = im.transpose(Image.ROTATE_90)
        elif op == "rotate_180":
            im = im.transpose(Image.ROTATE_180)
        elif op == "flip":
            im = ImageOps.mirror(im)
        elif op == "text":
            d = ImageDraw.Draw(im)
            size = int(p.get("size", 40))
            font = None
            for f in ("C:/Windows/Fonts/LeelawUI.ttf", "C:/Windows/Fonts/tahoma.ttf",
                      "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
                if Path(f).exists():
                    font = ImageFont.truetype(f, size)
                    break
            d.text((int(p.get("x", 20)), int(p.get("y", 20))), str(p.get("text", "")), fill=p.get("color", "#ffffff"),
                   font=font or ImageFont.load_default(), stroke_width=max(1, size // 18), stroke_fill="#000000")
        else:
            skipped.append(op)   # ต้องใช้ PhotoCraft (เช่น ลบพื้นหลัง ภาพสีน้ำมัน)
    if out.suffix.lower() in (".jpg", ".jpeg"):
        im = im.convert("RGB")
    im.save(out)
    return skipped


def _cutout(im, tol: int):
    """ลบพื้นหลังสีเรียบ: เริ่มจากขอบภาพ ไล่ลบพิกเซลที่สีใกล้พื้นหลัง (เหมาะกับภาพสินค้า/ภาพพื้นเรียบ)"""
    from collections import deque
    small = im.copy()
    small.thumbnail((512, 512))
    w, h = small.size
    px = small.convert("RGB").load()
    seen = bytearray(w * h)
    q = deque([(x, y) for x in range(w) for y in (0, h - 1)] + [(x, y) for y in range(h) for x in (0, w - 1)])
    mask = bytearray(b"\xff" * (w * h))
    while q:
        x, y = q.popleft()
        i = y * w + x
        if seen[i]:
            continue
        seen[i] = 1
        r, g, b = px[x, y]
        ok = False
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1), (x, y)):
            if 0 <= nx < w and 0 <= ny < h and (nx, ny) != (x, y):
                pr, pg, pb = px[nx, ny]
                if abs(pr - r) + abs(pg - g) + abs(pb - b) < tol:
                    ok = True
        if ok or x in (0, w - 1) or y in (0, h - 1):
            mask[i] = 0
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if 0 <= nx < w and 0 <= ny < h and not seen[ny * w + nx]:
                    pr, pg, pb = px[nx, ny]
                    if abs(pr - r) + abs(pg - g) + abs(pb - b) < tol:
                        q.append((nx, ny))
    from PIL import Image, ImageFilter
    m = Image.frombytes("L", (w, h), bytes(mask)).filter(ImageFilter.GaussianBlur(1)).resize(im.size)
    out = im.copy()
    out.putalpha(m)
    return out


def edit(data: bytes, name: str, preset: str | None = None, steps: list | None = None) -> tuple[bytes, str, list[str]]:
    """แต่งภาพ คืน (ไฟล์ PNG, ตัวที่ใช้, ขั้นตอนที่ข้ามไป)"""
    plan = steps_from(preset, steps)
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / ("in" + (Path(name).suffix.lower() or ".png"))
        src.write_bytes(data)
        out = Path(td) / "out.png"
        skipped = _pillow(src, plan, out)
        return out.read_bytes(), "Aetium_da vinci", skipped
