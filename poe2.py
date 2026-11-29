"""Path of Exile 2: วิเคราะห์ build จากผู้เล่นอื่น (poe.ninja) + Build Planner จาก Path of Building ในเครื่อง

แหล่งข้อมูล
- poe.ninja: ใช้เฉพาะ JSON API สาธารณะ (index-state, build-index-state) ไม่ข้ามการตรวจบอท (Cloudflare) ของหน้าเว็บ
  ถ้าต้องดูรายละเอียด build รายคน ให้เปิดหน้าเว็บในเบราว์เซอร์ของผู้ใช้ (browser_open) ให้ผู้ใช้ผ่านหน้าตรวจเอง
- Path of Building Community (PoE2) ในเครื่อง: อ่านไฟล์ build (.xml) ใน Documents และข้อมูลเจม Data/Gems.lua
- ทุกอย่างแคชไว้ใน DATA_DIR/poe2 เพื่อใช้ offline ได้

Path of Exile เป็นเครื่องหมายการค้าของ Grinding Gear Games, Path of Building เป็นโอเพนซอร์ส (MIT) ของ PoB Community
Aetium อ่านไฟล์ในเครื่องผู้ใช้เท่านั้น ไม่คัดลอกข้อมูลเกมไปแจกจ่าย
"""
from __future__ import annotations

import base64
import json
import os
import re
import time
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

import config

NINJA = "https://poe.ninja/poe2/api/data"
NINJA_WEB = "https://poe.ninja/poe2/builds"
CACHE_TTL = 6 * 3600
MAIN_SLOTS = ("Weapon 1", "Weapon 2", "Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Belt")
RES_CAP = 75   # ค่าต้านทานสูงสุดปกติของ PoE2

KEY_STATS = ["CombinedDPS", "TotalDPS", "FullDPS", "AverageHit", "Speed", "CritChance", "CritMultiplier", "HitChance",
             "Life", "EnergyShield", "Mana", "Spirit", "SpiritUnreserved", "TotalEHP", "Armour", "Evasion",
             "EvadeChance", "PhysicalDamageReduction", "EffectiveBlockChance", "DeflectChance",
             "FireResist", "ColdResist", "LightningResist", "ChaosResist",
             "ManaPerSecondCost", "ManaRegenRecovery", "ManaCost", "LifeRegenRecovery", "EnergyShieldRegenRecovery",
             "Str", "ReqStr", "Dex", "ReqDex", "Int", "ReqInt", "EffectiveMovementSpeedMod",
             "PhysicalMaximumHitTaken", "FireMaximumHitTaken", "ColdMaximumHitTaken", "LightningMaximumHitTaken",
             "ChaosMaximumHitTaken"]


# ---------------- แคช / เครือข่าย ----------------
def _cache_dir() -> Path:
    d = config.DATA_DIR / "poe2"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _get_json(name: str, url: str, fetch=None) -> tuple[dict, str]:
    """คืน (ข้อมูล, ที่มา) ที่มา = live / cache / cache-offline"""
    p = _cache_dir() / f"{name}.json"
    if p.exists() and time.time() - p.stat().st_mtime < CACHE_TTL:
        return json.loads(p.read_text(encoding="utf-8")), "cache"
    try:
        import netstate
        if fetch is None and not netstate.online():
            raise ConnectionError("offline")
        if fetch is None:
            import httpx
            r = httpx.get(url, timeout=20, headers={"User-Agent": "Aetium/2.6 (personal assistant)",
                                                    "Accept": "application/json"})
            r.raise_for_status()
            data = r.json()
        else:
            data = fetch(url)
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data, "live"
    except Exception as e:
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8")), "cache-offline"
        raise ConnectionError(f"ดึงข้อมูล poe.ninja ไม่ได้และยังไม่มีแคช ({type(e).__name__})") from e


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def ninja_meta(league: str = "", fetch=None) -> dict:
    """ความนิยมคลาส/ascendancy ต่อ league จาก poe.ninja (แนวโน้มด้วย)"""
    data, src = _get_json("build-index-state", f"{NINJA}/build-index-state", fetch)
    leagues = data.get("leagueBuilds") or []
    if not leagues:
        raise ValueError("poe.ninja ไม่ส่งข้อมูล build")
    pick = None
    if league:
        k = _slug(league)
        pick = next((lg for lg in leagues if k in (_slug(lg.get("leagueName")), _slug(lg.get("leagueUrl")))), None) \
            or next((lg for lg in leagues if k in _slug(lg.get("leagueName"))), None)
    pick = pick or max(leagues, key=lambda lg: lg.get("total") or 0)
    stats = sorted(pick.get("statistics") or [], key=lambda s: -(s.get("percentage") or 0))
    url = f"{NINJA_WEB}/{pick.get('leagueUrl', '')}"
    return {
        "league": pick.get("leagueName"), "league_url": pick.get("leagueUrl"), "total_characters": pick.get("total"),
        "source": src, "leagues": [lg.get("leagueName") for lg in leagues],
        "classes": [{"class": s.get("class"), "percent": round(s.get("percentage") or 0, 2),
                     "trend": s.get("trend")} for s in stats],
        "browse_url": url,
        "note": "รายละเอียด build รายคน (สกิล ไอเทม ต้นไม้) ดูได้ที่ browse_url: เปิดด้วย browser_open "
                "ถ้าเว็บมีหน้าตรวจ 'Just a moment' ให้ผู้ใช้กดผ่านเอง Aetium จะไม่ข้ามการตรวจนี้",
    }


