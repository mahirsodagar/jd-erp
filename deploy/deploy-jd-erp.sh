#!/usr/bin/env bash
# JD-ERP routine deploy (backend only). Installed root-owned, mode 755, at
# /usr/local/bin/deploy-jd-erp by client-vps-setup.sh. Run as root (or via the
# sudoers rule). Usage:
#   deploy-jd-erp                 # pull latest main, migrate, restart
#   deploy-jd-erp <git-ref>       # deploy a specific tag/commit (also used for ROLLBACK)
#
# Every run: records the previous commit in /var/log/jd-erp-deploys.log and
# takes a DB dump to /var/backups/jd-erp/pre-deploy_<ts>.sql.gz before migrating.
set -euo pipefail

APP_DIR=/var/www/jd-erp
APP_USER=www-data
DB_NAME=jd_erp_db
REF="${1:-}"
TS=$(date +%Y%m%d-%H%M%S)
LOG=/var/log/jd-erp-deploys.log

as_app() { sudo -u "$APP_USER" -H env HOME=/tmp "$@"; }

cd "$APP_DIR"
BEFORE=$(as_app git -C "$APP_DIR" rev-parse --short HEAD)

echo "==> pre-deploy DB dump"
umask 077
mysqldump --single-transaction --routines --triggers "$DB_NAME" | gzip > "/var/backups/jd-erp/pre-deploy_${TS}.sql.gz"
find /var/backups/jd-erp -name 'pre-deploy_*.sql.gz' -mtime +14 -delete

echo "==> fetch + checkout"
as_app git -C "$APP_DIR" fetch -q --tags origin
if [[ -n $REF ]]; then
  as_app git -C "$APP_DIR" checkout -q -f "$REF"
else
  as_app git -C "$APP_DIR" checkout -q -f main
  as_app git -C "$APP_DIR" reset -q --hard origin/main
fi

echo "==> deps + migrate + static"
as_app venv/bin/pip install -q --no-cache-dir -r requirements.txt
as_app venv/bin/python manage.py migrate --noinput
as_app venv/bin/python manage.py collectstatic --noinput
chmod 600 "$APP_DIR/.env"

echo "==> restart"
systemctl restart jd-erp.service
systemctl reload nginx
sleep 2
systemctl is-active --quiet jd-erp.service || { echo "jd-erp.service is NOT running"; journalctl -u jd-erp.service -n 30 --no-pager; exit 1; }

AFTER=$(as_app git -C "$APP_DIR" rev-parse --short HEAD)
echo "$TS  $BEFORE -> $AFTER  ($(whoami), ref=${REF:-main})" >> "$LOG"
echo "Deployed backend $AFTER (was $BEFORE). Rollback: deploy-jd-erp $BEFORE"
