# (ทางเลือก) ให้เครื่องนี้เชื่อถือลายเซ็น Aetium: ติดตั้งใบรับรองสาธารณะ Aetium-CodeSign.cer
# ทำเฉพาะเครื่องของตัวเอง/เครื่องที่เราดูแล  ต้องเปิด PowerShell แบบ Run as administrator
$cer = Join-Path $PSScriptRoot 'Aetium-CodeSign.cer'
Import-Certificate -FilePath $cer -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
Import-Certificate -FilePath $cer -CertStoreLocation Cert:\LocalMachine\TrustedPublisher | Out-Null
Write-Host "ติดตั้งใบรับรอง Aetium แล้ว ไฟล์ Aetium ที่เซ็นจะขึ้นชื่อผู้เผยแพร่ว่า Aetium บนเครื่องนี้"
