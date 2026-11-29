# ติดตั้ง/อัปเดต Aetium แบบคลิกเดียว (ไม่ต้องใช้สิทธิ์ผู้ดูแลเครื่อง)
# ใช้ผ่าน Aetium-Setup-x.y.z.cmd (ไฟล์เดียว) หรือรันตรงจากโฟลเดอร์โปรแกรม: powershell -ExecutionPolicy Bypass -File windows\install.ps1
# ติดตั้ง: Python 3.12 (ถ้ายังไม่มี) + WebView2 + Ollama + โมเดล + Aetium + บัญชีผู้ใช้ + ไอคอนบน Desktop/Start แล้วเปิดโปรแกรม
# ติดตั้งซ้ำ = อัปเดต (เก็บข้อมูล ความจำ ไฟล์ .env และรหัสผ่านที่เปลี่ยนแล้วไว้ทั้งหมด)
param([string]$Source = "", [switch]$NoLaunch, [switch]$NoModel)

$ErrorActionPreference = "Continue"
$env:PYTHONIOENCODING = "utf-8"   # ให้ Python พิมพ์ภาษาไทย/✓ ได้ในหน้าต่างทุกภาษา   # PowerShell 5.1: "Stop" ทำให้ข้อความ stderr ของ pip/ollama กลายเป็นข้อผิดพลาด จึงตรวจผลเองทีละขั้น
$ProgressPreference = "SilentlyContinue"
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Model      = "qwen3:4b-instruct"   # ค่าสำรองใน .env เท่านั้น ตัวที่ใช้จริงเลือกตามเครื่องทุกครั้งที่เปิด (AUTO_MODEL)
# ดีที่สุด -> เล็กสุด (ตรงกับ modelpick.py): ขนาด GB, การ์ดจอ MB ที่วางได้ทั้งก้อน, RAM GB ถ้ารันบน CPU (0 = ไม่แนะนำ)
$Ladder     = @(@{n = "qwen3:14b"; gb = 9.3; vram = 11000; cpu = 0 }, @{n = "qwen3:8b"; gb = 5.2; vram = 6500; cpu = 30 },
                @{n = "qwen3:4b-instruct"; gb = 2.5; vram = 3500; cpu = 7 }, @{n = "qwen3:1.7b"; gb = 1.4; vram = 0; cpu = 0 })
$RamGB = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)
$Vram = 0
try {
    $smi = (Get-Command nvidia-smi -ErrorAction SilentlyContinue).Source
    if (-not $smi -and (Test-Path "$env:WINDIR\System32\nvidia-smi.exe")) { $smi = "$env:WINDIR\System32\nvidia-smi.exe" }
    if ($smi) { $Vram = (& $smi --query-gpu=memory.total --format=csv,noheader,nounits | ForEach-Object { [int]"$_".Trim() } | Measure-Object -Maximum).Maximum }
} catch {}
function Fits($m) {
    if (-not $m.vram) { return $true }
    if ($Vram -ge $m.vram) { return $true }
    if ($Vram -ge $m.vram * 0.8 -and $RamGB -ge 15) { return $true }
    return [bool]($m.cpu -and $RamGB -ge $m.cpu)
}
$existingEnv = Join-Path (Join-Path $env:USERPROFILE "Aetium\app") ".env"
if (Test-Path $existingEnv) {   # ติดตั้งทับ: ถ้าผู้ใช้ตั้งโมเดลอื่นนอกรายการไว้ ใช้ตัวนั้นใน .env ต่อ
    $m = Select-String -Path $existingEnv -Pattern "^OLLAMA_MODEL=(\S+)" | Select-Object -Last 1
    if ($m) { $Model = $m.Matches[0].Groups[1].Value }
}
$AdminUser  = '__ADMIN_USER__'
$AdminHash  = '__ADMIN_HASH__'      # scrypt hash เท่านั้น ไม่มีรหัสผ่านจริงในไฟล์นี้
$UpdateUrl  = '__UPDATE_URL__'
$Root = Join-Path $env:USERPROFILE "Aetium"   # ไม่ใช้ AppData: บางแอปถูกจำลองโฟลเดอร์ AppData ทำให้ไอคอนหาโปรแกรมไม่เจอ
$App  = Join-Path $Root "app"
$Data = Join-Path $Root "data"
$LogFile = Join-Path $Root "install.log"
New-Item -ItemType Directory -Force -Path $Root, $Data | Out-Null
try { Start-Transcript -Path $LogFile -Append | Out-Null } catch {}

