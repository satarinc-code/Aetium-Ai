"""2.6: PoE2 Build Analyzer/Planner, offline mode, C2 แยกรันสคริปต์ไม่น่าไว้ใจ"""
import json
import os
import re
import time

import pytest

import isolate
import netstate
import poe2

XML = """<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2>
 <Build level="64" className="Sorceress" ascendClassName="Disciple of Varashta" mainSocketGroup="1" targetVersion="0_1">
  <PlayerStat value="1578.7" stat="CombinedDPS"/><PlayerStat value="901" stat="Life"/><PlayerStat value="0" stat="EnergyShield"/>
  <PlayerStat value="-42" stat="FireResist"/><PlayerStat value="75" stat="ColdResist"/><PlayerStat value="60" stat="LightningResist"/>
  <PlayerStat value="-10" stat="ChaosResist"/><PlayerStat value="113.9" stat="ManaPerSecondCost"/><PlayerStat value="28.9" stat="ManaRegenRecovery"/>
  <PlayerStat value="130" stat="Int"/><PlayerStat value="157" stat="ReqInt"/><PlayerStat value="40" stat="SpiritUnreserved"/>
 </Build>
 <Tree activeSpec="1"><Spec nodes="1,2,3,4"/></Tree>
 <Skills><SkillSet id="1"><Skill enabled="true">
  <Gem nameSpec="Spark" gemId="Metadata/Items/Gems/SkillGemSpark" level="20" quality="0" enabled="true"/>
  <Gem nameSpec="Unleash" gemId="Metadata/Items/Gems/SupportGemUnleash" level="1" enabled="true"/>
 </Skill></SkillSet></Skills>
 <Items><Item id="1">Rarity: RARE
Doom Band
Sapphire Ring</Item>
  <Slot name="Ring 1" itemId="1"/><Slot name="Helmet" itemId="0"/><Slot name="Weapon 2 Swap" itemId="0"/></Items>
</PathOfBuilding2>"""

GEMS_LUA = """return {
	["Metadata/Items/Gems/SkillGemSpark"] = {
		name = "Spark",
		gameId = "Metadata/Items/Gems/SkillGemSpark",
		gemType = "Spell",
		tagString = "Projectile, Lightning, Duration",
		reqInt = 100,
	},
	["Metadata/Items/Gems/SupportGemA"] = {
		name = "Lightning Boost I",
		gameId = "Metadata/Items/Gems/SupportGemA",
		gemType = "Support",
		tagString = "Lightning",
		reqInt = 10,
	},
	["Metadata/Items/Gems/SupportGemB"] = {
		name = "Heavy Swing",
		gameId = "Metadata/Items/Gems/SupportGemB",
		gemType = "Support",
		tagString = "Attack, Projectile, Lightning",
		reqStr = 10,
	},
	["Metadata/Items/Gems/SupportGemUnleash"] = {
		name = "Unleash",
		gameId = "Metadata/Items/Gems/SupportGemUnleash",
		gemType = "Support",
		tagString = "Lightning, Duration",
	},
}"""

META = {"leagueBuilds": [
    {"leagueName": "Standard", "leagueUrl": "standard", "total": 900, "statistics": [{"class": "Titan", "percentage": 50}]},
    {"leagueName": "Runes of Aldur", "leagueUrl": "runesofaldur", "total": 124138, "statistics": [
        {"class": "Spirit Walker", "percentage": 24.53, "trend": 1},
        {"class": "Disciple of Varashta", "percentage": 4.35, "trend": -1}]}]}


def test_parse_build_and_code_roundtrip():
    b = poe2.parse_build(XML)
    assert b["class"] == "Sorceress" and b["ascendancy"] == "Disciple of Varashta" and b["level"] == 64
    assert b["main_skill"] == "Spark" and b["skills"][0]["supports"] == ["Unleash"]
    assert b["items"]["Ring 1"]["rarity"] == "RARE" and "Doom Band" in b["items"]["Ring 1"]["name"]
    assert b["empty_slots"] == ["Helmet"]          # ช่องสำรอง (Swap) ไม่นับ
    assert b["passive_points"] == 4
    assert poe2.parse_build(poe2.decode_code(poe2.encode_code(XML)))["main_skill"] == "Spark"


def test_analyze_priorities_and_meta():
    meta = poe2.ninja_meta("aldur", fetch=lambda u: META)
    assert meta["league"] == "Runes of Aldur" and meta["browse_url"].endswith("/runesofaldur")
    assert meta["classes"][0]["class"] == "Spirit Walker"
    r = poe2.analyze(poe2.parse_build(XML), meta, gems={})
    text = " ".join(t["tip"] for t in r["tips"])
    assert r["tips"][0]["level"] == "high"
    assert "ไฟ -42%" in text and "สายฟ้า 60%" in text and "น้ำแข็ง" not in text   # รวมเป็นข้อเดียว เฉพาะตัวที่ขาด
    assert "Chaos" in text and "Int มี 130" in text and "มานา" in text and "Spirit 40" in text
    assert r["popularity"]["percent"] == 4.35 and r["popularity"]["rank"] == 2


