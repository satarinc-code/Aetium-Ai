"""ข้อผิดพลาดที่เจอจากการใช้งานจริง 2.6.30: สั่งแก้หลังตรวจเครื่อง, คำตอบแต่งว่าแก้แล้ว, ลิงก์ปลอม, เปิดไฟล์ในเบราว์เซอร์"""
import json
from pathlib import Path

import pytest

import agent
import browserctl
import pc_tools
from tools import Ctx

DIAG = {"findings": [
    {"area": "drivers", "level": "high", "problem": "ASUS Number Pad (HIDClass): registry corrupted [code 19]",
     "fix": "ติดตั้งไดรเวอร์ใหม่", "fix_action": "scan_hardware", "device_id": r"ACPI\ASUE140D\4&1"},
    {"area": "disk", "level": "low", "problem": "ดิสก์ C ว่าง 40%", "fix": "-"},
]}


def _history(followup):
    return [
        {"role": "user", "content": "ปุ่มคีย์บอร์ดเลข 2 กดไม่ได้"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "pc_diagnose", "input": {"area": "drivers"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": json.dumps(DIAG, ensure_ascii=False)}]},
        {"role": "assistant", "content": [{"type": "text", "text": "พบ 1. ASUS Number Pad เสีย"}]},
        {"role": "user", "content": followup},
    ]


def test_fix_hint_after_diagnosis():
    h = _history("จัดการข้อ1ได้ไหม")
    items = agent.last_fixes(h)
    assert items == [{"problem": DIAG["findings"][0]["problem"], "action": "scan_hardware", "device_id": r"ACPI\ASUE140D\4&1"}]
    hint = agent.fix_hint(h, "จัดการข้อ1ได้ไหม")
    assert '"action": "scan_hardware"' in hint and "reinstall_driver" in hint and "pc_fix" in hint
    assert agent.fix_hint(h, "ขอบคุณครับ") == ""
    assert agent.fix_hint(h[:1] + h[-1:], "แก้ให้หน่อย") == ""   # ยังไม่เคยตรวจเครื่อง


def test_fix_hint_reaches_model_and_tools(monkeypatch, fake, make_user):
    monkeypatch.setattr(agent, "is_lite", lambda ctx: True)
    u = make_user()[0]
    fake.script = [[{"type": "text", "text": "รับทราบ"}]]
    msgs = _history("pc_fix ปุ่มคีย์บอร์ด")
    ctx = Ctx(user=u)
    agent.chat(msgs, ctx)
    call = fake.calls[-1]
    assert any(t["name"] == "pc_fix" for t in call["tools"])
    sys_text = " ".join(b["text"] for b in call["system"])
    assert "scan_hardware" in sys_text


def test_made_up_fix_gets_warning(monkeypatch, fake, make_user):
    monkeypatch.setattr(agent, "is_lite", lambda ctx: True)
    fake.script = [[{"type": "text", "text": "ได้รับการจัดการแล้วในไฟล์ pc_fix_guide.txt (file_id: fix_001)"}]]
    r = agent.chat([{"role": "user", "content": "ซ่อมปุ่มให้หน่อย"}], Ctx(user=make_user()[0]))
    assert "ยังไม่ได้ทำอะไรบนเครื่อง" in r["reply"]
    fake.script = [[{"type": "text", "text": "สวัสดีครับ"}]]
    assert "หมายเหตุ" not in agent.chat([{"role": "user", "content": "สวัสดี"}], Ctx(user=make_user()[0]))["reply"]


def test_made_up_links_removed():
    msgs = [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": "ผลค้นหา https://real.example/doc"}]},
            {"role": "assistant", "content": [{"type": "text", "text": "x"}]}]
    out = agent._drop_made_up_links("อ่านที่ https://real.example/doc และ [MS](https://learn.microsoft.com/fake-wsl)", msgs)
    assert "https://real.example/doc" in out and "learn.microsoft.com" not in out and "MS" in out
    assert agent._drop_made_up_links("ไม่มีลิงก์", msgs) == "ไม่มีลิงก์"


def test_browser_local_file_only_in_workspace(tmp_path):
    root = pc_tools.workspace()
    root.mkdir(parents=True, exist_ok=True)
    page = root / "site" / "index.html"
    page.parent.mkdir(exist_ok=True)
    page.write_text("<h1>hi</h1>", encoding="utf-8")
    assert browserctl.local_url(page.as_uri()) == page.as_uri()
    assert browserctl.local_url(str(page)) == page.as_uri()
    assert browserctl.local_url("example.com") is None and browserctl.local_url("https://a.b") is None
    with pytest.raises(PermissionError):
        browserctl.local_url("file:///etc/passwd")
    with pytest.raises(PermissionError):
        browserctl.local_url(str(root / ".." / "secret.txt"))
    with pytest.raises(FileNotFoundError):
        browserctl.local_url(str(root / "nope.html"))


def test_function_button_needs_argument():
    html = Path(__file__).resolve().parent.parent.joinpath("static/app.html").read_text(encoding="utf-8")
    assert "ยังไม่ได้ใส่ข้อมูล" in html and "needarg" in html


def test_transcribe_request_goes_to_transcriber():
    audio = [{"id": "a" * 32, "name": "ประชุม.m4a"}]
    b = agent.audio_call("ถอดเสียงทุกคำ ไม่ต้องสรุป", audio, [])
    assert b["name"] == "transcribe_audio" and b["input"] == {"file_id": "a" * 32, "mode": "full"}
    assert agent.audio_call("ถอดเสียงไฟล์ที่แนบแล้วสรุปประเด็นสำคัญ", audio, [])["input"]["mode"] == "summary"
    # ไฟล์เสียงแนบไว้ข้อความก่อน แล้วค่อยขอถอดเต็ม
    hist = [{"role": "user", "content": [{"type": "text", "text": '<ไฟล์แนบ ชื่อ="a.mp3" file_id="' + "b" * 32 + '">\nx\n</ไฟล์แนบ>'},
                                         {"type": "text", "text": "สรุปให้หน่อย"}]}]
    assert agent.audio_call("ขอแบบถอดคำต่อคำ", [], hist)["input"] == {"file_id": "b" * 32, "mode": "full"}
    assert agent.audio_call("ถอดเสียงทุกคำ", [{"id": "c" * 32, "name": "a.pdf"}], []) is None
    assert agent.audio_call("สวัสดี", audio, []) is None


def test_full_transcript_skips_summary(monkeypatch, make_user):
    import db
    import meeting
    u = make_user()[0]
    import uuid
    fid = uuid.uuid4().hex
    db.file_path(fid).parent.mkdir(parents=True, exist_ok=True)
    db.file_path(fid).write_bytes(b"x")
    f = db.add_file(fid, u["id"], "talk.mp3", "audio/mpeg", 1, "upload")
    monkeypatch.setattr(meeting, "transcribe", lambda path, start, on_seg, lang, progress, on_lang=None:
                        (on_seg({"start": 0.0, "end": 2.0, "text": "สวัสดีครับทุกคน"}), on_seg({"start": 2.0, "end": 4.0, "text": "เริ่มประชุม"}), (None, "th"))[-1])
    called = []
    monkeypatch.setattr(meeting, "summarize_and_save", lambda *a: called.append(a) or "summary")
    out = meeting.run(u, {"file_id": f["id"], "mode": "full"}, lambda m: None)
    assert not called and "สวัสดีครับทุกคน" in out and "เริ่มประชุม" in out and "/api/files/" in out


def test_chat_with_audio_starts_transcription_without_model(login, fake, monkeypatch):
    import importlib.util
    import tasks
    c = login()
    ids = [c.post("/api/files", files={"f": (n, b"\x00\x00\x00\x18ftypmp42" + b"0" * 2000, "video/mp4")}).json()["id"]
           for n in ("ประชุม1.mp4", "ประชุม2.mov")]
    fid = ids[0]
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda n, *a: object() if n == "faster_whisper" else real(n, *a))
    seen = {}
    made = []
    monkeypatch.setattr(tasks, "create", lambda uid, title, prompt, kind, payload: made.append(payload) or {"id": "t9"})
    fake.script = [[{"type": "text", "text": "เริ่มถอดเสียงแล้ว"}]]
    r = c.post("/api/chat", json={"message": "ถอดเสียงทุกคำไม่สรุป", "file_ids": ids}).json()
    assert [m["file_id"] for m in made] == ids and all(m["mode"] == "full" for m in made)
    # ไฟล์วิดีโอส่งให้โมเดลเป็นหมายเหตุสั้นๆ ไม่ใช่ข้อมูลไบนารี
    assert "ไฟล์เสียง/วิดีโอ" in json.dumps(fake.calls[0]["messages"], ensure_ascii=False)
    assert len(fake.calls) == 1 and r["reply"] == "เริ่มถอดเสียงแล้ว"


def test_followup_while_thinking_is_merged(fake, make_user):
    u = make_user()[0]
    box = [[("f1", "เปลี่ยนเป็นภาษาอังกฤษด้วย")]]
    ctx = Ctx(user=u, inbox=lambda: box.pop(0) if box else [])
    fake.script = [[{"type": "tool_use", "id": "toolu_a", "name": "get_current_datetime", "input": {}}],
                   [{"type": "text", "text": "Today is ..."}]]
    msgs = [{"role": "user", "content": "บอกวันที่วันนี้"}]
    r = agent.chat(msgs, ctx)
    assert r["reply"] == "Today is ..." and ctx.absorbed == ["f1"]
    sent = json.dumps(fake.calls[1]["messages"], ensure_ascii=False)
    assert "เปลี่ยนเป็นภาษาอังกฤษด้วย" in sent and "tool_result" in sent
    # ข้อความเพิ่มมาตอนโมเดลจะตอบจบ: ประเมินใหม่อีกรอบก่อนตอบ
    box2 = [[("f2", "ขอสั้นๆ")]]
    ctx2 = Ctx(user=u, inbox=lambda: box2.pop(0) if box2 else [])
    fake.script = [[{"type": "text", "text": "ตอบยาว"}], [{"type": "text", "text": "ตอบสั้น"}]]
    r2 = agent.chat([{"role": "user", "content": "อธิบาย AI"}], ctx2)
    assert ctx2.absorbed == ["f2"] and r2["reply"] == "ตอบสั้น"


def test_followup_endpoint(login, fake):
    import server
    c = login()
    r = c.post("/api/chat", json={"message": "สวัสดี"}).json()
    cid = r["conversation_id"]
    assert r["absorbed"] == []
    assert c.post(f"/api/chat/{cid}/followup", json={"id": "x1", "message": "เพิ่ม"}).json() == {"accepted": False}
    server._running[cid] = 1.0
    try:
        assert c.post(f"/api/chat/{cid}/followup", json={"id": "x1", "message": "เพิ่ม"}).json() == {"accepted": True}
    finally:
        server._running.pop(cid, None)
        server._inbox.pop(cid, None)
    assert c.post("/api/chat/" + "0" * 32 + "/followup", json={"id": "x", "message": "y"}).status_code == 404



def test_media_upload_limit(login, monkeypatch):
    import config
    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 1)
    c = login()
    big = b"0" * (1024 * 1024 + 10)
    assert c.post("/api/files", files={"f": ("a.mp4", big, "video/mp4")}).status_code == 200
    r = c.post("/api/files", files={"f": ("a.txt", big, "text/plain")})
    assert r.status_code == 413 and "4096" in r.json()["detail"]


def test_followup_display_hides_note():
    h = [{"role": "user", "content": "ก"}, {"role": "assistant", "content": [{"type": "text", "text": "ข"}]},
         {"role": "user", "content": agent.FOLLOWUP_NOTE + "\nเพิ่มเติม"}]
    assert agent.display_messages(h)[-1]["text"] == "เพิ่มเติม"
