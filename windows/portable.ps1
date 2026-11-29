# ติดตั้ง Aetium แบบพกพาลง External Harddisk / แฟลชไดรฟ์ (ไม่ต้องใช้สิทธิ์ผู้ดูแล ไม่แตะ registry ของเครื่อง)
# ใช้ผ่าน Aetium-Portable-x.y.z.cmd หรือ: powershell -ExecutionPolicy Bypass -File windows\portable.ps1 [-Target E:\]
# ได้: <ไดรฟ์>\Aetium.cmd (ดับเบิลคลิกเปิด) + <ไดรฟ์>\Aetium\{python, ollama, models, app, data, workspace}
# เสียบไดรฟ์กับเครื่อง Windows เครื่องไหนก็เปิดได้ ปรับตามการ์ดจอ/RAM ของเครื่องนั้นเอง แล้วใช้ "คุณหมอPC" ตรวจเครื่องนั้นได้
param([string]$Target = "", [string]$Source = "", [string]$Models = "", [switch]$NoModel, [switch]$CopyData, [string]$DataFrom = "", [string]$HashFile = "")

$ErrorActionPreference = "Continue"
$env:PYTHONIOENCODING = "utf-8"   # ให้ Python พิมพ์ภาษาไทย/✓ ได้ในหน้าต่างทุกภาษา
$ProgressPreference = "SilentlyContinue"
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Model     = "qwen3:4b-instruct"   # ค่าสำรองใน .env เท่านั้น ตัวที่ใช้จริงเลือกตามเครื่องที่เสียบทุกครั้งที่เปิด (AUTO_MODEL)
$Ladder    = @(@{n = "qwen3:14b"; gb = 9.3 }, @{n = "qwen3:8b"; gb = 5.2 }, @{n = "qwen3:4b-instruct"; gb = 2.5 }, @{n = "qwen3:1.7b"; gb = 1.4 })
if ($Models) { $want = $Models.Split(",") | ForEach-Object { $_.Trim() }; $Ladder = @($Ladder | Where-Object { $want -contains $_.n }) }   # เลือกชุดโมเดลเอง (เช่น ตอนสร้างตัวติดตั้งออฟไลน์)
$AdminUser = '__ADMIN_USER__'
$AdminHash = '__ADMIN_HASH__'      # scrypt hash เท่านั้น
$UpdateUrl = '__UPDATE_URL__'
$PyVer     = "3.12.10"
if ($HashFile -and (Test-Path $HashFile)) { $AdminUser = "aetium"; $AdminHash = (Get-Content $HashFile -Raw).Trim() }   # เปิดจากในโปรแกรม

function Step($n, $text) { Write-Host ""; Write-Host "[$n/7] $text" -ForegroundColor Cyan }
function Ok($text) { Write-Host "    ✓ $text" -ForegroundColor Green }
function Warn($text) { Write-Host "    ! $text" -ForegroundColor Yellow }
function Download($url, $out) {
    for ($i = 1; $i -le 3; $i++) {
        try { Invoke-WebRequest -Uri $url -OutFile $out -UseBasicParsing -ErrorAction Stop; return } catch { if ($i -eq 3) { throw }; Start-Sleep 3 }
    }
}
trap { Write-Host ""; Write-Host "ติดตั้งไม่สำเร็จ: $_" -ForegroundColor Red; Write-Host "แก้แล้วเปิดตัวติดตั้งอีกครั้งได้ (ไฟล์ที่ทำไปแล้วจะถูกใช้ต่อ)"; Read-Host "กด Enter เพื่อปิด"; exit 1 }

