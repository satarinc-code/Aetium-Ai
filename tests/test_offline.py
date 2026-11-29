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
