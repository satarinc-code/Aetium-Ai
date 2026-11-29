"""คุณหมอPC งาน IT support: เดาส่วนที่ต้องตรวจจากอาการ แก้ทีละอุปกรณ์ และจัดการบัญชีผู้ใช้ Windows (ไม่รัน PowerShell จริง)"""
import re

from conftest import text

import pytest

import agent
import pc_tools
import pcdoctor
import winusers

USERS = [
    {"name": "aof", "admin": True, "enabled": True, "current": True, "source": "Local"},
    {"name": "staff", "admin": False, "enabled": True, "current": False, "source": "Local", "locked": True},
    {"name": "boss", "admin": False, "enabled": True, "current": False, "source": "MicrosoftAccount"},
]


def test_auto_areas_from_symptom():
    assert pcdoctor.auto_areas("ปริ้นไม่ออก")[:2] == ("printer", "drivers")
    assert "network" in pcdoctor.auto_areas("เน็ตใช้ไม่ได้ wifi หลุด")
    assert "drivers" in pcdoctor.auto_areas("ไม่มีเสียงออกลำโพง")
    assert pcdoctor.auto_areas("") == pcdoctor.AREAS


def test_device_fix_validates_id():
    desc, cmd, admin = pcdoctor.plan_fix({"action": "restart_device", "device_id": r"PCI\VEN_10EC&DEV_8168&SUBSYS_1&REV_15\4&1"})
    assert admin and "Enable-PnpDevice" in cmd
    for bad in ["", "x'; Remove-Item C:\\ -Recurse; '", "a b", "$(calc)"]:
        with pytest.raises(ValueError):
            pcdoctor.plan_fix({"action": "reinstall_driver", "device_id": bad})


def test_user_admin_guards():
    with pytest.raises(ValueError):
        winusers.plan({"action": "delete", "user": "staff"}, USERS)
    with pytest.raises(ValueError, match="ไม่พบ"):
        winusers.plan({"action": "unlock", "user": "ghost"}, USERS)
    with pytest.raises(ValueError, match="account.live.com"):
        winusers.plan({"action": "reset_password", "user": "boss"}, USERS)
    with pytest.raises(ValueError, match="กำลังใช้"):
        winusers.plan({"action": "disable", "user": "aof"}, USERS)
    with pytest.raises(ValueError):
        winusers.plan({"action": "rename", "user": "staff", "new_name": "a/b"}, USERS)
    assert "Disable-LocalUser -Name 'staff'" in winusers.plan({"action": "disable", "user": "staff"}, USERS)[1]


def test_last_admin_cannot_be_disabled():
    us = USERS + [{"name": "it", "admin": True, "enabled": True, "current": False, "source": "Local"}]
    winusers.plan({"action": "disable", "user": "it"}, us)   # มีผู้ดูแลอีกคน ปิดได้
    with pytest.raises(ValueError, match="คนสุดท้าย"):
        winusers.plan({"action": "disable", "user": "it"}, [u for u in us if u["name"] != "aof"])


def test_quoting_and_password_never_in_args():
    d, s = winusers.plan({"action": "unlock", "user": "o'neil$x"}, None)
    assert "'WinNT://./o''neil$x,user'" in s
    d, s = winusers.plan({"action": "reset_password", "user": "staff", "password": "Secret123!"}, USERS)
    assert "Secret123" not in s and "-AsSecureString" in s
    assert "password" not in winusers.TOOL_DEFS[1]["input_schema"]["properties"]


def test_user_admin_always_confirmed_and_routed():
    assert "pc_user_admin" in pc_tools.PC_NEEDS_APPROVAL and pc_tools.is_dangerous("pc_user_admin", {})
    assert not pc_tools.is_dangerous("pc_users", {})
    assert {"pc_users", "pc_user_admin"} <= set(pc_tools.PC_HANDLERS)
    for q in ["ลืมรหัสผ่านเข้าเครื่อง", "บัญชีผู้ใช้ถูกล็อก", "เปลี่ยนชื่อผู้ใช้ windows"]:
        assert next(n for n, rx in agent.HINT_RULES if re.search(rx, q, re.I)) == "pc_users", q
    assert next(n for n, rx in agent.HINT_RULES if re.search(rx, "ปริ้นไม่ออก", re.I)) == "pc_diagnose"


