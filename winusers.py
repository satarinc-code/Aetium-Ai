"""คุณหมอPC: จัดการบัญชีผู้ใช้ Windows ในเครื่อง (งาน IT support: เปลี่ยนชื่อ รีเซ็ตรหัสผ่าน ปลดล็อก เปิด/ปิดบัญชี)

pc_users        อ่านอย่างเดียว: รายชื่อบัญชีในเครื่อง สถานะ ถูกล็อกไหม ผู้ดูแลไหม บัญชี Microsoft หรือบัญชีในเครื่อง
pc_user_admin   เปลี่ยนแปลงบัญชี (ถามผู้ใช้บนเครื่องทุกครั้ง + Windows ขึ้น UAC ให้กดเอง)
รหัสผ่านใหม่: เปิดหน้าต่าง Windows ให้ผู้ใช้พิมพ์เอง 2 ครั้ง AI ไม่เห็นและไม่ได้ส่งรหัสผ่านไปไหน
บัญชี Microsoft (อีเมล) รีเซ็ตรหัสในเครื่องไม่ได้ ต้องทำที่ account.live.com · บัญชีโดเมนของหน่วยงานให้ผู้ดูแลโดเมนทำ
ใช้กับเครื่องที่ผู้ใช้เป็นเจ้าของหรือได้รับอนุญาตให้ดูแลเท่านั้น
"""
from __future__ import annotations

import base64
import json
import re
import subprocess
import sys

LIST_PS = r"""
$admins = @(Get-LocalGroupMember -SID S-1-5-32-544 -ErrorAction SilentlyContinue | ForEach-Object { $_.Name.Split('\')[-1] })
$locked = @{}; Get-CimInstance Win32_UserAccount -Filter "LocalAccount=True" -ErrorAction SilentlyContinue | ForEach-Object { $locked[$_.Name] = [bool]$_.Lockout }
$me = $env:USERNAME
$res = @(Get-LocalUser -ErrorAction SilentlyContinue | ForEach-Object {
  [ordered]@{ name = $_.Name; full_name = $_.FullName; enabled = [bool]$_.Enabled; locked = [bool]$locked[$_.Name]
    admin = $admins -contains $_.Name; source = "$($_.PrincipalSource)"; current = ($_.Name -eq $me)
    builtin = ($_.SID.Value -match '-(500|501|503|504)$')
    last_logon = if ($_.LastLogon) { $_.LastLogon.ToString('yyyy-MM-dd HH:mm') } else { '' }
    password_last_set = if ($_.PasswordLastSet) { $_.PasswordLastSet.ToString('yyyy-MM-dd') } else { '' } } })
"""

ACTIONS = {
    "rename": "เปลี่ยนชื่อบัญชี (ชื่อที่ใช้ล็อกอิน)",
    "set_full_name": "เปลี่ยนชื่อที่แสดง (ชื่อเต็ม)",
    "reset_password": "ตั้งรหัสผ่านใหม่ (ผู้ใช้พิมพ์เองในหน้าต่าง Windows)",
    "unlock": "ปลดล็อกบัญชีที่ถูกล็อกเพราะใส่รหัสผิดหลายครั้ง",
    "enable": "เปิดใช้บัญชี",
    "disable": "ปิดใช้บัญชี (ไม่ลบ ข้อมูลอยู่ครบ เปิดกลับได้)",
    "must_change_password": "บังคับให้เปลี่ยนรหัสผ่านตอนล็อกอินครั้งถัดไป",
}
_BAD_NAME = re.compile(r'["/\\\[\]:;|=,+*?<>@]')


