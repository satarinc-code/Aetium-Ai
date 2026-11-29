"""คุณหมอPC: สแกนหาปัญหาของเครื่อง Windows (อ่านอย่างเดียว) และวิธีแก้ที่ปลอดภัย (ต้องยืนยันทุกครั้ง)

pc_diagnose(area)  อ่านอย่างเดียว ไม่เปลี่ยนอะไรในเครื่อง
    area: overview | printer | network | drivers | security | disk | all
pc_fix(action)     แก้ปัญหาที่พบบ่อยจากรายการที่กำหนดไว้เท่านั้น (เช่น รีสตาร์ต Print Spooler, ล้าง DNS)
    เครื่องจะถามยืนยันทุกครั้ง บางอย่างต้องสิทธิ์ผู้ดูแล (Windows จะขึ้น UAC ให้กดเอง)
ใช้กับเครื่องที่ผู้ใช้เป็นเจ้าของหรือได้รับอนุญาตให้ดูแลเท่านั้น
"""
from __future__ import annotations

import base64
import json
import subprocess
import sys

AREAS = ("overview", "printer", "network", "drivers", "security", "disk")

_PS = {
    "overview": r"""
$os = Get-CimInstance Win32_OperatingSystem; $cs = Get-CimInstance Win32_ComputerSystem
$r = [ordered]@{
  computer = $env:COMPUTERNAME; os = "$($os.Caption) $($os.Version)"; model = "$($cs.Manufacturer) $($cs.Model)"
  ram_gb = [math]::Round($cs.TotalPhysicalMemory/1GB,1); free_ram_gb = [math]::Round($os.FreePhysicalMemory/1MB,1)
  uptime_days = [math]::Round(((Get-Date) - $os.LastBootUpTime).TotalDays,1)
  cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1).Name
  gpu = @(Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name })
}
$r
""",
    "printer": r"""
$sp = Get-Service Spooler -ErrorAction SilentlyContinue
$r = [ordered]@{ spooler = if ($sp) { "$($sp.Status)/$($sp.StartType)" } else { "missing" } }
$r.printers = @(Get-Printer -ErrorAction SilentlyContinue | ForEach-Object {
  [ordered]@{ name = $_.Name; status = "$($_.PrinterStatus)"; driver = $_.DriverName; port = $_.PortName; default = $false; shared = $_.Shared } })
try { $d = (Get-CimInstance Win32_Printer | Where-Object Default).Name; foreach ($p in $r.printers) { if ($p.name -eq $d) { $p.default = $true } } } catch {}
$r.jobs = @(Get-Printer -ErrorAction SilentlyContinue | ForEach-Object { $pn = $_.Name; Get-PrintJob -PrinterName $pn -ErrorAction SilentlyContinue |
  ForEach-Object { [ordered]@{ printer = $pn; doc = $_.DocumentName; status = "$($_.JobStatus)"; submitted = "$($_.SubmittedTime)" } } })
$r.ports = @(Get-PrinterPort -ErrorAction SilentlyContinue | Where-Object { $_.PrinterHostAddress } | ForEach-Object {
  [ordered]@{ name = $_.Name; host = $_.PrinterHostAddress; reachable = [bool](Test-Connection -ComputerName $_.PrinterHostAddress -Count 1 -Quiet -ErrorAction SilentlyContinue) } })
$r.problem_devices = @(Get-PnpDevice -Class Printer,PrintQueue -ErrorAction SilentlyContinue | Where-Object { $_.Status -ne 'OK' -and $_.Present } |
  ForEach-Object { [ordered]@{ name = $_.FriendlyName; status = "$($_.Status)"; code = $_.ConfigManagerErrorCode } })
$r
""",
    "network": r"""
$r = [ordered]@{}
$r.adapters = @(Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.HardwareInterface } | ForEach-Object {
  [ordered]@{ name = $_.Name; desc = $_.InterfaceDescription; status = "$($_.Status)"; speed = "$($_.LinkSpeed)" } })
$r.ip = @(Get-NetIPConfiguration -ErrorAction SilentlyContinue | Where-Object { $_.NetAdapter.Status -eq 'Up' } | ForEach-Object {
  [ordered]@{ adapter = $_.InterfaceAlias; ipv4 = "$($_.IPv4Address.IPAddress)"; gateway = "$($_.IPv4DefaultGateway.NextHop)"; dns = @($_.DNSServer | Where-Object AddressFamily -eq 2 | ForEach-Object { $_.ServerAddresses }) -join ',' } })
$gw = ($r.ip | Select-Object -First 1).gateway
$r.gateway_ok = if ($gw) { [bool](Test-Connection $gw -Count 1 -Quiet -ErrorAction SilentlyContinue) } else { $false }
$r.internet_ip_ok = [bool](Test-Connection 1.1.1.1 -Count 1 -Quiet -ErrorAction SilentlyContinue)
try { [void](Resolve-DnsName www.google.com -ErrorAction Stop -QuickTimeout); $r.dns_ok = $true } catch { $r.dns_ok = $false }
try { $w = Invoke-WebRequest -Uri "http://www.msftconnecttest.com/connecttest.txt" -UseBasicParsing -TimeoutSec 5; $r.http_ok = ($w.Content -match "Microsoft Connect Test") } catch { $r.http_ok = $false }
$r.apipa = @($r.ip | Where-Object { $_.ipv4 -like "169.254.*" }).Count -gt 0
try { $p = Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings"; $r.proxy = if ($p.ProxyEnable -eq 1) { $p.ProxyServer } else { "" } } catch {}
$r.wifi = (netsh wlan show interfaces 2>$null | Select-String "^\s+(SSID|Signal|State)\s+:" | ForEach-Object { $_.Line.Trim() }) -join "; "
$r
""",
    "drivers": r"""
$r = [ordered]@{}
$r.problem_devices = @(Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object { $_.Status -ne 'OK' } | ForEach-Object {
  [ordered]@{ name = $_.FriendlyName; class = $_.Class; status = "$($_.Status)"; code = $_.ConfigManagerErrorCode; id = $_.InstanceId } })
$r.count_ok = @(Get-PnpDevice -PresentOnly -Status OK -ErrorAction SilentlyContinue).Count
# ไดรเวอร์ของอุปกรณ์หลัก (จอ เน็ต เครื่องพิมพ์ เสียง) รุ่น/วันที่ ใช้ดูว่าเก่ามากไหม
$r.drivers = @(Get-CimInstance Win32_PnPSignedDriver -ErrorAction SilentlyContinue | Where-Object { $_.DeviceClass -in 'DISPLAY','NET','PRINTER','MEDIA','BLUETOOTH','USB' -and $_.DeviceName } |
  ForEach-Object { [ordered]@{ name = $_.DeviceName; class = $_.DeviceClass; provider = $_.DriverProviderName; version = $_.DriverVersion
    date = if ($_.DriverDate) { $_.DriverDate.ToString('yyyy-MM-dd') } else { '' }; age_years = if ($_.DriverDate) { [math]::Round(((Get-Date) - $_.DriverDate).TotalDays / 365, 1) } else { $null } } })
# เหตุการณ์ไดรเวอร์ 7 วันล่าสุด: จอค้าง/ไดรเวอร์จอรีเซ็ต (4101), ติดตั้งไดรเวอร์ไม่สำเร็จ (219, 411), ดิสก์ reset (129, 153), เครื่องพิมพ์ไดรเวอร์ล่ม (372, 808)
$since = (Get-Date).AddDays(-7)
$ev = @()
try { $ev += Get-WinEvent -FilterHashtable @{LogName='System'; Id=4101,219,411,129,153; StartTime=$since} -MaxEvents 200 -ErrorAction Stop } catch {}
try { $ev += Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-PrintService/Admin'; Id=372,808,6161; StartTime=$since} -MaxEvents 50 -ErrorAction Stop } catch {}
$r.events = @($ev | Group-Object Id, ProviderName | ForEach-Object { $e = $_.Group | Select-Object -First 1
  [ordered]@{ id = [int]$e.Id; count = $_.Count; last = $e.TimeCreated.ToString('yyyy-MM-dd HH:mm'); source = $e.ProviderName
    msg = ($e.Message -split "`n" | Select-Object -First 1).Trim() } })
$r
""",
    "security": r"""
$r = [ordered]@{}
try { $m = Get-MpComputerStatus -ErrorAction Stop; $r.defender = [ordered]@{ antivirus = $m.AntivirusEnabled; realtime = $m.RealTimeProtectionEnabled
  signature_age_days = $m.AntivirusSignatureAge; last_quick_scan_days = $m.QuickScanAge; tamper = $m.IsTamperProtected } } catch { $r.defender = "unavailable" }
try { $r.threats = @(Get-MpThreatDetection -ErrorAction Stop | Select-Object -First 10 | ForEach-Object { [ordered]@{ id = $_.ThreatID; at = "$($_.InitialDetectionTime)"; resources = ($_.Resources -join ',') } }) } catch {}
$r.firewall = @(Get-NetFirewallProfile -ErrorAction SilentlyContinue | ForEach-Object { [ordered]@{ profile = $_.Name; enabled = [bool]$_.Enabled } })
$hf = Get-HotFix -ErrorAction SilentlyContinue | Where-Object InstalledOn | Sort-Object InstalledOn -Descending | Select-Object -First 1
$r.last_update_days = if ($hf) { [math]::Round(((Get-Date) - $hf.InstalledOn).TotalDays) } else { $null }
$r.reboot_pending = (Test-Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired")
try { $r.uac = (Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System").EnableLUA -eq 1 } catch {}
try { $r.rdp_enabled = (Get-ItemProperty "HKLM:\System\CurrentControlSet\Control\Terminal Server").fDenyTSConnections -eq 0 } catch {}
try { $r.smb1_enabled = (Get-SmbServerConfiguration -ErrorAction Stop).EnableSMB1Protocol } catch {}
$risky = @{21='FTP';23='Telnet';135='RPC';139='NetBIOS';445='SMB';3389='Remote Desktop';5900='VNC';5985='WinRM'}
$r.listening = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalAddress -notin '127.0.0.1','::1' } |
  Sort-Object LocalPort -Unique | ForEach-Object { $pn = (Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName
  [ordered]@{ port = $_.LocalPort; process = $pn; risky = $risky[[int]$_.LocalPort] } })
$r.admins = @(Get-LocalGroupMember -SID S-1-5-32-544 -ErrorAction SilentlyContinue | ForEach-Object { $_.Name })
$r.guest_enabled = [bool](Get-LocalUser -ErrorAction SilentlyContinue | Where-Object { $_.SID -like '*-501' -and $_.Enabled })
$r.startup = @(Get-CimInstance Win32_StartupCommand -ErrorAction SilentlyContinue | ForEach-Object { [ordered]@{ name = $_.Name; command = $_.Command; location = $_.Location } })
try { $since = (Get-Date).AddDays(-1); $r.failed_logons_24h = @(Get-WinEvent -FilterHashtable @{LogName='Security'; Id=4625; StartTime=$since} -MaxEvents 500 -ErrorAction Stop).Count } catch { $r.failed_logons_24h = "need_admin" }
try { $r.bitlocker = @(Get-BitLockerVolume -ErrorAction Stop | ForEach-Object { [ordered]@{ drive = $_.MountPoint; protection = "$($_.ProtectionStatus)" } }) } catch { $r.bitlocker = "need_admin" }
$r
""",
    "disk": r"""
$r = [ordered]@{}
$r.volumes = @(Get-Volume -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter -and $_.Size -gt 0 } | ForEach-Object {
  [ordered]@{ drive = "$($_.DriveLetter):"; label = $_.FileSystemLabel; size_gb = [math]::Round($_.Size/1GB,1); free_gb = [math]::Round($_.SizeRemaining/1GB,1); health = "$($_.HealthStatus)"; type = "$($_.DriveType)" } })
$r.disks = @(Get-PhysicalDisk -ErrorAction SilentlyContinue | ForEach-Object { [ordered]@{ name = $_.FriendlyName; media = "$($_.MediaType)"; health = "$($_.HealthStatus)"; status = "$($_.OperationalStatus)" } })
$r
""",
}

