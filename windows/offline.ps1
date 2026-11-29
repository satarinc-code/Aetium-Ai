# ตัวติดตั้งแบบออฟไลน์: ทุกอย่างฝังอยู่ในชุดไฟล์ (Python, ตัวรัน AI, โมเดล, โปรแกรม) ไม่ต้องใช้อินเทอร์เน็ต
# วาง Aetium-Offline-Setup-x.y.z.exe ไว้โฟลเดอร์เดียวกับ Aetium-Offline-x.y.z.json และ Aetium-Offline-x.y.z.partNN แล้วดับเบิลคลิก
# เลือกได้: 1) ติดตั้งลงเครื่องนี้ (เก็บเฉพาะโมเดลที่เครื่องนี้รันได้ ประหยัดพื้นที่)  2) External Harddisk (เก็บโมเดลทุกตัว ใช้ได้ทุกเครื่อง)
param([string]$Source = "", [string]$Target = "", [string]$Mode = "", [string]$From = "")

$ErrorActionPreference = "Continue"
$env:PYTHONIOENCODING = "utf-8"
$ProgressPreference = "SilentlyContinue"
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}

$AdminUser = '__ADMIN_USER__'
$AdminHash = '__ADMIN_HASH__'      # scrypt hash เท่านั้น ไม่มีรหัสผ่านจริงในไฟล์นี้
$UpdateUrl = '__UPDATE_URL__'
$Ladder = @(@{n = "qwen3:14b"; gb = 9.3; vram = 11000; cpu = 0 }, @{n = "qwen3:8b"; gb = 5.2; vram = 6500; cpu = 30 },
            @{n = "qwen3:4b-instruct"; gb = 2.5; vram = 3500; cpu = 7 }, @{n = "qwen3:1.7b"; gb = 1.4; vram = 0; cpu = 0 })

function Step($n, $text) { Write-Host ""; Write-Host "[$n/5] $text" -ForegroundColor Cyan }
function Ok($text) { Write-Host "    ✓ $text" -ForegroundColor Green }
function Warn($text) { Write-Host "    ! $text" -ForegroundColor Yellow }
trap { Write-Host ""; Write-Host "ติดตั้งไม่สำเร็จ: $_" -ForegroundColor Red; Read-Host "กด Enter เพื่อปิด"; exit 1 }

# ---------- 1. หาไฟล์ชุดออฟไลน์ ----------
Step 1 "ตรวจไฟล์ชุดออฟไลน์"
$dirs = @($From, $env:AETIUM_LAUNCHER_DIR, $(if ($env:AETIUM_SETUP) { Split-Path -Parent $env:AETIUM_SETUP }),
          (Join-Path $env:USERPROFILE "Downloads"), (Get-Location).Path) | Where-Object { $_ -and (Test-Path $_) }
$manifest = $null
foreach ($d in $dirs) {
    $m = Get-ChildItem $d -Filter "Aetium-Offline-*.json" -ErrorAction SilentlyContinue | Where-Object { $_.Name -notlike "Aetium-Offline-Base-*" } |
         Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($m) { $manifest = $m; break }
}
if (-not $manifest) { throw "ไม่พบไฟล์ Aetium-Offline-<เวอร์ชัน>.json วางไว้โฟลเดอร์เดียวกับตัวติดตั้งพร้อมไฟล์ .partNN ทุกไฟล์" }
$Pkg = Get-Content $manifest.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
$PartDir = $manifest.DirectoryName
$missing = @($Pkg.parts | Where-Object { -not (Test-Path (Join-Path $PartDir $_.name)) -or (Get-Item (Join-Path $PartDir $_.name)).Length -ne $_.size })
if ($missing) {
    $where = if ($Pkg.base_url) { "`n    ไฟล์ .partNN (ชุดฐาน: Python + ตัวรัน AI + โมเดล ดาวน์โหลดครั้งเดียวใช้ได้หลายเวอร์ชัน) อยู่ที่ $($Pkg.base_url)" } else { "" }
    throw ("ไฟล์ไม่ครบหรือดาวน์โหลดไม่สมบูรณ์: " + (($missing | ForEach-Object { $_.name }) -join ", ") + $where)
}
if ($Pkg.app) {   # ชุดฐาน + โปรแกรมเวอร์ชันนี้ (ไฟล์เล็ก) แยกกัน
    $AppZip = Join-Path $PartDir $Pkg.app.name
    if (-not (Test-Path $AppZip) -or (Get-Item $AppZip).Length -ne $Pkg.app.size) { throw "ไม่พบไฟล์ $($Pkg.app.name) (หรือดาวน์โหลดไม่ครบ) ดาวน์โหลดจากหน้าเวอร์ชันเดียวกับตัวติดตั้งนี้" }
    if ((Get-FileHash $AppZip -Algorithm SHA256).Hash.ToLower() -ne $Pkg.app.sha256) { throw "ไฟล์ $($Pkg.app.name) เสียหาย (sha256 ไม่ตรง) ดาวน์โหลดใหม่" }
}
$needGB = [math]::Ceiling($Pkg.total / 1GB)
Ok ("Aetium {0} · {1} ไฟล์ · {2:N1} GB · โมเดล {3}" -f $Pkg.version, $Pkg.parts.Count, ($Pkg.total / 1GB), ($Pkg.models -join ", "))

