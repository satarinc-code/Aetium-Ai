# รัน Aetium บน Windows Server (กรณีไม่มี Docker) — รันใน PowerShell ที่โฟลเดอร์ Aetium
# ครั้งแรก:  py -3.12 -m venv .venv ; .\.venv\Scripts\pip install -r requirements.txt
# ให้รันอัตโนมัติหลังเปิดเครื่อง: ใช้ Task Scheduler สั่งสคริปต์นี้ "At startup"
Set-Location $PSScriptRoot\..
.\.venv\Scripts\uvicorn.exe server:app --host 0.0.0.0 --port 8000 --workers 1
