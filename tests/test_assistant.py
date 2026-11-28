"""ค้นเว็บฟรี, เรียนรู้ด้วยตนเอง (ความจำ + ทักษะ)"""
import json

import pytest

from conftest import text, tool

DDG_PAGE = """<div class="result results_links"><h2 class="result__title">
<a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.example.go.th%2Fnews&amp;rut=x">ข่าว <b>วิทยาลัย</b></a></h2>
<a class="result__snippet" href="//duckduckgo.com/l/?uddg=x">ประกาศรับสมัคร <b>2569</b></a></div>
<div class="result"><a href="https://duckduckgo.com/y.js?ad=1" class="result__a">โฆษณา</a></div>
<div class="result"><a class="result__a" href="https://docs.python.org/3/">Python docs</a></div>"""


def test_parse_duckduckgo():
    import websearch
    r = websearch.parse_ddg(DDG_PAGE)
    assert r[0] == {"title": "ข่าว วิทยาลัย", "url": "https://www.example.go.th/news", "snippet": "ประกาศรับสมัคร 2569"}
    assert [x["url"] for x in r] == ["https://www.example.go.th/news", "https://docs.python.org/3/"]


def test_fetch_blocks_internal_addresses():
    import websearch
    for url in ["http://127.0.0.1:8000/api/admin/users", "http://192.168.1.1/", "http://169.254.169.254/latest", "file:///etc/passwd"]:
        with pytest.raises(ValueError):
            websearch.fetch(url)


def test_fetch_html_to_text(monkeypatch):
    import httpx

    import websearch
    monkeypatch.setattr(websearch, "_check_public", lambda u: None)
    page = "<html><head><title>หน้าข่าว</title><script>x=1</script></head><body><nav>เมนู</nav><h1>หัวข้อ</h1><p>เนื้อหา <b>สำคัญ</b></p></body></html>"
    monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Response(200, text=page, headers={"content-type": "text/html"},
                                                                     request=httpx.Request("GET", url)))
    r = websearch.fetch("https://news.example.com/a")
    assert r["title"] == "หน้าข่าว" and "เนื้อหา สำคัญ" in r["text"] and "x=1" not in r["text"] and "เมนู" not in r["text"]


def test_tool_sets_per_mode(monkeypatch):
    import agent
    import config
    from tools import Ctx
    ctx = Ctx(user={"id": 1})
    names = lambda: {t["name"] for t in agent.tools_list(ctx)}  # noqa: E731
    assert "web_search" in names() and "search_web" not in names()            # Claude: ค้นเว็บของ Anthropic
    monkeypatch.setattr(config, "CLAUDE_WEB", "free")
    assert "search_web" in names() and "web_search" not in names()            # Claude + ตัวค้นฟรี
    monkeypatch.setattr(config, "LLM_PROVIDER", "ollama")
    assert {"search_web", "read_webpage", "save_skill"} <= names()             # โหมดฟรี
    monkeypatch.setattr(config, "LITE", True)
    assert {"search_web", "read_webpage", "save_skill", "use_skill"} <= names() and "delegate_research" not in names() and "send_email" in names()
    monkeypatch.setattr(config, "SEARCH_ENGINE", "off")
    assert "search_web" not in names()


def test_search_web_tool_in_chat(login, fake, monkeypatch):
    import config
    import websearch
    monkeypatch.setattr(config, "CLAUDE_WEB", "free")
    monkeypatch.setattr(websearch, "search", lambda q, n=6: [{"title": "ผล", "url": "https://a.example", "snippet": q}])
    c = login()
    fake.script = [[tool("search_web", {"query": "ปฏิทินวันหยุด 2570"})], [text("พบแล้ว")]]
    assert c.post("/api/chat", json={"message": "ค้นวันหยุด"}).json()["reply"] == "พบแล้ว"
    out = json.loads(fake.calls[-1]["messages"][-1]["content"][0]["content"])
    assert out["results"][0]["snippet"] == "ปฏิทินวันหยุด 2570"