# Device Manager error codes ที่พบบ่อย
CM_CODES = {1: "ตั้งค่าไม่ถูกต้อง", 3: "ไดรเวอร์เสียหายหรือหน่วยความจำไม่พอ", 10: "อุปกรณ์เริ่มทำงานไม่ได้", 18: "ต้องติดตั้งไดรเวอร์ใหม่",
            19: "ข้อมูลใน registry เสียหาย", 22: "อุปกรณ์ถูกปิดไว้", 28: "ยังไม่ได้ติดตั้งไดรเวอร์", 31: "ไดรเวอร์โหลดไม่ได้",
            39: "ไดรเวอร์เสียหายหรือหายไป", 43: "อุปกรณ์รายงานว่ามีปัญหา (มักเป็นฮาร์ดแวร์/สาย)", 45: "อุปกรณ์ไม่ได้เสียบอยู่",
            52: "ไดรเวอร์ไม่มีลายเซ็นดิจิทัล"}


def _run_ps(script: str, timeout: int = 90) -> dict:
    if sys.platform != "win32":
        raise RuntimeError("คุณหมอPC ใช้ได้บน Windows (Aetium Desktop) เท่านั้น")
    full = "$ErrorActionPreference='SilentlyContinue'; [Console]::OutputEncoding=[Text.Encoding]::UTF8\n" \
           f"$__r = & {{ {script} }}\n$__r | ConvertTo-Json -Depth 5 -Compress"
    p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", full],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                       creationflags=0x08000000)
    out = p.stdout.strip()
    try:
        return json.loads(out) if out else {}
    except ValueError:
        return {"raw": out[-3000:], "error": p.stderr[-1000:]}


