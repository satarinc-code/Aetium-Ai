"""ซิงก์การเรียนรู้ข้ามเครื่อง: จำลอง 2 เครื่อง (โฟลเดอร์ข้อมูลแยกกัน) ใช้ที่เก็บร่วมกัน"""
import json
from contextlib import contextmanager

import pytest

import config
import db
import drivesync as ds
import gdrive


@pytest.fixture()
def machines(tmp_path, monkeypatch):
    shared = tmp_path / "drive"
    shared.mkdir()
    orig = (config.DATA_DIR, config.DB_PATH)

    @contextmanager
    def on(name):
        d = tmp_path / name
        d.mkdir(exist_ok=True)
        config.DATA_DIR, config.DB_PATH = d, d / "aetium.db"
        try:
            db.init()
            u = db.user_by_name("aof") or db.create_user("aof", "Aof", "scrypt$x")
            yield u
        finally:
            config.DATA_DIR, config.DB_PATH = orig
    yield on, str(shared)
    config.DATA_DIR, config.DB_PATH = orig


def test_seal_roundtrip_and_tamper():
    key = ds.derive("correct horse", b"s" * 16)
    blob = ds.seal(key, {"a": "ความจำ"})
    assert b"\xe0\xb8" not in blob and ds.open_sealed(key, blob) == {"a": "ความจำ"}
    bad = bytearray(blob)
    bad[10] ^= 1
    with pytest.raises(ValueError):
        ds.open_sealed(key, bytes(bad))
    with pytest.raises(ValueError):
        ds.open_sealed(ds.derive("wrong pass!", b"s" * 16), blob)


def test_two_pcs_share_memories_skills_chats_and_deletes(machines):
    on, drive = machines
    with on("pc1") as u:
        db.add_memory(u["id"], "งาน", "ทำงานฝ่าย IT")
        db.save_skill(u["id"], "แก้ปริ้นเตอร์", "ปริ้นไม่ออก", "1. restart spooler")
        db.save_conversation("a" * 32, u["id"], "แชตแรก", [{"role": "user", "content": "สวัสดี"}])
        r = ds.setup(u, "รหัสซิงก์ยาว", "folder", drive)
        assert r["joined"] is False
        files = list((ds.Path(drive) / "Aetium-Sync" / "aof").glob("*.aesync"))
        assert len(files) == 1 and "ทำงานฝ่าย" not in files[0].read_bytes().decode("latin-1")
    with on("pc2") as u:
        with pytest.raises(ValueError, match="ไม่ตรง"):
            ds.setup(u, "รหัสผิดนะครับ", "folder", drive)
        db.add_memory(u["id"], "ชอบ", "ชอบคำตอบสั้น")
        r = ds.setup(u, "รหัสซิงก์ยาว", "folder", drive)
        assert r["joined"] and r["got"]["memories"] == 1 and r["got"]["skills"] == 1 and r["got"]["convs"] == 1
        facts = {m["fact"] for m in db.memories(u["id"])}
        assert facts == {"ทำงานฝ่าย IT", "ชอบคำตอบสั้น"}
        assert db.get_skill(u["id"], "แก้ปริ้นเตอร์")["steps"] == "1. restart spooler"
        assert db.get_conversation("a" * 32, u["id"])["title"] == "แชตแรก"
        assert ds.sync(u)["skipped"]            # ไม่มีอะไรเปลี่ยน: ไม่ส่งข้อมูล
        m = next(m for m in db.memories(u["id"]) if m["fact"] == "ทำงานฝ่าย IT")
        db.delete_memory(u["id"], m["id"])     # ลบที่เครื่อง 2
        assert not ds.sync(u).get("skipped")
    with on("pc1") as u:
        r = ds.sync(u)
        facts = {m["fact"] for m in db.memories(u["id"])}
        assert facts == {"ชอบคำตอบสั้น"} and r["got"]["removed"] == 1   # เครื่อง 1 ลบตาม + ได้ความจำใหม่
        db.save_skill(u["id"], "แก้ปริ้นเตอร์", "ปริ้นไม่ออก", "1. restart spooler 2. clear queue")
        ds.sync(u)
        assert ds.sync(u)["skipped"]
    with on("pc2") as u:
        ds.sync(u)
        assert "clear queue" in db.get_skill(u["id"], "แก้ปริ้นเตอร์")["steps"]
        assert {m["fact"] for m in db.memories(u["id"])} == {"ชอบคำตอบสั้น"}   # ที่ลบไม่กลับมา
        st = ds.status(u)
        assert st["enabled"] and st["mode"] == "folder" and len(st["devices"]) == 1


