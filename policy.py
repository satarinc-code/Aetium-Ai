"""นโยบายความปลอดภัยแบบ Agents Rule of Two (Meta) + ระดับความเสี่ยงต่อเครื่องมือ (OpenAI) + ไฟล์นโยบายที่ผู้ใช้แก้เองได้

ในรอบงานเดียว (นับจากข้อความล่าสุดที่ผู้ใช้พิมพ์เอง) agent ไม่ควรมีครบ 3 อย่างโดยไม่มีคนยืนยัน
  A = อ่านข้อมูลที่ไม่น่าเชื่อถือ (เว็บ ไฟล์ อีเมลขาเข้า MCP)
  B = เข้าถึงข้อมูลส่วนตัว (ความจำ คลังเอกสาร ไฟล์ในเครื่อง)
  C = ทำการเปลี่ยนแปลงหรือส่งข้อมูลออก (ส่งอีเมล เขียนไฟล์ รันคำสั่ง ตั้งงาน เรียก API ที่เขียนข้อมูล)
ถ้าการกระทำถัดไปทำให้ครบ A+B+C: แชตปกติ = ถามผู้ใช้ก่อน, งานตามเวลา/เบื้องหลัง (ไม่มีคนยืนยัน) = ปฏิเสธ

ไฟล์นโยบาย DATA_DIR/policy.rules (บรรทัดละกฎ กฎแรกที่ตรงชนะ, # = หมายเหตุ):
    allow run_command "Get-*"        ไม่ต้องถาม (ยกเว้นคำสั่งอันตราย และการส่งอีเมล ซึ่งถามเสมอ)
    ask   save_document *            ถามก่อนทุกครั้ง
    deny  read_webpage "*.ru*"       ห้ามเด็ดขาด
รูปแบบที่ 3 จับกับค่าอาร์กิวเมนต์หลักของเครื่องมือ (command, url, to, path, query ...) ใช้ * และ ? ได้ ไม่สนตัวพิมพ์
"""
from __future__ import annotations

import fnmatch
import re
import shlex
from pathlib import Path

import config

UNTRUSTED = {"read_webpage", "search_web", "web_fetch", "web_search", "read_my_file", "read_workspace_file",
             "search_my_files", "read_scanned", "screenshot", "delegate_research", "list_inbox", "read_email",
             "browse_page", "deep_research", "transcribe_audio", "ui_list", "read_calendar"}
PRIVATE = {"search_my_files", "read_my_file", "list_my_files", "read_workspace_file", "list_workspace",
           "list_inbox", "read_email", "read_calendar", "run_python"}
ACTION = {"send_email", "write_workspace_file", "run_command", "quarantine_file", "click", "type_text", "key",
          "schedule_task", "cancel_schedule", "ui_click", "ui_type", "add_calendar_event"}
# ระดับความเสี่ยง (แสดงในกล่องยืนยัน และใช้ในรายงาน)
HIGH = {"send_email", "run_command", "click", "type_text", "key", "ui_click", "ui_type", "quarantine_file"}
MEDIUM = {"write_workspace_file", "schedule_task", "cancel_schedule", "remember", "forget", "save_skill",
          "read_webpage", "run_python", "add_calendar_event", "browse_page"}
ARG_KEYS = ("command", "url", "to", "path", "query", "filename", "name", "file_id", "title")
NEVER_ALLOW = {"send_email"}   # กฎ allow ข้ามการยืนยันของเครื่องมือนี้ไม่ได้
READONLY_WORDS = re.compile(r"(^|_)(get|list|search|read|find|fetch|query|describe|show)(_|$)", re.I)

_cache: dict = {"mtime": None, "rules": []}


def is_external(name: str) -> bool:
    return name.startswith("mcp__") or name.startswith("api__")


def flags_of(name: str, inp: dict | None = None, method: str = "") -> set[str]:
    f: set[str] = set()
    if name in UNTRUSTED:
        f.add("A")
    if name in PRIVATE:
        f.add("B")
    if name in ACTION:
        f.add("C")
    if is_external(name):
        f.add("A")
        tool = name.split("__")[-1]
        if (method and method.upper() != "GET") or (not method and not READONLY_WORDS.search(tool)):
            f.add("C")
    return f