def _as_list(x) -> list:
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def findings(area: str, d: dict) -> list[dict]:
    """แปลงข้อมูลดิบเป็นปัญหาที่พบ + วิธีแก้ (ภาษาไทย) เรียงตามความรุนแรง"""
    f: list[dict] = []

    def add(level, text, fix="", action=""):
        f.append({"level": level, "problem": text, "fix": fix, **({"fix_action": action} if action else {})})
    if area == "printer":
        if not str(d.get("spooler", "")).startswith("Running"):
            add("high", f"บริการ Print Spooler ไม่ทำงาน ({d.get('spooler')})", "เริ่ม Print Spooler ใหม่", "restart_spooler")
        if not _as_list(d.get("printers")):
            add("high", "ไม่พบเครื่องพิมพ์ในเครื่องนี้", "เพิ่มเครื่องพิมพ์ใน Settings > Printers หรือสแกนหาอุปกรณ์ใหม่", "open_printers")
        for p in _as_list(d.get("printers")):
            if p.get("status") not in ("Normal", "0", "Idle", ""):
                add("medium", f"เครื่องพิมพ์ {p['name']} สถานะ {p['status']}", "ตรวจกระดาษ/หมึก/สาย แล้วล้างคิวงานพิมพ์", "clear_print_queue")
        stuck = [j for j in _as_list(d.get("jobs")) if "Error" in str(j.get("status")) or "Blocked" in str(j.get("status"))]
        if stuck or len(_as_list(d.get("jobs"))) >= 3:
            add("medium", f"มีงานพิมพ์ค้าง {len(_as_list(d.get('jobs')))} งาน", "ล้างคิวงานพิมพ์", "clear_print_queue")
        for port in _as_list(d.get("ports")):
            if port.get("reachable") is False:
                add("high", f"ติดต่อเครื่องพิมพ์เครือข่ายที่ {port.get('host')} ไม่ได้", "ตรวจว่าเครื่องพิมพ์เปิดอยู่ ต่อเน็ตวงเดียวกัน และ IP ไม่เปลี่ยน")
        for dev in _as_list(d.get("problem_devices")):
            add("high", f"อุปกรณ์เครื่องพิมพ์ {dev.get('name')} มีปัญหา: {CM_CODES.get(dev.get('code'), dev.get('status'))}",
                "ให้ Windows หาไดรเวอร์ใหม่", "scan_hardware")
    elif area == "network":
        ups = [a for a in _as_list(d.get("adapters")) if a.get("status") == "Up"]
        if not ups:
            add("high", "ไม่มีการ์ดเครือข่ายที่เชื่อมต่ออยู่", "ตรวจสาย LAN / เปิด Wi-Fi / ปิดโหมดเครื่องบิน", "open_network")
        if d.get("apipa"):
            add("high", "ได้ IP 169.254.x.x (ไม่ได้รับ IP จากเราเตอร์)", "ขอ IP ใหม่ ถ้ายังไม่ได้ให้รีสตาร์ตเราเตอร์", "renew_ip")
        if ups and not d.get("gateway_ok"):
            add("high", "ติดต่อเราเตอร์ (gateway) ไม่ได้", "ตรวจสาย/สัญญาณ Wi-Fi แล้วขอ IP ใหม่", "renew_ip")
        if d.get("gateway_ok") and not d.get("internet_ip_ok"):
            add("high", "ถึงเราเตอร์ได้แต่ออกอินเทอร์เน็ตไม่ได้", "ปัญหาอยู่ที่เราเตอร์หรือผู้ให้บริการ ลองรีสตาร์ตเราเตอร์")
        if d.get("internet_ip_ok") and not d.get("dns_ok"):
            add("high", "ออกเน็ตได้แต่แปลงชื่อเว็บ (DNS) ไม่ได้", "ล้างแคช DNS ถ้ายังไม่หายตั้ง DNS เป็น 1.1.1.1 / 8.8.8.8", "flush_dns")
        if d.get("dns_ok") and not d.get("http_ok"):
            add("medium", "แปลงชื่อเว็บได้แต่เปิดเว็บไม่ได้ (อาจติด proxy/ไฟร์วอลล์/หน้าล็อกอิน Wi-Fi)", "ตรวจ proxy และลองเปิดเบราว์เซอร์ดูหน้าล็อกอิน")
        if d.get("proxy"):
            add("low", f"ตั้ง proxy ไว้: {d['proxy']}", "ถ้าไม่ได้ตั้งเอง อาจเป็นมัลแวร์ ปิดได้ที่ Settings > Network > Proxy")
    elif area == "drivers":
        for dev in _as_list(d.get("problem_devices")):
            code = dev.get("code")
            name = f"{dev.get('name') or dev.get('id')} ({dev.get('class')}): {CM_CODES.get(code, dev.get('status'))} [code {code}]"
            virtual = str(dev.get("id", "")).upper().startswith(("SWD\\", "ROOT\\"))
            if code == 22:   # ผู้ใช้/โปรแกรมปิดไว้เอง ไม่ใช่ไดรเวอร์เสีย
                add("low", name, "ถ้าต้องการใช้ เปิดใน Device Manager (คลิกขวา > Enable device)", "open_device_manager")
            elif virtual:    # อุปกรณ์เสมือนของโปรแกรม (VPN, จอยเสมือน) มักไม่กระทบการใช้งาน
                add("low", name + " (อุปกรณ์เสมือนของโปรแกรม)", "ถ้าไม่ได้ใช้โปรแกรมนั้นไม่ต้องทำอะไร ถ้าใช้ ให้ติดตั้งโปรแกรมนั้นใหม่")
            else:
                add("high" if code in (28, 31, 39, 43, 10, 1, 18) else "medium", name,
                    "ให้ Windows หาไดรเวอร์ใหม่ ถ้าไม่หาย ลองติดตั้งไดรเวอร์อุปกรณ์นี้ใหม่ (reinstall_driver) หรือดาวน์โหลดจากเว็บผู้ผลิต",
                    "scan_hardware")
                f[-1]["device_id"] = dev.get("id", "")
        import re as _re
        for e in _as_list(d.get("events")):
            eid, n, src = e.get("id"), e.get("count", 1), str(e.get("source") or "")
            # เลข Event เดียวกันใช้ซ้ำหลายโปรแกรม (เช่น 129 ของ Hyper-V ไม่ใช่ดิสก์) ดูแหล่งที่มาด้วย
            if eid in (129, 153) and not _re.search(r"stor|disk|nvme|iastor|ahci|sata|scsi|raid", src, _re.I):
                continue
            if eid == 4101 and not _re.search(r"display|dxgkrnl|nvlddmkm|amdkmdag|igfx", src, _re.I):
                continue
            if eid in (219, 411) and "WUDFRd" in str(e.get("msg", "")):
                add("low", f"ไดรเวอร์โหมดผู้ใช้ (WUDFRd) โหลดไม่สำเร็จ {n} ครั้ง มักเป็นอุปกรณ์ที่ถอดออกหรือเซนเซอร์ที่ไม่ได้ใช้",
                    "ถ้าไม่มีอุปกรณ์ที่ใช้ไม่ได้ ไม่ต้องทำอะไร")
                continue
            if eid == 4101:
                add("high" if n >= 3 else "medium", f"ไดรเวอร์การ์ดจอค้างแล้วรีเซ็ตตัวเอง {n} ครั้งใน 7 วัน (จอดับ/กระพริบ)",
                    "อัปเดตไดรเวอร์การ์ดจอจากเว็บผู้ผลิต (NVIDIA/AMD/Intel) หรือ Windows Update", "open_update")
            elif eid in (219, 411):
                add("medium", f"ติดตั้งไดรเวอร์อุปกรณ์ไม่สำเร็จ {n} ครั้ง: {str(e.get('msg', ''))[:120]}",
                    "ให้ Windows สแกนหาอุปกรณ์ใหม่ ถ้ายังไม่ได้ ติดตั้งไดรเวอร์จากเว็บผู้ผลิต", "scan_hardware")
            elif eid in (129, 153):
                add("high", f"ดิสก์ตอบสนองช้า/ถูกรีเซ็ต {n} ครั้งใน 7 วัน (เครื่องค้างชั่วคราว)",
                    "สำรองข้อมูล ตรวจสายดิสก์ และอัปเดตไดรเวอร์ชิปเซ็ต/storage")
            elif eid in (372, 808, 6161):
                add("high", f"ไดรเวอร์เครื่องพิมพ์ทำงานผิดพลาด {n} ครั้ง (พิมพ์ไม่ออก/งานหาย)",
                    "รีสตาร์ต Print Spooler แล้วลบ-เพิ่มเครื่องพิมพ์ใหม่ หรือติดตั้งไดรเวอร์จากเว็บผู้ผลิต", "restart_spooler")
        seen = set()
        for drv in _as_list(d.get("drivers")):
            age = drv.get("age_years")
            # ไดรเวอร์ในตัวของ Microsoft ลงวันที่ 2006 เสมอ (ไม่ได้เก่าจริง) และอุปกรณ์เดียวกันอาจซ้ำหลายรายการ
            if str(drv.get("provider") or "").lower().startswith("microsoft") or drv.get("name") in seen:
                continue
            seen.add(drv.get("name"))
            if age and age >= 6 and drv.get("class") in ("DISPLAY", "NET", "PRINTER"):
                add("low", f"ไดรเวอร์ {drv.get('name')} เก่า {age} ปี (เวอร์ชัน {drv.get('version')})",
                    "ถ้าอุปกรณ์นี้มีปัญหา ลองอัปเดตไดรเวอร์จากเว็บผู้ผลิตหรือ Windows Update", "open_update")
    elif area == "security":
        dfd = d.get("defender")
        if isinstance(dfd, dict):
            if not dfd.get("antivirus") or not dfd.get("realtime"):
                add("high", "Windows Defender หรือการป้องกันแบบเรียลไทม์ปิดอยู่", "เปิดที่ Windows Security > Virus & threat protection", "open_security")
            if (dfd.get("signature_age_days") or 0) > 7:
                add("medium", f"ฐานข้อมูลไวรัสเก่า {dfd['signature_age_days']} วัน", "อัปเดตฐานข้อมูลไวรัส", "update_defender")
            if (dfd.get("last_quick_scan_days") or 0) > 14:
                add("low", f"ไม่ได้สแกนไวรัสมา {dfd['last_quick_scan_days']} วัน", "สแกนแบบเร็ว", "defender_quick_scan")
        if _as_list(d.get("threats")):
            files = sorted({r.split("->")[0].split("_", 1)[-1] for t in _as_list(d["threats"])
                            for r in str(t.get("resources", "")).split(",") if r})[:5]
            add("medium", f"Defender เคยพบภัย {len(_as_list(d['threats']))} ครั้ง เช่น {', '.join(files)}",
                "เปิด Windows Security > Protection history ตรวจว่ากักกัน/ลบแล้ว และอย่าเปิดไฟล์เหล่านั้นอีก", "open_security")
        for fw in _as_list(d.get("firewall")):
            if not fw.get("enabled"):
                add("high", f"ไฟร์วอลล์โปรไฟล์ {fw.get('profile')} ปิดอยู่", "เปิดไฟร์วอลล์", "enable_firewall")
        if (d.get("last_update_days") or 0) > 45:
            add("high", f"ไม่ได้ติดตั้งอัปเดต Windows มา {d['last_update_days']} วัน", "เปิด Windows Update แล้วติดตั้ง", "open_update")
        if d.get("reboot_pending"):
            add("medium", "มีอัปเดตรอรีสตาร์ต", "บันทึกงานแล้วรีสตาร์ตเครื่องเอง")
        if d.get("uac") is False:
            add("high", "UAC ถูกปิด โปรแกรมได้สิทธิ์ผู้ดูแลโดยไม่ถาม", "เปิด UAC ที่ Control Panel > User Accounts")
        if d.get("smb1_enabled"):
            add("high", "เปิด SMBv1 ไว้ (ช่องทางของ WannaCry)", "ปิด SMB1 ใน Windows Features")
        if d.get("guest_enabled"):
            add("medium", "บัญชี Guest เปิดอยู่", "ปิดบัญชี Guest")
        risky = [x for x in _as_list(d.get("listening")) if x.get("risky")]
        fw_on = all(fw.get("enabled") for fw in _as_list(d.get("firewall"))) and bool(_as_list(d.get("firewall")))
        for x in risky:
            # 135/139/445 เปิดเป็นค่าปกติของ Windows ถ้าไฟร์วอลล์เปิดอยู่ถือว่าเสี่ยงต่ำ
            add("low" if fw_on and x["port"] in (135, 139, 445) else "medium", f"เปิดพอร์ต {x['port']} ({x['risky']}) ให้เครื่องอื่นเชื่อมต่อได้ โดย {x.get('process') or '-'}",
                "ถ้าไม่ได้ใช้ ให้ปิดบริการนั้น หรือจำกัดในไฟร์วอลล์ให้เฉพาะเครือข่ายที่ไว้ใจ")
        if isinstance(d.get("failed_logons_24h"), int) and d["failed_logons_24h"] >= 10:
            add("high", f"มีการพยายามล็อกอินผิด {d['failed_logons_24h']} ครั้งใน 24 ชั่วโมง", "เปลี่ยนรหัสผ่านให้ยาว ปิด Remote Desktop ถ้าไม่ใช้")
        admins = _as_list(d.get("admins"))
        if len(admins) > 3:
            add("low", f"มีผู้ดูแลเครื่อง {len(admins)} บัญชี: {', '.join(admins)}", "ตรวจว่ารู้จักทุกบัญชี")
    elif area == "disk":
        for v in _as_list(d.get("volumes")):
            if v.get("size_gb") and v.get("free_gb") is not None and v["free_gb"] / v["size_gb"] < 0.1:
                add("medium" if v["free_gb"] > 5 else "high", f"ไดรฟ์ {v['drive']} เหลือที่ว่าง {v['free_gb']} GB", "ล้างไฟล์ขยะด้วย Disk Cleanup", "disk_cleanup")
            if v.get("health") not in ("Healthy", "", None):
                add("high", f"ไดรฟ์ {v['drive']} สถานะ {v['health']}", "สำรองข้อมูลทันที แล้วตรวจดิสก์")
        for dk in _as_list(d.get("disks")):
            if dk.get("health") not in ("Healthy", "", None):
                add("high", f"ฮาร์ดดิสก์ {dk.get('name')} สุขภาพ {dk.get('health')}", "สำรองข้อมูลทันที ดิสก์อาจเสียเร็วๆ นี้")
    elif area == "overview":
        if (d.get("free_ram_gb") or 99) < 1:
            add("medium", f"RAM ว่างเหลือ {d['free_ram_gb']} GB", "ปิดโปรแกรมที่ไม่ใช้ หรือรีสตาร์ตเครื่อง")
        if (d.get("uptime_days") or 0) > 14:
            add("low", f"ไม่ได้รีสตาร์ตเครื่องมา {d['uptime_days']} วัน", "รีสตาร์ตเครื่องช่วยแก้ปัญหาค้างหลายอย่าง")
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(f, key=lambda x: order[x["level"]])


