#!/usr/bin/env bash
# =============================================================================
# JD ERP – one-time FRONTEND setup on the production VPS (run after
# client-vps-setup.sh). Run as root from this directory:
#     sudo WEB_REPO=git@github.com:<your-org>/jd-erp-web.git bash client-web-setup.sh
#
# Steps:
#   1  Node.js 22 LTS from NodeSource (Ubuntu's nodejs 18 is too old for Vite 8)
#   2  /var/www/jd-erp-web-src (source + build, owner www-data), second
#      read-only deploy key for the FRONTEND repository, first clone
#   3  /var/www/jd-erp-web-src/.env.production  -> VITE_API_URL=https://api.dkul.in  (no /api suffix)
#   4  /usr/local/bin/deploy-jd-erp-web (root-owned), first build + publish
#      to /var/www/jd-erp-web
#   5  nginx site erp-dkul-in (HTTP; run certbot afterwards, see end)
#
# Idempotent and resumable. No secrets involved (the frontend has none).
# =============================================================================
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
WEB_REPO="${WEB_REPO:-}"
WEB_BRANCH="${WEB_BRANCH:-main}"
API_URL="${API_URL:-https://api.dkul.in}"   # ORIGIN only: the app appends /api/... itself
WEB_HOST="${WEB_HOST:-erp.dkul.in}"
SRC=/var/www/jd-erp-web-src
WEB=/var/www/jd-erp-web
KEY_DIR=/var/www/jd-erp-web-deploy-key
APP_USER=www-data

if [[ $EUID -ne 0 ]]; then echo "run as root"; exit 1; fi
if [[ -z $WEB_REPO ]]; then echo "WEB_REPO is required (your frontend repository URL)"; exit 1; fi
for f in deploy-jd-erp-web.sh nginx-erp-dkul-in.conf; do [[ -f $HERE/$f ]] || { echo "missing $HERE/$f"; exit 1; }; done

step() { echo; echo "==================== $* ===================="; }
as_app() { sudo -u "$APP_USER" -H env HOME=/tmp "$@"; }

# -----------------------------------------------------------------------------
step "1/5 Node.js 22"
# -----------------------------------------------------------------------------
if ! command -v node >/dev/null || [[ $(node -v | cut -c2-3) -lt 20 ]]; then
  curl -fsSL https://deb.nodesource.com/setup_22.x -o /root/nodesource_setup.sh
  bash /root/nodesource_setup.sh
  apt-get install -y -q nodejs
fi
node -v; npm -v

# -----------------------------------------------------------------------------
step "2/5 source dir, deploy key, first clone"
# -----------------------------------------------------------------------------
mkdir -p "$SRC" "$WEB" "$KEY_DIR"
chown "$APP_USER:$APP_USER" "$SRC" "$WEB" "$KEY_DIR"
chmod 700 "$KEY_DIR"
if [[ ! -f $KEY_DIR/id_ed25519 ]]; then
  as_app ssh-keygen -q -t ed25519 -N '' -C "jd-erp-web-prod-deploy@$(hostname)" -f "$KEY_DIR/id_ed25519"
fi
ssh-keyscan -t ed25519 github.com 2>/dev/null > "$KEY_DIR/known_hosts"
chown "$APP_USER:$APP_USER" "$KEY_DIR"/*
GIT_SSH="ssh -i $KEY_DIR/id_ed25519 -o IdentitiesOnly=yes -o UserKnownHostsFile=$KEY_DIR/known_hosts"

# "cloned" = a commit is checked out; a .git left by an interrupted run is redone.
if ! as_app git -C "$SRC" rev-parse --verify -q HEAD >/dev/null 2>&1; then
  rm -rf "$SRC/.git"
  cat <<EOF

  >>> ACTION: add this READ-ONLY deploy key to the FRONTEND repository
      ($WEB_REPO -> Settings -> Deploy keys, "Allow write access" OFF):

$(cat "$KEY_DIR/id_ed25519.pub")

EOF
  read -r -p "  Press Enter once the deploy key is added (Ctrl-C to stop; re-run resumes here) ..."
  # GitHub's test login always exits 1, so test the message, not the exit code.
  while :; do
    out=$(as_app $GIT_SSH -T git@github.com 2>&1 </dev/null || true)
    [[ $out == *"successfully authenticated"* ]] && break
    echo "  GitHub does not accept the key yet ($out)."
    echo "  Check it is added to $WEB_REPO (not another repo)."
    read -r -p "  Press Enter to try again ..."
  done
  as_app git -C "$SRC" init -q -b "$WEB_BRANCH"
  as_app git -C "$SRC" config core.sshCommand "$GIT_SSH"
  as_app git -C "$SRC" remote add origin "$WEB_REPO"
  as_app git -C "$SRC" fetch -q origin "$WEB_BRANCH"
  as_app git -C "$SRC" checkout -q -f -B "$WEB_BRANCH" "origin/$WEB_BRANCH"
  as_app git -C "$SRC" branch -q --set-upstream-to "origin/$WEB_BRANCH"
fi
echo "checked out $(as_app git -C "$SRC" rev-parse --short HEAD) from $WEB_REPO"

# -----------------------------------------------------------------------------
step "3/5 build configuration"
# -----------------------------------------------------------------------------
# Vite reads .env.production at build time. Only public values live here.
if [[ ! -f $SRC/.env.production ]]; then
  echo "VITE_API_URL=$API_URL" > "$SRC/.env.production"
  chown "$APP_USER:$APP_USER" "$SRC/.env.production"
fi
cat "$SRC/.env.production"

# -----------------------------------------------------------------------------
step "4/5 deploy script + first build"
# -----------------------------------------------------------------------------
install -m 755 -o root -g root "$HERE/deploy-jd-erp-web.sh" /usr/local/bin/deploy-jd-erp-web
/usr/local/bin/deploy-jd-erp-web

# -----------------------------------------------------------------------------
step "5/5 nginx site $WEB_HOST"
# -----------------------------------------------------------------------------
sed "s/server_name .*;/server_name $WEB_HOST;/" "$HERE/nginx-erp-dkul-in.conf" > /etc/nginx/sites-available/erp-dkul-in
ln -sfn /etc/nginx/sites-available/erp-dkul-in /etc/nginx/sites-enabled/erp-dkul-in
rm -f /etc/nginx/sites-enabled/dkul-in
nginx -t && systemctl reload nginx

cat <<EOF

Done. Next (root):
  certbot --nginx -d $WEB_HOST --redirect
  # then in /var/www/jd-erp/.env (as www-data) make sure these include https://$WEB_HOST :
  #   CORS_ALLOWED_ORIGINS, CSRF_TRUSTED_ORIGINS, FRONTEND_BASE_URL, STUDENT_PORTAL_LOGIN_URL
  # and: systemctl restart jd-erp.service
Routine frontend release:  sudo deploy-jd-erp-web
EOF
