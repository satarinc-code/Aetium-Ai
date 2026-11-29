import io
import json

import docx
import openpyxl

from conftest import text, tool


# ---------- การเข้าสู่ระบบ ----------
def test_health_and_auth_required(app_client):
    assert app_client.get("/health").json()["ok"] is True
    assert app_client.get("/api/me").status_code == 401
    assert app_client.post("/api/chat", json={"message": "hi"}).status_code == 401


def test_login_logout_and_cookie(app_client, make_user):
    from fastapi.testclient import TestClient

    import server
    u, pw = make_user()
    c = TestClient(server.app)
    assert c.post("/api/login", json={"username": u["username"], "password": "wrong-pass-123"}).status_code == 401
    r = c.post("/api/login", json={"username": u["username"].upper(), "password": pw})
    assert r.status_code == 200 and r.json()["token"] is None  # เว็บได้ cookie อย่างเดียว
    assert "httponly" in r.headers["set-cookie"].lower()
    assert c.get("/api/me").json()["username"] == u["username"]
    c.post("/api/logout")
    assert c.get("/api/me").status_code == 401


def test_desktop_gets_bearer_token(app_client, make_user):
    u, pw = make_user()
    r = app_client.post("/api/login", json={"username": u["username"], "password": pw}, headers={"x-aetium-desktop": "1"})
    tok = r.json()["token"]
    app_client.cookies.clear()
    assert app_client.get("/api/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 200


def test_login_throttle(app_client, make_user):
    u, _ = make_user()
    for _ in range(5):
        app_client.post("/api/login", json={"username": u["username"], "password": "nope-nope-nope"})
    r = app_client.post("/api/login", json={"username": u["username"], "password": "nope-nope-nope"})
    assert r.status_code == 429


def test_inactive_user_cannot_login(app_client, make_user):
    u, pw = make_user(active=0)
    assert app_client.post("/api/login", json={"username": u["username"], "password": pw}).status_code == 401


def test_change_password(login):
    c = login()
    assert c.post("/api/me", json={"old_password": "wrong", "new_password": "new-password-99"}).status_code in (400, 403)
    assert c.post("/api/me", json={"old_password": "correct-horse-1", "new_password": "short"}).status_code == 400
    assert c.post("/api/me", json={"old_password": "correct-horse-1", "new_password": "new-password-99"}).status_code == 200


def test_college_features_removed(app_client, login):
    a = login("admin")
    for path in ["/services", "/staff", "/api/staff/tickets", "/api/briefing"]:  # /api/tasks = งานเบื้องหลัง (รอบ 2)
        assert a.get(path).status_code in (404, 405), path
    names = {t["name"] for t in __import__("agent").tools_list()}
    assert not names & {"book_room", "borrow_equipment", "create_it_ticket", "add_task", "list_tasks"}


def test_security_headers(app_client):
    h = app_client.get("/").headers
    assert "content-security-policy" in h and h["x-frame-options"] == "DENY"


# ---------- แชต ----------
def test_chat_reply_and_history_persist(login, fake):
    c = login()
    fake.script = [[text("สวัสดีครับ ผม Aetium")]]
    r = c.post("/api/chat", json={"message": "สวัสดี"}).json()
    assert r["reply"] == "สวัสดีครับ ผม Aetium"
    cid = r["conversation_id"]
    fake.script = [[text("จำได้ครับ")]]
    c.post("/api/chat", json={"message": "จำได้ไหม", "conversation_id": cid})
    sent = fake.calls[-1]["messages"]
    assert [m["role"] for m in sent] == ["user", "assistant", "user"]
    assert fake.calls[-1]["model"] == "claude-opus-5-5"
    assert fake.calls[-1]["output_config"] == {"effort": "high"}
    conv = c.get(f"/api/conversations/{cid}").json()
    assert len(conv["messages"]) == 4
    assert c.get("/api/conversations").json()[0]["id"] == cid


def test_users_are_isolated(login, fake):
    a, b = login(), login()
    fake.script = [[text("ลับ")]]
    cid = a.post("/api/chat", json={"message": "ของ A"}).json()["conversation_id"]
    assert b.get(f"/api/conversations/{cid}").status_code == 404
    assert b.get("/api/conversations").json() == []
    # B ส่งข้อความเข้า conversation_id ของ A ไม่ได้ -> ได้แชตใหม่ของตัวเอง
    fake.script = [[text("x")]]
    r = b.post("/api/chat", json={"message": "แอบ", "conversation_id": cid}).json()
    assert r["conversation_id"] != cid


def test_learning_memory_goes_into_system_prompt(login, fake):
    c = login()
    fake.script = [[tool("remember", {"category": "preference", "fact": "ชอบคำตอบสั้น"})], [text("จำแล้วครับ")]]
    r = c.post("/api/chat", json={"message": "ฉันชอบคำตอบสั้นๆ จำไว้นะ"}).json()
    assert r["reply"] == "จำแล้วครับ" and r["steps"][0]["tool"] == "remember"
    assert any("ชอบคำตอบสั้น" in m["fact"] for m in c.get("/api/memories").json())
    fake.script = [[text("ok")]]
    c.post("/api/chat", json={"message": "อีกเรื่อง"})
    system = json.dumps(fake.calls[-1]["system"], ensure_ascii=False)
    assert "ชอบคำตอบสั้น" in system


def test_remember_rejects_secrets(login, fake):
    c = login()
    fake.script = [[tool("remember", {"category": "x", "fact": "รหัสผ่าน wifi คือ abc12345"})], [text("ไม่จำครับ")]]
    c.post("/api/chat", json={"message": "จำรหัส"})
    assert c.get("/api/memories").json() == []


def test_save_document_docx_download_and_owner_only(login, fake):
    a, b = login(), login()
    content = "# บันทึกข้อความ\n\n**เรื่อง** ทดสอบ\n\n- ข้อหนึ่ง\n- ข้อสอง\n\n| ก | ข |\n|---|---|\n| 1 | 2 |"
    fake.script = [[tool("save_document", {"filename": "บันทึก.docx", "content": content})], [text("เสร็จแล้ว")]]
    a.post("/api/chat", json={"message": "ร่างบันทึก"})
    tr = fake.calls[-1]["messages"][-1]["content"][0]
    out = json.loads(tr["content"])
    url = out["download_url"]
    r = a.get(url)
    assert r.status_code == 200
    d = docx.Document(io.BytesIO(r.content))
    body = "\n".join(p.text for p in d.paragraphs)
    assert "บันทึกข้อความ" in body and "ข้อหนึ่ง" in body and len(d.tables) == 1
    assert b.get(url).status_code == 404


def test_save_spreadsheet(login, fake):
    c = login()
    fake.script = [[tool("save_spreadsheet", {"filename": "สรุป.xlsx", "sheets": [
        {"name": "คะแนน", "rows": [["ชื่อ", "คะแนน"], ["ก", 10], ["ข", 20]]}]})], [text("ok")]]
    c.post("/api/chat", json={"message": "ทำตาราง"})
    out = json.loads(fake.calls[-1]["messages"][-1]["content"][0]["content"])
    wb = openpyxl.load_workbook(io.BytesIO(c.get(out["download_url"]).content))
    assert wb.active["A1"].value == "ชื่อ" and wb.active["B3"].value == 20


def test_upload_and_attach_text_file(login, fake):
    c = login()
    up = c.post("/api/files", files={"f": ("notes.txt", "เนื้อหาไฟล์แนบ 123".encode(), "text/plain")}).json()
    fake.script = [[text("สรุปแล้ว")]]
    c.post("/api/chat", json={"message": "สรุปไฟล์นี้", "file_ids": [up["id"]]})
    sent = json.dumps(fake.calls[-1]["messages"][-1], ensure_ascii=False)
    assert "เนื้อหาไฟล์แนบ 123" in sent
    assert [f["id"] for f in c.get("/api/files").json()] == [up["id"]]
    assert c.delete(f"/api/files/{up['id']}").status_code == 200


def test_attach_image_becomes_image_block(login, fake):
    c = login()
    png = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                        "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")
    up = c.post("/api/files", files={"f": ("a.png", png, "image/png")}).json()
    fake.script = [[text("เป็นรูป")]]
    c.post("/api/chat", json={"message": "ดูรูป", "file_ids": [up["id"]]})
    assert fake.calls[-1]["messages"][-1]["content"][0]["type"] == "image"