def class_share(meta: dict, ascendancy: str) -> dict | None:
    k = _slug(ascendancy)
    for i, c in enumerate(meta.get("classes") or []):
        if _slug(c["class"]) == k:
            return {**c, "rank": i + 1, "of": len(meta["classes"])}
    return None


# ---------------- Path of Building ในเครื่อง ----------------
def pob_app_dir() -> Path | None:
    for p in [os.getenv("POB_DIR"), os.path.join(os.getenv("APPDATA", ""), "Path of Building Community (PoE2)"),
              os.path.join(os.getenv("ProgramFiles", ""), "Path of Building Community (PoE2)")]:
        if p and Path(p, "Data").is_dir():
            return Path(p)
    return None


def pob_builds_dir() -> Path | None:
    home = Path(os.getenv("USERPROFILE") or Path.home())
    for p in [os.getenv("POB_BUILDS_DIR"), home / "Documents" / "Path of Building (PoE2)" / "Builds",
              home / "OneDrive" / "Documents" / "Path of Building (PoE2)" / "Builds"]:
        if p and Path(p).is_dir():
            return Path(p)
    return None


def pob_list() -> list[dict]:
    d = pob_builds_dir()
    if not d:
        return []
    out = []
    for f in sorted(d.rglob("*.xml"), key=lambda f: -f.stat().st_mtime)[:200]:
        try:
            b = ET.parse(f).getroot().find("Build")
            out.append({"name": str(f.relative_to(d))[:-4], "class": b.get("className"),
                        "ascendancy": b.get("ascendClassName"), "level": int(b.get("level") or 0)})
        except Exception:
            continue
    return out


def decode_code(code: str) -> str:
    """แปลง build code ของ PoB (base64 url-safe + zlib) เป็น XML"""
    s = re.sub(r"\s", "", code).replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    return zlib.decompress(base64.b64decode(s)).decode("utf-8")


def encode_code(xml: str) -> str:
    return base64.b64encode(zlib.compress(xml.encode("utf-8"), 9)).decode().replace("+", "-").replace("/", "_")


def _num(v):
    try:
        f = float(v)
        return int(f) if f.is_integer() else round(f, 2)
    except (TypeError, ValueError):
        return v


