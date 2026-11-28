@echo off
chcp 65001 >nul
REM ===== เปิด Aetium โหมดฟรี บน PC เครื่องนี้ =====
REM ค่าเริ่มต้น: เปิดได้เฉพาะเครื่องนี้ (ปลอดภัยกว่า คนอื่นในเครือข่ายเข้าไม่ได้)
REM ถ้าต้องการให้เครื่องอื่นในวง LAN เข้าได้ ให้รัน: windows\start.bat lan
cd /d "%~dp0.."
if not exist .venv (echo [!] ยังไม่ได้ติดตั้ง ให้รัน windows\setup.bat ก่อน & pause & exit /b 1)
set HOST=127.0.0.1
if /i "%~1"=="lan" set HOST=0.0.0.0
if /i "%AETIUM_LAN%"=="true" set HOST=0.0.0.0
if "%HOST%"=="0.0.0.0" echo [i] เปิดให้เครื่องอื่นในวง LAN เข้าได้ที่ http://^<IP เครื่องนี้^>:8000 (Windows จะถามเรื่อง Firewall)
start "" http://localhost:8000
.venv\Scripts\python -m uvicorn server:app --host %HOST% --port 8000 --workers 1
pause