def test_cannot_attach_other_users_file(login, fake):
    a, b = login(), login()
    up = a.post("/api/files", files={"f": ("x.txt", b"x", "text/plain")}).json()
    assert b.post("/api/chat", json={"message": "x", "file_ids": [up["id"]]}).status_code == 404


def test_email_requires_approval_dry_run(login, fake):
    import config
    c = login()
    outbox = config.DATA_DIR / "outbox.log"
    before = outbox.read_text(encoding="utf-8") if outbox.exists() else ""
    fake.script = [[text("ขออนุมัติส่ง"), tool("send_email", {"to": "a@example.com", "subject": "ทดสอบ", "body": "สวัสดี"})]]
    r = c.post("/api/chat", json={"message": "ส่งอีเมล"}).json()
    assert r["pending"][0]["name"] == "send_email" and r["pending"][0]["needs_approval"]
    assert (outbox.read_text(encoding="utf-8") if outbox.exists() else "") == before  # ยังไม่ส่ง
    fake.script = [[text("ส่งแล้ว")]]
    r2 = c.post("/api/approve", json={"conversation_id": r["conversation_id"],
                                      "decisions": {r["pending"][0]["id"]: True}}).json()
    assert r2["reply"] == "ส่งแล้ว"
    assert "a@example.com" in outbox.read_text(encoding="utf-8")