# เดาส่วนที่ต้องตรวจจากอาการที่ผู้ใช้เล่า (โมเดลเล็กส่ง area ผิด/ไม่ส่งก็ยังตรวจถูก)
AUTO = (("printer", r"ปริ้น|พริ้น|print|พิมพ์|สแกนเนอร์|scanner"), ("network", r"เน็ต|internet|wifi|ไวไฟ|wi-fi|lan|dns|เว็บ|\bip\b"),
        ("drivers", r"ไดรเวอร์|driver|อุปกรณ์|device|(?<!เ)จอ|เสียง|ลำโพง|ไมค์|กล้อง|usb|บลูทูธ|bluetooth|เมาส์|คีย์บอร์ด"),
        ("security", r"ไวรัส|มัลแวร์|แฮก|hack|ไฟร์วอลล์|firewall|defender|ปลอดภัย"),
        ("disk", r"ดิสก์|disk|ไดรฟ์|เต็ม|ที่ว่าง|ฮาร์ดดิสก์|ssd"))


def auto_areas(problem: str) -> tuple:
    import re
    hit = [a for a, rx in AUTO if re.search(rx, problem or "", re.I)]
    if hit and ("printer" in hit or "network" in hit) and "drivers" not in hit:
        hit.append("drivers")   # พิมพ์ไม่ออก/เน็ตไม่ได้ มักเกี่ยวกับไดรเวอร์ด้วย
    return tuple(dict.fromkeys(hit + ["overview"])) if hit else AREAS