def parse_build(xml: str) -> dict:
    root = ET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
    b = root.find("Build")
    if b is None:
        raise ValueError("ไม่ใช่ไฟล์ build ของ Path of Building")
    stats = {s.get("stat"): _num(s.get("value")) for s in b.findall("PlayerStat")}
    skills, main_name = [], ""
    main_idx = int(b.get("mainSocketGroup") or 1) - 1
    for i, sk in enumerate(root.iter("Skill")):   # ลำดับตรงกับ mainSocketGroup ของ PoB (นับกลุ่มว่างด้วย)
        gems = [g for g in sk.findall("Gem") if g.get("enabled", "true") == "true"
                and (g.get("nameSpec") or g.get("gemId"))]   # สกิลที่ไอเทมให้มา (ไม่มีชื่อ/เจม) ข้าม
        if not gems:
            continue
        names = [g.get("nameSpec") or g.get("variantId") or g.get("skillId") or "?" for g in gems]
        active = [n for g, n in zip(gems, names) if "SupportGem" not in (g.get("gemId") or "")]
        supports = [n for g, n in zip(gems, names) if "SupportGem" in (g.get("gemId") or "")]
        name = ", ".join(active) or names[0]
        skills.append({"skill": name, "supports": supports,
                       "level": _num(gems[0].get("level")), "quality": _num(gems[0].get("quality")),
                       "slot": sk.get("slot") or "", "label": sk.get("label") or ""})
        if i == main_idx:
            main_name = name
    items = {}
    item_text = {it.get("id"): (it.text or "").strip() for it in root.iter("Item")}
    for sl in root.iter("Slot"):
        iid = sl.get("itemId")
        if iid and iid != "0" and iid in item_text:
            lines = [ln.strip() for ln in item_text[iid].splitlines() if ln.strip()]
            rarity = next((ln.split(":", 1)[1].strip() for ln in lines if ln.lower().startswith("rarity:")), "")
            name = [ln for ln in lines if not ln.lower().startswith("rarity:")][:2]
            items[sl.get("name")] = {"name": " / ".join(name), "rarity": rarity}
    spec = root.find("Tree/Spec")
    nodes = [n for n in (spec.get("nodes") or "").split(",") if n] if spec is not None else []
    notes = (root.findtext("Notes") or "").strip()
    return {
        "class": b.get("className"), "ascendancy": b.get("ascendClassName"), "level": int(b.get("level") or 0),
        "version": b.get("targetVersion"), "stats": {k: stats[k] for k in KEY_STATS if k in stats},
        "skills": skills, "main_skill": main_name or (skills[0]["skill"] if skills else ""),
        "items": items, "empty_slots": [sl.get("name") for sl in root.iter("Slot")
                        if sl.get("itemId") in (None, "", "0") and sl.get("name") in MAIN_SLOTS],
        "passive_points": len(nodes), "notes": notes[:600],
    }


def load_build(name: str = "", code: str = "", xml: str = "") -> dict:
    if code:
        return parse_build(decode_code(code))
    if xml:
        return parse_build(xml)
    d = pob_builds_dir()
    if not d:
        raise FileNotFoundError("ไม่พบโฟลเดอร์ build ของ Path of Building (PoE2) ใน Documents "
                                "ติดตั้ง Path of Building Community (PoE2) หรือวาง build code มาแทน")
    files = sorted(d.rglob("*.xml"), key=lambda f: -f.stat().st_mtime)
    if not files:
        raise FileNotFoundError("ยังไม่มี build ที่บันทึกไว้ใน Path of Building")
    f = files[0]
    if name:
        k = name.lower().removesuffix(".xml")
        f = next((x for x in files if str(x.relative_to(d))[:-4].lower() == k), None) \
            or next((x for x in files if k in x.stem.lower()), None)
        if not f:
            raise FileNotFoundError(f"ไม่พบ build ชื่อ {name}")
    r = parse_build(f.read_text(encoding="utf-8", errors="replace"))
    r["file"] = str(f.relative_to(d))
    return r


# ---------------- ความรู้เจมจาก PoB Data/Gems.lua ----------------
_GEMS: dict | None = None


def load_gems(text: str | None = None) -> dict:
    """{ชื่อเจม: {type, tags, req}} จาก Gems.lua ของ PoB (แคชไว้ใช้ offline)"""
    global _GEMS
    if text is None and _GEMS is not None:
        return _GEMS
    cache = _cache_dir() / "gems.json"
    if text is None:
        app = pob_app_dir()
        if app and (app / "Data" / "Gems.lua").exists():
            text = (app / "Data" / "Gems.lua").read_text(encoding="utf-8", errors="replace")
        elif cache.exists():
            _GEMS = json.loads(cache.read_text(encoding="utf-8"))
            return _GEMS
        else:
            _GEMS = {}
            return _GEMS
    gems = {}
    for m in re.finditer(r'\[\"[^\"]+\"\]\s*=\s*\{(.*?)\n\t\},', text, re.S):
        body = m.group(1)
        g = lambda k: (re.search(rf'\b{k}\s*=\s*"([^"]*)"', body) or [None, ""])[1]
        n = g("name")
        if not n:
            continue
        req = {s: int((re.search(rf"\breq{s}\s*=\s*(\d+)", body) or [0, 0])[1]) for s in ("Str", "Dex", "Int")}
        gems[n] = {"type": g("gemType"), "tags": [t.strip() for t in g("tagString").split(",") if t.strip()],
                   "req": req, "support": "Support" in g("gameId") or g("gemType") == "Support"}
    if gems:
        cache.write_text(json.dumps(gems, ensure_ascii=False), encoding="utf-8")
    _GEMS = gems
    return gems


_W = {"lightning": 3, "fire": 3, "cold": 3, "chaos": 3, "physical": 3, "minion": 3, "projectile": 2, "aoe": 2,
      "melee": 2, "spell": 2, "attack": 2, "strike": 2, "slam": 2, "duration": 1, "trigger": 0, "repeatable": 1}