trap { Write-Host ""; Write-Host "ติดตั้งไม่สำเร็จ: $_" -ForegroundColor Red; Write-Host "บันทึกอยู่ที่ $LogFile  แก้แล้วเปิดตัวติดตั้งอีกครั้งได้ (ข้อมูลเดิมไม่หาย)"; try { Stop-Transcript | Out-Null } catch {}; exit 1 }
function Step($n, $text) { Write-Host ""; Write-Host "[$n/8] $text" -ForegroundColor Cyan }
function Ok($text) { Write-Host "    ✓ $text" -ForegroundColor Green }
function Warn($text) { Write-Host "    ! $text" -ForegroundColor Yellow }
function Download($url, $out) {
    for ($i = 1; $i -le 3; $i++) {
        try { Invoke-WebRequest -Uri $url -OutFile $out -UseBasicParsing -ErrorAction Stop; return } catch { if ($i -eq 3) { throw }; Start-Sleep 3 }
    }
}
function Has-Winget { return [bool](Get-Command winget -ErrorAction SilentlyContinue) }

# ---------- 1. Python ----------
function Find-Python {
    # เลือก Python 3.10-3.13 ก่อน (แพ็กเกจเสริม เช่น ระบบฟังเสียง มีให้ครบ) ถ้ามีแต่รุ่นใหม่กว่า ใช้ได้แต่ไม่มีระบบฟังเสียง
    $cands = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $cands += (py -0p 2>$null | ForEach-Object { if ($_ -match '([A-Za-z]:\\.*python\.exe)') { $Matches[1] } })
    }
    $c = Get-Command python -ErrorAction SilentlyContinue
    if ($c) { $cands += $c.Source }
    foreach ($v in @("313", "312", "311", "310")) {
        foreach ($base in @("$env:LOCALAPPDATA\Programs\Python", "$env:ProgramFiles", "${env:ProgramFiles(x86)}", "C:\")) {
            $p = Join-Path $base "Python$v\python.exe"
            if (Test-Path $p) { $cands += $p }
        }
    }
    $found = @()
    foreach ($exe in ($cands | Where-Object { $_ -and $_ -notlike "*WindowsApps*" -and (Test-Path $_) } | Select-Object -Unique)) {
        $ver = "" | & $exe -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($ver -match "^3\.(\d+)$" -and [int]$Matches[1] -ge 10) { $found += [pscustomobject]@{ Exe = $exe; Minor = [int]$Matches[1] } }
    }
    $best = $found | Where-Object { $_.Minor -le 13 } | Sort-Object Minor -Descending | Select-Object -First 1
    if ($best) { return $best.Exe }
    if (-not $script:TriedPy312) { return $null }     # มีแต่รุ่นใหม่มาก: ลองติดตั้ง 3.12 ก่อน
    return ($found | Sort-Object Minor -Descending | Select-Object -First 1).Exe
}

Step 1 "ตรวจ Python"
$script:TriedPy312 = $false
$Py = Find-Python
if (-not $Py) {
    Write-Host "    กำลังติดตั้ง Python 3.12 ..."
    $script:TriedPy312 = $true
    if (Has-Winget) {
        try { winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements | Out-Null } catch {}
        $Py = Find-Python
    }
    if (-not $Py -or $Py -notlike "*Python312*") {
        try {
            $exe = Join-Path $env:TEMP "python-3.12-setup.exe"
            Download "https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe" $exe
            Start-Process $exe -ArgumentList "/quiet InstallAllUsers=0 PrependPath=0 Include_launcher=0 Include_test=0" -Wait
        } catch { Warn "ดาวน์โหลด Python 3.12 ไม่สำเร็จ ($_)" }
        $Py = Find-Python
    }
    if (-not $Py) { throw "ติดตั้ง Python ไม่สำเร็จ" }
}
Ok "Python: $Py"

# ---------- 2. WebView2 (หน้าต่างโปรแกรม) ----------
Step 2 "ตรวจ Microsoft Edge WebView2"
$wv = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
$hasWv = @("HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\$wv", "HKLM:\SOFTWARE\Microsoft\EdgeUpdate\Clients\$wv",
           "HKCU:\Software\Microsoft\EdgeUpdate\Clients\$wv") | Where-Object { Test-Path $_ }