# ---------- 2. เลือกที่ติดตั้ง ----------
Step 2 "เลือกที่ติดตั้ง"
if (-not $Mode) {
    Write-Host "    1) ติดตั้งลงเครื่องนี้ (เก็บเฉพาะโมเดลที่เครื่องนี้รันได้ ประหยัดพื้นที่)"
    Write-Host "    2) External Harddisk / แฟลชไดรฟ์ (เก็บโมเดลทุกตัว เสียบเครื่องไหนก็ปรับตามเครื่องนั้น)"
    $Mode = if ((Read-Host "    เลือก 1 หรือ 2") -eq "2") { "portable" } else { "fixed" }
}
if ($Mode -eq "portable" -and -not $Target) {
    $vols = @(Get-CimInstance Win32_LogicalDisk | Where-Object { $_.DriveType -in 2, 3 -and $_.DeviceID -ne $env:SystemDrive })
    if (-not $vols) { throw "ไม่พบไดรฟ์อื่น เสียบ External Harddisk แล้วเปิดใหม่" }
    $i = 0
    foreach ($v in $vols) { $i++; Write-Host ("    {0}) {1} {2}  ว่าง {3:N0} GB ({4})" -f $i, $v.DeviceID, $v.VolumeName, ($v.FreeSpace / 1GB), $v.FileSystem) }
    $pick = if ($i -eq 1) { "1" } else { Read-Host "    เลือกหมายเลขไดรฟ์" }
    $v = $vols[[int]$pick - 1]
    if (-not $v) { throw "เลือกไดรฟ์ไม่ถูกต้อง" }
    if ($v.FileSystem -eq "FAT32") { throw "ไดรฟ์เป็น FAT32 ใส่ไฟล์โมเดลใหญ่กว่า 4 GB ไม่ได้ ฟอร์แมตเป็น exFAT/NTFS ก่อน" }
    $Target = $v.DeviceID + "\"
}
if ($Mode -eq "fixed") { $Target = $env:USERPROFILE + "\" }
$Root = Join-Path $Target "Aetium"
$drv = Get-CimInstance Win32_LogicalDisk -Filter ("DeviceID='" + $Target.Substring(0, 2) + "'") -ErrorAction SilentlyContinue
if ($drv -and $drv.FreeSpace / 1GB -lt $needGB + 1) { throw ("พื้นที่ว่างไม่พอ ต้องการ {0} GB (ว่าง {1:N1} GB)" -f ($needGB + 1), ($drv.FreeSpace / 1GB)) }
New-Item -ItemType Directory -Force -Path $Root | Out-Null
Ok "ติดตั้งที่ $Root"

# ---------- 3. แตกไฟล์ (ตรวจ sha256 ทุกไฟล์ระหว่างแตก) ----------
Step 3 "แตกไฟล์และตรวจความถูกต้อง (หลายนาที)"
Get-Process ollama*, pythonw -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$Root*" } | Stop-Process -Force -ErrorAction SilentlyContinue
$tar = Join-Path $env:WINDIR "System32\tar.exe"
if (-not (Test-Path $tar)) { throw "ไม่พบ tar.exe (ต้องใช้ Windows 10 1803 ขึ้นไป)" }
$psi = New-Object Diagnostics.ProcessStartInfo $tar, ("-x -f - -C `"" + $Target.TrimEnd("\") + "\.`"")
$psi.UseShellExecute = $false; $psi.RedirectStandardInput = $true; $psi.CreateNoWindow = $true
$p = [Diagnostics.Process]::Start($psi)
$out = $p.StandardInput.BaseStream
$buf = New-Object byte[] (8MB)
$done = 0
foreach ($part in $Pkg.parts) {
    $sha = [Security.Cryptography.SHA256]::Create()
    $fs = [IO.File]::OpenRead((Join-Path $PartDir $part.name))
    try {
        while (($n = $fs.Read($buf, 0, $buf.Length)) -gt 0) {
            [void]$sha.TransformBlock($buf, 0, $n, $null, 0)
            $out.Write($buf, 0, $n)
            $done += $n
            Write-Host -NoNewline ("`r    {0:N0}%" -f (100 * $done / $Pkg.total))
        }
    } finally { $fs.Close() }
    [void]$sha.TransformFinalBlock($buf, 0, 0)
    $hex = -join ($sha.Hash | ForEach-Object { $_.ToString("x2") })
    if ($hex -ne $part.sha256) { $p.Kill(); throw "ไฟล์ $($part.name) เสียหาย (sha256 ไม่ตรง) ดาวน์โหลดไฟล์นี้ใหม่แล้วเปิดตัวติดตั้งอีกครั้ง" }
}
$out.Close(); $p.WaitForExit()
Write-Host ""
if ($p.ExitCode -ne 0) { throw "แตกไฟล์ไม่สำเร็จ (tar $($p.ExitCode))" }
Ok "แตกไฟล์ครบ ตรวจ sha256 ผ่านทุกไฟล์"
if ($Pkg.app) {
    $tmpApp = Join-Path $env:TEMP ("aetium-app-" + [guid]::NewGuid().ToString("N"))
    Expand-Archive $AppZip $tmpApp -Force
    $AppDir = Join-Path $Root "app"
    New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
    Copy-Item (Join-Path $tmpApp "aetium\*") $AppDir -Recurse -Force
    Remove-Item $tmpApp -Recurse -Force -ErrorAction SilentlyContinue
    Copy-Item (Join-Path $AppDir "windows\portable-launch.ps1") (Join-Path $Root "launch.ps1") -Force
    Ok "โปรแกรม Aetium $($Pkg.version) (ชุดฐาน $($Pkg.base_version))"
}
[IO.File]::WriteAllText((Join-Path $Root "mode.txt"), $Mode, (New-Object Text.ASCIIEncoding))

