"""คุณหมอPC (ตรวจจากข้อมูลตัวอย่าง ไม่รัน PowerShell) + ตรวจลิงก์หลอกลวง"""
import pcdoctor
import phishcheck
import pc_tools


def _acts(f):
    return {x.get("fix_action") for x in f}


def test_printer_spooler_stopped_and_stuck_jobs():
    f = pcdoctor.findings("printer", {"spooler": "Stopped", "printers": [{"name": "HP", "status": "Error"}],
                                      "jobs": [{"status": "Error"}], "ports": [{"host": "10.0.0.5", "reachable": False}]})
    assert {"restart_spooler", "clear_print_queue"} <= _acts(f)
    assert any("10.0.0.5" in x["problem"] for x in f)


def test_network_dns_vs_gateway():
    up = [{"name": "Wi-Fi", "status": "Up"}]
    f = pcdoctor.findings("network", {"adapters": up, "gateway_ok": True, "internet_ip_ok": True, "dns_ok": False})
    assert _acts(f) == {"flush_dns"}
    f = pcdoctor.findings("network", {"adapters": up, "gateway_ok": False, "apipa": True})
    assert "renew_ip" in _acts(f)
    assert pcdoctor.findings("network", {"adapters": up, "gateway_ok": True, "internet_ip_ok": True,
                                         "dns_ok": True, "http_ok": True}) == []


def test_drivers_and_security():
    f = pcdoctor.findings("drivers", {"problem_devices": {"name": "Unknown", "class": "Printer", "code": 28}})
    assert f[0]["level"] == "high" and f[0]["fix_action"] == "scan_hardware"
    f = pcdoctor.findings("security", {"defender": {"antivirus": True, "realtime": False, "signature_age_days": 30},
                                       "firewall": [{"profile": "Public", "enabled": False}], "smb1_enabled": True,
                                       "failed_logons_24h": 50})
    assert {"open_security", "update_defender", "enable_firewall"} <= _acts(f)
    assert sum(x["level"] == "high" for x in f) >= 4


def test_fix_whitelist_and_always_confirm():
    import pytest
    with pytest.raises(ValueError):
        pcdoctor.fix({"action": "format_c"})
    assert "pc_fix" in pc_tools.PC_NEEDS_APPROVAL and pc_tools.is_dangerous("pc_fix", {"action": "flush_dns"})
    assert not pc_tools.is_dangerous("pc_diagnose", {"area": "all"})
    assert {"pc_diagnose", "pc_fix"} <= set(pc_tools.PC_HANDLERS)


def test_check_link():
    assert phishcheck.check("https://www.kasikornbank.com/th")["level"] == "low"
    assert phishcheck.check("https://kbank-verify.xyz/login")["level"] == "high"
    assert phishcheck.check("https://www.online-shop.com")["level"] == "low"
    r = phishcheck.check("บัญชีของคุณถูกระงับ ยืนยันตัวตนภายใน 24 ชั่วโมง https://bit.ly/abc")
    assert r["level"] == "high" and r["pressure_words"]


def test_pc_words_route_to_doctor():
    import re
    import agent
    for q in ["ปริ้นไม่ออก", "เน็ตใช้ไม่ได้", "ไดรเวอร์หาย", "ตรวจความปลอดภัยของเครื่อง"]:
        assert next(n for n, rx in agent.HINT_RULES if re.search(rx, q, re.I)) == "pc_diagnose", q
    assert next(n for n, rx in agent.HINT_RULES if re.search(rx, "ลิงก์นี้หลอกไหม http://x.top", re.I)) == "check_link"


def test_bundled_skills_install(login):
    client = login()
    r = client.get("/api/skills/bundled")
    assert r.status_code == 200
    items = r.json()
    assert len(items) >= 7 and {"แก้ปัญหาเครื่อง", "ความปลอดภัย"} <= {k["pack"] for k in items}
    slug = next(k["slug"] for k in items if k["slug"] == "printer-fix")
    k = client.post(f"/api/skills/bundled/{slug}").json()
    assert k["status"] == "active" and "pc_diagnose" in k["steps"]
    assert next(x for x in client.get("/api/skills/bundled").json() if x["slug"] == slug)["installed"]


def test_generate_image_sdwebui(monkeypatch):
    import imagegen
    import httpx
    png = b"\x89PNG fake"

    class R:
        status_code = 200
        def __init__(self, d=None): self.d = d
        def json(self): return self.d
        def raise_for_status(self): pass
    monkeypatch.setattr(httpx, "get", lambda url, **k: R({}) if "sd-models" in url else R({"models": []}))
    monkeypatch.setattr(httpx, "post", lambda url, **k: R({"images": [__import__("base64").b64encode(png).decode()]}))
    data, engine = imagegen.generate("a cat")
    assert data == png and "Stable" in engine


def test_generate_image_none_gives_howto(monkeypatch):
    import imagegen
    import httpx
    import pytest
    def boom(*a, **k): raise httpx.ConnectError("x")
    monkeypatch.setattr(httpx, "get", boom)
    with pytest.raises(RuntimeError, match="Stable Diffusion"):
        imagegen.generate("a cat")


def test_photocraft_endpoint(login):
    import io
    from PIL import Image
    c = login()
    b = io.BytesIO(); Image.new("RGB", (64, 48), (200, 50, 50)).save(b, "PNG")
    fid = c.post("/api/files", files={"f": ("a.png", b.getvalue(), "image/png")}).json()["id"]
    r = c.post("/api/photocraft", json={"file_id": fid, "preset": "bw", "steps": [{"op": "resize", "width": 32}]})
    assert r.status_code == 200, r.text
    img = Image.open(io.BytesIO(c.get(r.json()["download_url"]).content))
    assert img.size == (32, 24)
    assert c.post("/api/photocraft", json={"file_id": fid, "preset": "nope"}).status_code == 400


def test_pc_control_safety(tmp_path, monkeypatch):
    import pytest
    import pcapps
    import pc_tools
    exe = tmp_path / "evil.exe"; exe.write_bytes(b"MZ")
    with pytest.raises(PermissionError):
        pcapps.open_path({"path": str(exe)})
    assert {"browser_click", "browser_type"} <= pc_tools.SCREEN_ACTIONS          # ถามก่อนเสมอ
    assert pc_tools.is_dangerous("browser_type", {"ref": 1, "text": "x"})
    assert "browser_read" in pc_tools.UNTRUSTED_TOOLS
    import browserctl
    assert browserctl.SENSITIVE.search("password") and browserctl.SENSITIVE.search("cc-number card_number")
