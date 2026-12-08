#!/usr/bin/env bash
# JD-ERP frontend deploy: build the Vite app on the server from YOUR repository
# and publish the result. Installed root-owned at /usr/local/bin/deploy-jd-erp-web
# by client-web-setup.sh. Usage:
#   deploy-jd-erp-web               # build + publish latest main
#   deploy-jd-erp-web <git-ref>     # a specific tag/commit (also ROLLBACK)
#
# Build runs as www-data in /var/www/jd-erp-web-src. The previous published
# build is kept at /var/www/jd-erp-web.prev for instant rollback.
set -euo pipefail

SRC=/var/www/jd-erp-web-src
WEB=/var/www/jd-erp-web
APP_USER=www-data
REF="${1:-}"
TS=$(date +%Y%m%d-%H%M%S)
LOG=/var/log/jd-erp-deploys.log

as_app() { sudo -u "$APP_USER" -H env HOME=/tmp PATH=/usr/local/bin:/usr/bin:/bin "$@"; }

BEFORE=$(as_app git -C "$SRC" rev-parse --short HEAD)

echo "==> fetch + checkout"
as_app git -C "$SRC" fetch -q --tags origin
if [[ -n $REF ]]; then
  as_app git -C "$SRC" checkout -q -f "$REF"
else
  as_app git -C "$SRC" checkout -q -f main
  as_app git -C "$SRC" reset -q --hard origin/main
fi

echo "==> npm ci + build (VITE_API_URL from $SRC/.env.production)"
as_app bash -c "cd $SRC && npm ci --no-audit --no-fund --silent && npm run build --silent"
test -f "$SRC/dist/index.html" || { echo "build produced no dist/index.html"; exit 1; }

echo "==> publish"
rm -rf "$WEB.prev"
[[ -d $WEB ]] && cp -a "$WEB" "$WEB.prev"
rsync -a --delete "$SRC/dist/" "$WEB/"
chown -R "$APP_USER:$APP_USER" "$WEB"

AFTER=$(as_app git -C "$SRC" rev-parse --short HEAD)
echo "$TS  web  $BEFORE -> $AFTER  ($(whoami), ref=${REF:-main})" >> "$LOG"
echo "Deployed frontend $AFTER (was $BEFORE). Rollback: deploy-jd-erp-web $BEFORE"
echo "Instant rollback without rebuild: rsync -a --delete $WEB.prev/ $WEB/"