def diagnose(a: dict) -> dict:
    area = (a.get("area") or "auto").lower()
    areas = AREAS if area == "all" else auto_areas(a.get("problem", "")) if area == "auto" else (area,)
    if any(x not in AREAS for x in areas):
        raise ValueError(f"area ต้องเป็น {', '.join(AREAS)} หรือ all")
    out = {"areas": {}, "findings": []}
    for ar in areas:
        d = _run_ps(_PS[ar])
        out["areas"][ar] = d
        for x in findings(ar, d):
            out["findings"].append({"area": ar, **x})
    rank = {"high": 0, "medium": 1, "low": 2}
    out["findings"].sort(key=lambda x: rank.get(x["level"], 3))
    out["summary"] = (f"พบปัญหา {len(out['findings'])} เรื่อง (สำคัญ {sum(x['level'] == 'high' for x in out['findings'])})"
                      if out["findings"] else "ไม่พบปัญหาในส่วนที่ตรวจ")
    out["note"] = ("อธิบายผลเป็นภาษาไทยง่ายๆ เรียงจากเรื่องสำคัญ เสนอวิธีแก้ทีละข้อ ถ้ามี fix_action ใช้ pc_fix ได้ "
                   "(เครื่องจะถามผู้ใช้ก่อน) ห้ามรันคำสั่งที่ลบ/เปลี่ยนระบบอื่นเอง")
    return out


