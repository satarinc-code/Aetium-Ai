"""โหมดฟรี (Ollama): จำลองเซิร์ฟเวอร์ Ollama แล้วตรวจว่าลูปเครื่องมือ/การอนุมัติ/ไฟล์แนบใช้ได้เหมือน Claude"""
import base64
import json

import pytest


@pytest.fixture()
def ollama(monkeypatch):
    import config
    import llm_ollama
    monkeypatch.setattr(config, "LLM_PROVIDER", "ollama")
    monkeypatch.setattr(config, "IS_FREE", True)
    llm_ollama._no_tools.clear()
    llm_ollama._no_vision.clear()
    st = {"script": [], "calls": []}

    def post(payload):
        st["calls"].append(json.loads(json.dumps(payload)))
        item = st["script"].pop(0) if st["script"] else {"message": {"content": "ok"}}
        if isinstance(item, Exception):
            raise item
        return {"done_reason": "stop", "prompt_eval_count": 40, "eval_count": 10, **item}
    monkeypatch.setattr(llm_ollama, "_post", post)
    return st


def call(name, args):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}}


def test_free_mode_chat_and_tools(login, ollama):
    c = login()
    ollama["script"] = [call("remember", {"category": "preference", "fact": "ใช้ฟอนต์ TH Sarabun"}),
                        {"message": {"content": "<think>คิดก่อน</think>จำแล้วครับ"}}]
    r = c.post("/api/chat", json={"message": "จำไว้ว่าใช้ TH Sarabun"}).json()
    assert r["reply"] == "จำแล้วครับ"  # ตัด <think> ออก
    first, second = ollama["calls"]
    assert first["model"] == "qwen3:8b" and first["messages"][0]["role"] == "system"
    names = {t["function"]["name"] for t in first["tools"]}
    assert "remember" in names and "web_search" not in names  # ไม่มีค้นเว็บในโหมดฟรี
    assert second["messages"][-1]["role"] == "tool" and second["messages"][-1]["tool_name"] == "remember"
    assert second["messages"][-2]["tool_calls"][0]["function"]["name"] == "remember"
    assert any("TH Sarabun" in m["fact"] for m in c.get("/api/memories").json())
    assert c.get("/api/me").json()["provider"] == "ollama"


def test_free_mode_approval_still_required(login, ollama):
    c = login()
    ollama["script"] = [call("send_email", {"to": "a@example.com", "subject": "s", "body": "b"})]
    r = c.post("/api/chat", json={"message": "ส่งเมล"}).json()
    assert r["pending"][0]["needs_approval"]
    ollama["script"] = [{"message": {"content": "ยกเลิกแล้ว"}}]
    r2 = c.post("/api/approve", json={"conversation_id": r["conversation_id"],
                                      "decisions": {r["pending"][0]["id"]: False}}).json()
    assert r2["reply"] == "ยกเลิกแล้ว"
    assert ollama["calls"][-1]["messages"][-1]["content"].startswith("ERROR:")


def test_model_without_tools_falls_back_to_text(login, ollama):
    import llm_ollama
    c = login()
    ollama["script"] = [llm_ollama.OllamaError('registry.ollama.ai/library/gemma2:2b does not support tools'),
                        {"message": {"content": "ตอบแบบข้อความ"}}]
    r = c.post("/api/chat", json={"message": "สวัสดี"}).json()
    assert r["reply"] == "ตอบแบบข้อความ"
    assert "tools" not in ollama["calls"][1] and "ไม่มีเครื่องมือ" in ollama["calls"][1]["messages"][0]["content"]
    c.post("/api/chat", json={"message": "อีกครั้ง", "conversation_id": r["conversation_id"]})
    assert "tools" not in ollama["calls"][2]  # จำไว้ ไม่ลองซ้ำ


def test_attachments_without_vision(login, ollama):
    c = login()
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
    up = c.post("/api/files", files={"f": ("a.png", png, "image/png")}).json()
    c.post("/api/chat", json={"message": "ดูรูป", "file_ids": [up["id"]]})
    last = ollama["calls"][-1]["messages"][-1]
    assert "images" not in last and "อ่านรูปไม่ได้" in last["content"]


def test_ollama_down_gives_clear_error(login, ollama):
    import llm_ollama
    c = login()
    ollama["script"] = [llm_ollama.OllamaError("เชื่อมต่อ Ollama ที่ http://ollama:11434 ไม่ได้ (ConnectError)")]
    r = c.post("/api/chat", json={"message": "x"})
    assert r.status_code == 502 and "Ollama" in r.json()["detail"]


def test_admin_ai_status(login, ollama, monkeypatch):
    import llm_ollama
    monkeypatch.setattr(llm_ollama, "status", lambda: {"ok": False, "models": [], "missing": ["qwen3:8b"]})
    a = login("admin")
    s = a.get("/api/admin/ai-status").json()
    assert s["provider"] == "ollama" and s["missing"] == ["qwen3:8b"]


def test_real_http_conversion(monkeypatch):
    """ทดสอบฟังก์ชัน _post จริงกับ httpx (จำลองเซิร์ฟเวอร์ด้วย MockTransport)"""
    import httpx

    import llm_ollama
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "สวัสดี"}, "done_reason": "stop",
                                         "prompt_eval_count": 5, "eval_count": 2})
    real = httpx.post
    monkeypatch.setattr(httpx, "post", lambda url, **kw: httpx.Client(transport=httpx.MockTransport(handler)).post(url, **kw))
    r = llm_ollama.create("qwen3:8b", 1000, [{"type": "text", "text": "sys"}], [{"role": "user", "content": "hi"}], [])
    assert r.content == [{"type": "text", "text": "สวัสดี"}] and r.stop_reason == "end_turn" and r.usage.output_tokens == 2
    assert seen["body"]["options"]["num_ctx"] == 16384 and seen["body"]["stream"] is False
    monkeypatch.setattr(httpx, "post", real)