def test_meta_offline_uses_cache(monkeypatch):
    poe2.ninja_meta("", fetch=lambda u: META)
    p = poe2._cache_dir() / "build-index-state.json"
    old = time.time() - poe2.CACHE_TTL - 10
    os.utime(p, (old, old))

    def boom(u):
        raise OSError("no network")
    m = poe2.ninja_meta("", fetch=boom)
    assert m["source"] == "cache-offline" and m["league"] == "Runes of Aldur"   # league ที่คนเล่นมากสุด


def test_gem_knowledge_suggests_matching_supports():
    gems = poe2.load_gems(GEMS_LUA)
    assert gems["Spark"]["tags"] == ["Projectile", "Lightning", "Duration"] and gems["Spark"]["req"]["Int"] == 100
    ideas = poe2.suggest_supports("Spark", ["Unleash"], gems)
    assert ideas == ["Lightning Boost I"]     # ไม่แนะนำ support สาย attack ให้ spell และไม่ซ้ำที่ใช้อยู่


def test_poe2_plan_api_with_code(login):
    c = login()
    r = c.post("/api/poe2/plan", json={"code": poe2.encode_code(XML)})
    assert r.status_code == 200, r.text
    assert r.json()["build"]["main_skill"] == "Spark"
    assert c.post("/api/poe2/plan", json={"code": "not-a-code"}).status_code == 400


def test_poe2_routing_and_tools():
    import agent
    import tools
    for q in ["ช่วยวิเคราะห์ build path of exile 2 ของฉันหน่อย", "pob build planner"]:
        assert next(n for n, rx in agent.HINT_RULES if re.search(rx, q, re.I)) == "poe2_plan", q
    assert next(n for n, rx in agent.HINT_RULES if re.search(rx, "ดู poe.ninja ว่าคลาสไหนนิยม", re.I)) == "poe2_meta"
    names = {t["name"] for t in tools.TOOLS}
    assert {"poe2_meta", "poe2_builds", "poe2_plan", "isolation_status", "run_untrusted_script", "setup_isolation"} <= names
    assert {"run_untrusted_script", "setup_isolation"} <= tools.NEEDS_APPROVAL


def test_offline_hides_web_tools(monkeypatch):
    import agent
    import db
    from tools import Ctx
    monkeypatch.setattr(agent.config, "LLM_PROVIDER", "ollama")
    user = db.get_user_by_name("admin") if hasattr(db, "get_user_by_name") else {"id": 1, "username": "admin"}
    ctx = Ctx(user=user)
    monkeypatch.setenv("OFFLINE_MODE", "on")
    names = {t["name"] for t in agent.tools_list(ctx)}
    assert "search_web" not in names and "read_webpage" not in names and "poe2_plan" in names
    assert not netstate.online()
    monkeypatch.setenv("OFFLINE_MODE", "off")
    assert netstate.online() and "search_web" in {t["name"] for t in agent.tools_list(ctx)}


def test_health_reports_offline(app_client, monkeypatch):
    monkeypatch.setenv("OFFLINE_MODE", "on")
    r = app_client.get("/health").json()
    assert r["online"] is False and r["offline_mode"] == "on"


# ---------------- C2 ----------------
def test_wsb_config_is_locked_down(tmp_path):
    x = isolate.wsb_config(tmp_path / "in", tmp_path / "out", tmp_path / "py", None)
    assert "<Networking>Disable</Networking>" in x and "<ClipboardRedirection>Disable</ClipboardRedirection>" in x
    assert re.search(r"<HostFolder>[^<]*in</HostFolder><SandboxFolder>C:\\task</SandboxFolder><ReadOnly>true", x)
    assert re.search(r"<HostFolder>[^<]*out</HostFolder><SandboxFolder>C:\\out</SandboxFolder><ReadOnly>false", x)
    assert re.search(r"C:\\py</SandboxFolder><ReadOnly>true", x)
    assert x.count("<MappedFolder>") == 3       # ไม่ map โฟลเดอร์ผู้ใช้อื่น
    cmd = isolate._runner_cmd("a.py", 60)
    assert "C:\\py\\python.exe" in cmd and "exit.txt" in cmd and "shutdown /s" in cmd


def test_agent_setup_script_is_least_privilege(tmp_path):
    s = isolate.setup_script("pw", tmp_path / "py", tmp_path / "site", "me")
    assert "New-LocalUser" in s and "SpecialAccounts" in s
    assert "Administrators -Member" not in s and "Add-LocalGroupMember" not in s   # ไม่ให้สิทธิ์ผู้ดูแล
    assert "(OI)(CI)RX" in s                                                      # Python อ่านอย่างเดียว


