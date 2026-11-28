# ถอนการติดตั้ง Aetium: ลบโปรแกรมและไอคอน ข้อมูล (ความจำ แชต ไฟล์) จะถามก่อนลบ ค่าเริ่มต้นคือเก็บไว้
Add-Type -AssemblyName PresentationFramework
$Root = Join-Path $env:USERPROFILE "Aetium"   # ไม่ใช้ AppData: บางแอปถูกจำลองโฟลเดอร์ AppData ทำให้ไอคอนหาโปรแกรมไม่เจอ
$App = Join-Path $Root "app"
$ans = [System.Windows.MessageBox]::Show("ถอนการติดตั้งโปรแกรม Aetium?`n(Ollama และโมเดลยังอยู่ ถอนแยกได้ใน Settings > Apps)", "Aetium", "YesNo", "Question")
if ($ans -ne "Yes") { exit }
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*$App*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Remove-Item (Join-Path ([Environment]::GetFolderPath("Desktop")) "Aetium.lnk") -ErrorAction SilentlyContinue
Remove-Item (Join-Path ([Environment]::GetFolderPath("Programs")) "Aetium") -Recurse -Force -ErrorAction SilentlyContinue
try { [Microsoft.Win32.Registry]::CurrentUser.DeleteSubKeyTree("Software\Classes\*\shell\AetiumSummarize", $false) } catch {}
Set-Location $env:TEMP
Remove-Item $App -Recurse -Force -ErrorAction SilentlyContinue
$d = [System.Windows.MessageBox]::Show("ลบข้อมูลของ Aetium ด้วยไหม (ความจำ แชต ไฟล์ที่สร้าง)?`n`nเลือก No เพื่อเก็บไว้ ติดตั้งใหม่แล้วใช้ต่อได้`nที่อยู่: $Root\data", "Aetium", "YesNo", "Warning", "No")
if ($d -eq "Yes") { Remove-Item $Root -Recurse -Force -ErrorAction SilentlyContinue }
[System.Windows.MessageBox]::Show("ถอนการติดตั้ง Aetium แล้ว", "Aetium") | Out-Null