def _q(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _valid_name(s: str, what: str, limit: int = 20) -> str:
    s = (s or "").strip()
    if not s or len(s) > limit or _BAD_NAME.search(s) or s.endswith("."):
        raise ValueError(f"{what} ไม่ถูกต้อง (ห้ามมี \" / \\ [ ] : ; | = , + * ? < > @ และยาวไม่เกิน {limit} ตัว)")
    return s


def _ps(script: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout, creationflags=0x08000000)


def list_users(_: dict | None = None) -> dict:
    if sys.platform != "win32":
        raise RuntimeError("ใช้ได้บน Windows เท่านั้น")
    p = _ps("[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + LIST_PS + "\nConvertTo-Json -InputObject $res -Depth 3 -Compress")
    if p.returncode != 0 and not p.stdout.strip():
        raise RuntimeError("อ่านรายชื่อบัญชีไม่ได้: " + p.stderr.strip()[:300])
    users = json.loads(p.stdout or "[]")
    users = users if isinstance(users, list) else [users]
    tips = []
    for u in users:
        if u.get("locked"):
            tips.append(f"บัญชี {u['name']} ถูกล็อก (ใส่รหัสผิดหลายครั้ง) ปลดล็อกได้ด้วย unlock")
        if u.get("source") == "MicrosoftAccount":
            tips.append(f"บัญชี {u['name']} เป็นบัญชี Microsoft: ลืมรหัสให้รีเซ็ตที่ https://account.live.com/password/reset")
    return {"users": users, "tips": tips,
            "note": "อธิบายเป็นภาษาไทย ถ้าจะแก้ ใช้ pc_user_admin (เครื่องถามผู้ใช้ก่อน) ห้ามขอรหัสผ่านในแชต"}


def plan(a: dict, users: list[dict] | None = None) -> tuple[str, str]:
    """ตรวจคำขอ แล้วคืน (คำอธิบาย, สคริปต์ PowerShell ที่จะรันแบบผู้ดูแล)"""
    action = a.get("action", "")
    if action not in ACTIONS:
        raise ValueError("action ใช้ได้: " + ", ".join(ACTIONS))
    name = _valid_name(a.get("user", ""), "ชื่อบัญชี")
    u = next((x for x in users or [] if x["name"].lower() == name.lower()), None)
    if users is not None and not u:
        raise ValueError(f"ไม่พบบัญชี {name} ในเครื่องนี้ (ดูรายชื่อด้วย pc_users)")
    if u and u.get("source") == "MicrosoftAccount" and action in ("reset_password", "must_change_password"):
        raise ValueError(f"{name} เป็นบัญชี Microsoft ตั้งรหัสใหม่ในเครื่องไม่ได้ ให้รีเซ็ตที่ https://account.live.com/password/reset")
    if u and action == "disable":
        if u.get("current"):
            raise ValueError("ปิดบัญชีที่กำลังใช้อยู่ไม่ได้ (จะเข้าเครื่องไม่ได้)")
        enabled_admins = [x for x in users if x.get("admin") and x.get("enabled")]
        if u.get("admin") and len(enabled_admins) <= 1:
            raise ValueError("นี่คือผู้ดูแลเครื่องคนสุดท้าย ปิดแล้วจะไม่มีใครแก้ระบบได้")
    who = f"[ADSI]({_q('WinNT://./' + name + ',user')})"   # อัญประกาศเดี่ยว: กัน $ ` ในชื่อถูกตีความ
    if action == "rename":
        new = _valid_name(a.get("new_name", ""), "ชื่อใหม่")
        return (f"{ACTIONS[action]}: {name} → {new} (โฟลเดอร์ C:\\Users เดิมไม่เปลี่ยนชื่อ)",
                f"Rename-LocalUser -Name {_q(name)} -NewName {_q(new)}")
    if action == "set_full_name":
        full = (a.get("full_name") or "").strip()
        if not full or len(full) > 64 or any(c in full for c in "\"<>|"):
            raise ValueError("ชื่อเต็มไม่ถูกต้อง (ไม่เกิน 64 ตัว)")
        return f"{ACTIONS[action]}: {name} → {full}", f"Set-LocalUser -Name {_q(name)} -FullName {_q(full)}"
    if action == "reset_password":
        # ผู้ใช้พิมพ์รหัสเองในหน้าต่างนี้ (ซ่อนตัวอักษร) รหัสไม่ผ่าน AI ไม่ถูกบันทึก
        script = (f"$host.UI.RawUI.WindowTitle = {_q('Aetium: ตั้งรหัสผ่านใหม่ให้ ' + name)}; "
                  f"Write-Host {_q('ตั้งรหัสผ่านใหม่ให้บัญชี ' + name + ' (ตัวอักษรจะไม่แสดง)')}; "
                  "for ($i = 0; $i -lt 3; $i++) { $a = Read-Host 'รหัสผ่านใหม่' -AsSecureString; $b = Read-Host 'พิมพ์อีกครั้ง' -AsSecureString; "
                  "$pa = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($a)); "
                  "$pb = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($b)); "
                  "if ($pa -ne $pb) { Write-Host 'ไม่ตรงกัน ลองใหม่' -ForegroundColor Yellow; continue }; "
                  f"try {{ Set-LocalUser -Name {_q(name)} -Password $a -ErrorAction Stop; Write-Host 'ตั้งรหัสผ่านใหม่แล้ว' -ForegroundColor Green; "
                  "Start-Sleep 2; exit 0 } catch { Write-Host $_.Exception.Message -ForegroundColor Red } }; exit 1")
        return f"{ACTIONS[action]}: {name}", script
    if action == "unlock":
        return f"{ACTIONS[action]}: {name}", f"$u = {who}; $u.IsAccountLocked = $false; $u.SetInfo()"
    if action == "enable":
        return f"{ACTIONS[action]}: {name}", f"Enable-LocalUser -Name {_q(name)}"
    if action == "disable":
        return f"{ACTIONS[action]}: {name}", f"Disable-LocalUser -Name {_q(name)}"
    return f"{ACTIONS[action]}: {name}", f"$u = {who}; $u.PasswordExpired = 1; $u.SetInfo()"


def admin(a: dict) -> dict:
    if sys.platform != "win32":
        raise RuntimeError("ใช้ได้บน Windows เท่านั้น")
    users = list_users()["users"]
    desc, script = plan(a, users)
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    visible = a.get("action") == "reset_password"   # ต้องเห็นหน้าต่างเพื่อพิมพ์รหัส
    cmd = (f"$p = Start-Process powershell -Verb RunAs {'' if visible else '-WindowStyle Hidden '}-Wait -PassThru "
           f"-ArgumentList '-NoProfile','-EncodedCommand','{enc}'; exit $p.ExitCode")
    p = _ps(cmd, timeout=600)
    ok = p.returncode == 0 and "canceled" not in p.stderr.lower()
    return {"action": a.get("action"), "did": desc, "ok": ok, "output": (p.stdout + p.stderr)[-1500:],
            "note": "ถ้าผู้ใช้กด No ที่ UAC หรือปิดหน้าต่างจะไม่สำเร็จ ตรวจผลด้วย pc_users" +
                    (" · ชื่อใหม่ใช้ตอนล็อกอินครั้งถัดไป" if a.get("action") == "rename" else "")}


TOOL_DEFS = [
    {"name": "pc_users",
     "description": "คุณหมอPC: ดูบัญชีผู้ใช้ Windows ในเครื่องนี้ (ชื่อ ชื่อเต็ม เปิด/ปิด ถูกล็อกไหม ผู้ดูแลไหม บัญชี Microsoft หรือในเครื่อง) อ่านอย่างเดียว",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "pc_user_admin",
     "description": "คุณหมอPC: แก้บัญชีผู้ใช้ Windows ในเครื่อง (เครื่องถามผู้ใช้ก่อนทุกครั้ง + UAC) action: " + ", ".join(ACTIONS)
                    + " · reset_password เปิดหน้าต่างให้ผู้ใช้พิมพ์รหัสเอง ห้ามขอหรือใส่รหัสผ่านเอง",
     "input_schema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": list(ACTIONS)}, "user": {"type": "string"},
         "new_name": {"type": "string"}, "full_name": {"type": "string"}, "purpose": {"type": "string"}},
         "required": ["action", "user", "purpose"]}},
]
HANDLERS = {"pc_users": list_users, "pc_user_admin": admin}
