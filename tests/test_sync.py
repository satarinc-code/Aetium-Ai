"""ซิงก์การเรียนรู้ข้ามเครื่อง: จำลอง 2 เครื่อง (โฟลเดอร์ข้อมูลแยกกัน) ใช้ที่เก็บร่วมกัน"""
import json
import time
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
    # เครื่อง 2 เลิกใช้: ลบไฟล์ของมันออกจากที่ซิงก์แล้ว เครื่อง 1 ไม่แสดงเครื่องนั้นอีก
    with on("pc2") as u:
        me = ds.device_id()
    for f in (ds.Path(drive) / "Aetium-Sync" / "aof").glob(f"{me}*"):
        f.unlink()
    with on("pc1") as u:
        assert len(ds.status(u)["devices"]) == 1
        ds.sync(u)
        assert ds.status(u)["devices"] == []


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


class FakeDrive:
    """Drive จำลอง: รองรับ q แบบที่ gdrive.Store ใช้ (in parents / name = / name contains / mimeType) และ spaces"""

    def __init__(self):
        self.files, self.n = {}, 0   # id -> dict(name, parent, data, mime)

    class R:
        def __init__(self, d=None, content=b""):
            self.d, self.content, self.status_code = d or {}, content, 200

        def json(self):
            return self.d

        def raise_for_status(self):
            pass

    def _new(self, name, parent, data=b"", mime=""):
        self.n += 1
        fid = f"f{self.n}"
        self.files[fid] = {"name": name, "parent": parent, "data": data, "mime": mime}
        return fid

    def get(self, url, params=None, headers=None, timeout=None):
        if params and params.get("alt") == "media":
            return self.R(content=self.files[url.rsplit("/", 1)[1]]["data"])
        q, space = params["q"], params.get("spaces")
        out = []
        for fid, f in sorted(self.files.items(), key=lambda kv: int(kv[0][1:])):
            in_app = f["parent"] == "appDataFolder"
            if (space == "appDataFolder") != in_app:
                continue
            ok = True
            for cond in q.split(" and "):
                cond = cond.strip()
                if cond.endswith("in parents"):
                    ok &= f["parent"] == cond.split("'")[1]
                elif cond.startswith("name = "):
                    ok &= f["name"] == cond.split("'")[1]
                elif cond.startswith("name contains "):
                    ok &= cond.split("'")[1] in f["name"]
                elif cond.startswith("mimeType = "):
                    ok &= f["mime"] == cond.split("'")[1]
            if ok:
                out.append({"id": fid, "name": f["name"], "modifiedTime": f"t{int(fid[1:]):05d}", "size": len(f["data"])})
        return self.R({"files": out})

    def post(self, url, params=None, content=None, headers=None, timeout=None, data=None, json=None):
        import json as _j
        if json is not None:   # สร้างโฟลเดอร์
            return self.R({"id": self._new(json["name"], json["parents"][0], mime=json["mimeType"])})
        meta = _j.loads(content.split(b"\r\n\r\n", 1)[1].split(b"\r\n", 1)[0])
        blob = content.split(b"\r\n\r\n")[2].rsplit(b"\r\n--", 1)[0]
        return self.R({"id": self._new(meta["name"], meta["parents"][0], blob)})

    def patch(self, url, params=None, content=None, headers=None, timeout=None):
        self.files[url.rsplit("/", 1)[1]]["data"] = content
        return self.R({})

    def delete(self, url, headers=None, timeout=None):
        self.files.pop(url.rsplit("/", 1)[1], None)
        return self.R({})

    def install(self, monkeypatch):
        for m in ("get", "post", "patch", "delete"):
            monkeypatch.setattr(gdrive.httpx, m, getattr(self, m))
        monkeypatch.setattr(gdrive, "_access", lambda uid: "tok")
        gdrive._folder_ids.clear()

    def names(self, parent):
        return sorted(f["name"] for f in self.files.values() if f["parent"] == parent)


