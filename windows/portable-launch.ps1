# เปิด Aetium จาก External Harddisk (ถูกคัดลอกไปเป็น <ไดรฟ์>\Aetium\launch.ps1)
# ทุกอย่างอยู่บนไดรฟ์: โปรแกรม ข้อมูล โมเดล ไม่ติดตั้งอะไรลงเครื่องที่เสียบ และปิด Ollama ของไดรฟ์ให้เมื่อปิดหน้าต่าง
$ErrorActionPreference = "Continue"
$env:PYTHONIOENCODING = "utf-8"   # ให้ Python พิมพ์ภาษาไทย/✓ ได้ในหน้าต่างทุกภาษา
$Root = $PSScriptRoot
# mode.txt = "fixed" เมื่อติดตั้งแบบออฟไลน์ลงเครื่อง (ทุกอย่างอยู่ในโฟลเดอร์เดียวเหมือนกัน แต่เข้ารหัสข้อมูลด้วย EFS ได้)
$mode = try { (Get-Content (Join-Path $Root "mode.txt") -Raw -ErrorAction Stop).Trim() } catch { "portable" }
if ($mode -ne "fixed") { $env:AETIUM_PORTABLE = "1" }
$env:DATA_DIR = Join-Path $Root "data"
$env:WORKSPACE_DIR = Join-Path $Root "workspace"
$env:OLLAMA_MODELS = Join-Path $Root "models"
$env:OLLAMA_HOST = "127.0.0.1:11435"          # พอร์ตแยก ไม่ชนกับ Ollama ที่ติดตั้งในเครื่องนั้น
$env:OLLAMA_URL = "http://127.0.0.1:11435"
$env:OLLAMA_FLASH_ATTENTION = "1"
$env:OLLAMA_KV_CACHE_TYPE = "q8_0"
$env:AETIUM_HANDOFF_PORT = "47612"            # เปิดคู่กับ Aetium ที่ติดตั้งในเครื่องได้
function Up { try { Invoke-WebRequest "$env:OLLAMA_URL/api/version" -UseBasicParsing -TimeoutSec 2 | Out-Null; $true } catch { $false } }
$srv = $null
if (-not (Up)) {
    $srv = Start-Process (Join-Path $Root "ollama\ollama.exe") -ArgumentList "serve" -WindowStyle Hidden -PassThru
    for ($i = 0; $i -lt 20 -and -not (Up); $i++) { Start-Sleep 1 }
}
$app = Join-Path $Root "app"
$p = Start-Process (Join-Path $Root "python\pythonw.exe") -ArgumentList "`"$app\desktop.py`"" -WorkingDirectory $app -PassThru
$p.WaitForExit()
# ปิดหน้าต่างแล้ว (รวมถึงรีสตาร์ตหลังอัปเดต): รอจนไม่มี Aetium จากไดรฟ์นี้ แล้วปิด Ollama ของไดรฟ์ ให้ถอดไดรฟ์ได้
do {
    Start-Sleep 3
    $alive = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*$app*desktop.py*" }
} while ($alive)
if ($srv) { Get-Process ollama* -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$Root*" } | Stop-Process -Force -ErrorAction SilentlyContinue }