def test_skill_tools_save_and_reuse(login, fake):
    a, b = login(), login()
    steps = "1. หัวเรื่อง: บันทึกข้อความ\n2. ส่วนราชการ ... \n3. ลงนาม ผอ. เสมอ"
    fake.script = [[tool("save_skill", {"name": "ร่างบันทึกขออนุมัติ", "when_to_use": "เมื่อผู้ใช้ขอร่างบันทึกขออนุมัติ", "steps": steps})],
                   [text("บันทึกวิธีทำไว้แล้ว")]]
    a.post("/api/chat", json={"message": "ร่างบันทึกขออนุมัติ"})
    sk = a.get("/api/skills").json()
    assert sk[0]["name"] == "ร่างบันทึกขออนุมัติ" and sk[0]["version"] == 1 and b.get("/api/skills").json() == []
    assert sk[0]["status"] == "draft"  # ทักษะใหม่เป็นร่างจนกว่าผู้ใช้ยืนยัน
    a.post("/api/chat", json={"message": "ร่างบันทึกขออนุมัติ"})
    assert "ร่างบันทึกขออนุมัติ: เมื่อผู้ใช้ขอ" not in json.dumps(fake.calls[-1]["system"], ensure_ascii=False)
    assert a.post(f"/api/skills/{sk[0]['id']}/status", json={"status": "active"}).json()["status"] == "active"
    # ทักษะอยู่ในคำสั่งระบบครั้งต่อไป และเรียกใช้ได้
    fake.script = [[tool("use_skill", {"name": "ร่างบันทึกขออนุมัติ"})], [text("ok")]]
    a.post("/api/chat", json={"message": "ร่างบันทึกขออนุมัติอีกฉบับ"})
    assert "ร่างบันทึกขออนุมัติ: เมื่อผู้ใช้ขอ" in json.dumps(fake.calls[-2]["system"], ensure_ascii=False)
    assert "ลงนาม ผอ." in fake.calls[-1]["messages"][-1]["content"][0]["content"]
    # บันทึกชื่อเดิม = ปรับปรุงฉบับใหม่
    fake.script = [[tool("save_skill", {"name": "ร่างบันทึกขออนุมัติ", "when_to_use": "x", "steps": "ฉบับใหม่"})], [text("ok")]]
    a.post("/api/chat", json={"message": "ปรับวิธี"})
    sk = a.get("/api/skills").json()[0]
    assert sk["version"] == 2 and sk["steps"] == "ฉบับใหม่" and sk["uses"] == 1
    fake.script = [[tool("save_skill", {"name": "x", "when_to_use": "y", "steps": "รหัสผ่าน router คือ 1234"})], [text("ไม่บันทึก")]]
    a.post("/api/chat", json={"message": "จำ"})
    assert len(a.get("/api/skills").json()) == 1
    assert a.delete(f"/api/skills/{sk['id']}").status_code == 200 and a.get("/api/skills").json() == []


def test_self_learning_on_open(login, fake):
    import db
    c = login()
    fake.script = [[text("ได้ครับ")]]
    c.post("/api/chat", json={"message": "ผมดูแลเครือข่ายอาคาร 3 ช่วยเขียนขั้นตอนเช็ก switch ให้หน่อย"})
    old = db.add_memory(c.user["id"], "ข้อมูลงาน", "ดูแลอาคาร 2")
    learned = {"memories": [{"category": "ข้อมูลงาน", "fact": "ดูแลเครือข่ายอาคาร 3"},
                            {"category": "อื่นๆ", "fact": "รหัสผ่าน wifi คือ 1234"}],
               "forget_ids": [old, 999999],
               "skills": [{"name": "ตรวจสุขภาพ switch", "when_to_use": "ผู้ใช้ขอเช็ก switch", "steps": "1. show int status\n2. show log"}]}
    fake.script = [[text("```json\n" + json.dumps(learned, ensure_ascii=False) + "\n```")]]
    n_before = len(fake.calls)
    r = c.post("/api/learn", json={"auto": True}).json()
    assert r == {"memories": 1, "forgot": 1, "skills": ["ตรวจสุขภาพ switch"]}
    facts = [m["fact"] for m in c.get("/api/memories").json()]
    assert "ดูแลเครือข่ายอาคาร 3" in facts and "ดูแลอาคาร 2" not in facts and not any("รหัสผ่าน" in f for f in facts)
    assert c.get("/api/skills").json()[0]["source"] == "learned"
    learn_call = fake.calls[n_before]
    assert "tools" not in learn_call and "switch" in json.dumps(learn_call["messages"][0]["content"], ensure_ascii=False)
    sk = c.get("/api/skills").json()[0]
    assert sk["status"] == "draft"  # ทักษะที่เรียนเองต้องให้ผู้ใช้เปิดใช้ก่อน
    # เปิดอีกครั้งในรอบเดียวกัน: ไม่เรียก AI ซ้ำ
    n = len(fake.calls)
    assert c.post("/api/learn", json={"auto": True}).json().get("skipped") and len(fake.calls) == n
    # กด "เรียนรู้ตอนนี้" = บังคับ (ไม่มีแชตใหม่จึงไม่เรียก AI)
    assert c.post("/api/learn", json={"auto": False}).json() == {"memories": 0, "forgot": 0, "skills": []}


def test_learning_handles_bad_json(login, fake):
    c = login()
    fake.script = [[text("ok")]]
    c.post("/api/chat", json={"message": "สวัสดี"})
    fake.script = [[text("ขอโทษ ไม่มี JSON")]]
    assert c.post("/api/learn").json() == {"memories": 0, "forgot": 0, "skills": []}