def test_gdrive_store_visible_folders_and_migration(monkeypatch, tmp_path):
    fd = FakeDrive()
    fd.install(monkeypatch)
    monkeypatch.setattr(gdrive.config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(gdrive, "connected", lambda uid: True)
    # 1) เชื่อมแบบเดิม (มีแค่ appdata): เก็บในโฟลเดอร์ซ่อน
    gdrive._set_info(1, scope=gdrive.SCOPE_APPDATA)
    old = gdrive.Store(1, "aof")
    old.put_meta({"salt": "00"})
    old.put("dev1", b"\x00\x01blob")
    old.put_backup("2026-11-29-F", b"bk")
    old.write("recovery.key", b"KEY")
    assert fd.names("appDataFolder") == ["aof__backup-2026-11-29-F.aebak", "aof__dev1.aesync", "aof__recovery.key", "aof__sync-meta.json"]
    assert gdrive.status(1)["need_upgrade"]
    # 2) อนุญาตใหม่ (ได้ drive.file): สร้าง My Drive/Aetium/{ซิงก์,สำรอง} แล้วคัดลอกของเดิมมา (ไม่ลบของเดิม)
    gdrive._set_info(1, scope=gdrive.SCOPE)
    assert not gdrive.status(1)["need_upgrade"]
    s = gdrive.Store(1, "aof")
    assert s.get_meta() == {"salt": "00"} and s.get("dev1") == b"\x00\x01blob" and list(s.list()) == ["dev1"]
    f = gdrive._folder_ids[1]
    folders = {v["name"]: k for k, v in fd.files.items() if v["mime"] == gdrive.FOLDER_MIME}
    assert set(folders) == {"Aetium", "ซิงก์", "สำรอง"} and fd.files[folders["Aetium"]]["parent"] == "root"
    assert fd.names(f["sync"]) == ["aof__dev1.aesync", "aof__sync-meta.json"]
    assert fd.names(f["backup"]) == ["aof__backup-2026-11-29-F.aebak"]
    assert "aof__moved.json" in fd.names("appDataFolder") and "aof__recovery.key" in fd.names("appDataFolder")
    assert s.read("recovery.key") == b"KEY"                      # กุญแจสำรองยังอยู่ในโฟลเดอร์ซ่อน
    assert [b["name"] for b in s.list_backups()] == ["2026-11-29-F"]
    s.put("dev2", b"new")
    assert "aof__dev2.aesync" in fd.names(f["sync"]) and "aof__dev2.aesync" not in fd.names("appDataFolder")
    # ย้ายครั้งเดียว: เปิดใหม่ไม่คัดลอกซ้ำ
    n = len(fd.files)
    gdrive._folder_ids.clear()
    gdrive.Store(1, "aof").list()
    assert len(fd.files) == n
    # 3) เครื่องอื่นที่ยังมีสิทธิ์แบบเดิม: ไม่ซิงก์แยกกัน แต่แจ้งให้อนุญาตใหม่
    gdrive._set_info(2, scope=gdrive.SCOPE_APPDATA)
    with pytest.raises(ValueError, match="อนุญาต Google ใหม่"):
        gdrive.Store(2, "aof").list()
    assert gdrive.SCOPE_FILE in gdrive.SCOPE and gdrive.SCOPE_APPDATA in gdrive.SCOPE
    # 4) ชื่อซ้ำ (2 โปรเซสย้ายพร้อมกัน): เก็บตัวล่าสุด ลบตัวซ้ำ
    dup = fd._new("aof__dev1.aesync", f["sync"], b"newer")
    s2 = gdrive.Store(1, "aof")
    assert s2.get("dev1") == b"newer"
    assert fd.names(f["sync"]).count("aof__dev1.aesync") == 1 and dup in fd.files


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


def test_backup_prune_plan_keeps_recent_and_monthly():
    names = []
    t = ds._day_ts("2024-01-01")
    for i in range(0, 800):
        day = time.strftime("%Y-%m-%d", time.localtime(t + i * 86400 + 3600))
        names.append(day + ("-F" if i % 7 == 0 else "-I"))
    today = "2026-03-11"
    gone = set(ds.prune_plan(names, today, 365))
    kept = [n for n in names if n not in gone]
    cutoff = ds._day_ts(today) - 365 * 86400
    recent = [n for n in names if ds._day_ts(n[:10]) >= cutoff]
    assert all(n in kept for n in recent)                          # ภายใน 1 ปี เก็บครบทุกวัน
    old_kept = [n for n in kept if n not in recent]
    assert all(n.endswith("-F") for n in old_kept)                 # เก่ากว่านั้นเหลือแต่ไฟล์เต็ม
    months = {n[:7] for n in names if ds._day_ts(n[:10]) < cutoff}
    assert {n[:7] for n in old_kept} == months                     # เดือนละอย่างน้อย 1 ไฟล์
    assert len(old_kept) <= len(months) + 1
    # ไฟล์เพิ่มเติมแรกในช่วงที่เก็บ ยังมีไฟล์เต็มเป็นฐานอยู่
    first_inc = min(n for n in recent if n.endswith("-I"))
    assert any(n.endswith("-F") and n < first_inc for n in kept)
    assert ds.prune_plan(names, today, 0) == []


def test_backup_prune_deletes_in_folder_store(machines, monkeypatch):
    on, drive = machines
    with on("pc1") as u:
        ds.setup(u, "รหัสซิงก์ยาว", "folder", drive)
        st = ds.store_for(u)
        for n in ("2020-01-05-F", "2020-01-12-I", "2020-01-19-F", "2020-02-02-F"):
            st.put_backup(n, b"x")
        gone = ds.prune_backups(u)
        assert gone == ["2020-01-05-F", "2020-01-12-I"]
        assert {b["name"] for b in st.list_backups()} >= {"2020-01-19-F", "2020-02-02-F"}