def test_email_rejected_is_not_sent(login, fake):
    import config
    c = login()
    fake.script = [[tool("send_email", {"to": "nobody@example.org", "subject": "x", "body": "y"})]]
    r = c.post("/api/chat", json={"message": "ส่ง"}).json()
    fake.script = [[text("ไม่ส่งครับ")]]
    c.post("/api/approve", json={"conversation_id": r["conversation_id"], "decisions": {r["pending"][0]["id"]: False}})
    outbox = config.DATA_DIR / "outbox.log"
    assert "nobody@example.org" not in (outbox.read_text(encoding="utf-8") if outbox.exists() else "")
    assert fake.calls[-1]["messages"][-1]["content"][0]["is_error"] is True


def test_pc_tool_round_trip(login, fake):
    c = login()
    fake.script = [[tool("list_workspace", {}, "toolu_pc")]]
    r = c.post("/api/chat", json={"message": "ดูไฟล์ในเครื่อง"}).json()
    assert r["pending"][0]["run_on"] == "pc"
    fake.script = [[text("มีไฟล์ a.py")]]
    r2 = c.post("/api/approve", json={"conversation_id": r["conversation_id"], "decisions": {"toolu_pc": True},
                                      "client_results": {"toolu_pc": {"output": '{"entries":["a.py"]}', "is_error": False}}}).json()
    assert r2["reply"] == "มีไฟล์ a.py"
    tr = fake.calls[-1]["messages"][-1]["content"][0]
    assert tr["tool_use_id"] == "toolu_pc" and "a.py" in tr["content"]


def test_new_message_while_pending_closes_tool_use(login, fake):
    c = login()
    fake.script = [[tool("send_email", {"to": "a@example.com", "subject": "s", "body": "b"}, "toolu_x")]]
    cid = c.post("/api/chat", json={"message": "ส่ง"}).json()["conversation_id"]
    fake.script = [[text("โอเค")]]
    assert c.post("/api/chat", json={"message": "ไม่เอาแล้ว", "conversation_id": cid}).json()["reply"] == "โอเค"
    first = fake.calls[-1]["messages"][-1]["content"][0]
    assert first["type"] == "tool_result" and first["tool_use_id"] == "toolu_x"