def _family(name: str) -> str:
    return re.sub(r"\s+(I{1,3}|IV|V)$", "", name).lower()


def suggest_supports(skill: str, used: list[str], gems: dict, limit: int = 6) -> list[str]:
    """support ที่ tag ตรงกับสกิลหลัก (ให้น้ำหนักธาตุ/ประเภท) ไม่ซ้ำตระกูลที่ใช้อยู่ ไม่ข้ามสาย spell/attack"""
    base = gems.get(skill)
    if not base:
        return []
    tags = {t.lower() for t in base["tags"]}
    is_spell = base.get("type") == "Spell" or "spell" in tags
    main_attr = max(base.get("req") or {"Int": 0}, key=lambda k: (base.get("req") or {}).get(k, 0))
    used_f = {_family(u) for u in used}
    scored = {}
    for n, g in gems.items():
        if not g.get("support") or _family(n) in used_f:
            continue
        gt = {t.lower() for t in g["tags"]}
        if (is_spell and "attack" in gt) or (not is_spell and "spell" in gt and "attack" not in gt):
            continue
        sc = sum(_W.get(t, 1) for t in tags & gt)
        if not sc:
            continue
        sc += 1 if (g.get("req") or {}).get(main_attr) else 0
        fam = _family(n)
        if fam not in scored or scored[fam][0] < sc:
            scored[fam] = (sc, n)
    return [n for sc, n in sorted(scored.values(), key=lambda x: (-x[0], x[1]))[:limit]]


