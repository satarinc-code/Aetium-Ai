"""ตรวจลิงก์/ข้อความ/อีเมลว่าน่าจะหลอกลวง (phishing) ไหม โดยไม่เปิดลิงก์

ดูจากลักษณะเท่านั้น (heuristics): punycode, โดเมนเลียนแบบแบรนด์, IP แทนชื่อ, http ไม่เข้ารหัส,
ลิงก์ย่อ, TLD ที่มักใช้หลอก, @ ใน URL, ซับโดเมนซ้อนยาว, คำเร่งรีบ/ขอรหัส OTP/ข้อมูลบัญชี
ผลเป็นคะแนนความเสี่ยง ไม่ใช่คำตัดสิน 100%
"""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

URL_RX = re.compile(r"(?:https?://|www\.)[^\s<>\"'()]+", re.I)
BRANDS = {
    "kasikornbank": "kasikornbank.com", "kbank": "kasikornbank.com", "scb": "scb.co.th", "krungthai": "krungthai.com",
    "bangkokbank": "bangkokbank.com", "krungsri": "krungsri.com", "ttbbank": "ttbbank.com", "gsb": "gsb.or.th",
    "truemoney": "truemoney.com", "promptpay": "", "kerry": "th.kerryexpress.com", "thailandpost": "thailandpost.co.th",
    "flash": "flashexpress.com", "shopee": "shopee.co.th", "lazada": "lazada.co.th", "line": "line.me",
    "facebook": "facebook.com", "google": "google.com", "microsoft": "microsoft.com", "office365": "microsoft.com",
    "outlook": "outlook.com", "apple": "apple.com", "icloud": "icloud.com", "paypal": "paypal.com", "netflix": "netflix.com",
    "amazon": "amazon.com", "rd.go.th": "rd.go.th", "revenue": "rd.go.th", "pea": "pea.co.th", "mea": "mea.or.th",
}
SHORTENERS = {"bit.ly", "tinyurl.com", "t.co", "goo.gl", "cutt.ly", "is.gd", "ow.ly", "rebrand.ly", "shorturl.at",
              "rb.gy", "s.id", "t.ly", "lnkd.in", "buff.ly", "tiny.cc"}
RISKY_TLD = {"zip", "mov", "top", "xyz", "icu", "click", "link", "work", "rest", "cam", "monster", "quest", "cfd", "sbs",
             "lol", "buzz", "gq", "cf", "tk", "ml", "ga", "support", "help", "live", "online", "site", "shop"}
URGENT = re.compile(r"ด่วน|ภายใน\s*\d+\s*(ชั่วโมง|ชม|นาที)|ระงับ|ถูกล็อก|บัญชี(ของคุณ)?(จะ)?ถูก|ยืนยันตัวตน|ยืนยันบัญชี|"
                    r"รหัส\s*otp|otp|รหัสผ่าน|เลขบัตร|เลขบัญชี|คืนเงิน|ได้รับรางวัล|ถูกรางวัล|ค้างชำระ|พัสดุ(ตกค้าง|ถูกระงับ)|"
                    r"ค่าปรับ|เงินกู้|โอนเงิน|urgent|suspend|verify your|confirm your|password|refund|you won|invoice overdue", re.I)
CONFUSABLE = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b", "@": "a", "$": "s"})


def _host(url: str) -> tuple[str, object]:
    u = urlsplit(url if re.match(r"https?://", url, re.I) else "http://" + url)
    return (u.hostname or "").lower().rstrip("."), u


