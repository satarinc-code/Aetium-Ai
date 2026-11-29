"""เครื่องมือผู้ดูแลระบบ (รันบนเซิร์ฟเวอร์)

  python manage.py create-admin            สร้างผู้ดูแลคนแรก (ถามชื่อ/รหัสผ่าน)
  python manage.py add-user                เพิ่มผู้ใช้ (ถามข้อมูล)
  python manage.py import-users users.csv  เพิ่มผู้ใช้หลายคนจาก CSV: username,display_name,password,role
  python manage.py reset-password <user>   ตั้งรหัสผ่านใหม่ (ออกจากระบบทุกเครื่อง)
  python manage.py list-users              ดูรายชื่อผู้ใช้
  python manage.py backup [โฟลเดอร์]        สำรองฐานข้อมูล (ค่าเริ่มต้น data/backups)
  python manage.py eval [--model X] [--repeat 3] [--only mem,doc]   ประเมินคุณภาพ (ดู evals/run.py)
  python manage.py advise [--models a,b]    ทดสอบโมเดล Ollama ที่ติดตั้งไว้ แล้วแนะนำตัวที่เหมาะกับเครื่องนี้
  python manage.py tune                     ดูว่า Aetium ปรับ context/การ์ดจอให้เครื่องนี้อย่างไร (AUTO_TUNE)
  python manage.py update [--check]         ตรวจ/ติดตั้งเวอร์ชันใหม่จาก UPDATE_URL
  python manage.py ensure-user <ชื่อ> --hash <scrypt$...> [--role admin]   สร้างบัญชีถ้ายังไม่มี (ใช้โดยตัวติดตั้ง)
  python manage.py export-training [ไฟล์]   ส่งออกแชตที่กด 👍 สำหรับฝึก LoRA (ดู training/README.md)

ใน Docker: docker compose exec aetium python manage.py create-admin
"""
from __future__ import annotations

import csv
import getpass
import sys
from pathlib import Path

if __name__ == "__main__" and sys.argv[1:2] in (["eval"], ["advise"]):
    # ประเมินต้องตั้งฐานข้อมูลชั่วคราวก่อน import config/db (ไม่ยุ่งกับข้อมูลจริง)
    sys.path.insert(0, str(Path(__file__).resolve().parent / "evals"))
    import run as eval_run
    sys.exit((eval_run.main if sys.argv[1] == "eval" else eval_run.advise)(sys.argv[2:]))

import auth  # noqa: E402
import config  # noqa: E402
import db  # noqa: E402


def _ask_password() -> str:
    while True:
        pw = getpass.getpass("รหัสผ่าน: ")
        err = auth.check_password_policy(pw)
        if err:
            print("✗", err)
            continue
        if getpass.getpass("ยืนยันรหัสผ่าน: ") != pw:
            print("✗ รหัสผ่านไม่ตรงกัน")
            continue
        return pw


def _new_user(role: str | None = None) -> None:
    username = input("ชื่อผู้ใช้ (ภาษาอังกฤษ): ").strip().lower()
    if not username or db.user_by_name(username):
        sys.exit("✗ ชื่อว่างหรือมีผู้ใช้นี้แล้ว")
    display = input("ชื่อที่แสดง: ").strip() or username
    if role is None:
        role = (input("บทบาท user/admin [user]: ").strip() or "user").lower()
        if role not in ("user", "admin"):
            sys.exit("✗ บทบาทไม่ถูกต้อง")
    u = db.create_user(username, display, auth.hash_password(_ask_password()), role)
    db.audit(None, "user_created", f"{u['username']} ({role}) via manage.py")
    print(f"✓ สร้าง {u['username']} ({role}) แล้ว")