def test_it_eval_cases_route_to_right_tool():
    """ทุกข้อในชุดประเมิน IT support: โมเดลเล็กต้องเห็นเครื่องมือที่ถูก (เลือกเครื่องมือตามข้อความก่อนถึงโมเดล)"""
    import json
    from pathlib import Path
    cases = [json.loads(x) for x in (Path(__file__).parent.parent / "evals" / "cases.jsonl").read_text(encoding="utf-8").splitlines()
             if x.strip() and '"IT support"' in x]
    assert len(cases) == 31
    miss = []
    for c in cases:
        hint = next((n for n, rx in agent.HINT_RULES if re.search(rx, c["prompt"], re.I)), None)
        if hint not in c["expect_tools"]:
            miss.append((c["prompt"], hint))
    assert not miss, miss


def test_driver_events_filtered_by_source():
    ev = [{"id": 129, "count": 2, "source": "Microsoft-Windows-Hyper-V-Hypervisor", "msg": "Hypervisor initialized I/O remapping."},
          {"id": 129, "count": 3, "source": "stornvme", "msg": "Reset to device"},
          {"id": 219, "count": 8, "source": "Microsoft-Windows-Kernel-PnP", "msg": "The driver \\\\Driver\\\\WUDFRd failed to load."}]
    f = pcdoctor.findings("drivers", {"events": ev})
    assert [x["level"] for x in f] == ["high", "low"] and "3 ครั้ง" in f[0]["problem"]


def test_old_driver_ignores_microsoft_inbox_and_duplicates():
    drv = [{"name": "Wi-Fi Direct", "class": "NET", "provider": "Microsoft", "age_years": 20.5, "version": "10.0"},
           {"name": "Realtek GBE", "class": "NET", "provider": "Realtek", "age_years": 9.3, "version": "10.21"},
           {"name": "Realtek GBE", "class": "NET", "provider": "Realtek", "age_years": 9.3, "version": "10.21"}]
    f = pcdoctor.findings("drivers", {"drivers": drv})
    assert len(f) == 1 and "Realtek" in f[0]["problem"]


def test_function_buttons_route_to_their_tool():
    """ปุ่ม Functions ที่สั่งเครื่องมือด้วยชื่อ (เช่น 'ตรวจเครื่องทั้งหมด' -> pc_diagnose) ต้องได้เครื่องมือนั้นเสมอ"""
    from pathlib import Path
    html = (Path(__file__).parent.parent / "static" / "app.html").read_text(encoding="utf-8")
    # ปุ่มส่งชื่อเครื่องมือมาตรงๆ และต้องเป็นเครื่องมือที่สั่งตรงได้
    for n in set(re.findall(r'\{ name: "([a-z_0-9]+)", (?:input|arg)', html)):
        assert n in agent.DIRECT_TOOLS, n
    tools = [{"name": n, "description": ""} for n in ("pc_diagnose", "pc_fix", "search_web", "remember", "forget", "read_file",
                                                      "write_file", "run_command", "screenshot", "send_email", "save_document")]

    class C:
        user, profile, query = {"id": 1}, None, "please run pc_fix now"
    import config
    old = (config.DYNAMIC_TOOLS, agent.DYNAMIC_MAX)
    try:
        config.DYNAMIC_TOOLS, agent.DYNAMIC_MAX = True, 4
        agent.is_lite, orig = (lambda ctx: True), agent.is_lite
        names = [t["name"] for t in agent.select_tools(tools, C(), [])]
    finally:
        config.DYNAMIC_TOOLS, agent.DYNAMIC_MAX = old
        agent.is_lite = orig
    assert names[0] == "pc_fix"


