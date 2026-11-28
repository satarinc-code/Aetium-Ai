"""ส่งออกข้อมูลฝึกโมเดล (LoRA) จากการใช้งานจริง — python manage.py export-training [ไฟล์.jsonl]

เลือกเฉพาะแชตที่ผู้ใช้กด 👍 และไม่มี 👎 ในแชตนั้น ได้รูปแบบ chat + tool calls (แบบ OpenAI/Ollama ที่ Unsloth/TRL อ่านได้)
ความปลอดภัย: ปิดบังรหัสผ่าน/บัตร/เลขบัตรประชาชน (security.redact), ตัดผลจากเว็บ/ไฟล์ภายนอกออก (กันคำสั่งแฝงเข้าไปในโมเดล),
และตัดไฟล์แนบ ข้อมูลนี้เป็นข้อมูลส่วนตัว เก็บไว้ในเครื่องตัวเอง อย่าอัปโหลดขึ้นที่สาธารณะ
"""
from __future__ import annotations

import json
from pathlib import Path

import agent
import config
import db
import llm_ollama
import security
from tools import Ctx

EXTERNAL = "[ตัดเนื้อหาจากภายนอกออกเพื่อความปลอดภัย]"


def _clean(messages: list) -> list:
    out = []
    for m in messages:
        c = m["content"]
        if isinstance(c, str):
            out.append({**m, "content": security.redact(c)})
            continue
        blocks = []
        for b in c:
            t = b.get("type")
            if t in ("image", "document"):
                continue
            if t == "text":
                if b["text"].startswith("<ไฟล์แนบ"):
                    continue
                blocks.append({**b, "text": security.redact(b["text"])})
            elif t == "tool_result":
                r = b.get("content")
                r = r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)
                r = EXTERNAL if r.startswith("<ข้อมูลภายนอก") else security.redact(r[:4000])
                blocks.append({**b, "content": r})
            elif t == "tool_use":
                blocks.append({**b, "input": json.loads(security.redact(json.dumps(b.get("input", {}), ensure_ascii=False)))})
            elif t in ("server_tool_use", "web_search_tool_result", "web_fetch_tool_result"):
                continue  # เครื่องมือฝั่ง Anthropic: โมเดลเล็กไม่มี
            else:
                blocks.append(b)
        if blocks:
            out.append({**m, "content": blocks})
    return out


def export(path: str | None = None) -> tuple[Path, int]:
    path = Path(path or config.DATA_DIR / "training" / "aetium-train.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with db.conn() as c:
        rows = c.execute("SELECT user_id, conv_id, MIN(rating) AS lo, MAX(rating) AS hi FROM feedback "
                         "GROUP BY user_id, conv_id").fetchall()
    with path.open("w", encoding="utf-8") as fh:
        for r in rows:
            if r["hi"] <= 0 or r["lo"] < 0:
                continue
            conv = db.get_conversation(r["conv_id"], r["user_id"])
            user = db.user_by_id(r["user_id"])
            if not conv or not user:
                continue
            ctx = Ctx(user=user, conversation_id=r["conv_id"], provider="ollama")
            msgs = _clean(conv["history"])
            names = {b["name"] for m in msgs if m["role"] == "assistant" and isinstance(m["content"], list)
                     for b in m["content"] if b.get("type") == "tool_use"}
            tools = [t for t in agent.tools_list(ctx) if t["name"] in names and "input_schema" in t]
            system = agent.LITE_PROMPT if hasattr(agent, "LITE_PROMPT") else ""
            rec = {"messages": llm_ollama.to_ollama_messages(system, msgs, False),
                   "tools": llm_ollama.to_ollama_tools(tools)}
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n += 1
    return path, n