def main(argv: list[str]) -> None:
    if not argv:
        print(__doc__)
        return
    cmd, rest = argv[0], argv[1:]
    if cmd == "create-admin":
        _new_user("admin")
    elif cmd == "add-user":
        _new_user()
    elif cmd == "import-users":
        if not rest:
            sys.exit("ระบุไฟล์ CSV")
        n = 0
        with open(rest[0], encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                name = (row.get("username") or "").strip().lower()
                role = (row.get("role") or "user").strip().lower()
                pw = row.get("password") or ""
                err = auth.check_password_policy(pw)
                if not name or db.user_by_name(name) or role not in ("user", "admin") or err:
                    print(f"ข้าม {name or '(ว่าง)'}: {err or 'ชื่อซ้ำ/ข้อมูลไม่ครบ'}")
                    continue
                db.create_user(name, row.get("display_name") or name, auth.hash_password(pw), role)
                n += 1
        db.audit(None, "users_imported", f"{n} users via manage.py")
        print(f"✓ เพิ่มผู้ใช้ {n} คน (แนะนำให้ลบไฟล์ CSV ที่มีรหัสผ่านทิ้ง)")
    elif cmd == "reset-password":
        u = db.user_by_name(rest[0]) if rest else None
        if not u:
            sys.exit("✗ ไม่พบผู้ใช้")
        db.update_user(u["id"], pw_hash=auth.hash_password(_ask_password()), active=1)
        db.delete_user_tokens(u["id"])
        db.audit(None, "password_reset", f"{u['username']} via manage.py")
        print("✓ ตั้งรหัสผ่านใหม่แล้ว")
    elif cmd == "tune":
        import json as _json

        import hwtune
        r = hwtune.tune(force=True)
        if not r.get("auto"):
            print("AUTO_TUNE ปิดอยู่ หรือไม่ได้ใช้ Ollama: ใช้ OLLAMA_NUM_CTX/OLLAMA_NUM_GPU จาก .env")
        else:
            hw = r["hardware"]
            print(f"เครื่อง: RAM {hw['ram_gb']} GB, CPU {hw['cpu_threads']} threads, "
                  f"การ์ดจอ: {', '.join(g['name'] + ' ' + str(g['vram_mb']) + ' MB' for g in hw['gpus']) or 'ไม่พบ NVIDIA'}")
            print(f"โมเดล {r['model']}: context {r['num_ctx']}, บนการ์ดจอ {r['on_gpu']}  ({r['why']})")
            print(_json.dumps({k: r.get(k) for k in ("num_ctx", "num_gpu", "need_mb", "budget_mb")}))
    elif cmd == "list-users":
        for u in db.list_users():
            state = "ใช้งาน" if u["active"] else "ปิด"
            print(f"{u['id']:>4}  {u['username']:<20} {u['role']:<6} {state:<6} วันนี้ {u.get('tokens_today', 0):,} tokens  {u['display_name']}")
    elif cmd == "backup":
        out = Path(rest[0]) if rest else config.DATA_DIR / "backups"
        out.mkdir(parents=True, exist_ok=True)
        print("✓", db.backup_to(out / f"aetium-{db.now_iso()[:19].replace(':', '')}.db"))
    elif cmd == "update":
        import updater
        r = updater.check() if "--check" in rest else updater.apply()
        print({k: v for k, v in r.items() if k != "manifest"})
    elif cmd == "ensure-user":
        if not rest or "--hash" not in rest:
            sys.exit("ใช้: ensure-user <ชื่อ> --hash <scrypt$...> [--role admin]")
        name = rest[0].strip().lower()
        h = rest[rest.index("--hash") + 1]
        role = rest[rest.index("--role") + 1] if "--role" in rest else "user"
        if not h.startswith(("scrypt$", "scrypt2$")) or role not in ("user", "admin"):
            sys.exit("✗ hash หรือบทบาทไม่ถูกต้อง")
        if db.user_by_name(name):
            print(f"มีบัญชี {name} อยู่แล้ว (ไม่เปลี่ยนรหัสผ่าน)")
        else:
            db.create_user(name, name, h, role)
            db.audit(None, "user_created", f"{name} ({role}) via installer")
            print(f"✓ สร้างบัญชี {name}")
    elif cmd == "export-training":
        sys.path.insert(0, str(Path(__file__).resolve().parent / "training"))
        import export
        path, n = export.export(rest[0] if rest else None)
        print(f"✓ ส่งออก {n} แชตไปที่ {path}" + ("" if n >= 200 else " (แนะนำ 200 แชตขึ้นไปก่อนฝึก)"))
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
