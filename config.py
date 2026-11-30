"""ค่าตั้งค่าทั้งหมด อ่านจาก environment / ไฟล์ .env (ดู .env.example)"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


DATA_DIR = Path(os.getenv("DATA_DIR", BASE_DIR / "data")).resolve()
# โหมดเก็บถาวร: ความจำ/ทักษะ/แชตที่ถูกลืม ลบ หรือแก้ ย้ายเข้าคลังแทนการลบทิ้ง (กู้คืนได้)
ARCHIVE = os.getenv("ARCHIVE", "true").lower() != "false"
FILES_DIR = DATA_DIR / "files"
DB_PATH = DATA_DIR / "aetium.db"

MODEL = os.getenv("AETIUM_MODEL", "claude-opus-5-5")
EFFORT = os.getenv("AETIUM_EFFORT", "high")              # low / medium / high / xhigh / max
MAX_TOKENS = int(os.getenv("AETIUM_MAX_TOKENS", "32000"))
USE_FALLBACKS = env_bool("USE_FALLBACKS", True)          # ถ้าโมเดลหลักปฏิเสธ ให้เซิร์ฟเวอร์สลับโมเดลสำรอง
ENABLE_WEB = env_bool("ENABLE_WEB", True)                # ค้นเว็บ/อ่านหน้าเว็บ (Anthropic รันให้)
MAX_STEPS = int(os.getenv("MAX_STEPS", "25"))
MAX_HISTORY_MESSAGES = int(os.getenv("MAX_HISTORY_MESSAGES", "160"))

ORG_NAME = os.getenv("ORG_NAME", "Aetium")  # ชื่อที่แสดงบนแท็บเบราว์เซอร์
DAILY_TOKEN_LIMIT = int(os.getenv("DAILY_TOKEN_LIMIT", "2000000"))  # ต่อคนต่อวัน 0 = ไม่จำกัด
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "25"))
MAX_MEDIA_MB = int(os.getenv("MAX_MEDIA_MB", "4096"))   # ไฟล์เสียง/วิดีโอประชุม (mp4 ฯลฯ) ใหญ่ได้ เก็บลงดิสก์ทีละส่วน
SESSION_DAYS = int(os.getenv("SESSION_DAYS", "30"))
COOKIE_SECURE = env_bool("COOKIE_SECURE", False)         # true เมื่อเปิดผ่าน HTTPS
TRUST_PROXY = env_bool("TRUST_PROXY", False)             # true เมื่ออยู่หลัง reverse proxy (Caddy/nginx)

# อีเมล
EMAIL_DRY_RUN = env_bool("EMAIL_DRY_RUN", True)
EMAIL_ALLOWED_DOMAINS = [d.strip().lower() for d in os.getenv("EMAIL_ALLOWED_DOMAINS", "").split(",") if d.strip()]
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM = os.getenv("SMTP_FROM", SMTP_USER)

FILES_DIR.mkdir(parents=True, exist_ok=True)

# ---- ผู้ให้บริการ AI ----
# claude = Claude API (เก่งที่สุด มีค่าใช้จ่ายตามการใช้งาน)
# ollama = โมเดลโอเพนซอร์สรันบนเครื่องของคุณเอง (ฟรี ไม่มีค่า API แต่ความสามารถต่ำกว่า)
# LOW_SPEC=true = โหมดเครื่องสเปกต่ำ (PC สำนักงาน CPU อย่างเดียว RAM 8 GB): โมเดลเล็ก บริบทสั้น เครื่องมือน้อย คำสั่งระบบสั้น
LOW_SPEC = env_bool("LOW_SPEC", False)
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "ollama" if LOW_SPEC else "claude").strip().lower()
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
# qwen3:4b-instruct = รุ่นไม่คิดยาว ตอบเร็วและเรียกเครื่องมือได้ดี (qwen3:4b รุ่นปัจจุบันเป็นรุ่น "คิดก่อนตอบ" ช้ามากบนเครื่องสเปกต่ำ)
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "") or ("qwen3:4b-instruct" if LOW_SPEC else "qwen3:8b")
OLLAMA_NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "") or (4096 if LOW_SPEC else 16384))  # ใหญ่ = ใช้ RAM มาก
_gpu = os.getenv("OLLAMA_NUM_GPU", "").strip()
OLLAMA_NUM_GPU = int(_gpu) if _gpu.lstrip("-").isdigit() else None   # จำนวนชั้นบนการ์ดจอ (ว่าง = ให้ Ollama/AUTO_TUNE เลือก)
AUTO_MODEL = env_bool("AUTO_MODEL", True)   # เลือกโมเดลที่ดีที่สุดที่ลงไว้และเครื่องที่เปิดอยู่รันไหว ทุกครั้งที่เปิด (modelpick.py)
AUTO_TUNE = env_bool("AUTO_TUNE", True)   # ตรวจการ์ดจอ/RAM ตอนเปิดโปรแกรม แล้วเลือก context และการวางโมเดลบนการ์ดจอให้เร็วที่สุด (hwtune.py)
OLLAMA_MAX_OUTPUT = int(os.getenv("OLLAMA_MAX_OUTPUT", "") or (1500 if LOW_SPEC else 8192))
OLLAMA_MAX_MESSAGES = int(os.getenv("OLLAMA_MAX_MESSAGES", "") or 0)  # จำกัดจำนวนข้อความ 0 = ใช้งบโทเค็น (CONTEXT_BUDGET) แทน
OLLAMA_TOOLS = env_bool("OLLAMA_TOOLS", True)                  # false = โมเดลตอบอย่างเดียว ไม่เรียกเครื่องมือ
OLLAMA_VISION = env_bool("OLLAMA_VISION", False)               # true เมื่อใช้โมเดลที่อ่านรูปได้ (เช่น qwen2.5vl, gemma3)
OLLAMA_THINK = os.getenv("OLLAMA_THINK", "").strip().lower()  # false = ไม่คิดนาน ตอบเร็ว
OLLAMA_TIMEOUT = int(os.getenv("OLLAMA_TIMEOUT", "900"))
# เครื่องมือที่ให้โมเดลเล็กใช้ (น้อย = คำสั่งสั้น เรียกผิดน้อย) ปรับได้ด้วย LITE_TOOLS=ชื่อ,ชื่อ
LITE_TOOLS = [t.strip() for t in os.getenv("LITE_TOOLS", "get_current_datetime,remember,forget,save_document,"
                                          "list_my_files,read_my_file,search_my_files,search_web,read_webpage,save_skill,use_skill,"
                                          "schedule_task,list_schedules,read_scanned,save_spreadsheet,send_email,"
                                          "run_python,make_chart,save_presentation,save_pdf,deep_research,start_background_task,"
                                          "transcribe_audio,add_calendar_event,list_events,list_inbox,read_email,"
                                          "ui_list,ui_click,ui_type,pc_diagnose,pc_fix,pc_users,pc_user_admin,check_link,generate_image,photo_edit,"
                                          "list_apps,open_app,open_path,open_vscode,browser_open,browser_read,browser_click,"
                                          "browser_type,browser_key,browser_back,poe2_meta,poe2_builds,poe2_plan,isolation_status,run_untrusted_script,setup_isolation,aetium_shield,backup_encryption_key").split(",") if t.strip()]
IS_FREE = LLM_PROVIDER in ("ollama", "openai_compat")   # โมเดลในเครื่อง (ไม่มีค่า API)
LITE = IS_FREE and LOW_SPEC

# ---- ค้นเว็บแบบฟรี (ใช้ได้ทุกโหมด) ----
SEARCH_ENGINE = os.getenv("SEARCH_ENGINE", "duckduckgo").strip().lower()   # duckduckgo / searxng / off
SEARXNG_URL = os.getenv("SEARXNG_URL", "http://searxng:8080").rstrip("/")
FETCH_ALLOW_PRIVATE = env_bool("FETCH_ALLOW_PRIVATE", False)  # true = ให้อ่านเว็บภายในเครือข่ายได้ด้วย (ระวัง)
# Claude: ใช้ค้นเว็บของ Anthropic (ดีกว่า มีค่าใช้จ่ายเล็กน้อย) หรือ free = ใช้ตัวค้นฟรีเหมือนโหมดอื่น
CLAUDE_WEB = os.getenv("CLAUDE_WEB", "anthropic").strip().lower()

# ---- เรียนรู้ด้วยตนเอง ----
AUTO_LEARN = env_bool("AUTO_LEARN", True)            # ทบทวนแชตล่าสุดแล้วจำเอง + สร้างทักษะใหม่ ทุกครั้งที่เปิดโปรแกรม
LEARN_EVERY_HOURS = float(os.getenv("LEARN_EVERY_HOURS", "6"))  # ทำไม่ถี่กว่านี้ (ประหยัด)

# ความปลอดภัย
CHAT_PER_MINUTE = int(os.getenv("CHAT_PER_MINUTE", "20"))   # จำกัดจำนวนข้อความต่อนาทีต่อผู้ใช้ (0 = ไม่จำกัด)
ANTIVIRUS = os.getenv("ANTIVIRUS", "auto")                    # auto = ใช้ Windows Defender/ClamAV ถ้ามี / off = ตรวจแบบคงที่อย่างเดียว

# ---- ความจำและบริบท (ตามรายงานแนวทาง) ----
EMBED_MODEL = os.getenv("EMBED_MODEL", "").strip()          # เช่น bge-m3 (ค้นความจำด้วยเวกเตอร์เพิ่ม) ว่าง = trigram อย่างเดียว
CONTEXT_BUDGET = int(os.getenv("CONTEXT_BUDGET", "") or (int(OLLAMA_NUM_CTX * 0.55) if IS_FREE else 120000))  # โทเค็นของประวัติที่ส่งโมเดล
COMPACT_AT = float(os.getenv("COMPACT_AT", "0.8"))           # ประวัติเกินกี่ส่วนของงบ ให้สรุปส่วนเก่า
KEEP_TOOL_RESULTS = int(os.getenv("KEEP_TOOL_RESULTS", "2"))  # ผลเครื่องมือกี่รอบล่าสุดที่ส่งเต็ม (ที่เก่ากว่าย่อ)
READ_LIMIT = int(os.getenv("READ_LIMIT", "") or (6000 if LITE else 40000))  # อ่านไฟล์/เว็บยาวเกินนี้ ส่งเฉพาะส่วนที่เกี่ยว
DYNAMIC_TOOLS = env_bool("DYNAMIC_TOOLS", LITE)               # เลือกเครื่องมือตามงาน (โมเดลเล็กเห็นน้อยลง)

# ---- Ollama ให้เร็วขึ้น ----
OLLAMA_KEEP_ALIVE = os.getenv("OLLAMA_KEEP_ALIVE", "30m")    # ค้างโมเดลไว้ในหน่วยความจำ
OLLAMA_WARMUP = env_bool("OLLAMA_WARMUP", True)              # โหลดโมเดลล่วงหน้าตอนเปิดโปรแกรม

# ---- โหมดผสม: โมเดลในเครื่องเป็นหลัก ส่งงานยากให้ Claude ----
HYBRID = env_bool("HYBRID", False)                  # ต้องมี ANTHROPIC_API_KEY
HYBRID_AUTO = env_bool("HYBRID_AUTO", False)        # true = ส่งให้ Claude เองเมื่อโมเดลเล็กล้มเหลว (ข้อมูลออกนอกเครื่อง)
HYBRID_DAILY_TOKENS = int(os.getenv("HYBRID_DAILY_TOKENS", "200000"))
SAFE_READER = env_bool("SAFE_READER", False)        # อ่านเว็บผ่านตัวสรุปที่ไม่มีเครื่องมือก่อน (กันคำสั่งแฝง เพิ่มค่าใช้จ่าย)

# ---- งานตามเวลา / MCP / เสียง / หน้าจอ ----
SCHEDULER = env_bool("SCHEDULER", True)
MCP_ENABLED = env_bool("MCP_ENABLED", True)
VOICE = env_bool("VOICE", True)                     # พูดสั่งงาน (ต้องติดตั้ง faster-whisper)
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "small")
# ถอดเสียงประชุม: เน้นแม่น (ไทย/อังกฤษ) ทำเบื้องหลังจึงใช้ตัวใหญ่ได้ ดาวน์โหลดครั้งแรก ~1.6 GB ฟรี
MEETING_WHISPER_MODEL = os.getenv("MEETING_WHISPER_MODEL", "large-v3-turbo")
MEETING_DEFAULT_LANG = os.getenv("MEETING_DEFAULT_LANG", "th")   # ใช้เมื่อตรวจภาษาไม่มั่นใจ
COMPUTER_USE = env_bool("COMPUTER_USE", True)       # ควบคุม PC/เบราว์เซอร์ผ่าน Aetium Desktop (คลิก/พิมพ์ถามก่อนทุกครั้ง · ภาพหน้าจอเฉพาะโหมด Claude)
VISION_MODEL = os.getenv("VISION_MODEL", "").strip()  # โมเดลอ่านรูป/เอกสารสแกนในโหมดฟรี เช่น qwen2.5vl:3b

# ---------------- รอบ 2: แนวทางบริษัทใหญ่ ----------------
PII_GUARD = os.getenv("PII_GUARD", "mask").strip().lower()       # mask / ask / off  กรองข้อมูลส่วนตัวก่อนส่งออกนอกเครื่อง
# OpenAI-compatible (LM Studio, llama.cpp server, AMD Lemonade, Foundry Local, vLLM): LLM_PROVIDER=openai_compat
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "http://localhost:1234/v1").rstrip("/")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
# รันโค้ด Python ในแซนด์บ็อกซ์ (code interpreter)
RUN_PYTHON = env_bool("RUN_PYTHON", True)
LOCAL_ONLY = env_bool("AETIUM_LOCAL_ONLY", False)   # Desktop ตั้งเป็น true: รับเฉพาะ Host 127.0.0.1/localhost
ISOLATE_UNTRUSTED = env_bool("ISOLATE_UNTRUSTED", True)   # C2: โค้ดจากรอบที่มีข้อมูลภายนอก รันนอกบัญชีผู้ใช้ถ้าทำได้
PYTHON_TIMEOUT = int(os.getenv("PYTHON_TIMEOUT", "60"))
PYTHON_MEMORY_MB = int(os.getenv("PYTHON_MEMORY_MB", "512"))
# อีเมลขาเข้า (IMAP) รหัสผ่านเก็บในคลังรหัสลับ: python manage.py secret set imap_password
IMAP_HOST = os.getenv("IMAP_HOST", "")
IMAP_USER = os.getenv("IMAP_USER", "")
IMAP_PORT = int(os.getenv("IMAP_PORT", "993"))
# เบราว์เซอร์จริงสำหรับเว็บที่ใช้ JavaScript: auto = ใช้ Playwright เมื่อหน้า HTML ปกติแทบไม่มีข้อความ / off
BROWSER_RENDER = os.getenv("BROWSER_RENDER", "auto").strip().lower()
# ส่ง traces ออกเป็น OpenTelemetry (OTLP/HTTP JSON) เช่น http://localhost:4318
OTEL_ENDPOINT = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").rstrip("/")
HOOKS_ALLOW_COMMANDS = env_bool("HOOKS_ALLOW_COMMANDS", False)
A2A_ENABLED = env_bool("A2A_ENABLED", False)          # ให้ agent อื่นส่งงานให้ Aetium (ต้องตั้ง A2A_TOKEN)
A2A_TOKEN = os.getenv("A2A_TOKEN", "")
PROMPT_GUARD_MODEL = os.getenv("PROMPT_GUARD_MODEL", "").strip()   # โมเดลเล็กตรวจคำสั่งแฝงเพิ่ม (ว่าง = ใช้คำสำคัญอย่างเดียว)
TTS = env_bool("TTS", True)                                # ปุ่มอ่านออกเสียงคำตอบ (ใช้เสียงของ Windows/เบราว์เซอร์)
TASK_WORKER = env_bool("TASK_WORKER", True)            # คิวงานเบื้องหลัง (ปิดในเทสต์)
