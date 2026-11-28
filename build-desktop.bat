@echo off
chcp 65001 >nul
REM สร้าง Aetium.exe สำหรับแจก (รันบน Windows ที่มี Python 3.10+)
py -m pip install -r requirements-desktop.txt pyinstaller
py -m PyInstaller --noconfirm --onefile --windowed --name Aetium desktop.py
echo.
echo เสร็จแล้ว: dist\Aetium.exe  วางไฟล์ .env (มี AETIUM_SERVER=...) ไว้โฟลเดอร์เดียวกับ Aetium.exe
pause
