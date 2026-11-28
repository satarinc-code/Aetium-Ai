"""ตัวติดตั้งคลิกเดียว + อัปเดตอัตโนมัติ + บัญชีเริ่มต้น (เก็บเป็น hash เท่านั้น)"""
import hashlib
import io
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _make_release(tmp: Path, version: str, extra: dict | None = None) -> Path:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("aetium/VERSION", version + "\n")
        z.writestr("aetium/server.py", "# new server\n")
        z.writestr("aetium/requirements.txt", (ROOT / "requirements.txt").read_text(encoding="utf-8"))
        for k, v in (extra or {}).items():
            z.writestr(k, v)
    data = buf.getvalue()
    rel = tmp / "release"
    rel.mkdir(exist_ok=True)
    (rel / "a.zip").write_bytes(data)
    (rel / "latest.json").write_text(json.dumps({"version": version, "url": "a.zip",
                                                 "sha256": hashlib.sha256(data).hexdigest(), "notes": "ทดสอบ"}))
    return rel / "latest.json"


@pytest.fixture()
def app_copy(tmp_path, monkeypatch):
    import updater
    app = tmp_path / "app"
    app.mkdir()
    (app / "VERSION").write_text("2.0.0")
    (app / "server.py").write_text("# old\n")
    (app / "old_only.py").write_text("x")
    (app / "requirements.txt").write_text((ROOT / "requirements.txt").read_text(encoding="utf-8"))
    (app / ".env").write_text("SECRET=keep")
    (app / ".venv").mkdir()
    monkeypatch.setattr(updater, "APP_DIR", app)
    return app


def test_update_applies_and_keeps_user_files(tmp_path, app_copy):
    import updater
    manifest = _make_release(tmp_path, "2.1.0")
    info = updater.check(str(manifest))
    assert info["available"] and info["latest"] == "2.1.0" and info["current"] == "2.0.0"
    r = updater.apply(str(manifest), pip=False)
    assert r == {"updated": True, "from": "2.0.0", "to": "2.1.0", "notes": "ทดสอบ"}
    assert (app_copy / "server.py").read_text() == "# new server\n" and updater.current_version() == "2.1.0"
    assert (app_copy / ".env").read_text() == "SECRET=keep" and (app_copy / ".venv").is_dir()
    assert not (app_copy / "old_only.py").exists() and (app_copy / "app.bak" / "old_only.py").exists()
    assert updater.apply(str(manifest), pip=False)["updated"] is False   # เป็นล่าสุดแล้ว


def test_update_rejects_bad_hash_and_zip_slip(tmp_path, app_copy):
    import updater
    manifest = _make_release(tmp_path, "2.2.0")
    m = json.loads(manifest.read_text())
    manifest.write_text(json.dumps({**m, "sha256": "0" * 64}))
    with pytest.raises(ValueError, match="sha256"):
        updater.apply(str(manifest), pip=False)
    manifest = _make_release(tmp_path, "2.3.0", {"../evil.py": "boom"})
    with pytest.raises(ValueError, match="ไม่ปลอดภัย"):
        updater.apply(str(manifest), pip=False)
    assert (app_copy / "server.py").read_text() == "# old\n" and not (tmp_path / "evil.py").exists()
    with pytest.raises(ValueError, match="https"):
        updater.check("http://example.com/latest.json")


def test_version_compare():
    import updater
    assert updater._v("2.10.0") > updater._v("2.9.9") and updater._v("v2.0.1") > updater._v("2.0")


def test_build_release_has_hash_not_password(tmp_path):
    import auth
    h = auth.hash_password("only-for-this-test-123")
    env = {**__import__("os").environ, "AETIUM_INSTALL_USER": "aetium", "AETIUM_INSTALL_HASH": h,
           "AETIUM_UPDATE_URL": "https://example.com/aetium/latest.json"}
    subprocess.run([sys.executable, str(ROOT / "build_release.py"), str(tmp_path / "dist")], env=env, check=True,
                   capture_output=True)
    ver = (ROOT / "VERSION").read_text().strip()
    setup = (tmp_path / "dist" / f"Aetium-Setup-{ver}.cmd").read_bytes()
    text = setup.decode("utf-8")
    assert text.startswith("@echo off\r\n") and "\r\n##PS-BEGIN" in text and "##PAYLOAD" in text
    assert h in text and "only-for-this-test-123" not in text and "https://example.com/aetium/latest.json" in text
    import base64
    payload = text[text.index("##PAYLOAD") + 9:]
    z = zipfile.ZipFile(io.BytesIO(base64.b64decode("".join(payload.split()))))
    names = z.namelist()
    assert "aetium/server.py" in names and "aetium/windows/install.ps1" in names
    assert not any(n.endswith("/.env") or "/data/" in n or "__pycache__" in n for n in names)
    upd = zipfile.ZipFile(tmp_path / "dist" / f"aetium-{ver}.zip")
    assert h not in "".join(upd.read(n).decode("utf-8", "ignore") for n in upd.namelist())   # ไฟล์อัปเดตไม่มี hash
    m = json.loads((tmp_path / "dist" / "latest.json").read_text())
    assert m["version"] == ver and m["sha256"] == hashlib.sha256((tmp_path / "dist" / f"aetium-{ver}.zip").read_bytes()).hexdigest()
    shutil.rmtree(tmp_path / "dist")


def test_ensure_user_from_hash(tmp_path):
    import os
    import auth
    h = auth.hash_password("Another-Pass-987")
    env = {**os.environ, "DATA_DIR": str(tmp_path / "d")}
    run = lambda *a: subprocess.run([sys.executable, str(ROOT / "manage.py"), *a], env=env, cwd=ROOT,  # noqa: E731
                                    capture_output=True, text=True, encoding="utf-8")
    assert "สร้างบัญชี" in run("ensure-user", "aetium", "--hash", h, "--role", "admin").stdout
    assert "อยู่แล้ว" in run("ensure-user", "aetium", "--hash", auth.hash_password("x" * 12)).stdout  # ไม่ทับรหัสที่เปลี่ยนแล้ว
    assert run("ensure-user", "bad", "--hash", "plaintext").returncode != 0


def test_login_with_installed_account(app_client):
    import auth
    import db
    from fastapi.testclient import TestClient

    import server
    db.create_user("aetium-t", "aetium", auth.hash_password("Install-Pass-1"), "admin")
    c = TestClient(server.app)
    assert c.post("/api/login", json={"username": "aetium-t", "password": "wrong-pass-1"}).status_code == 401
    assert c.post("/api/login", json={"username": "aetium-t", "password": "Install-Pass-1"}).status_code == 200
    assert c.get("/api/admin/update").json()["available"] is False
    assert c.get("/health").json()["version"] == (ROOT / "VERSION").read_text().strip()
