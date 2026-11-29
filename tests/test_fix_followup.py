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
