"""ตั้งค่าทดสอบ: ใช้โฟลเดอร์ข้อมูลชั่วคราว และแทน Claude ด้วยตัวปลอมที่ตอบตามสคริปต์"""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="aetium-test-")
os.environ.update(DATA_DIR=_tmp, ANTHROPIC_API_KEY="sk-test", EMAIL_DRY_RUN="true", OFFLINE_MODE="off",
                  AETIUM_EFFORT="high", AETIUM_EFFORT_PUBLIC="low", AETIUM_MODEL="claude-opus-5-5", DAILY_TOKEN_LIMIT="2000000", WORKSPACE_DIR=str(Path(_tmp) / "ws"), SCHEDULER="false", OLLAMA_WARMUP="false", MCP_ENABLED="true",
                  TASK_WORKER="false", AUTO_TUNE="false", AUTO_MODEL="false", BROWSER_RENDER="off", PII_GUARD="mask", SYNC_LOOP="false")

import pytest  # noqa: E402


class FakeClaude:
    """รับรายการคำตอบ (list ของ blocks หรือ (blocks, stop_reason)) แล้วตอบทีละอัน เก็บ params ทุกครั้งที่เรียก"""

    def __init__(self):
        self.script, self.calls = [], []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **params):
        import copy
        self.calls.append(copy.deepcopy(params))
        item = self.script.pop(0) if self.script else [{"type": "text", "text": "ok"}]
        blocks, stop = item if isinstance(item, tuple) else (item, None)
        if stop is None:
            stop = "tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn"
        msg = SimpleNamespace(content=blocks, stop_reason=stop,
                              usage=SimpleNamespace(input_tokens=100, output_tokens=50,
                                                    cache_creation_input_tokens=0, cache_read_input_tokens=0))

        class _Ctx:
            def __enter__(self):
                return SimpleNamespace(get_final_message=lambda: msg)

            def __exit__(self, *a):
                return False
        return _Ctx()


def text(t):
    return {"type": "text", "text": t}


def tool(name, inp, tid="toolu_1"):
    return {"type": "tool_use", "id": tid, "name": name, "input": inp}


@pytest.fixture()
def fake(monkeypatch):
    import agent
    f = FakeClaude()
    monkeypatch.setattr(agent, "client", f)
    return f


@pytest.fixture(scope="session")
def app_client():
    from fastapi.testclient import TestClient

    import server
    return TestClient(server.app)


_n = [0]


@pytest.fixture()
def make_user():
    import auth
    import db

    def _make(role="user", password="correct-horse-1", **fields):
        _n[0] += 1
        u = db.create_user(f"u{_n[0]}{role}", f"ผู้ใช้ {_n[0]}", auth.hash_password(password), role)
        if fields:
            db.update_user(u["id"], **fields)
        return db.user_by_id(u["id"]), password
    return _make


@pytest.fixture()
def login(app_client, make_user):
    """คืน TestClient ใหม่ที่ login แล้ว (cookie แยกกันต่อผู้ใช้)"""
    from fastapi.testclient import TestClient

    import server

    def _login(role="user", **fields):
        u, pw = make_user(role, **fields)
        c = TestClient(server.app)
        r = c.post("/api/login", json={"username": u["username"], "password": pw})
        assert r.status_code == 200, r.text
        c.user = u
        return c
    return _login
