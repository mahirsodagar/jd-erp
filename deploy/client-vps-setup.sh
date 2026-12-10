#!/usr/bin/env bash
# =============================================================================
# JD ERP – one-time production VPS setup (Ubuntu 24.04)            revision 2
#
# Run as root on the new VPS from this directory (all files reviewed together):
#     sudo GIT_REPO=git@github.com:<your-org>/jd-erp.git bash client-vps-setup.sh
#
# Files in this directory, installed verbatim (review each one):
#   jd-erp.service      systemd unit (gunicorn on 127.0.0.1:8002, user www-data)
#   nginx-jd-erp.conf   nginx site, HTTP over the server IP; TLS added with DNS
#   crontab-www-data    the three scheduled jobs, ALL COMMENTED OUT (disabled)
#   deploy-jd-erp.sh    the routine deploy script  -> /usr/local/bin/deploy-jd-erp
#   sudoers-jd-erp      scoped sudo rules          -> NOT installed unless
#                       INSTALL_SUDOERS=yes (opt-in, see step 11)
#
# Steps:
#   1  system packages (nginx, MySQL 8, Python build deps, certbot, fail2ban)
#   2  timezone Asia/Kolkata, 4 GB swap, unattended security upgrades
#   3  MySQL database jd_erp_db + user jd_erp; password saved to
#      /root/jd-erp/db.pass (root only) BEFORE the user is created, so a
#      stopped run resumes with the same password
#   4  /var/www/jd-erp owned by www-data, deploy key owned by www-data,
#      first clone from GIT_REPO, Python venv
#   5  /var/www/jd-erp/.env (chmod 600, www-data). Outbound e-mail, SMS,
#      WhatsApp and payment gateways are OFF in this file
#   6  systemd unit, initial migrate + collectstatic, service started
#   7  nginx site
#   8  www-data crontab: our jobs APPENDED, commented out; existing lines kept
#   9  /usr/local/bin/deploy-jd-erp (root-owned)
#  10  nightly DB dump to /var/backups/jd-erp (root only, 0700), 14 days kept
#  11  scoped sudo for DEPLOY_USER – only if INSTALL_SUDOERS=yes
#
# NOT touched, per the client's request: sshd, ufw, DNS, TLS.
#
# Idempotent and resumable: every step checks what exists and skips or
# completes it. Re-run the same command after a failure.
# No secrets in this directory. DB password and SECRET_KEY are generated on
# the box; the only copies are /root/jd-erp/db.pass and /var/www/jd-erp/.env.
# =============================================================================
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
DEPLOY_USER="${DEPLOY_USER:-mahir}"      # used by step 11 only
INSTALL_SUDOERS="${INSTALL_SUDOERS:-no}" # opt-in
GIT_REPO="${GIT_REPO:-}"                 # required, e.g. git@github.com:<org>/jd-erp.git
GIT_BRANCH="${GIT_BRANCH:-main}"
APP_DIR=/var/www/jd-erp
APP_USER=www-data
KEY_DIR=/var/www/jd-erp-deploy-key      # owned by www-data, outside the repo
DB_NAME=jd_erp_db
DB_USER=jd_erp
STATE_DIR=/root/jd-erp                  # root-only state (db.pass)
PY=/usr/bin/python3

if [[ $EUID -ne 0 ]]; then echo "run as root (sudo bash $0)"; exit 1; fi
if [[ -z $GIT_REPO ]]; then echo "GIT_REPO is required (your repository URL)"; exit 1; fi
for f in jd-erp.service nginx-jd-erp.conf crontab-www-data deploy-jd-erp.sh sudoers-jd-erp; do
  [[ -f $HERE/$f ]] || { echo "missing $HERE/$f"; exit 1; }
done

step() { echo; echo "==================== $* ===================="; }
as_app() { sudo -u "$APP_USER" -H env HOME=/tmp "$@"; }   # www-data has no writable home

mkdir -p "$STATE_DIR" && chmod 700 "$STATE_DIR"

# -----------------------------------------------------------------------------
step "1/11 packages"
# -----------------------------------------------------------------------------
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q \
  nginx mysql-server \
  build-essential pkg-config default-libmysqlclient-dev \
  python3-dev python3-venv python3-pip \
  libmagic1 libjpeg-dev zlib1g-dev \
  certbot python3-certbot-nginx \
  fail2ban unattended-upgrades \
  git curl rsync