def test_refusal_is_rolled_back(login, fake):
    c = login()
    fake.script = [([], "refusal")]
    r = c.post("/api/chat", json={"message": "เรื่องต้องห้าม"}).json()
    assert r.get("refused")
    assert c.get(f"/api/conversations/{r['conversation_id']}").json()["messages"] == []


def test_quota_exceeded(login, fake):
    c = login(daily_limit=100)
    fake.script = [[text("ครั้งแรก")]]
    assert c.post("/api/chat", json={"message": "1"}).status_code == 200  # ใช้ไป 150 tokens
    r = c.post("/api/chat", json={"message": "2"})
    assert r.status_code == 429 and "โควตา" in r.json()["detail"]
    assert c.get("/api/me").json()["tokens_today"] == 150


def test_unknown_tool_from_model_is_error(login, fake):
    c = login()
    fake.script = [[tool("rm_rf_everything", {})], [text("ทำไม่ได้")]]
    c.post("/api/chat", json={"message": "x"})
    assert fake.calls[-1]["messages"][-1]["content"][0]["is_error"] is True


# ---------- แอดมิน ----------
def test_admin_endpoints(login, fake):
    user, admin = login(), login("admin")
    assert user.get("/api/admin/users").status_code == 403
    r = admin.post("/api/admin/users", json={"username": "newbie", "display_name": "น้องใหม่",
                                             "password": "password-1234", "role": "user"})
    assert r.status_code == 200, r.text
    uid = r.json()["id"]
    assert admin.post("/api/admin/users", json={"username": "newbie", "display_name": "x",
                                                "password": "password-1234"}).status_code in (400, 409)
    assert admin.post(f"/api/admin/users/{uid}", json={"daily_limit": 5000, "active": False}).status_code == 200
    row = [u for u in admin.get("/api/admin/users").json() if u["id"] == uid][0]
    assert row["daily_limit"] == 5000 and not row["active"]
    # แก้ชื่อที่แสดง: ตัดช่องว่างเกิน, ว่าง = ใช้ชื่อผู้ใช้, ยาวเกินไม่รับ
    assert admin.post(f"/api/admin/users/{uid}", json={"display_name": "  คุณ   ใหม่ "}).status_code == 200
    assert [u for u in admin.get("/api/admin/users").json() if u["id"] == uid][0]["display_name"] == "คุณ ใหม่"
    admin.post(f"/api/admin/users/{uid}", json={"display_name": "   "})
    assert [u for u in admin.get("/api/admin/users").json() if u["id"] == uid][0]["display_name"] == "newbie"
    assert admin.post(f"/api/admin/users/{uid}", json={"display_name": "x" * 101}).status_code == 422
    assert user.post("/api/me", json={"display_name": " ชื่อเล่น "}).status_code == 200
    assert user.get("/api/me").json()["display_name"] == "ชื่อเล่น"
    # แอดมินลดสิทธิ์ตัวเองไม่ได้
    assert admin.post(f"/api/admin/users/{admin.user['id']}", json={"role": "user"}).status_code == 400
    assert admin.post("/api/admin/users", json={"username": "st1", "display_name": "x", "password": "password-1234", "role": "staff"}).status_code == 422
    assert isinstance(admin.get("/api/admin/usage").json(), list)
    assert any(a["action"] == "user_created" for a in admin.get("/api/admin/audit").json())
    b = admin.get("/api/admin/backup")
    assert b.status_code == 200 and b.content[:15] == b"SQLite format 3"


def test_manage_cli_backup(tmp_path):
    import manage
    manage.main(["backup", str(tmp_path)])
    assert list(tmp_path.glob("aetium-*.db"))