if ($hasWv) { Ok "มีแล้ว" } else {
    try {
        $wvExe = Join-Path $env:TEMP "MicrosoftEdgeWebview2Setup.exe"
        Download "https://go.microsoft.com/fwlink/p/?LinkId=2124703" $wvExe
        Start-Process $wvExe -ArgumentList "/silent /install" -Wait
        Ok "ติดตั้งแล้ว"
    } catch { Warn "ติดตั้ง WebView2 ไม่สำเร็จ ($_) ถ้าหน้าต่าง Aetium ไม่ขึ้น ให้ติดตั้งจาก https://developer.microsoft.com/microsoft-edge/webview2/" }
}

# ---------- 3. Ollama ----------
function Find-Ollama {
    $c = Get-Command ollama -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    foreach ($p in @("$env:LOCALAPPDATA\Programs\Ollama\ollama.exe", "$env:ProgramFiles\Ollama\ollama.exe")) { if (Test-Path $p) { return $p } }
    return $null
}
function Ollama-Up { try { Invoke-WebRequest "http://127.0.0.1:11434/api/version" -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop | Out-Null; return $true } catch { return $false } }

Step 3 "ตรวจ Ollama (สมองของ Aetium ที่รันในเครื่อง ฟรี)"
$Ollama = Find-Ollama
if (-not $Ollama) {
    Write-Host "    กำลังติดตั้ง Ollama ..."
    if (Has-Winget) {
        try { winget install -e --id Ollama.Ollama --silent --accept-package-agreements --accept-source-agreements | Out-Null } catch {}
        $Ollama = Find-Ollama
    }
    if (-not $Ollama) {
        $oExe = Join-Path $env:TEMP "OllamaSetup.exe"
        Download "https://ollama.com/download/OllamaSetup.exe" $oExe
        Start-Process $oExe -ArgumentList "/VERYSILENT /NORESTART /SUPPRESSMSGBOXES" -Wait
        $Ollama = Find-Ollama
    }
    if (-not $Ollama) { throw "ติดตั้ง Ollama ไม่สำเร็จ" }
}
# ทำให้เร็วขึ้นและใช้หน่วยความจำน้อยลง
[Environment]::SetEnvironmentVariable("OLLAMA_FLASH_ATTENTION", "1", "User")
[Environment]::SetEnvironmentVariable("OLLAMA_KV_CACHE_TYPE", "q8_0", "User")
if (-not (Ollama-Up)) {
    $tray = Join-Path (Split-Path $Ollama) "ollama app.exe"
    if (Test-Path $tray) { Start-Process $tray } else { Start-Process $Ollama -ArgumentList "serve" -WindowStyle Hidden }
    for ($i = 0; $i -lt 30 -and -not (Ollama-Up); $i++) { Start-Sleep 2 }
}
Ok "Ollama: $Ollama"

# ---------- 4. โมเดล ----------
# ติดตั้งลงเครื่อง (ไม่ใช่ External Harddisk): ลงเฉพาะตัวที่ดีที่สุดที่เครื่องนี้รันไหว ประหยัดพื้นที่ที่สุด
# แล้วเอาโมเดลในรายการที่เครื่องนี้ไม่ได้ใช้ออก (ดาวน์โหลดใหม่ได้เสมอ) ทุกครั้งที่เปิด Aetium ยังเลือก/ปรับตามเครื่องเอง (modelpick.py)
Step 4 "ตัวรัน AI กับโมเดลที่เหมาะกับสเปกเครื่องอัตโนมัติเมื่อเปิดใช้ในเครื่องนั้น ๆ"
if ($NoModel) { Warn "ข้าม (-NoModel)" } else {
    $fit = @($Ladder | Where-Object { Fits $_ })
    $list = & $Ollama list 2>$null | Out-String
    $mdir = if ($env:OLLAMA_MODELS) { $env:OLLAMA_MODELS } else { Join-Path $env:USERPROFILE ".ollama\models" }
    $qual = (Split-Path -Qualifier $mdir).TrimEnd(":")
    $Best = $null
    foreach ($m in $fit) {   # ตัวดีที่สุดที่รันไหวก่อน ถ้าดาวน์โหลดไม่ได้/ที่ไม่พอ ลองตัวถัดไป
        if ($list -match [regex]::Escape($m.n)) { $Best = $m; Ok "$($m.n) มีแล้ว"; break }
        $free = (Get-PSDrive $qual -ErrorAction SilentlyContinue).Free / 1GB
        if ($free -and $free -lt ($m.gb + 3)) { Warn ("ข้าม {0} (~{1} GB) พื้นที่ว่างเหลือ {2:N1} GB" -f $m.n, $m.gb, $free); continue }
        Write-Host "    ดาวน์โหลด $($m.n) (~$($m.gb) GB) เหมาะกับเครื่องนี้ ..."
        & $Ollama pull $m.n
        if ($LASTEXITCODE -eq 0) { $Best = $m; Ok "$($m.n) พร้อมใช้"; break } else { Warn "ดาวน์โหลด $($m.n) ไม่สำเร็จ ลองตัวถัดไป" }
    }
    if (-not $Best) { throw "ดาวน์โหลดโมเดลไม่สำเร็จ ตรวจอินเทอร์เน็ตแล้วเปิดตัวติดตั้งอีกครั้ง" }
    $Model = $Best.n
    $keepPick = try { (Get-Content (Join-Path $Data "model-pick.json") -Raw -ErrorAction Stop | ConvertFrom-Json).pick } catch { "" }
    foreach ($m in $Ladder) {   # ประหยัดพื้นที่: เอาโมเดลในรายการที่เครื่องนี้ไม่ใช้ออก (เก็บตัวที่ผู้ใช้เลือกเองไว้)
        if ($m.n -ne $Best.n -and $m.n -ne $keepPick -and $list -match [regex]::Escape($m.n)) {
            & $Ollama rm $m.n 2>$null | Out-Null
            if ($LASTEXITCODE -eq 0) { Ok "เอา $($m.n) ออก (เครื่องนี้ไม่ใช้) คืนพื้นที่ ~$($m.gb) GB" }
        }
    }
}