def test_tick_interval_and_gdrive_requires_connect(machines, monkeypatch):
    on, drive = machines
    with on("pc1") as u:
        with pytest.raises(ValueError, match="Google Drive"):
            ds.setup(u, "รหัสซิงก์ยาว", "gdrive")
        ds.setup(u, "รหัสซิงก์ยาว", "folder", drive)
        assert ds.tick() == ds.FAST == 30   # เพิ่งใช้งาน: ทุก 30 วินาที
        st = json.loads(ds._state_path(u["id"]).read_text(encoding="utf-8"))
        st["active_at"] = 0
        ds._state_path(u["id"]).write_text(json.dumps(st), encoding="utf-8")
        assert ds.tick() == ds.SLOW == 60   # ว่าง: ทุก 1 นาที
        monkeypatch.setattr(ds, "sync", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
        assert [ds.tick() for _ in range(6)] == [60, 120, 240, 480, 600, 600]   # เน็ตหลุด: เว้นนานขึ้น
        monkeypatch.undo()
        assert ds.tick() in (30, 60)        # กลับมาปกติ


def test_gdrive_store_uses_appdata_only(monkeypatch):
    calls = []

    class R:
        def __init__(self, d=None, content=b""):
            self.d, self.content, self.status_code = d or {}, content, 200

        def json(self):
            return self.d

        def raise_for_status(self):
            pass
    files = {}

    def get(url, params=None, headers=None, timeout=None):
        calls.append(("GET", url, params))
        if params and params.get("alt") == "media":
            return R(content=files[url.rsplit("/", 1)[1]][1])
        return R({"files": [{"id": i, "name": n, "modifiedTime": "t", "size": len(b)} for i, (n, b) in files.items()]})

    def post(url, params=None, content=None, headers=None, timeout=None, data=None):
        calls.append(("POST", url, params))
        name = json.loads(content.split(b"\r\n\r\n", 1)[1].split(b"\r\n", 1)[0])["name"]
        files[f"id{len(files)}"] = (name, content.split(b"\r\n\r\n")[2].rsplit(b"\r\n--", 1)[0])
        return R({"id": f"id{len(files) - 1}"})

    monkeypatch.setattr(gdrive.httpx, "get", get)
    monkeypatch.setattr(gdrive.httpx, "post", post)
    monkeypatch.setattr(gdrive, "_access", lambda uid: "tok")
    s = gdrive.Store(1, "aof__")
    s.put_meta({"salt": "00"})
    s.put("dev1", b"\x00\x01blob")
    assert s.get_meta() == {"salt": "00"} and s.get("dev1") == b"\x00\x01blob" and list(s.list()) == ["dev1"]
    assert all(c[2]["spaces"] == "appDataFolder" for c in calls if c[0] == "GET" and "alt" not in (c[2] or {}))
    assert gdrive.SCOPE.endswith("drive.appdata")


def test_archive_instead_of_delete_and_restore(machines):
    on, drive = machines
    with on("pc1") as u:
        mid = db.add_memory(u["id"], "งาน", "ใช้ปริ้นเตอร์ HP")
        db.update_memory(u["id"], mid, "ใช้ปริ้นเตอร์ Canon")
        db.delete_memory(u["id"], mid, "ลืมอัตโนมัติ (ไม่ได้ใช้นาน)")
        db.save_skill(u["id"], "สรุปข่าว", "ทุกเช้า", "ค้นข่าว")
        db.delete_skill(u["id"], db.get_skill(u["id"], "สรุปข่าว")["id"])
        db.save_conversation("b" * 32, u["id"], "แชตเก่า", [])
        db.delete_conversation("b" * 32, u["id"])
        arc = db.archive_list(u["id"])
        assert [a["title"] for a in arc] == ["แชตเก่า", "สรุปข่าว", "ใช้ปริ้นเตอร์ Canon", "ใช้ปริ้นเตอร์ HP"]
        assert db.memories(u["id"]) == []
        for a in arc[:3]:
            db.archive_restore(u["id"], a["id"])
        assert [m["fact"] for m in db.memories(u["id"])] == ["ใช้ปริ้นเตอร์ Canon"]
        assert db.get_skill(u["id"], "สรุปข่าว") and db.get_conversation("b" * 32, u["id"])
        assert len(db.archive_list(u["id"])) == 1


def test_restore_after_delete_syncs_back_and_daily_backup(machines):
    on, drive = machines
    with on("pc1") as u:
        db.add_memory(u["id"], "งาน", "ดูแลเซิร์ฟเวอร์")
        ds.setup(u, "รหัสซิงก์ยาว", "folder", drive)
    with on("pc2") as u:
        ds.setup(u, "รหัสซิงก์ยาว", "folder", drive)
        db.delete_memory(u["id"], db.memories(u["id"])[0]["id"])
        ds.sync(u)
        b = ds.backup(u)
        assert b["name"] and ds.backup(u) is None                 # วันละ 1 ไฟล์
        assert ds.backup(u, force=True)["name"] != b["name"]      # กดเองซ้ำ: ไฟล์ใหม่ ไม่ทับ
    with on("pc1") as u:
        ds.sync(u)
        assert db.memories(u["id"]) == []                          # ลบตาม (แต่อยู่ในคลังของ pc2)
        arc = db.archive_list(u["id"])
        assert arc == []
        r = ds.restore_backup(u, b["name"])                        # กู้จากสำรอง: ได้คลังของ pc2 มาด้วย
        assert r["archive"] == 1
        db.archive_restore(u["id"], db.archive_list(u["id"])[0]["id"])
        ds.sync(u)
        assert [m["fact"] for m in db.memories(u["id"])] == ["ดูแลเซิร์ฟเวอร์"]
    with on("pc2") as u:
        ds.sync(u)                                                 # กู้คืนแล้ว เครื่องอื่นได้กลับมาด้วย
        assert [m["fact"] for m in db.memories(u["id"])] == ["ดูแลเซิร์ฟเวอร์"]
        assert len(ds.list_backups(u)) == 2


def test_recovery_key_resets_passphrase_and_old_v1_meta(machines):
    on, drive = machines
    with on("pc1") as u:
        db.add_memory(u["id"], "งาน", "ดูแลระบบ")
        r = ds.setup(u, "รหัสซิงก์ยาว", "folder", drive)
        code = r["recovery_key"]
        assert len(ds._norm_rec(code)) == 30
    with on("pc2") as u:
        with pytest.raises(ValueError, match="กุญแจกู้คืน"):
            ds.recover(u, "AAAAA-AAAAA-AAAAA-AAAAA-AAAAA-AAAAA", "รหัสใหม่ยาวพอ", "folder", drive)
        r = ds.recover(u, code.lower().replace("-", " "), "รหัสใหม่ยาวพอ", "folder", drive)   # พิมพ์เล็ก/เว้นวรรคก็ได้
        assert r["got"]["memories"] == 1
    with on("pc3") as u:
        with pytest.raises(ValueError):
            ds.setup(u, "รหัสซิงก์ยาว", "folder", drive)       # รหัสเดิมใช้ไม่ได้แล้ว
        assert ds.setup(u, "รหัสใหม่ยาวพอ", "folder", drive)["got"]["memories"] == 1
    with on("pc1") as u:                                         # เครื่องเดิมยังซิงก์ต่อได้ (กุญแจหลักไม่เปลี่ยน)
        assert ds.sync(u, force=True)["errors"] == []
        new = ds.make_recovery(u, "รหัสใหม่ยาวพอ")
        assert new != code


def test_conversations_sync_in_buckets_only_changed(machines):
    on, drive = machines
    ids = [f"{h}" + "0" * 31 for h in "0123456789abcdef"]
    with on("pc1") as u:
        for i in ids:
            db.save_conversation(i, u["id"], "แชต " + i[0], [])
        ds.setup(u, "รหัสซิงก์ยาว", "folder", drive)
        files = {p.name for p in (ds.Path(drive) / "Aetium-Sync" / "aof").glob("*.aescv")}
        assert len(files) == 16
        db.save_conversation(ids[3], u["id"], "แชต 3 แก้", [{"role": "user", "content": "x"}])
        r = ds.sync(u)
        one = ds.seal(ds._key(u["id"]), {"convs": []})
        assert r["size_kb"] * 1024 < 16 * len(one) + 4096           # เขียนแค่ไฟล์หลัก + กลุ่มที่เปลี่ยน
    with on("pc2") as u:
        r = ds.setup(u, "รหัสซิงก์ยาว", "folder", drive)
        assert r["got"]["convs"] == 16 and db.get_conversation(ids[3], u["id"])["title"] == "แชต 3 แก้"


def test_incremental_backup_restores_with_full_base(machines, monkeypatch):
    on, drive = machines
    with on("pc1") as u:
        db.save_conversation("c" * 32, u["id"], "แชตเก่า", [])
        ds.setup(u, "รหัสซิงก์ยาว", "folder", drive)
        assert ds.backup(u)["full"] is True
        db.save_conversation("d" * 32, u["id"], "แชตใหม่", [])
        monkeypatch.setattr(ds.time, "strftime", lambda f, *a: "2099-01-02" if f == "%Y-%m-%d" else "2099-01-02-000000")
        inc = ds.backup(u)
        assert inc["full"] is True and inc["name"] == "2099-01-02-F"   # ห่างเกิน 7 วัน: ทำไฟล์เต็มใหม่
        monkeypatch.setattr(ds.time, "strftime", lambda f, *a: "2099-01-03" if f == "%Y-%m-%d" else "2099-01-03-000000")
        db.save_conversation("e" * 32, u["id"], "แชตล่าสุด", [])
        with db.conn() as c:   # เวลาจำลองปี 2099
            c.execute("UPDATE conversations SET updated=? WHERE id=?", (ds._day_ts("2099-01-03") + 60, "e" * 32))
        inc = ds.backup(u)
        assert inc["full"] is False and inc["name"] == "2099-01-03-I"
    with on("pc9") as u:
        ds.setup(u, "รหัสซิงก์ยาว", "folder", drive)
        with db.conn() as c:
            c.execute("DELETE FROM conversations")
        r = ds.restore_backup(u, "2099-01-03-I")                       # ไฟล์เต็ม 01-02 + ส่วนที่เปลี่ยน 01-03
        titles = {x["title"] for x in db.list_conversations(u["id"])}
        assert {"แชตเก่า", "แชตใหม่", "แชตล่าสุด"} <= titles and r["convs"] >= 3


def test_recovery_key_escrow_in_drive(machines):
    on, drive = machines
    with on("pc1") as u:
        db.add_memory(u["id"], "งาน", "สำรองกุญแจ")
        r = ds.setup(u, "รหัสซิงก์ยาว", "folder", drive, escrow=True)
        assert r["escrow"] and ds.status(u)["escrow"]
        new = ds.make_recovery(u, "รหัสซิงก์ยาว")             # กุญแจใหม่ อัปเดตสำรองด้วย
        assert ds.escrow_get(ds.store_for(u)) == new
        db.add_memory(u["id"], "งาน", "ซิงก์รอบถัดไปต้องไม่ลบสถานะสำรองกุญแจ")
        assert ds.sync(u, force=True)["errors"] == []
        assert ds.status(u)["escrow"]
    with on("pc2") as u:                                        # ลืมรหัสและไม่มีกุญแจที่จดไว้
        r = ds.recover(u, "", "รหัสใหม่ยาวพอ", "folder", drive)
        assert r["got"]["memories"] == 2
        assert ds.status(u)["escrow"]
        with pytest.raises(ValueError):
            ds.set_escrow(u, "ผิดรหัสนะครับ", False)
        assert ds.set_escrow(u, "รหัสใหม่ยาวพอ", False) == {"escrow": False}
        assert not ds.status(u)["escrow"]
    with on("pc3") as u:
        with pytest.raises(ValueError, match="ไม่ได้เก็บสำรอง"):
            ds.recover(u, "", "อีกรหัสยาวพอ", "folder", drive)