systemctl enable --now nginx mysql fail2ban

# -----------------------------------------------------------------------------
step "2/11 timezone, swap, automatic security updates"
# -----------------------------------------------------------------------------
timedatectl set-timezone Asia/Kolkata
if ! swapon --show --noheadings | grep -q '^/swapfile'; then
  [[ -f /swapfile ]] || fallocate -l 4G /swapfile
  chmod 600 /swapfile
  file /swapfile | grep -q 'swap file' || mkswap /swapfile
  swapon /swapfile
fi
grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
if [[ ! -f /etc/sysctl.d/99-jd-erp.conf ]]; then
  echo 'vm.swappiness=10' > /etc/sysctl.d/99-jd-erp.conf
  sysctl -q -p /etc/sysctl.d/99-jd-erp.conf
fi
dpkg-reconfigure -f noninteractive unattended-upgrades

# -----------------------------------------------------------------------------
step "3/11 MySQL database + user"
# -----------------------------------------------------------------------------
# root uses socket auth; no MySQL root password is set or needed.
# The password is written to $STATE_DIR/db.pass FIRST. If the run stops
# anywhere after this, the next run reuses that file, so DB and .env agree.
if [[ ! -s $STATE_DIR/db.pass ]]; then
  (umask 077; openssl rand -hex 24 > "$STATE_DIR/db.pass.tmp" && mv "$STATE_DIR/db.pass.tmp" "$STATE_DIR/db.pass")