# ---------- เครื่องมือบน PC (ส่วนที่ Aetium Desktop รัน) ----------
def test_pc_tools_sandbox(monkeypatch):
    import pytest

    import pc_tools
    pc_tools.workspace().mkdir(parents=True, exist_ok=True)
    pc_tools.write_workspace_file({"path": "src/a.py", "content": "print(1)"})
    pc_tools.write_workspace_file({"path": "src/a.py", "content": "print(2)"})
    assert pc_tools.read_workspace_file({"path": "src/a.py"}) == "print(2)"
    import journal
    assert any(t["files"] == ["src/a.py"] for t in journal.tasks(pc_tools.workspace()))
    assert "src/" in pc_tools.list_workspace({})["entries"]
    with pytest.raises(ValueError):
        pc_tools.read_workspace_file({"path": "../../etc/passwd"})
    monkeypatch.setenv("ALLOW_COMMANDS", "false")
    with pytest.raises(PermissionError):
        pc_tools.run_command({"command": "echo hi", "purpose": "test"})
    monkeypatch.setenv("ALLOW_COMMANDS", "true")
    assert "hi" in pc_tools.run_command({"command": "echo hi", "purpose": "test"})


def _desktop(monkeypatch, tmp_path):
    import importlib
    import sys
    import types
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace(settings={}))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    import desktop
    importlib.reload(desktop)
    asked, answer = [], [True]
    desktop.window = types.SimpleNamespace(create_confirmation_dialog=lambda t, m: asked.append(t) or answer[0])
    return desktop, asked, answer


def test_desktop_auto_approve_runs_without_asking(monkeypatch, tmp_path):
    desktop, asked, answer = _desktop(monkeypatch, tmp_path)
    monkeypatch.delenv("AUTO_APPROVE", raising=False)
    monkeypatch.delenv("ALLOW_COMMANDS", raising=False)
    b = desktop.PcBridge()
    assert b.run_tool("write_workspace_file", {"path": "auto.txt", "content": "hi"})["is_error"] is False
    assert "hi" in b.run_tool("run_command", {"command": "echo hi", "purpose": "t"})["output"]
    assert asked == []  # ไม่ถามเลย
    # คำสั่งอันตรายยังถามเสมอ
    answer[0] = False
    r = b.run_tool("run_command", {"command": "rm -rf build", "purpose": "ลบ"})
    assert r["is_error"] and len(asked) == 1 and "ลบ" in asked[0]
    log = b.action_log()
    assert [x["status"] for x in log] == ["ok", "ok", "denied"] and log[0]["tool"] == "write_workspace_file"
    assert b.run_tool("format_disk", {})["is_error"]


def test_desktop_confirm_mode(monkeypatch, tmp_path):
    desktop, asked, answer = _desktop(monkeypatch, tmp_path)
    monkeypatch.setenv("AUTO_APPROVE", "false")
    b = desktop.PcBridge()
    answer[0] = False
    assert b.run_tool("write_workspace_file", {"path": "x.txt", "content": "hello"})["is_error"] and asked
    n = len(asked)
    assert b.run_tool("list_workspace", {})["is_error"] is False and len(asked) == n  # อ่านอย่างเดียวไม่ถาม


def test_dangerous_command_detection():
    import pc_tools
    bad = ["Remove-Item x -Recurse", "del a.txt", "shutdown /r /t 0", "format C:", "Format-Volume -DriveLetter D",
           "reg delete HKLM\\X", "net user bob /add", "git push origin main", "Stop-Service spooler"]
    ok = ["ipconfig /all", "Get-Service", "Test-NetConnection 8.8.8.8", "Get-Process | Format-Table",
          "ssh admin@10.0.0.1 'show ip int brief'", "git status", "python app.py"]
    assert all(pc_tools.is_dangerous("run_command", {"command": c}) for c in bad)
    assert not any(pc_tools.is_dangerous("run_command", {"command": c}) for c in ok)
