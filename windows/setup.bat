@echo off
chcp 65001 >nul
REM ===== ติดตั้ง Aetium บน PC Windows (ไม่ใช้ Docker) — รันครั้งแรกครั้งเดียว =====
cd /d "%~dp0.."

where py >nul 2>nul
if errorlevel 1 (
  echo [!] ยังไม่มี Python  ติดตั้ง Python 3.12 จาก https://www.python.org/downloads/ แล้วติ๊ก "Add python.exe to PATH"
  start https://www.python.org/downloads/
  pause & exit /b 1
)

if exist .env goto install
echo.
echo เลือกสมองของ Aetium
echo   1 = ฟรี: โมเดลโอเพนซอร์สรันในเครื่องนี้ (ต้องติดตั้ง Ollama, ช้ากว่า, ไม่มีค่าใช้จ่าย)
echo   2 = Claude API: เก่งที่สุด จ่ายตามการใช้งาน (ต้องมี API key จาก console.anthropic.com)
choice /c 12 /n /m "พิมพ์ 1 หรือ 2: "
if errorlevel 2 (
  copy .env.example .env >nul
  echo.
  echo เปิดไฟล์ .env ให้แล้ว: วาง API key หลัง ANTHROPIC_API_KEY= แล้วกดบันทึกและปิดหน้าต่าง
  notepad .env
) else (
  copy .env.lowspec.example .env >nul
)

:install
echo [1/3] ติดตั้งแพ็กเกจ Python ...
if not exist .venv py -3 -m venv .venv
.venv\Scripts\python -m pip install --upgrade pip -q
.venv\Scripts\pip install -q -r requirements.txt -r requirements-desktop.txt -r requirements-mcp.txt -r requirements-extra.txt || (echo [!] ติดตั้งแพ็กเกจไม่สำเร็จ & pause & exit /b 1)

findstr /b /c:"LLM_PROVIDER=ollama" .env >nul
if errorlevel 1 goto admin
where ollama >nul 2>nul
if errorlevel 1 (
  echo [!] ยังไม่มี Ollama  ดาวน์โหลดและติดตั้งจาก https://ollama.com/download แล้วรันสคริปต์นี้ใหม่
  start https://ollama.com/download
  pause & exit /b 1
)
for /f "tokens=1,* delims==" %%a in ('findstr /b "OLLAMA_MODEL=" .env') do set MODEL=%%b
for /f "tokens=1" %%m in ("%MODEL%") do set MODEL=%%m
if "%MODEL%"=="" set MODEL=qwen3:4b-instruct
echo [2/3] ดาวน์โหลดโมเดล %MODEL% (ครั้งแรกใช้เวลาสักพัก) ...
ollama pull %MODEL% || (echo [!] ดาวน์โหลดโมเดลไม่สำเร็จ ตรวจอินเทอร์เน็ต & pause & exit /b 1)
rem ทำให้ Ollama เร็วขึ้นและใช้หน่วยความจำน้อยลง (มีผลหลังปิด-เปิด Ollama ใหม่)
setx OLLAMA_FLASH_ATTENTION 1 >nul
setx OLLAMA_KV_CACHE_TYPE q8_0 >nul
echo     ตั้ง OLLAMA_FLASH_ATTENTION=1 และ OLLAMA_KV_CACHE_TYPE=q8_0 แล้ว (ปิด Ollama ที่ถาดไอคอนแล้วเปิดใหม่ครั้งหนึ่ง)

:admin
echo [3/3] สร้างบัญชีของคุณ ...
.venv\Scripts\python manage.py list-users | findstr /c:" admin " >nul
if errorlevel 1 .venv\Scripts\python manage.py create-admin

echo.
echo เสร็จแล้ว  เปิดใช้งาน: windows\desktop.bat (โปรแกรมบนเครื่อง ทำงานกับไฟล์/คำสั่งได้) หรือ windows\start.bat (แบบเว็บ)
pause