def test_detect_falls_back_to_builtin_with_note(monkeypatch):
    monkeypatch.setattr(isolate, "_detect", lambda: {"windows_sandbox": "unsupported", "agent_account": False,
                                                      "choice": "builtin", "hint": ""})
    r = isolate.run("a.py", b"print(6*7)", timeout=30) if isolate.detect(fresh=True) else None
    assert r["isolation"] == "builtin" and r["stdout"].strip() == "42" and "บัญชีของคุณ" in r["note"]
    with pytest.raises(PermissionError):
        isolate.run("a.ps1", b"Write-Host hi")
    with pytest.raises(ValueError):
        isolate.run("a.exe", b"MZ")


def test_run_python_tainted_goes_through_isolation(monkeypatch):
    import tools
    from tools import Ctx
    called = {}

    def fake_run(name, script, inputs=None, timeout=None, prefer=""):
        called["name"] = name
        return {"stdout": "ok\n", "stderr": "", "ok": True, "secs": 1, "files": [], "timed_out": False,
                "isolation": "windows_sandbox"}
    monkeypatch.setattr(isolate, "run", fake_run)
    out, err = tools.run_tool("run_python", {"code": "print('ok')"}, Ctx(user={"id": 1}, tainted=True))
    assert not err and json.loads(out)["isolation"] == "windows_sandbox" and called["name"] == "code.py"
    called.clear()
    out, err = tools.run_tool("run_python", {"code": "print(1)"}, Ctx(user={"id": 1}))
    assert not err and not called                 # รอบปกติ (ไม่มีข้อมูลภายนอก) ใช้แซนด์บ็อกซ์ในตัวตามเดิม


def test_game_icon_local_only(login):
    import io
    from PIL import Image
    c = login()
    assert c.get("/api/games/icon/poe2").status_code == 404          # ไม่มีรูปในโปรแกรม ใช้ตราที่วาดเอง
    b = io.BytesIO(); Image.new("RGBA", (800, 400), (200, 50, 50, 255)).save(b, "PNG")
    assert c.post("/api/games/icon/poe2", files={"f": ("x.png", b.getvalue(), "image/png")}).status_code == 200
    r = c.get("/api/games/icon/poe2")
    assert r.status_code == 200 and Image.open(io.BytesIO(r.content)).size == (512, 256)
    assert c.post("/api/games/icon/other", files={"f": ("x.png", b.getvalue(), "image/png")}).status_code == 404
    assert c.post("/api/games/icon/poe2", files={"f": ("x.png", b"nope", "image/png")}).status_code == 400


# ---------------- เกราะป้องกัน ----------------
def test_password_hash_strong_and_legacy_upgrade(login, make_user):
    import hashlib
    import secrets as _s
    import auth
    import db
    h = auth.hash_password("correct-horse-1")
    assert h.startswith("scrypt2$65536$8$1$") and auth.verify_password("correct-horse-1", h)
    assert not auth.verify_password("wrong-pass-123", h)
    salt = _s.token_bytes(16)   # hash แบบเดิม (2.0–2.6.4) ยังเข้าได้ และถูกอัปเกรดตอน login
    old = f"scrypt${salt.hex()}${hashlib.scrypt(b'correct-horse-1', salt=salt, n=2**14, r=8, p=1).hex()}"
    assert auth.verify_password("correct-horse-1", old) and auth.needs_rehash(old)
    u, _ = make_user()
    db.update_user(u["id"], pw_hash=old)
    from fastapi.testclient import TestClient
    import server
    c = TestClient(server.app)
    assert c.post("/api/login", json={"username": u["username"], "password": "correct-horse-1"}).status_code == 200
    assert db.user_by_id(u["id"])["pw_hash"].startswith("scrypt2$")


def test_cross_origin_and_host_guard(app_client, monkeypatch):
    import config
    r = app_client.post("/api/login", json={"username": "x", "password": "y"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert app_client.post("/api/login", json={"username": "x", "password": "y"},
                           headers={"Origin": "http://testserver"}).status_code == 401   # หน้าเดียวกัน ผ่านไปตรวจรหัสตามปกติ
    monkeypatch.setattr(config, "LOCAL_ONLY", True)
    assert app_client.get("/health", headers={"Host": "attacker.example:8765"}).status_code == 403
    assert app_client.get("/health", headers={"Host": "127.0.0.1:8765"}).status_code == 200


def test_shield_summary(login):
    c = login()
    r = c.get("/api/shield").json()
    assert r["total"] == 7 and [x["layer"] for x in r["layers"]] == list(range(1, 8))
    names = {x["name"] for x in r["layers"]}
    assert {"เครือข่าย", "การเข้าสู่ระบบ", "เข้ารหัสข้อมูลในเครื่อง", "แยกรันสคริปต์ไม่น่าไว้ใจ"} <= names
    import atrest
    assert atrest.status()["on"] is False   # ไม่ใช่ Windows: บอกตรงๆ ว่ายังไม่เข้ารหัส