# ---------- 5. ไฟล์โปรแกรม ----------
Step 5 "ติดตั้งไฟล์ Aetium"
if (-not $Source) { $Source = Split-Path -Parent $PSScriptRoot }
if (-not (Test-Path (Join-Path $Source "server.py"))) { throw "ไม่พบไฟล์โปรแกรมที่ $Source" }
$newVer = (Get-Content (Join-Path $Source "VERSION") -Raw).Trim()
# ปิด Aetium ที่เปิดอยู่ก่อนแทนที่ไฟล์
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -like "*$App*desktop.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
New-Item -ItemType Directory -Force -Path $App | Out-Null
$keep = @(".env", ".venv", "data", "app.bak")
if ((Resolve-Path $Source).Path -ne (Resolve-Path $App).Path) {
    Get-ChildItem $App -Force | Where-Object { $keep -notcontains $_.Name } | Remove-Item -Recurse -Force
    Get-ChildItem $Source -Force | Where-Object { $keep -notcontains $_.Name -and $_.Name -ne "__pycache__" } |
        ForEach-Object { Copy-Item $_.FullName -Destination $App -Recurse -Force }
}
Ok "เวอร์ชัน $newVer ที่ $App"

# ---------- 6. แพ็กเกจ Python ----------
Step 6 "ติดตั้งแพ็กเกจ (ครั้งแรกใช้เวลาหลายนาที)"
$VPy = Join-Path $App ".venv\Scripts\python.exe"
$cfg = Join-Path $App ".venv\pyvenv.cfg"
if ((Test-Path $cfg) -and -not (Select-String -Path $cfg -SimpleMatch -Pattern (Split-Path $Py) -Quiet)) {
    Write-Host "    สร้างสภาพแวดล้อมใหม่ด้วย $Py"
    Remove-Item (Join-Path $App ".venv") -Recurse -Force
}
if (-not (Test-Path $VPy)) { & $Py -m venv (Join-Path $App ".venv"); if ($LASTEXITCODE -ne 0) { throw "สร้าง venv ไม่สำเร็จ" } }
& $VPy -m pip install -q --disable-pip-version-check --upgrade pip 2>$null | Out-Null
& $VPy -m pip install -q --disable-pip-version-check -r "$App\requirements.txt" -r "$App\requirements-desktop.txt" -r "$App\requirements-mcp.txt" -r "$App\requirements-extra.txt"
if ($LASTEXITCODE -ne 0) { throw "ติดตั้งแพ็กเกจไม่สำเร็จ ตรวจอินเทอร์เน็ตแล้วเปิดตัวติดตั้งอีกครั้ง" }
& $VPy -m pip install -q --disable-pip-version-check -r "$App\requirements-voice.txt" 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) { Warn "ไม่ได้ติดตั้งระบบพูดสั่งงาน (ใช้งานอื่นได้ตามปกติ)" }
Ok "เรียบร้อย"