def check_url(url: str) -> dict:
    host, u = _host(url)
    flags: list[str] = []
    score = 0

    def add(points: int, why: str):
        nonlocal score
        score += points
        flags.append(why)
    if not host:
        return {"url": url, "score": 0, "level": "unknown", "flags": ["อ่านโดเมนไม่ได้"]}
    if u.scheme == "http":
        add(1, "ใช้ http ไม่เข้ารหัส")
    if "@" in (u.netloc or ""):
        add(3, "มี @ ใน URL (ส่วนหน้า @ หลอกตา โดเมนจริงคือส่วนหลัง)")
    try:
        ipaddress.ip_address(host)
        add(3, "ใช้เลข IP แทนชื่อเว็บ")
    except ValueError:
        pass
    labels = host.split(".")
    if any(x.startswith("xn--") for x in labels):
        add(3, "โดเมน punycode (xn--) อาจใช้ตัวอักษรหน้าตาเหมือนเพื่อหลอก")
    if host in SHORTENERS:
        add(2, "เป็นลิงก์ย่อ ไม่เห็นปลายทางจริง")
    tld = labels[-1] if labels else ""
    if tld in RISKY_TLD:
        add(1, f"นามสกุลโดเมน .{tld} มักถูกใช้หลอกลวง")
    if len(labels) >= 5:
        add(1, "ซับโดเมนซ้อนหลายชั้น")
    if host.replace("xn--", "").count("-") >= 3:
        add(1, "ชื่อโดเมนมีขีดหลายตัว")
    norm = host.translate(CONFUSABLE)
    tokens = set(re.split(r"[.-]", norm))
    for brand, real in BRANDS.items():
        if not real:
            continue
        real_root = ".".join(real.split(".")[-3:]) if real.endswith(".th") else ".".join(real.split(".")[-2:])
        is_real = host == real or host.endswith("." + real) or host == real_root or host.endswith("." + real_root)
        if is_real:
            continue
        # ชื่อสั้น (line, scb, pea) ต้องเป็นคำทั้งคำ ไม่งั้น online/pineapple จะโดนด้วย
        if (brand in tokens) if len(brand) < 6 else (brand in norm.replace("-", "").replace(".", "")):
            add(3, f"อ้างชื่อ {brand} แต่ไม่ใช่โดเมนจริง ({real})")
            break
    path = (u.path or "") + "?" + (u.query or "")
    if re.search(r"login|signin|verify|account|update|secure|wallet|otp|confirm", path, re.I) and score:
        add(1, "เส้นทางลิงก์ชวนให้ล็อกอิน/ยืนยันบัญชี")
    if re.search(r"\.(exe|scr|apk|bat|cmd|js|vbs|msi|iso|zip|rar)(\?|$)", u.path or "", re.I):
        add(2, "ลิงก์ดาวน์โหลดไฟล์ที่รันได้/บีบอัด")
    level = "high" if score >= 4 else "medium" if score >= 2 else "low"
    return {"url": url, "domain": host, "score": score, "level": level, "flags": flags}


def check(text: str) -> dict:
    text = text or ""
    urls = list(dict.fromkeys(URL_RX.findall(text)))[:20]
    if not urls and re.fullmatch(r"[\w.-]+\.[a-z]{2,}(/\S*)?", text.strip(), re.I):
        urls = [text.strip()]
    links = [check_url(x.rstrip(".,;:!?")) for x in urls]
    words = sorted({m.group(0).lower() for m in URGENT.finditer(text)})[:8]
    worst = max((x["score"] for x in links), default=0) + (2 if len(words) >= 2 else 1 if words else 0)
    level = "high" if worst >= 4 else "medium" if worst >= 2 else "low"
    th = {"high": "เสี่ยงสูง น่าจะหลอกลวง อย่ากดลิงก์/อย่ากรอกข้อมูล", "medium": "น่าสงสัย ตรวจสอบกับช่องทางทางการก่อน",
          "low": "ไม่พบสัญญาณชัดเจน แต่ยังควรระวัง"}[level]
    return {"level": level, "verdict": th, "links": links, "pressure_words": words,
            "advice": ["อย่าให้รหัส OTP/รหัสผ่านกับใคร ธนาคารและหน่วยงานไม่ขอทางลิงก์/แชต",
                       "เข้าเว็บเองโดยพิมพ์ชื่อเว็บจริง หรือโทรเบอร์ทางการบนบัตร/เว็บไซต์",
                       "ถ้ากรอกข้อมูลไปแล้ว: เปลี่ยนรหัสผ่าน แจ้งธนาคารอายัด และแจ้งตำรวจไซเบอร์ 1441"],
            "note": "ตรวจจากรูปแบบเท่านั้น ไม่ได้เปิดลิงก์"}