# ---------------- วิเคราะห์ / วางแผน ----------------
def analyze(build: dict, meta: dict | None = None, gems: dict | None = None) -> dict:
    s, tips = build.get("stats") or {}, []

    def add(level, area, msg):
        tips.append({"level": level, "area": area, "tip": msg})

    low = [(th, s.get(f"{el}Resist")) for el, th in (("Fire", "ไฟ"), ("Cold", "น้ำแข็ง"), ("Lightning", "สายฟ้า"))
           if isinstance(s.get(f"{el}Resist"), (int, float)) and s.get(f"{el}Resist") < RES_CAP]
    if low:
        add("high" if min(v for _, v in low) < 40 else "medium", "ป้องกัน",
            "ค่าต้านทาน " + ", ".join(f"{th} {v}%" for th, v in low) + f" ยังไม่ถึง {RES_CAP}% "
            "เติมจากแหวน/เข็มขัด/รองเท้า/หมวก หรือ node ต้านทานบนต้นไม้ (สำคัญที่สุดก่อนเข้า endgame)")
    ch = s.get("ChaosResist")
    if isinstance(ch, (int, float)) and ch < 0:
        add("medium", "ป้องกัน", f"ค่าต้านทาน Chaos {ch}% ติดลบ บอสช่วงท้ายจะเจ็บมาก หาไอเทมที่มี +Chaos Resistance")
    pool = (s.get("Life") or 0) + (s.get("EnergyShield") or 0)
    lvl = build.get("level") or 1
    want = 700 + lvl * 35
    if pool and pool < want:
        add("high" if pool < want * 0.6 else "medium", "ป้องกัน",
            f"Life+ES รวม {pool} ต่ำสำหรับเลเวล {lvl} (ควรราว {want}+) เพิ่ม % Life/ES บนต้นไม้และไอเทม")
    regen = s.get("ManaRegenRecovery")
    cost = s.get("ManaPerSecondCost")
    if isinstance(cost, (int, float)) and isinstance(regen, (int, float)) and cost > regen * 1.2 and cost > 0:
        add("medium", "มานา", f"ใช้มานา {cost:.0f}/วินาที แต่ฟื้น {regen:.0f}/วินาที จะหมดมานาเร็ว "
                              "ลองเจมลดค่ามานา (Efficiency) เพิ่ม mana regen หรือใช้ขวดมานา")
    for a, th in (("Str", "Str"), ("Dex", "Dex"), ("Int", "Int")):
        have, need = s.get(a), s.get(f"Req{a}")
        if isinstance(have, (int, float)) and isinstance(need, (int, float)) and have < need:
            add("high", "ค่าสถานะ", f"{th} มี {have} แต่เจม/ไอเทมต้องการ {need} บางเจมจะใช้ไม่ได้ เติม {th} จากต้นไม้หรือไอเทม")
    sp = s.get("SpiritUnreserved")
    if isinstance(sp, (int, float)) and sp >= 30:
        add("low", "Spirit", f"ยังเหลือ Spirit {sp} ใส่ buff/aura เพิ่มได้ (เช่น Herald หรือ aura ที่เข้ากับธาตุหลัก)")
    empty = [x for x in build.get("empty_slots") or [] if not (x == "Weapon 2" and "Weapon 1" in (build.get("items") or {}))]
    if empty:
        add("medium" if len(empty) > 3 else "low", "ไอเทม",
            "ช่องที่ยังไม่ใส่ไอเทม: " + ", ".join(empty) + " (ใส่ไอเทมใน PoB ให้ครบเพื่อให้ตัวเลขตรงกับในเกม)")
    dps = max([v for v in (s.get("CombinedDPS"), s.get("TotalDPS"), s.get("FullDPS")) if isinstance(v, (int, float))] or [0])
    if isinstance(dps, (int, float)) and dps and dps < lvl * 60:
        add("medium", "ดาเมจ", f"DPS {dps:,.0f} ค่อนข้างต่ำสำหรับเลเวล {lvl} อัปอาวุธ/ไม้คทา (+level ของสกิล) "
                              "และใส่ support ที่เพิ่มดาเมจให้สกิลหลัก ถ้าตัวเลขไม่ตรงกับในเกม ตรวจว่าเลือกสกิลหลักและตั้ง Configuration ใน PoB ถูกแล้ว")
    cc = s.get("CritChance")
    if isinstance(cc, (int, float)) and 0 < cc < 15 and (s.get("CritMultiplier") or 0) > 2:
        add("low", "ดาเมจ", f"โอกาสคริติคอล {cc}% ต่ำ ลงทุน crit multiplier ยังไม่คุ้ม เน้นดาเมจพื้นฐานก่อน")
    for sk in build.get("skills") or []:
        if sk["skill"] == build.get("main_skill") and len(sk["supports"]) < 3:
            add("medium", "เจม", f"สกิลหลัก {sk['skill']} ใส่ support แค่ {len(sk['supports'])} อัน ใส่ให้เต็มช่อง")
    sugg = {}
    gems = gems if gems is not None else load_gems()
    if gems and build.get("main_skill"):
        main = next((sk for sk in build["skills"] if sk["skill"] == build["main_skill"]), None)
        if main:
            sugg = {"skill": main["skill"], "tags": gems.get(main["skill"], {}).get("tags", []),
                    "support_ideas": suggest_supports(main["skill"], main["supports"], gems)}
    pop = None
    if meta:
        pop = class_share(meta, build.get("ascendancy") or build.get("class") or "")
        if pop:
            trend = pop.get("trend")
            add("info", "เมต้า", f"{pop['class']} ถูกใช้ {pop['percent']}% ของผู้เล่น {meta['league']} "
                                f"(อันดับ {pop['rank']}/{pop['of']}{', แนวโน้ม ' + str(trend) if trend is not None else ''}) "
                                f"ดู build ยอดนิยมของสายนี้ที่ {meta['browse_url']}")
    order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    tips.sort(key=lambda t: order.get(t["level"], 9))
    return {"build": {k: build.get(k) for k in ("class", "ascendancy", "level", "main_skill", "passive_points", "file")},
            "stats": s, "tips": tips, "gem_ideas": sugg, "popularity": pop,
            "next_steps": ["แก้ข้อ high ก่อน (ป้องกัน/ค่าสถานะ) แล้วค่อยเพิ่มดาเมจ",
                           "เปรียบเทียบกับ build ยอดนิยมของ ascendancy เดียวกันบน poe.ninja",
                           "แก้ใน Path of Building แล้วบันทึก จากนั้นให้ Aetium วิเคราะห์ใหม่"]}


def plan(name: str = "", code: str = "", league: str = "", fetch=None) -> dict:
    b = load_build(name=name, code=code)
    meta = None
    try:
        meta = ninja_meta(league, fetch)
    except Exception as e:
        b["meta_error"] = str(e)
    r = analyze(b, meta)
    if b.get("meta_error"):
        r["note"] = "ออฟไลน์/ดึง poe.ninja ไม่ได้ วิเคราะห์จาก Path of Building อย่างเดียว"
    return r


def status() -> dict:
    app, bd = pob_app_dir(), pob_builds_dir()
    return {"pob_installed": bool(app), "pob_dir": str(app or ""), "builds_dir": str(bd or ""),
            "builds": pob_list()[:30], "gems_known": len(load_gems()),
            "meta_cached": (_cache_dir() / "build-index-state.json").exists()}
