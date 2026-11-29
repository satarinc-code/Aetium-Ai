"""เลือกโมเดลตามเครื่องที่เปิดใช้: ลงตัวดีที่สุดไว้ เครื่องอ่อนลดลงเอง"""
import json

import config
import modelpick as mp

GTX1650 = {"ram_gb": 15.9, "gpus": [{"name": "GTX 1650", "vram_mb": 4096, "used_mb": 300}]}
RTX4070 = {"ram_gb": 31.8, "gpus": [{"name": "RTX 4070", "vram_mb": 12282, "used_mb": 500}]}
RTX3060 = {"ram_gb": 15.9, "gpus": [{"name": "RTX 3060", "vram_mb": 8192, "used_mb": 400}]}
OFFICE = {"ram_gb": 7.8, "gpus": []}
WEAK = {"ram_gb": 3.9, "gpus": []}


def test_ladder_picks_best_that_fits():
    all_ = mp.LADDER_NAMES
    assert mp.choose(RTX4070, all_)["model"] == "qwen3:14b"
    assert mp.choose(RTX3060, all_)["model"] == "qwen3:8b"
    assert mp.choose(GTX1650, all_)["model"] == "qwen3:4b-instruct"
    assert mp.choose(OFFICE, all_)["model"] == "qwen3:4b-instruct"
    assert mp.choose(WEAK, all_)["model"] == "qwen3:1.7b"


def test_only_installed_models_and_reports_missing_better():
    c = mp.choose(RTX4070, ["qwen3:4b-instruct", "qwen3:1.7b"])
    assert c["model"] == "qwen3:4b-instruct" and c["missing_better"] and c["best_for_pc"] == "qwen3:14b"
    assert mp.choose(WEAK, ["qwen3:4b-instruct"])["model"] == "qwen3:4b-instruct"   # มีตัวเดียวก็ใช้ตัวนั้น


def test_ensure_switches_model_per_pc_and_notifies(monkeypatch, make_user):
    u, _ = make_user()
    monkeypatch.setattr(config, "AUTO_MODEL", True)
    monkeypatch.setattr(config, "LLM_PROVIDER", "ollama")
    monkeypatch.setattr(config, "OLLAMA_MODEL", "qwen3:4b-instruct")
    monkeypatch.setattr(config, "LOW_SPEC", True)
    monkeypatch.setattr(config, "LITE", True)
    for k in ("OLLAMA_MAX_OUTPUT", "READ_LIMIT", "OLLAMA_THINK"):
        monkeypatch.setattr(config, k, getattr(config, k))
    monkeypatch.delenv("OLLAMA_THINK", raising=False)
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    monkeypatch.setattr(mp, "installed", lambda: list(mp.LADDER_NAMES))
    (config.DATA_DIR / "model.json").write_text(json.dumps({"model": "qwen3:4b-instruct"}), encoding="utf-8")
    monkeypatch.setattr(mp, "_choice", None)
    r = mp.ensure(RTX4070)   # เสียบ External Harddisk กับเครื่องแรง
    assert r["model"] == "qwen3:14b" and config.OLLAMA_MODEL == "qwen3:14b"
    assert r["changed_from"] == "qwen3:4b-instruct" and config.LITE is False
    import db
    assert any("qwen3:14b" in n["body"] for n in db.notifications(u["id"]))
    monkeypatch.setattr(mp, "_choice", None)
    assert mp.ensure(WEAK)["model"] == "qwen3:1.7b"   # เครื่องอ่อน: ลดลงเอง
    assert json.loads((config.DATA_DIR / "model.json").read_text(encoding="utf-8"))["model"] == "qwen3:1.7b"


def test_custom_model_in_env_is_respected(monkeypatch):
    monkeypatch.setattr(config, "AUTO_MODEL", True)
    monkeypatch.setattr(config, "LLM_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_MODEL", "llama3.2:3b")
    monkeypatch.setattr(config, "OLLAMA_MODEL", "llama3.2:3b")
    monkeypatch.setattr(mp, "installed", lambda: ["llama3.2:3b", "qwen3:8b"])
    monkeypatch.setattr(mp, "_choice", None)
    assert mp.ensure(RTX4070)["model"] == "llama3.2:3b" and config.OLLAMA_MODEL == "llama3.2:3b"
    monkeypatch.setattr(mp, "_choice", None)


def test_manual_pick_and_api(monkeypatch, login):
    import server  # noqa: F401
    monkeypatch.setattr(config, "AUTO_MODEL", True)
    monkeypatch.setattr(config, "LLM_PROVIDER", "ollama")
    for k in ("OLLAMA_MODEL", "OLLAMA_MAX_OUTPUT", "READ_LIMIT", "OLLAMA_THINK", "LOW_SPEC", "LITE"):
        monkeypatch.setattr(config, k, getattr(config, k))
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    monkeypatch.setattr(mp, "installed", lambda: ["qwen3:4b-instruct", "qwen3:1.7b"])
    monkeypatch.setattr(mp, "_choice", None)
    import hwtune
    monkeypatch.setattr(hwtune, "detect", lambda: GTX1650)
    monkeypatch.setattr(hwtune, "tune", lambda force=False: {})
    c = login()
    r = c.get("/api/models").json()
    assert r["pick"] == "auto" and r["auto_model"] == "qwen3:4b-instruct"
    names = {m["id"]: m for m in r["models"]}
    assert names["qwen3:14b"]["name"] == "Unicorn Crystallized" and not names["qwen3:14b"]["fits"]
    assert names["qwen3:4b-instruct"]["name"] == "Kshatriya" and names["qwen3:1.7b"]["name"] == "Stark Jegan"
    r = c.post("/api/models", json={"model": "qwen3:1.7b"}).json()
    assert r["pick"] == "qwen3:1.7b" and config.OLLAMA_MODEL == "qwen3:1.7b"
    assert mp.current()["manual"] and mp.current()["auto"] is False
    r = c.post("/api/models", json={"model": "auto"}).json()
    assert r["pick"] == "auto" and config.OLLAMA_MODEL == "qwen3:4b-instruct"
    assert c.post("/api/models", json={"model": "gpt-x"}).status_code == 400
    import netstate
    monkeypatch.setattr(netstate, "online", lambda force=False: False)
    assert c.post("/api/models", json={"model": "qwen3:8b"}).status_code == 400   # ไม่ได้ลง + ออฟไลน์
    monkeypatch.setattr(mp, "_choice", None)