# วิธีแก้ที่อนุญาต: (คำอธิบาย, คำสั่ง PowerShell, ต้องสิทธิ์ผู้ดูแล)
FIXES = {
    "restart_spooler": ("รีสตาร์ตบริการ Print Spooler", "Restart-Service Spooler -Force", True),
    "clear_print_queue": ("ล้างงานพิมพ์ที่ค้างทั้งหมด",
                          "Stop-Service Spooler -Force; Get-ChildItem \"$env:SystemRoot\\System32\\spool\\PRINTERS\\*\" -File | "
                          "Move-Item -Destination $env:TEMP -Force; Start-Service Spooler", True),
    "flush_dns": ("ล้างแคช DNS", "ipconfig /flushdns", False),
    "renew_ip": ("ขอ IP ใหม่จากเราเตอร์", "ipconfig /release; Start-Sleep 2; ipconfig /renew", False),
    "reset_network": ("รีเซ็ต Winsock/TCP-IP (ต้องรีสตาร์ตเครื่องเองหลังทำ)", "netsh winsock reset; netsh int ip reset", True),
    "scan_hardware": ("ให้ Windows สแกนหาอุปกรณ์และติดตั้งไดรเวอร์ที่หายไป", "pnputil /scan-devices", True),
    "update_defender": ("อัปเดตฐานข้อมูลไวรัสของ Defender", "Update-MpSignature", True),
    "defender_quick_scan": ("สแกนไวรัสแบบเร็ว", "Start-MpScan -ScanType QuickScan", True),
    "enable_firewall": ("เปิดไฟร์วอลล์ทุกโปรไฟล์", "Set-NetFirewallProfile -Profile Domain,Public,Private -Enabled True", True),
    "disk_cleanup": ("เปิด Disk Cleanup (เลือกเองว่าจะล้างอะไร)", "Start-Process cleanmgr", False),
    "open_printers": ("เปิดหน้าตั้งค่าเครื่องพิมพ์", "Start-Process ms-settings:printers", False),
    "open_network": ("เปิดหน้าตั้งค่าเครือข่าย", "Start-Process ms-settings:network-status", False),
    "open_update": ("เปิด Windows Update", "Start-Process ms-settings:windowsupdate", False),
    "open_security": ("เปิด Windows Security", "Start-Process windowsdefender:", False),
    "open_device_manager": ("เปิด Device Manager", "Start-Process devmgmt.msc", False),
}


