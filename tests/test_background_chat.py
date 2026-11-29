"""เปลี่ยนแชตระหว่างรอ: คำสั่งไม่หาย ทำงานต่อเบื้องหลัง กลับมาดูผล/อนุมัติต่อได้"""
import threading

from conftest import text, tool


def test_user_message_saved_while_running_and_running_flag(login, fake, monkeypatch):
    import agent
    import server
    c = login()
    cid = "ab" * 16
    gate, seen = threading.Event(), {}
    real = agent._call

    def slow(ctx, *a, **k):
        seen["conv"] = c.get(f"/api/conversations/{cid}").json()   # ระหว่างคิด: เปิดแชตนี้จากที่อื่น
        seen["list"] = c.get("/api/conversations").json()
        gate.set()
        return real(ctx, *a, **k)
    monkeypatch.setattr(agent, "_call", slow)
    fake.script = [[text("เสร็จแล้ว")]]
    r = c.post("/api/chat", json={"message": "สรุปรายงานให้หน่อย", "new_id": cid}).json()
    assert r["conversation_id"] == cid and r["reply"] == "เสร็จแล้ว"
    assert seen["conv"]["running"] is True and seen["conv"]["messages"][0]["text"] == "สรุปรายงานให้หน่อย"
    assert any(x["id"] == cid and x["running"] for x in seen["list"])
    after = c.get(f"/api/conversations/{cid}").json()
    assert after["running"] is False and [m["role"] for m in after["messages"]] == ["user", "assistant"]
    assert cid not in server._running


def test_new_id_cannot_take_over_another_users_chat(login, fake):
    a, b = login(), login()
    cid = "cd" * 16
    fake.script = [[text("ของ A")]]
    assert a.post("/api/chat", json={"message": "x", "new_id": cid}).json()["conversation_id"] == cid
    fake.script = [[text("ของ B")]]
    rb = b.post("/api/chat", json={"message": "y", "new_id": cid}).json()
    assert rb["conversation_id"] != cid
    assert a.get(f"/api/conversations/{cid}").json()["messages"][-1]["text"] == "ของ A"
    assert b.post("/api/chat", json={"message": "y", "new_id": "../etc"}).status_code == 422


def test_pending_shown_when_coming_back(login, fake):
    c = login()
    fake.script = [[tool("list_workspace", {}, "toolu_bg")]]
    r = c.post("/api/chat", json={"message": "ดูไฟล์ในเครื่อง"}).json()
    cid = r["conversation_id"]
    conv = c.get(f"/api/conversations/{cid}").json()   # ผู้ใช้เปลี่ยนแชตแล้วกลับมา
    assert conv["pending"]["pending"][0]["id"] == "toolu_bg"
    assert any(x["id"] == cid and x["waiting"] for x in c.get("/api/conversations").json())
    fake.script = [[text("มีไฟล์ a.py")]]
    c.post("/api/approve", json={"conversation_id": cid, "decisions": {"toolu_bg": True},
                                 "client_results": {"toolu_bg": {"output": "a.py"}}})
    assert c.get(f"/api/conversations/{cid}").json()["pending"] is None


def test_failed_run_does_not_leave_half_saved_message(login, fake, monkeypatch):
    import agent
    from fastapi import HTTPException
    c = login()
    fake.script = [[text("ok")]]
    cid = c.post("/api/chat", json={"message": "แรก"}).json()["conversation_id"]
    monkeypatch.setattr(agent, "_call", lambda *a, **k: (_ for _ in ()).throw(HTTPException(503, "AI ไม่ว่าง")))
    assert c.post("/api/chat", json={"message": "ที่สอง", "conversation_id": cid}).status_code == 503
    assert [m["text"] for m in c.get(f"/api/conversations/{cid}").json()["messages"]] == ["แรก", "ok"]
