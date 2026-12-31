#!/bin/bash
# =============================================================================
# JD ERP – one-time setup for legacy-fetch. Run once as root, by the client:
#   bash legacy-fetch-setup.sh            (legacy-fetch.sh in the same folder)
# Safe to run again. Does not touch jd_erp_db, /var/www/jd-erp or the old server.
#
# 1. system user "legacyfetch": no login shell, no password, no extra groups
# 2. MySQL account "legacyfetch": socket login only, rights on dkul_legacy only
# 3. /var/www/jd-erp-legacy: export + uploads belong to legacyfetch, reports to
#    www-data (the import tool writes there)
# 4. /usr/local/sbin/legacy-fetch, owned by root
# 5. /etc/sudoers.d/legacy-fetch: mahir may run it as legacyfetch, never as root
# =============================================================================
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
RUN_USER=legacyfetch
OPERATOR=mahir
STAGE=/var/www/jd-erp-legacy
SRC="$(cd "$(dirname "$0")" && pwd)/legacy-fetch.sh"

[[ $EUID -eq 0 ]] || { echo "run as root"; exit 1; }
[[ -s $SRC ]] || { echo "legacy-fetch.sh must be in the same folder"; exit 1; }
bash -n "$SRC"
if pgrep -af legacy-fetch | grep -v legacy-fetch-setup >/dev/null; then
  echo "legacy-fetch is running - wait until it has finished"; exit 1
fi

echo "== 1/5 system user"
id "$RUN_USER" >/dev/null 2>&1 \
  || useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$RUN_USER"
id "$RUN_USER"

echo "== 2/5 MySQL account (dkul_legacy only)"
# auth_socket: only the Linux user legacyfetch can log in; there is no password.
mysql <<'SQL'
CREATE USER IF NOT EXISTS 'legacyfetch'@'localhost' IDENTIFIED WITH auth_socket;
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'legacyfetch'@'localhost';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, DROP, ALTER, INDEX, REFERENCES,
      LOCK TABLES, CREATE VIEW, SHOW VIEW
  ON `dkul\_legacy`.* TO 'legacyfetch'@'localhost';
SQL
mysql -e "SHOW GRANTS FOR 'legacyfetch'@'localhost'"
# student_enroll belongs to the old ERP's enrolment form; the import never calls it.
# The first copy was loaded by root, so it sits here with definer root@localhost.
# Removed from this copy only; the old server and the backup file keep it, and
# legacy-fetch no longer loads procedures.
mysql -e 'DROP PROCEDURE IF EXISTS `dkul_legacy`.`student_enroll`'

echo "== 3/5 folders"
# the folder itself stays root-owned; others may pass through but not list it
install -d -o root -g www-data -m 751 "$STAGE"
install -d -o "$RUN_USER" -g www-data -m 2750 "$STAGE/export" "$STAGE/uploads"
install -d -o www-data -g www-data -m 750 "$STAGE/reports"
# -h: never follow symlinks. Group stays www-data so the import tool can read.
chown -Rh "$RUN_USER":www-data "$STAGE/export" "$STAGE/uploads"
chown -Rh www-data:www-data "$STAGE/reports"
# setgid on folders: new files get the group www-data by themselves
find "$STAGE/export" "$STAGE/uploads" -type d -exec chmod 2750 {} +
find "$STAGE/export" "$STAGE/uploads" -type f -exec chmod 640 {} +
ls -la "$STAGE"

echo "== 4/5 script"
install -o root -g root -m 755 "$SRC" /usr/local/sbin/legacy-fetch

echo "== 5/5 sudoers"
T=$(mktemp)
cat > "$T" <<SUDO
# legacy-fetch runs as $RUN_USER, not as root. Only these four forms are allowed.
$OPERATOR ALL=($RUN_USER) NOPASSWD: /usr/local/sbin/legacy-fetch "", /usr/local/sbin/legacy-fetch query, /usr/local/sbin/legacy-fetch compare, /usr/local/sbin/legacy-fetch db-file
SUDO
visudo -cf "$T"
install -o root -g root -m 440 "$T" /etc/sudoers.d/legacy-fetch
rm -f "$T"

echo
echo "== checks"
FAIL=0
as_run() { (cd / && sudo -u "$RUN_USER" "$@"); }
my() { as_run mysql --no-defaults --user="$RUN_USER" --protocol=socket "$@"; }
if my -e 'SELECT 1' >/dev/null; then echo "ok    MySQL login as $RUN_USER"; else echo "FAIL  MySQL login"; FAIL=1; fi
if my -e 'USE jd_erp_db' 2>/dev/null; then echo "FAIL  $RUN_USER can open jd_erp_db"; FAIL=1; else echo "ok    no access to jd_erp_db"; fi
if as_run test -r /var/www/jd-erp/.env; then echo "FAIL  $RUN_USER can read the ERP .env"; FAIL=1; else echo "ok    cannot read the ERP .env"; fi
if mysql -N -e "SHOW GRANTS FOR 'jd_erp'@'localhost'" | grep -q 'SELECT ON .dkul.*legacy'; then
  echo "ok    app user jd_erp still has SELECT on dkul_legacy"
else echo "FAIL  app user jd_erp has no SELECT on dkul_legacy"; FAIL=1; fi
N=$(mysql -N -e "SELECT (SELECT COUNT(*) FROM information_schema.triggers WHERE trigger_schema='dkul_legacy')
                      + (SELECT COUNT(*) FROM information_schema.routines WHERE routine_schema='dkul_legacy')")
if [[ $N == 0 ]]; then echo "ok    no triggers or routines in the old database"
else echo "FAIL  $N triggers/routines in dkul_legacy: tell Mahir before running legacy-fetch"; FAIL=1; fi
[[ $FAIL == 0 ]] && echo "SETUP OK" || { echo "SETUP NEEDS A LOOK"; exit 1; }