# แก้ทีละอุปกรณ์ (ต้องระบุ device_id จาก pc_diagnose) — {id} ถูกตรวจรูปแบบและใส่ในเครื่องหมายคำพูดเดี่ยว
DEVICE_FIXES = {
    "restart_device": ("ปิดแล้วเปิดอุปกรณ์ใหม่ (เหมือนถอดแล้วเสียบใหม่)",
                       "Disable-PnpDevice -InstanceId '{id}' -Confirm:$false; Start-Sleep 2; Enable-PnpDevice -InstanceId '{id}' -Confirm:$false", True),
    "reinstall_driver": ("ถอดอุปกรณ์ออกแล้วให้ Windows ติดตั้งไดรเวอร์ใหม่ (ไม่ลบไฟล์ไดรเวอร์ในเครื่อง)",
                         "pnputil /remove-device '{id}'; Start-Sleep 2; pnputil /scan-devices", True),
}
_DEV_ID = r"^[A-Za-z0-9\\&_.#{}\-]{3,300}$"


def plan_fix(a: dict) -> tuple[str, str, bool]:
    """(คำอธิบาย, คำสั่ง, ต้องสิทธิ์ผู้ดูแล) ของ action ที่อนุญาตเท่านั้น"""
    import re
    action = a.get("action", "")
    if action in DEVICE_FIXES:
        dev = str(a.get("device_id", "")).strip()
        if not re.match(_DEV_ID, dev):
            raise ValueError("ต้องระบุ device_id ของอุปกรณ์จากผล pc_diagnose (area drivers)")
        desc, cmd, admin = DEVICE_FIXES[action]
        return f"{desc}: {dev}", cmd.replace("{id}", dev), admin
    if action not in FIXES:
        raise ValueError(f"ไม่รู้จัก action นี้ ใช้ได้: {', '.join([*FIXES, *DEVICE_FIXES])}")
    return FIXES[action]