# ---------- 7. ตั้งค่า + บัญชี ----------
Step 7 "ตั้งค่าและบัญชีผู้ใช้"
$envFile = Join-Path $App ".env"
if (-not (Test-Path $envFile)) {
    $ram = $RamGB
    $ctx = if ($ram -ge 12) { 8192 } else { 4096 }
    $ws = Join-Path $env:USERPROFILE "Aetium-workspace"
    $lines = (Get-Content (Join-Path $App ".env.lowspec.example") -Encoding UTF8) + @(
        "", "# ---- ตั้งโดยตัวติดตั้ง ----",
        "OLLAMA_MODEL=$Model", "OLLAMA_NUM_CTX=$ctx", "DATA_DIR=$Data", "WORKSPACE_DIR=$ws",
        "AUTO_TUNE=true                    # ปรับ context/การ์ดจอตามเครื่องทุกครั้งที่เปิด (false = ใช้ OLLAMA_NUM_CTX ข้างบน)", "COOKIE_SECURE=false", "AUTO_UPDATE=true", "UPDATE_URL=$UpdateUrl")
    [IO.File]::WriteAllLines($envFile, $lines, (New-Object Text.UTF8Encoding $false))
    Ok "สร้าง .env (RAM $ram GB, context $ctx)"
} elseif ($UpdateUrl -and -not (Select-String -Path $envFile -Pattern "^UPDATE_URL=." -Quiet)) {
    Add-Content -Path $envFile -Value "UPDATE_URL=$UpdateUrl" -Encoding UTF8
}
Push-Location $App
try {
    if ($AdminHash -like "scrypt*`$*") { & $VPy manage.py ensure-user $AdminUser --hash $AdminHash --role admin }
    else { Warn "ตัวติดตั้งนี้ไม่มีบัญชีเริ่มต้น สร้างเองด้วย: .venv\Scripts\python manage.py create-admin" }
} finally { Pop-Location }

# ---------- 8. ไอคอน ----------
Step 8 "สร้างไอคอนบน Desktop และเมนู Start"
$pyw = Join-Path $App ".venv\Scripts\pythonw.exe"
$ico = Join-Path $App "static\aetium.ico"
$sh = New-Object -ComObject WScript.Shell
$startDir = Join-Path ([Environment]::GetFolderPath("Programs")) "Aetium"
New-Item -ItemType Directory -Force -Path $startDir | Out-Null
foreach ($lnkPath in @((Join-Path ([Environment]::GetFolderPath("Desktop")) "Aetium.lnk"), (Join-Path $startDir "Aetium.lnk"))) {
    $l = $sh.CreateShortcut($lnkPath)
    $l.TargetPath = $pyw; $l.Arguments = "`"$App\desktop.py`""; $l.WorkingDirectory = $App
    $l.IconLocation = "$ico,0"; $l.Description = "Aetium ผู้ช่วย AI ส่วนตัว"; $l.Save()
    & (Join-Path $App "windows\aumid.ps1") -Path $lnkPath   # โลโก้ Aetium บน taskbar + ปักหมุดได้
}
$u = $sh.CreateShortcut((Join-Path $startDir "Uninstall Aetium.lnk"))
$u.TargetPath = "powershell.exe"
$u.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$App\windows\uninstall.ps1`""
$u.IconLocation = "$ico,0"; $u.Save()
Ok "Desktop > Aetium"
# คลิกขวาที่ไฟล์ > "สรุปด้วย Aetium" (เฉพาะบัญชีนี้ HKCU ไม่ต้องใช้สิทธิ์ผู้ดูแล)
try {
    # ใช้ .NET แทน Set-ItemProperty เพราะ * ในเส้นทาง registry ถูกตีความเป็น wildcard
    $k = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey("Software\Classes\*\shell\AetiumSummarize")
    $k.SetValue("", "สรุปด้วย Aetium"); $k.SetValue("Icon", "$ico")
    $c = $k.CreateSubKey("command"); $c.SetValue("", "`"$pyw`" `"$App\desktop.py`" --file `"%1`""); $c.Close(); $k.Close()
    Ok "คลิกขวาที่ไฟล์ > สรุปด้วย Aetium"
} catch { Warn "เพิ่มเมนูคลิกขวาไม่สำเร็จ (ใช้งานอื่นได้ตามปกติ)" }

Write-Host ""
Write-Host "ติดตั้ง Aetium $newVer เสร็จแล้ว" -ForegroundColor Green
if (-not $NoLaunch) { Start-Process $pyw -ArgumentList "`"$App\desktop.py`"" -WorkingDirectory $App }
try { Stop-Transcript | Out-Null } catch {}