def test_forced_it_call_when_small_model_asks_back():
    tools = [{"name": "pc_users"}, {"name": "pc_diagnose"}, {"name": "pc_user_admin"}]
    user = [{"role": "user", "content": "ลืมรหัสผ่านเข้าเครื่องของน้องในแผนก"}]
    b = agent.forced_it_call(user[0]["content"], tools, user)
    assert b["name"] == "pc_users" and b["input"] == {}
    q = "ตรวจปัญหาเครื่องนี้ทั้งหมดด้วย pc_diagnose area all"
    b = agent.forced_it_call(q, tools, [{"role": "user", "content": q}])
    assert b["name"] == "pc_diagnose" and b["input"]["area"] == "all"
    # ไม่บังคับเมื่อไม่ใช่งาน IT หรือเพิ่งได้ผลเครื่องมือกลับมา
    assert agent.forced_it_call("แต่งกลอนให้หน่อย", tools, [{"role": "user", "content": "แต่งกลอน"}]) is None
    res = [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "x", "content": "ok"}]}]
    assert agent.forced_it_call("ลืมรหัสผ่าน", tools, res) is None
    assert agent.forced_it_call("ลืมรหัสผ่าน", [{"name": "search_web"}], user) is None


def test_doctor_buttons_run_check_immediately(login, fake):
    """ปุ่มคุณหมอPC ต้องตรวจเครื่องทันที ไม่ให้โมเดลตอบเป็นคำแนะนำทั่วไปก่อน"""
    c = login()
    r = c.post("/api/chat", json={"message": "เครื่องพิมพ์พิมพ์ไม่ออก",
                                  "run_tool": {"name": "pc_diagnose", "input": {"area": "printer"}}}).json()
    assert not fake.calls   # ยังไม่ได้ถามโมเดล
    p = r["pending"][0]
    assert p["name"] == "pc_diagnose" and p["input"] == {"area": "printer"} and p["run_on"] == "pc"
    fake.script = [[text("พบ Spooler หยุดทำงาน")]]
    r2 = c.post("/api/approve", json={"conversation_id": r["conversation_id"], "decisions": {p["id"]: True},
                                      "client_results": {p["id"]: {"output": '{"findings":[{"problem":"Spooler stopped"}]}'}}}).json()
    assert r2["reply"] == "พบ Spooler หยุดทำงาน"
    assert "Spooler stopped" in fake.calls[-1]["messages"][-1]["content"][0]["content"]
    # สั่งตรงได้เฉพาะเครื่องมืออ่านอย่างเดียว และค่าต้องถูกต้อง
    for bad in ({"name": "pc_fix", "input": {}}, {"name": "pc_user_admin", "input": {}},
                {"name": "pc_diagnose", "input": {"area": "rm -rf"}}, {"name": "pc_diagnose", "input": {"cmd": "x"}}):
        assert c.post("/api/chat", json={"message": "x", "run_tool": bad}).status_code == 400


def test_doctor_buttons_all_send_direct_check():
    import pathlib
    html = pathlib.Path(__file__).resolve().parent.parent.joinpath("static/app.html").read_text(encoding="utf-8")
    block = html[html.index('{ en: "PC Doctor"'):html.index('{ en: "Security"')]
    assert block.count('{ name: "pc_diagnose", input: { area: "') == 5 and block.count('{ name: "pc_users", input: {} }') == 1


def test_direct_call_validation():
    assert agent.direct_call("check_link", {"text": " http://x.y "})["input"] == {"text": "http://x.y"}
    for n, inp in (("check_link", {}), ("check_link", {"text": 5}), ("open_app", {"name": ""}), ("send_email", {}),
                   ("run_command", {"command": "x"}), ("pc_diagnose", {"area": "all", "x": 1})):
        with pytest.raises(ValueError):
            agent.direct_call(n, inp)
