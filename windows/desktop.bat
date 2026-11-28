@echo off
chcp 65001 >nul
REM ===== เปิด Aetium Desktop บนเครื่องนี้ (รันเซิร์ฟเวอร์ในตัว + ให้ Aetium ทำงานกับไฟล์และคำสั่งบนเครื่องได้) =====
cd /d "%~dp0.."
if not exist .venv (echo [!] ยังไม่ได้ติดตั้ง ให้รัน windows\setup.bat ก่อน & pause & exit /b 1)
start "" .venv\Scripts\pythonw.exe desktop.py
