#!/usr/bin/env bash
# สำรองข้อมูล Aetium (ฐานข้อมูล + ไฟล์ผู้ใช้) เก็บ 14 ชุดล่าสุด
# ตั้งให้รันทุกคืน:  crontab -e  แล้วเพิ่ม
#   30 1 * * * /opt/aetium/deploy/backup.sh >> /opt/aetium/data/backup.log 2>&1
set -euo pipefail
cd "$(dirname "$0")/.."
DEST="${BACKUP_DIR:-./backups}"
STAMP=$(date +%Y%m%d-%H%M)
mkdir -p "$DEST"
# สำเนาฐานข้อมูลแบบปลอดภัยขณะระบบทำงาน (sqlite backup API)
if command -v docker >/dev/null && [ -n "$(docker compose ps -q aetium 2>/dev/null)" ]; then
  docker compose exec -T aetium python manage.py backup /data/backups >/dev/null
else
  python3 manage.py backup ./data/backups >/dev/null
fi
LATEST=$(ls -t data/backups/aetium-*.db | head -1)
tar -czf "$DEST/aetium-$STAMP.tar.gz" "$LATEST" data/files
rm -f data/backups/aetium-*.db
ls -t "$DEST"/aetium-*.tar.gz | tail -n +15 | xargs -r rm -f
echo "$(date '+%F %T') backup ok: $DEST/aetium-$STAMP.tar.gz"