fi
DB_PASS=$(cat "$STATE_DIR/db.pass")
mysql <<SQL
CREATE DATABASE IF NOT EXISTS \`$DB_NAME\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS '$DB_USER'@'localhost' IDENTIFIED BY '$DB_PASS';
ALTER USER '$DB_USER'@'localhost' IDENTIFIED BY '$DB_PASS';
GRANT ALL PRIVILEGES ON \`$DB_NAME\`.* TO '$DB_USER'@'localhost';
FLUSH PRIVILEGES;
SQL
mysql -u "$DB_USER" -p"$DB_PASS" -e 'SELECT 1' "$DB_NAME" >/dev/null && echo "DB login OK"

# -----------------------------------------------------------------------------
step "4/11 application directory, deploy key, first clone, venv"
# -----------------------------------------------------------------------------
# Ownership first, then everything below runs AS www-data.
mkdir -p "$APP_DIR" "$APP_DIR/logs" "$APP_DIR/media" "$APP_DIR/staticfiles" "$KEY_DIR"
chown "$APP_USER:$APP_USER" "$APP_DIR" "$APP_DIR/logs" "$APP_DIR/media" "$APP_DIR/staticfiles" "$KEY_DIR"
chmod 750 "$APP_DIR"; chmod 700 "$KEY_DIR"

if [[ ! -f $KEY_DIR/id_ed25519 ]]; then
  as_app ssh-keygen -q -t ed25519 -N '' -C "jd-erp-prod-deploy@$(hostname)" -f "$KEY_DIR/id_ed25519"
fi
ssh-keyscan -t ed25519 github.com 2>/dev/null > "$KEY_DIR/known_hosts"
chown "$APP_USER:$APP_USER" "$KEY_DIR"/*
GIT_SSH="ssh -i $KEY_DIR/id_ed25519 -o IdentitiesOnly=yes -o UserKnownHostsFile=$KEY_DIR/known_hosts"

# "cloned" = a commit is checked out; a .git left by an interrupted run is redone.
if ! as_app git -C "$APP_DIR" rev-parse --verify -q HEAD >/dev/null 2>&1; then
  rm -rf "$APP_DIR/.git"
  cat <<EOF

  >>> ACTION: add this READ-ONLY deploy key to YOUR repository
      ($GIT_REPO -> Settings -> Deploy keys, "Allow write access" OFF).
      The private key stays on this server, owned by www-data.

$(cat "$KEY_DIR/id_ed25519.pub")

EOF
  read -r -p "  Press Enter once the deploy key is added (Ctrl-C to stop; re-run resumes here) ..."
  # GitHub's test login always exits 1, so test the message, not the exit code.
  while :; do
    out=$(as_app $GIT_SSH -T git@github.com 2>&1 </dev/null || true)
    [[ $out == *"successfully authenticated"* ]] && break
    echo "  GitHub does not accept the key yet ($out)."
    echo "  Check it is added to $GIT_REPO (not another repo)."
    read -r -p "  Press Enter to try again ..."
  done
  # init + fetch into the existing (non-empty) directory
  as_app git -C "$APP_DIR" init -q -b "$GIT_BRANCH"
  as_app git -C "$APP_DIR" config core.sshCommand "$GIT_SSH"
  as_app git -C "$APP_DIR" remote add origin "$GIT_REPO"
  as_app git -C "$APP_DIR" fetch -q origin "$GIT_BRANCH"
  as_app git -C "$APP_DIR" checkout -q -f -B "$GIT_BRANCH" "origin/$GIT_BRANCH"
  as_app git -C "$APP_DIR" branch -q --set-upstream-to "origin/$GIT_BRANCH"
fi
echo "checked out $(as_app git -C "$APP_DIR" rev-parse --short HEAD) from $GIT_REPO"

if [[ ! -x $APP_DIR/venv/bin/python ]]; then
  as_app $PY -m venv "$APP_DIR/venv"
fi
as_app "$APP_DIR/venv/bin/pip" install -q --no-cache-dir --upgrade pip wheel
as_app "$APP_DIR/venv/bin/pip" install -q --no-cache-dir -r "$APP_DIR/requirements.txt"

# -----------------------------------------------------------------------------
step "5/11 .env"
# -----------------------------------------------------------------------------
# django-environ: NO inline comments after values.
# Everything outbound is OFF until cutover is approved:
#   EMAIL_BACKEND=console  -> mails are written to the service log, not sent
#   BULK_SMS_PASSWORD empty -> SMS sends fail closed ("not configured")
#   WHATSAPP_ENABLED=False, SMARTGATEWAY_ENABLED=False, RAZORPAY_ENABLED=False
#   LEAD_MAIL_IMAP_* empty  -> mailbox poller has nothing to connect to
if [[ ! -f $APP_DIR/.env ]]; then
  SERVER_IP=$(hostname -I | awk '{print $1}')
  (umask 077; cat > "$APP_DIR/.env" <<EOF
DEBUG=False
SECRET_KEY=$(openssl rand -base64 50 | tr -d '\n=/+')
ALLOWED_HOSTS=$SERVER_IP,127.0.0.1,localhost
DATABASE_URL=mysql://$DB_USER:$DB_PASS@127.0.0.1:3306/$DB_NAME
CORS_ALLOWED_ORIGINS=https://erp.dkul.in
CSRF_TRUSTED_ORIGINS=https://erp.dkul.in
FRONTEND_BASE_URL=https://erp.dkul.in
SMARTGATEWAY_PUBLIC_BASE_URL=https://api.dkul.in
MEDIA_ACCEL_PREFIX=/protected-media/
CACHE_URL=dbcache://jd_erp_cache
DRF_NUM_PROXIES=1
EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend
ZEPTOMAIL_SMTP_TOKEN=
BULK_SMS_PASSWORD=
WHATSAPP_ENABLED=False
SMARTGATEWAY_ENABLED=False
RAZORPAY_ENABLED=False
JDSD_TRUST_LIVE=False
JDIFT_MAIN_LIVE=False
LEAD_MAIL_IMAP_HOST=imap.gmail.com
LEAD_MAIL_IMAP_PORT=993
LEAD_MAIL_IMAP_USER=
LEAD_MAIL_IMAP_PASSWORD=
LEAD_MAIL_IMAP_FOLDER=INBOX
EOF
  )
  chown "$APP_USER:$APP_USER" "$APP_DIR/.env"
  echo ".env created (chmod 600, owner $APP_USER); outbound channels disabled"
else
  echo ".env exists – left unchanged"
fi
chmod 600 "$APP_DIR/.env"

# -----------------------------------------------------------------------------
step "6/11 systemd unit jd-erp.service"
# -----------------------------------------------------------------------------
install -m 644 -o root -g root "$HERE/jd-erp.service" /etc/systemd/system/jd-erp.service
systemctl daemon-reload
systemctl enable jd-erp.service
as_app bash -c "cd $APP_DIR && venv/bin/python manage.py migrate --noinput && venv/bin/python manage.py createcachetable && venv/bin/python manage.py collectstatic --noinput"
systemctl restart jd-erp.service
sleep 2; systemctl --no-pager --lines=3 status jd-erp.service || true

# -----------------------------------------------------------------------------
step "7/11 nginx site"
# -----------------------------------------------------------------------------
install -m 644 -o root -g root "$HERE/nginx-jd-erp.conf" /etc/nginx/sites-available/jd-erp
ln -sf /etc/nginx/sites-available/jd-erp /etc/nginx/sites-enabled/jd-erp
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx

# -----------------------------------------------------------------------------
step "8/11 www-data crontab (jobs appended, DISABLED)"
# -----------------------------------------------------------------------------
# Existing crontab lines are kept. Our block is added once, between markers,
# with every job commented out. Enable at cutover by removing the leading '#'.
MARK_BEGIN="# >>> jd-erp jobs (managed by client-vps-setup.sh) >>>"
if ! crontab -u "$APP_USER" -l 2>/dev/null | grep -qF "$MARK_BEGIN"; then
  { crontab -u "$APP_USER" -l 2>/dev/null || true; echo; cat "$HERE/crontab-www-data"; } \
    | crontab -u "$APP_USER" -
  echo "jd-erp cron block appended (disabled)"
else
  echo "jd-erp cron block already present – unchanged"
fi
crontab -u "$APP_USER" -l

# -----------------------------------------------------------------------------
step "9/11 routine deploy script"
# -----------------------------------------------------------------------------
install -m 755 -o root -g root "$HERE/deploy-jd-erp.sh" /usr/local/bin/deploy-jd-erp

# -----------------------------------------------------------------------------
step "10/11 nightly database dump (root only)"
# -----------------------------------------------------------------------------
mkdir -p /var/backups/jd-erp && chown root:root /var/backups/jd-erp && chmod 700 /var/backups/jd-erp
cat > /etc/cron.d/jd-erp-db-backup <<EOF
# nightly dump of $DB_NAME at 02:15, keep 14 days. Restore: see HANDOVER_OPERATIONS.md
15 2 * * * root umask 077; mysqldump --single-transaction --routines --triggers $DB_NAME | gzip > /var/backups/jd-erp/${DB_NAME}_\$(date +\\%Y\\%m\\%d).sql.gz && find /var/backups/jd-erp -name '*.sql.gz' -mtime +14 -delete
EOF
chmod 644 /etc/cron.d/jd-erp-db-backup

# -----------------------------------------------------------------------------
step "11/11 scoped sudo for $DEPLOY_USER (opt-in)"
# -----------------------------------------------------------------------------
if [[ $INSTALL_SUDOERS == yes ]]; then
  id "$DEPLOY_USER" >/dev/null
  sed "s/DEPLOY_USER/$DEPLOY_USER/g" "$HERE/sudoers-jd-erp" > /etc/sudoers.d/jd-erp
  chmod 440 /etc/sudoers.d/jd-erp
  visudo -cf /etc/sudoers.d/jd-erp
  echo "installed /etc/sudoers.d/jd-erp for $DEPLOY_USER"
else
  echo "SKIPPED (INSTALL_SUDOERS=$INSTALL_SUDOERS). Review sudoers-jd-erp; install later with:"
  echo "  sudo INSTALL_SUDOERS=yes DEPLOY_USER=$DEPLOY_USER GIT_REPO=$GIT_REPO bash $HERE/client-vps-setup.sh"
  echo "(all other steps are no-ops on re-run)"
fi

# -----------------------------------------------------------------------------
step "done"
# -----------------------------------------------------------------------------
cat <<EOF
Checks (expected):
  curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/api/     -> 401 or 404 (Django answered; 502 = gunicorn down)
  systemctl is-active jd-erp.service nginx mysql                      -> active x3
  sudo -u $APP_USER crontab -l                                        -> jd-erp lines present, all commented

Next (dummy data only, no DNS / TLS yet):
  sudo -u $APP_USER -H env HOME=/tmp $APP_DIR/venv/bin/python $APP_DIR/manage.py createsuperuser
  then test from the browser over http://<server-ip>/
EOF
