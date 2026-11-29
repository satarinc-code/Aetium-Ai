"""ชุดออฟไลน์: แบ่งไฟล์แล้วต่อกลับได้ครบ ไม่ใส่ข้อมูลส่วนตัว (.env, data)"""
import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import pack_offline  # noqa: E402


def test_split_and_rejoin(tmp_path, monkeypatch):
    src = tmp_path / "src" / "Aetium"
    for d in ("app", "data", "models/blobs", "python"):
        (src / d).mkdir(parents=True)
    blob = bytes(range(256)) * 4000
    (src / "models/blobs/sha256-a").write_bytes(blob)
    (src / "app/server.py").write_text("x", encoding="utf-8")
    (src / "app/.env").write_text("SECRET=1", encoding="utf-8")
    (src / "data/aetium.db").write_text("db", encoding="utf-8")
    monkeypatch.setattr(pack_offline.Chunks.__init__, "__defaults__", (300_000,))
    pack_offline.main(str(tmp_path / "src"), str(tmp_path / "out"), "1.0", "qwen3:4b-instruct")
    man = json.loads((tmp_path / "out/Aetium-Offline-1.0.json").read_text(encoding="utf-8"))
    assert len(man["parts"]) >= 3 and man["models"] == ["qwen3:4b-instruct"]
    data = b""
    for p in man["parts"]:
        b = (tmp_path / "out" / p["name"]).read_bytes()
        assert len(b) == p["size"] <= 300_000 and hashlib.sha256(b).hexdigest() == p["sha256"]
        data += b
    assert len(data) == man["total"]
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        names = t.getnames()
        assert t.extractfile("Aetium/models/blobs/sha256-a").read() == blob
    assert "Aetium/app/server.py" in names and "Aetium/app/.env" not in names and not any("/data/" in n for n in names)


def test_base_without_app_plus_small_app_manifest(tmp_path, monkeypatch):
    import zipfile
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
    import offline_manifest
    src = tmp_path / "src" / "Aetium"
    for d in ("app", "models/blobs", "python"):
        (src / d).mkdir(parents=True)
    (src / "app/server.py").write_text("x", encoding="utf-8")
    (src / "python/python.exe").write_bytes(b"py")
    (src / "launch.ps1").write_text("l", encoding="utf-8")
    pack_offline.main(str(tmp_path / "src"), str(tmp_path / "base"), "base-abc", "qwen3:1.7b", "Aetium-Offline-Base-abc",
                      skip_app=True)
    base = tmp_path / "base/Aetium-Offline-Base-abc.json"
    man = json.loads(base.read_text(encoding="utf-8"))
    assert man["has_app"] is False and man["parts"][0]["name"] == "Aetium-Offline-Base-abc.part01"
    with tarfile.open(tmp_path / "base" / man["parts"][0]["name"]) as t:
        names = t.getnames()
    assert "Aetium/python/python.exe" in names and "Aetium/launch.ps1" in names and not any("/app/" in n for n in names)
    z = tmp_path / "aetium-9.9.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("aetium/server.py", "x")
    p = offline_manifest.build(str(base), str(z), "9.9", "https://example/base", str(tmp_path))
    m = json.loads(p.read_text(encoding="utf-8"))
    assert m["version"] == "9.9" and m["app"]["name"] == "aetium-9.9.zip" and len(m["app"]["sha256"]) == 64
    assert m["parts"] == man["parts"] and m["base_url"] == "https://example/base"