# ---------- 1. เลือกไดรฟ์ ----------
Step 1 "เลือก External Harddisk / แฟลชไดรฟ์"
if (-not $Target) {
    $usb = @(Get-Disk -ErrorAction SilentlyContinue | Where-Object { $_.BusType -in @("USB", "SD", "MMC") } |
        Get-Partition -ErrorAction SilentlyContinue | Where-Object DriveLetter | ForEach-Object { "$($_.DriveLetter):" })
    $vols = Get-CimInstance Win32_LogicalDisk | Where-Object { $_.DeviceID -in $usb -or $_.DriveType -eq 2 }
    if (-not $vols) { throw "ไม่พบ External Harddisk/แฟลชไดรฟ์ เสียบไดรฟ์แล้วเปิดใหม่ หรือระบุ -Target E:\" }
    $i = 0
    foreach ($v in $vols) { $i++; Write-Host ("    {0}) {1} {2}  ว่าง {3:N0} GB จาก {4:N0} GB ({5})" -f $i, $v.DeviceID, $v.VolumeName, ($v.FreeSpace / 1GB), ($v.Size / 1GB), $v.FileSystem) }
    $pick = if ($i -eq 1) { "1" } else { Read-Host "    เลือกหมายเลขไดรฟ์" }
    $v = @($vols)[[int]$pick - 1]
    if (-not $v) { throw "เลือกไดรฟ์ไม่ถูกต้อง" }
    $Target = $v.DeviceID + "\"
}
$Target = $Target.TrimEnd("\") + "\"
if (-not (Test-Path $Target)) { New-Item -ItemType Directory -Force -Path $Target | Out-Null }
$drv = Get-CimInstance Win32_LogicalDisk -Filter ("DeviceID='" + $Target.Substring(0, 2) + "'") -ErrorAction SilentlyContinue
if ($drv -and $drv.FreeSpace -lt 8GB -and -not (Test-Path (Join-Path $Target "Aetium\models"))) { throw ("พื้นที่ว่างไม่พอ ต้องการอย่างน้อย 8 GB สำหรับโมเดลเล็ก แนะนำ 25 GB เพื่อลงครบทุกตัว (ว่าง {0:N1} GB)" -f ($drv.FreeSpace / 1GB)) }
if ($drv -and $drv.FileSystem -eq "FAT32") { Warn "ไดรฟ์เป็น FAT32 ไฟล์โมเดลใหญ่กว่า 4 GB จะใส่ไม่ได้ แนะนำฟอร์แมตเป็น exFAT/NTFS (จะลงได้แค่โมเดลเล็ก 4b/1.7b)" }
$Root = Join-Path $Target "Aetium"
$App = Join-Path $Root "app"; $PyDir = Join-Path $Root "python"; $ODir = Join-Path $Root "ollama"; $Models = Join-Path $Root "models"
New-Item -ItemType Directory -Force -Path $Root, $App, $PyDir, $ODir, $Models, (Join-Path $Root "data"), (Join-Path $Root "workspace") | Out-Null
Ok "ติดตั้งที่ $Root"

# ---------- 2. Python แบบพกพา ----------
Step 2 "Python แบบพกพา (embeddable จาก python.org)"
$Py = Join-Path $PyDir "python.exe"
if (-not (Test-Path $Py)) {
    $zip = Join-Path $env:TEMP "python-$PyVer-embed-amd64.zip"
    Download "https://www.python.org/ftp/python/$PyVer/python-$PyVer-embed-amd64.zip" $zip
    Expand-Archive $zip $PyDir -Force
    Remove-Item $zip -Force -ErrorAction SilentlyContinue
}
# เปิด site-packages และให้หาโมดูลของโปรแกรมใน ..\app ได้
$pth = Get-ChildItem $PyDir -Filter "python3*._pth" | Select-Object -First 1
$lines = @("python312.zip", ".", "Lib\site-packages", "..\app", "import site")
if ($pth) { $lines[0] = ($pth.BaseName -replace "\._pth$", "") + ".zip"; [IO.File]::WriteAllLines($pth.FullName, $lines) }
if (-not (Test-Path (Join-Path $PyDir "Lib\site-packages\pip"))) {
    $gp = Join-Path $env:TEMP "get-pip.py"
    Download "https://bootstrap.pypa.io/get-pip.py" $gp
    & $Py $gp -q --no-warn-script-location
    if ($LASTEXITCODE -ne 0) { throw "ติดตั้ง pip ไม่สำเร็จ" }
}
# get-pip รุ่นใหม่ไม่ใส่ setuptools มาให้ แต่บางแพ็กเกจ (เช่น pyautogui) ต้องใช้ตอนติดตั้ง
& $Py -m pip install -q --disable-pip-version-check --no-warn-script-location setuptools wheel
Ok "Python $PyVer"

# ---------- 3. Ollama แบบพกพา ----------
Step 3 "Ollama แบบพกพา"
$OExe = Join-Path $ODir "ollama.exe"
if (-not (Test-Path $OExe)) {
    $local = @("$env:LOCALAPPDATA\Programs\Ollama", "$env:ProgramFiles\Ollama") | Where-Object { Test-Path (Join-Path $_ "ollama.exe") } | Select-Object -First 1
    if ($local) {
        Write-Host "    คัดลอกจาก $local (เร็วกว่าดาวน์โหลด)"
        Get-ChildItem $local -Force | Where-Object { $_.Name -notlike "unins*" -and $_.Name -ne "ollama app.exe" } |
            ForEach-Object { Copy-Item $_.FullName -Destination $ODir -Recurse -Force }
    } else {
        Write-Host "    ดาวน์โหลด Ollama (ประมาณ 1-2 GB) ..."
        $oz = Join-Path $env:TEMP "ollama-windows-amd64.zip"
        Download "https://github.com/ollama/ollama/releases/latest/download/ollama-windows-amd64.zip" $oz
        Expand-Archive $oz $ODir -Force
        Remove-Item $oz -Force -ErrorAction SilentlyContinue
    }
}
if (-not (Test-Path $OExe)) { throw "เตรียม Ollama ไม่สำเร็จ" }
# ประหยัดพื้นที่ ~2 GB: เก็บไลบรารี NVIDIA (CUDA 12) + Vulkan (AMD/Intel) ไว้ชุดเดียว ตัดชุดซ้ำ (CUDA 13, ROCm) ออก
Get-ChildItem (Join-Path $ODir "lib\ollama") -Directory -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like "rocm*" -or ($_.Name -like "cuda_v1[3-9]*" -and (Test-Path (Join-Path $ODir "lib\ollama\cuda_v12"))) } |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Ok "Ollama พร้อม"

# ---------- 4. โมเดล ----------
# ลงตัวที่ดีที่สุดก่อนเสมอ แล้วลงตัวเล็กไว้สำรอง เสียบกับเครื่องไหน Aetium เลือกตัวที่เครื่องนั้นรันไหวเอง (modelpick.py)
Step 4 "ตัวรัน AI กับโมเดลที่เหมาะกับสเปกเครื่องอัตโนมัติเมื่อเปิดใช้ในเครื่องนั้น ๆ (ลงตัวดีที่สุดก่อน รวมราว 18.4 GB)"
$srcModels = if ($env:OLLAMA_MODELS) { $env:OLLAMA_MODELS } else { Join-Path $env:USERPROFILE ".ollama\models" }
$srv = $null; $got = 0
if ($NoModel) { Warn "ข้าม (-NoModel)" } else {
    foreach ($m in $Ladder) {
        $parts = $m.n.Split(":"); $tag = if ($parts.Count -gt 1) { $parts[1] } else { "latest" }
        $manRel = "manifests\registry.ollama.ai\library\$($parts[0])\$tag"
        if (Test-Path (Join-Path $Models $manRel)) { Ok "$($m.n) มีแล้ว"; $got++; continue }
        $d = Get-CimInstance Win32_LogicalDisk -Filter ("DeviceID='" + $Target.Substring(0, 2) + "'") -ErrorAction SilentlyContinue
        if ($d -and $d.FreeSpace / 1GB -lt ($m.gb + 3)) { Warn ("ข้าม {0} (~{1} GB) ไดรฟ์ว่างเหลือ {2:N1} GB" -f $m.n, $m.gb, ($d.FreeSpace / 1GB)); continue }
        if ($d -and $d.FileSystem -eq "FAT32" -and $m.gb -ge 4) { Warn "ข้าม $($m.n) ไฟล์ใหญ่กว่า 4 GB ใส่ใน FAT32 ไม่ได้ (ฟอร์แมตเป็น exFAT/NTFS แล้วติดตั้งซ้ำเพื่อเพิ่ม)"; continue }
        if (Test-Path (Join-Path $srcModels $manRel)) {
            # คัดลอกเฉพาะไฟล์ของโมเดลนี้จากเครื่องนี้ ไม่ต้องดาวน์โหลดใหม่
            $man = Get-Content (Join-Path $srcModels $manRel) -Raw | ConvertFrom-Json
            $dig = @($man.config.digest) + @($man.layers | ForEach-Object { $_.digest })
            New-Item -ItemType Directory -Force -Path (Join-Path $Models "blobs"), (Split-Path (Join-Path $Models $manRel)) | Out-Null
            foreach ($dg in $dig) {
                $f = "blobs\" + ($dg -replace ":", "-")
                if (-not (Test-Path (Join-Path $Models $f))) { Copy-Item (Join-Path $srcModels $f) (Join-Path $Models $f) -Force }
            }
            Copy-Item (Join-Path $srcModels $manRel) (Join-Path $Models $manRel) -Force
            Ok "$($m.n) คัดลอกจากเครื่องนี้แล้ว"; $got++; continue
        }
        if (-not $srv) {
            $env:OLLAMA_MODELS = $Models; $env:OLLAMA_HOST = "127.0.0.1:11435"
            $srv = Start-Process $OExe -ArgumentList "serve" -WindowStyle Hidden -PassThru
            Start-Sleep 4
        }
        Write-Host "    ดาวน์โหลด $($m.n) (~$($m.gb) GB) ..."
        & $OExe pull $m.n
        if ($LASTEXITCODE -eq 0) { Ok "$($m.n) พร้อมใช้"; $got++ } else { Warn "ดาวน์โหลด $($m.n) ไม่สำเร็จ ข้ามไปตัวถัดไป" }
    }
    if ($srv) { Stop-Process -Id $srv.Id -Force -ErrorAction SilentlyContinue }
    if ($got -eq 0) { throw "ดาวน์โหลดโมเดลไม่สำเร็จ ตรวจอินเทอร์เน็ตแล้วเปิดใหม่" }
}

# ---------- 5. ไฟล์โปรแกรม + แพ็กเกจ ----------
Step 5 "ไฟล์ Aetium และแพ็กเกจ (ครั้งแรกใช้เวลาหลายนาที)"
if (-not $Source) { $Source = Split-Path -Parent $PSScriptRoot }
if (-not (Test-Path (Join-Path $Source "server.py"))) { throw "ไม่พบไฟล์โปรแกรมที่ $Source" }
$keep = @(".env", ".venv", "data", "app.bak", "__pycache__")
Get-ChildItem $App -Force | Where-Object { $keep -notcontains $_.Name } | Remove-Item -Recurse -Force
Get-ChildItem $Source -Force | Where-Object { $keep -notcontains $_.Name } | ForEach-Object { Copy-Item $_.FullName -Destination $App -Recurse -Force }
& $Py -m pip install -q --disable-pip-version-check --no-warn-script-location -r "$App\requirements.txt" -r "$App\requirements-desktop.txt" -r "$App\requirements-mcp.txt" -r "$App\requirements-extra.txt"
if ($LASTEXITCODE -ne 0) { throw "ติดตั้งแพ็กเกจไม่สำเร็จ ตรวจอินเทอร์เน็ตแล้วเปิดใหม่" }
Ok ("เวอร์ชัน " + (Get-Content (Join-Path $App "VERSION") -Raw).Trim())

# ---------- 6. ตั้งค่า + บัญชี ----------
Step 6 "ตั้งค่าและบัญชีผู้ใช้"
$envFile = Join-Path $App ".env"
if (-not (Test-Path $envFile)) {
    $lines = (Get-Content (Join-Path $App ".env.lowspec.example") -Encoding UTF8) + @(
        "", "# ---- แบบพกพา (ตั้งโดยตัวติดตั้ง) DATA_DIR/WORKSPACE_DIR/OLLAMA_URL ตั้งโดย Aetium.cmd ตามอักษรไดรฟ์ ----",
        "OLLAMA_MODEL=$Model", "AUTO_TUNE=true", "COOKIE_SECURE=false", "AUTO_UPDATE=true", "UPDATE_URL=$UpdateUrl")
    [IO.File]::WriteAllLines($envFile, $lines, (New-Object Text.UTF8Encoding $false))
}
$env:DATA_DIR = Join-Path $Root "data"; $env:AETIUM_PORTABLE = "1"
$srcData = if ($DataFrom) { $DataFrom } else { Join-Path $env:USERPROFILE "Aetium\data" }
if ($CopyData -and (Test-Path (Join-Path $srcData "aetium.db"))) {
    Get-ChildItem $srcData -Force | Where-Object { $_.Name -ne "local" } | ForEach-Object { Copy-Item $_.FullName $env:DATA_DIR -Recurse -Force }
    Ok "คัดลอกความจำ ไฟล์ และบัญชีจากเครื่องนี้แล้ว"
}
Push-Location $App
try {
    if ($AdminHash -like "scrypt*`$*") { & $Py manage.py ensure-user $AdminUser --hash $AdminHash --role admin }
    elseif (-not $CopyData) { Warn "ยังไม่มีบัญชี สร้างด้วย: Aetium\python\python.exe Aetium\app\manage.py create-admin" }
} finally { Pop-Location }

# ---------- 7. ตัวเปิดโปรแกรม ----------
Step 7 "สร้างตัวเปิด Aetium.cmd บนไดรฟ์"
Copy-Item (Join-Path $App "windows\portable-launch.ps1") (Join-Path $Root "launch.ps1") -Force
$cmd = "@echo off`r`nstart `"`" powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"%~dp0Aetium\launch.ps1`"`r`n"
[IO.File]::WriteAllText((Join-Path $Target "Aetium.cmd"), $cmd, (New-Object Text.ASCIIEncoding))
Ok "$($Target)Aetium.cmd"

Write-Host ""
Write-Host "ติดตั้งแบบพกพาเสร็จแล้ว: เสียบไดรฟ์กับเครื่อง Windows แล้วดับเบิลคลิก Aetium.cmd" -ForegroundColor Green
Write-Host "แนะนำ: เปิด BitLocker To Go กับไดรฟ์นี้ (คลิกขวาที่ไดรฟ์ > Turn on BitLocker) ถ้าไดรฟ์หาย ข้อมูลจะไม่รั่ว" -ForegroundColor Yellow
Write-Host "ใช้ตรวจเครื่องอื่นได้เฉพาะเครื่องของคุณหรือเครื่องที่เจ้าของอนุญาต"
