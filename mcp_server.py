"""เปิดความจำและทักษะของ Aetium ให้แอป AI อื่นอ่านผ่าน MCP (อ่านอย่างเดียว)

ใช้กับ Claude Desktop / แอปที่รองรับ MCP แบบ stdio:
    python mcp_server.py --user <ชื่อผู้ใช้>
ตัวอย่างใน claude_desktop_config.json:
    {"mcpServers": {"aetium": {"command": "C:\\\\...\\\\.venv\\\\Scripts\\\\python.exe",
                               "args": ["C:\\\\...\\\\aetium\\\\mcp_server.py", "--user", "me"]}}}
ไม่มีเครื่องมือเขียน/ลบ เพื่อไม่ให้แอปอื่นแก้ความจำของคุณ ข้อมูลลับถูกปิดบังก่อนส่งออก
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import db  # noqa: E402
import memory  # noqa: E402
import security  # noqa: E402


def build(username: str):
    from mcp.server.mcpserver import MCPServer
    db.init()
    user = db.user_by_name(username)
    if not user:
        raise SystemExit(f"ไม่พบผู้ใช้ {username}")
    uid = user["id"]
    srv = MCPServer("aetium", instructions="ความจำและทักษะส่วนตัวของผู้ใช้จาก Aetium (อ่านอย่างเดียว)")

    @srv.tool()
    def search_memories(query: str, limit: int = 10) -> list[dict]:
        """ค้นความจำของผู้ใช้ที่เกี่ยวกับ query (ความชอบ ข้อมูลงาน บทเรียน)"""
        core, found = memory.relevant_memories(uid, query, max(1, min(limit, 30)))
        return [{"category": m["category"], "fact": security.redact(m["fact"])} for m in core + found]

    @srv.tool()
    def list_skills() -> list[dict]:
        """รายการทักษะ (วิธีทำงานที่ผู้ใช้ยืนยันแล้ว)"""
        return [{"name": s["name"], "when_to_use": s["when_to_use"]} for s in db.list_skills(uid)
                if s.get("status", "active") == "active"]

    @srv.tool()
    def get_skill(name: str) -> dict:
        """อ่านขั้นตอนของทักษะตามชื่อ"""
        s = db.get_skill(uid, name)
        if not s or s.get("status", "active") != "active":
            return {"error": "ไม่พบทักษะ"}
        return {"name": s["name"], "when_to_use": s["when_to_use"], "steps": security.redact(s["steps"])}
    return srv


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", required=True)
    build(ap.parse_args().user).run()