def risk_of(name: str) -> str:
    if name in HIGH:
        return "สูง"
    if name in MEDIUM or is_external(name):
        return "กลาง"
    return "ต่ำ"


def turn_flags(messages: list, has_private_context: bool = False) -> set[str]:
    """ธงที่เกิดแล้วในรอบนี้ (นับจากข้อความล่าสุดที่ผู้ใช้พิมพ์เอง)"""
    seen: set[str] = {"B"} if has_private_context else set()
    for m in reversed(messages):
        content = m.get("content")
        if m["role"] == "assistant":
            if isinstance(content, list):
                for b in content:
                    if b.get("type") in ("tool_use", "server_tool_use"):
                        seen |= flags_of(str(b.get("name", "")), b.get("input") or {}) - {"C"}
            continue
        if isinstance(content, str):
            break
        types = {b.get("type") for b in content}
        if types <= {"tool_result"}:
            continue
        if "document" in types or any(b.get("type") == "text" and b.get("text", "").startswith("<ไฟล์แนบ")
                                      for b in content):
            seen.add("A")
        break
    return seen


# ---------------- ไฟล์นโยบาย ----------------
def rules_path() -> Path:
    return config.DATA_DIR / "policy.rules"


def parse_rules(text: str) -> list[tuple[str, str, str]]:
    rules = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            parts = shlex.split(line)
        except ValueError:
            continue
        if len(parts) < 2 or parts[0].lower() not in ("allow", "ask", "deny"):
            continue
        rules.append((parts[0].lower(), parts[1], parts[2] if len(parts) > 2 else "*"))
    return rules


def rules() -> list[tuple[str, str, str]]:
    p = rules_path()
    try:
        mt = p.stat().st_mtime
    except OSError:
        return []
    if _cache["mtime"] != mt:
        _cache.update(mtime=mt, rules=parse_rules(p.read_text(encoding="utf-8", errors="replace")))
    return _cache["rules"]


def _arg(inp: dict) -> str:
    for k in ARG_KEYS:
        if inp.get(k) not in (None, ""):
            return str(inp[k])
    return ""


def user_rule(name: str, inp: dict) -> tuple[str, str] | None:
    value = _arg(inp or {}).lower()
    for verdict, tool_pat, arg_pat in rules():
        if fnmatch.fnmatchcase(name.lower(), tool_pat.lower()) and fnmatch.fnmatchcase(value, arg_pat.lower()):
            return verdict, f'กฎของคุณ: {verdict} {tool_pat} "{arg_pat}"'
    return None


def decide(name: str, inp: dict, seen: set[str], mode: str = "aetium", method: str = "") -> tuple[str | None, str]:
    """คืน (คำตัดสิน, เหตุผล) คำตัดสิน: deny / ask / allow / None (ใช้ค่าปกติของเครื่องมือ)"""
    r = user_rule(name, inp)
    if r and r[0] == "deny":
        return r
    mine = flags_of(name, inp, method)
    if "C" in mine and {"A", "B"} <= (seen | mine):
        why = ("ครบ 3 เงื่อนไขเสี่ยงในรอบเดียว (Rule of Two): อ่านข้อมูลภายนอก + เข้าถึงข้อมูลส่วนตัว "
               "แล้วกำลังจะเปลี่ยนแปลง/ส่งข้อมูลออก")
        if mode in ("scheduled", "research"):
            return "deny", why + " — งานที่ไม่มีคนยืนยันทำไม่ได้"
        return "ask", why
    if r:
        if r[0] == "allow" and name in NEVER_ALLOW:
            return None, ""
        return r
    return None, ""


def explain(seen: set[str]) -> str:
    names = {"A": "อ่านข้อมูลภายนอก", "B": "เข้าถึงข้อมูลส่วนตัว", "C": "ทำการเปลี่ยนแปลง/ส่งออก"}
    return ", ".join(names[f] for f in sorted(seen)) or "-"


TEMPLATE = """# นโยบายของ Aetium (แก้ได้ บันทึกแล้วมีผลทันที)
# รูปแบบ: allow|ask|deny  ชื่อเครื่องมือ  "รูปแบบค่า"   (* = อะไรก็ได้)
# ตัวอย่าง:
# allow run_command "Get-*"
# ask   save_document *
# deny  read_webpage "*.ru*"
"""
