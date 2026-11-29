# เซ็นลายเซ็นดิจิทัล (Authenticode) ให้ไฟล์ .exe ของ Aetium พร้อมประทับเวลา
# ใช้: powershell -ExecutionPolicy Bypass -File sign-aetium.ps1 -Pfx aetium-codesign.pfx -PassFile pfx.pass -Files a.exe,b.exe
param([string]$Pfx, [string]$PassFile, [string[]]$Files)
$Files = @($Files | ForEach-Object { $_ -split "," } | Where-Object { $_ })
# Set-AuthenticodeSignature ต้องการใบรับรองที่มีคีย์ส่วนตัว จึงโหลดแบบ X509Certificate2
$plain = (Get-Content $PassFile -Raw).Trim()
$x = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2((Resolve-Path $Pfx).Path, $plain, 'Exportable')
foreach ($f in $Files) {
  $ok = $false
  foreach ($ts in 'http://timestamp.digicert.com','http://timestamp.sectigo.com','http://ts.ssl.com') {
    $r = Set-AuthenticodeSignature -FilePath $f -Certificate $x -HashAlgorithm SHA256 -TimestampServer $ts -ErrorAction SilentlyContinue
    if ($r -and $r.SignerCertificate) { $ok = $true; Write-Host "SIGNED $f via $ts status=$($r.Status)"; break }
  }
  if (-not $ok) { Write-Host "FAILED $f" }
}
foreach ($f in $Files) { $s = Get-AuthenticodeSignature $f; Write-Host "VERIFY $f status=$($s.Status) signer=$($s.SignerCertificate.Subject) ts=$([bool]$s.TimeStamperCertificate)" }