def test_low_spec_profile(login, ollama, monkeypatch):
    import config
    monkeypatch.setattr(config, "LOW_SPEC", True)
    monkeypatch.setattr(config, "LITE", True)
    monkeypatch.setattr(config, "OLLAMA_MAX_MESSAGES", 4)
    monkeypatch.setattr(config, "OLLAMA_MAX_OUTPUT", 1500)
    monkeypatch.setattr(config, "COMPUTER_USE", False)
    c = login()
    cid = None
    for i in range(4):
        ollama["script"] = [{"message": {"content": f"ตอบ {i}"}}]
        r = c.post("/api/chat", json={"message": f"ถาม {i}", "conversation_id": cid}).json()
        cid = r["conversation_id"]
    p = ollama["calls"][-1]
    names = {t["function"]["name"] for t in p["tools"]}
    # ไม่มี VISION_MODEL จึงไม่มี OCR, ไม่ได้ตั้ง IMAP/COMPUTER_USE จึงไม่มีอีเมลขาเข้า/ควบคุมโปรแกรม
    assert names == set(config.LITE_TOOLS) - {"read_scanned", "list_inbox", "read_email", "ui_list", "ui_click", "ui_type"} - {
        "browser_open", "browser_read", "browser_click", "browser_type", "browser_key", "browser_back"}
    assert len(p["messages"][0]["content"]) < 1500  # คำสั่งระบบสั้น
    assert p["messages"][1]["role"] == "user" and len(p["messages"]) <= 5  # ส่งแค่ข้อความล่าสุด
    assert p["messages"][-1]["content"] == "ถาม 3" and p["options"]["num_predict"] == 1500
    # ประวัติเต็มยังเก็บไว้ในฐานข้อมูล
    assert len(c.get(f"/api/conversations/{cid}").json()["messages"]) == 8


def test_trim_keeps_tool_pairs():
    import llm_ollama
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "u1"},
            {"role": "assistant", "content": "", "tool_calls": [{}]}, {"role": "tool", "content": "r"},
            {"role": "assistant", "content": "a"}, {"role": "user", "content": "u2"},
            {"role": "assistant", "content": "", "tool_calls": [{}]}, {"role": "tool", "content": "r2"}]
    out = llm_ollama._trim(msgs, 3)
    assert out[0]["role"] == "system" and out[1] == {"role": "user", "content": "u2"} and len(out) == 4
    assert llm_ollama._trim(msgs, 2)[1]["content"] == "u2"  # ช่วงท้ายไม่มี user -> ย้อนไปหา


def test_thinking_leak_is_removed():
    import llm_ollama
    assert llm_ollama.clean_text("<think>คิด</think>\nคำตอบ") == "คำตอบ"
    assert llm_ollama.clean_text("Okay, the user wants...\n</think>\n\nสวัสดีครับ") == "สวัสดีครับ"
    assert llm_ollama.clean_text("ปกติ") == "ปกติ"


def test_typed_tool_calls_become_real_calls():
    import llm_ollama
    names = {"remember", "save_document", "search_web"}
    t, c = llm_ollama.text_tool_calls('remember(fact="ชื่อเล็ก (ชอบสั้น)", category="ความชอบ")', names)
    assert t == "" and c == [{"name": "remember", "input": {"fact": "ชื่อเล็ก (ชอบสั้น)", "category": "ความชอบ"}}]
    t, c = llm_ollama.text_tool_calls('ร่างให้แล้ว\n\nsave_document(filename="ลา.docx", content="# หัว\\nเนื้อหา")', names)
    assert t == "ร่างให้แล้ว" and c[0]["input"]["content"] == "# หัว\nเนื้อหา"
    t, c = llm_ollama.text_tool_calls('<tool_call>{"name": "search_web", "arguments": {"query": "python"}}</tool_call>', names)
    assert c == [{"name": "search_web", "input": {"query": "python"}}]
    t, c = llm_ollama.text_tool_calls("ใช้ฟังก์ชัน print(x) ใน Python", names)
    assert c == [] and "print(x)" in t


def test_ollama_typed_call_runs_tool(monkeypatch):
    import config
    import llm_ollama
    monkeypatch.setattr(llm_ollama, "_post", lambda p: {"message": {"content": 'remember(fact="ชอบกาแฟ")'}, "done_reason": "stop"})
    monkeypatch.setattr(llm_ollama, "_caps", lambda m: {"tools"})
    monkeypatch.setattr(config, "OLLAMA_TOOLS", True)
    r = llm_ollama.create("m", 100, "sys", [{"role": "user", "content": "จำไว้"}],
                          [{"name": "remember", "description": "", "input_schema": {"type": "object", "properties": {}}}])
    assert r.stop_reason == "tool_use" and r.content[0]["name"] == "remember" and r.content[0]["input"] == {"fact": "ชอบกาแฟ"}


def test_fake_download_domain_is_stripped(login, fake):
    from conftest import text
    c = login()
    fid = "0123456789abcdef0123456789abcdef"
    fake.script = [[text(f"ดาวน์โหลด: [ไฟล์](https://your-server.com/api/files/{fid})")]]
    assert c.post("/api/chat", json={"message": "x"}).json()["reply"] == f"ดาวน์โหลด: [ไฟล์](/api/files/{fid})"