# ---------- 4. ตั้งค่า + บัญชี + โมเดล ----------
Step 4 "ตั้งค่า บัญชีผู้ใช้ และโมเดล"
$App = Join-Path $Root "app"; $Py = Join-Path $Root "python\python.exe"; $OExe = Join-Path $Root "ollama\ollama.exe"
$envFile = Join-Path $App ".env"
if (-not (Test-Path $envFile)) {
    $lines = (Get-Content (Join-Path $App ".env.lowspec.example") -Encoding UTF8) + @(
        "", "# ---- ตั้งโดยตัวติดตั้งออฟไลน์ DATA_DIR/WORKSPACE_DIR/OLLAMA_URL ตั้งโดย launch.ps1 ----",
        "COOKIE_SECURE=false", "AUTO_UPDATE=true", "UPDATE_URL=$UpdateUrl")
    [IO.File]::WriteAllLines($envFile, $lines, (New-Object Text.UTF8Encoding $false))
}
$env:DATA_DIR = Join-Path $Root "data"
New-Item -ItemType Directory -Force -Path $env:DATA_DIR, (Join-Path $Root "workspace") | Out-Null
if ($Mode -eq "portable") { $env:AETIUM_PORTABLE = "1" }
Push-Location $App
try { if ($AdminHash -like "scrypt*`$*") { & $Py manage.py ensure-user $AdminUser --hash $AdminHash --role admin } } finally { Pop-Location }
if ($Mode -eq "fixed") {
    # ติดตั้งลงเครื่อง: เก็บเฉพาะตัวที่ดีที่สุดที่เครื่องนี้รันไหว เอาตัวที่ไม่ได้ใช้ออก
    $Ram = (Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB; $Vram = 0
    try {
        $smi = (Get-Command nvidia-smi -ErrorAction SilentlyContinue).Source
        if (-not $smi -and (Test-Path "$env:WINDIR\System32\nvidia-smi.exe")) { $smi = "$env:WINDIR\System32\nvidia-smi.exe" }
        if ($smi) { $Vram = (& $smi --query-gpu=memory.total --format=csv,noheader,nounits | ForEach-Object { [int]"$_".Trim() } | Measure-Object -Maximum).Maximum }
    } catch {}
    $have = @($Ladder | Where-Object { $Pkg.models -contains $_.n })
    $best = $have | Where-Object { -not $_.vram -or $Vram -ge $_.vram -or ($Vram -ge $_.vram * 0.8 -and $Ram -ge 15) -or ($_.cpu -and $Ram -ge $_.cpu) } | Select-Object -First 1
    if ($best -and $have.Count -gt 1) {
        $env:OLLAMA_MODELS = Join-Path $Root "models"; $env:OLLAMA_HOST = "127.0.0.1:11435"
        $srv = Start-Process $OExe -ArgumentList "serve" -WindowStyle Hidden -PassThru
        Start-Sleep 4
        foreach ($m in $have) {
            if ($m.n -ne $best.n) { & $OExe rm $m.n 2>$null | Out-Null; if ($LASTEXITCODE -eq 0) { Ok "เอา $($m.n) ออก (เครื่องนี้ไม่ใช้) คืนพื้นที่ ~$($m.gb) GB" } }
        }
        Stop-Process -Id $srv.Id -Force -ErrorAction SilentlyContinue
    }
    if ($best) { Ok "โมเดลสำหรับเครื่องนี้: $($best.n)" }
} else { Ok ("เก็บโมเดลทุกตัวไว้: " + ($Pkg.models -join ", ")) }

# ---------- 5. ตัวเปิดโปรแกรม ----------
Step 5 "สร้างตัวเปิด Aetium"
$launch = Join-Path $Root "launch.ps1"
$ico = Join-Path $App "static\aetium.ico"
if ($Mode -eq "fixed") {
    $sh = New-Object -ComObject WScript.Shell
    $startDir = Join-Path ([Environment]::GetFolderPath("Programs")) "Aetium"
    New-Item -ItemType Directory -Force -Path $startDir | Out-Null
    foreach ($lnkPath in @((Join-Path ([Environment]::GetFolderPath("Desktop")) "Aetium.lnk"), (Join-Path $startDir "Aetium.lnk"))) {
        $l = $sh.CreateShortcut($lnkPath)
        $l.TargetPath = "powershell.exe"; $l.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$launch`""
        $l.WorkingDirectory = $Root; $l.WindowStyle = 7
        $l.IconLocation = "$ico,0"; $l.Description = "Aetium ผู้ช่วย AI ส่วนตัว"; $l.Save()
        & (Join-Path $App "windows\aumid.ps1") -Path $lnkPath
    }
    Ok "Desktop > Aetium"
} else {
    $cmd = "@echo off`r`nstart `"`" powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"%~dp0Aetium\launch.ps1`"`r`n"
    [IO.File]::WriteAllText((Join-Path $Target "Aetium.cmd"), $cmd, (New-Object Text.ASCIIEncoding))
    Ok "$($Target)Aetium.cmd"
}
$size = (Get-ChildItem $Root -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum / 1GB
Write-Host ""
Write-Host ("ติดตั้ง Aetium {0} แบบออฟไลน์เสร็จแล้ว ใช้พื้นที่ {1:N1} GB" -f $Pkg.version, $size) -ForegroundColor Green
Start-Process "powershell.exe" -ArgumentList "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$launch`"" -WindowStyle Hidden