def fix(a: dict) -> dict:
    action = a.get("action", "")
    desc, cmd, admin = plan_fix(a)
    if sys.platform != "win32":
        raise RuntimeError("ใช้ได้บน Windows เท่านั้น")
    if admin:
        # เปิด PowerShell แบบผู้ดูแล: Windows จะขึ้น UAC ให้ผู้ใช้กดยืนยันเอง
        # ส่งคำสั่งแบบ -EncodedCommand (base64 UTF-16LE) ไม่ต้องกังวลเรื่องเครื่องหมายคำพูดซ้อน
        enc = base64.b64encode(cmd.encode("utf-16-le")).decode()
        cmd = (f"$p = Start-Process powershell -Verb RunAs -WindowStyle Hidden -Wait -PassThru "
               f"-ArgumentList '-NoProfile','-EncodedCommand','{enc}'; exit $p.ExitCode")
    p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600, creationflags=0x08000000)
    ok = p.returncode == 0 and "denied" not in p.stderr.lower() and "canceled" not in p.stderr.lower()
    return {"action": action, "did": desc, "ok": ok, "output": (p.stdout + p.stderr)[-2000:],
            "note": "ถ้าผู้ใช้กด No ที่ UAC จะไม่สำเร็จ ให้ตรวจซ้ำด้วย pc_diagnose หลังแก้"}


TOOL_DEFS = [
    {"name": "pc_diagnose",
     "description": "คุณหมอPC: สแกนหาปัญหาของเครื่อง Windows นี้แบบอ่านอย่างเดียว ไม่แน่ใจให้ใช้ area auto + problem (อาการที่ผู้ใช้เล่า) area: printer (พิมพ์ไม่ออก), network (เน็ตใช้ไม่ได้), "
                    "drivers (ไดรเวอร์หาย/อุปกรณ์มีปัญหา), security (ไวรัส ไฟร์วอลล์ อัปเดต พอร์ตเสี่ยง การล็อกอินผิด), "
                    "disk (ที่ว่าง/สุขภาพดิสก์), overview, all · ใช้ก่อนแนะนำวิธีแก้เสมอ",
     "input_schema": {"type": "object", "properties": {"area": {"type": "string", "enum": ["auto", *AREAS, "all"]},
                                                       "problem": {"type": "string", "description": "อาการที่ผู้ใช้เล่า"}}}},
    {"name": "pc_fix",
     "description": "แก้ปัญหาที่ pc_diagnose พบ ด้วยวิธีที่กำหนดไว้เท่านั้น (เครื่องถามผู้ใช้ก่อนทุกครั้ง) action: " + ", ".join(FIXES)
                    + " · แก้ทีละอุปกรณ์: restart_device, reinstall_driver (ต้องใส่ device_id จากผลตรวจ)",
     "input_schema": {"type": "object", "properties": {"action": {"type": "string", "enum": [*FIXES, *DEVICE_FIXES]},
                                                       "device_id": {"type": "string"},
                                                       "purpose": {"type": "string"}}, "required": ["action", "purpose"]}},
]
