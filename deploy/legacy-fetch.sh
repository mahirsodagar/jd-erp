#!/bin/bash
# =============================================================================
# JD ERP – legacy fetch (runs on the NEW VPS 200.97.178.229, as root)
#
# READ-ONLY towards the legacy cPanel host (host.invalesco.com = 69.16.249.134):
# nothing is written, uploaded, installed or changed there. It only
#   * logs in to cPanel and downloads the database backup
#     (the same file as cPanel > Files > Backup > "Download a MySQL Database Backup")
#   * downloads the uploads folder over encrypted FTP (FTPS)
# with the existing cPanel login of jediiians007. No SSH, no keys, no settings.
#
# Everything is saved on THIS VPS only:
#   /var/www/jd-erp-legacy/export/   database backup, row counts, logs
#   /var/www/jd-erp-legacy/uploads/  copy of the uploads (~41 GB)
#   database dkul_legacy             loaded from the backup, SELECT-only for jd_erp
#   /var/www/jd-erp/.env             one line LEGACY_DATABASE_URL (import tool)
# jd_erp_db (the ERP database) is NOT touched.
#
# Usage (inside tmux, so a dropped call does not stop the copy):
#   tmux new -s legacy
#   bash /home/mahir/deploy/legacy-fetch.sh            # full run, safe to re-run
#   bash /home/mahir/deploy/legacy-fetch.sh compare    # paste phpMyAdmin counts
#   DB_FILE_PROVIDED=yes bash ...legacy-fetch.sh       # database file came via the browser
# =============================================================================
set -euo pipefail

HOST="${HOST:-host.invalesco.com}"          # name on the legacy host's certificate
CP_USER="${CP_USER:-jediiians007}"
LEGACY_SQL_DB="${LEGACY_SQL_DB:-jediiians007_dkul_erp}"
UPLOADS_PATH="public_html/dkul_erp/admin/uploads"   # relative to the FTP login folder
STAGE=/var/www/jd-erp-legacy
EXP=$STAGE/export
LEGACY_DB=dkul_legacy
APP_DB_USER=jd_erp
ENV_FILE=/var/www/jd-erp/.env
DEPLOY_USER=mahir

if [[ $EUID -ne 0 ]]; then echo "run as root"; exit 1; fi
step() { echo; echo "==================== $* ===================="; }
mkdir -p "$EXP" "$STAGE/uploads"

# -----------------------------------------------------------------------------
# compare mode: paste the phpMyAdmin result, compare with the copy on the VPS
# -----------------------------------------------------------------------------
if [[ ${1:-} == compare ]]; then
  [[ -s $EXP/vps_counts.tsv ]] || { echo "run the full script first"; exit 1; }
  echo "Paste the phpMyAdmin result (Copy to clipboard), then press Enter and Ctrl-D:"
  awk '$NF ~ /^[0-9]+$/ && NF >= 2 {print $1"\t"$NF}' > "$EXP/legacy_counts.tsv"
  echo "legacy tables pasted: $(wc -l < "$EXP/legacy_counts.tsv")   tables on VPS: $(wc -l < "$EXP/vps_counts.tsv")"
  BAD=0
  while IFS=$'\t' read -r t n; do
    m=$(awk -F'\t' -v t="$t" '$1==t {print $2}' "$EXP/vps_counts.tsv")
    if [[ $m != "$n" ]]; then echo "DIFF  $t  legacy-now=$n  copy=${m:-MISSING}"; BAD=$((BAD+1)); fi
  done < "$EXP/legacy_counts.tsv"
  echo "differences: $BAD"
  echo "(0 expected. A small difference on busy tables such as leads or attendance only means"
  echo " staff saved new records between the backup and the count – it is refreshed at cutover.)"
  exit 0
fi

# -----------------------------------------------------------------------------
step "0/6 checks"
# -----------------------------------------------------------------------------
for c in curl wget python3 mysql; do command -v $c >/dev/null || { echo "missing $c"; exit 1; }; done
echo "free disk: $(df -h / | awk 'NR==2{print $4}') (about 45 GB needed)"
getent hosts "$HOST" >/dev/null || { echo "cannot resolve $HOST"; exit 1; }

TMPH=$(mktemp -d /root/.legacy-fetch.XXXXXX)          # netrc + cookies, deleted on exit
chmod 700 "$TMPH"
cleanup() {
  if [[ -n ${TOKEN:-} ]]; then curl -s -o /dev/null -b "$TMPH/cookies" "https://$HOST:2083$TOKEN/logout/" || true; fi
  rm -rf "$TMPH"; unset P
}
trap cleanup EXIT

read -rsp "cPanel password for $CP_USER (typed once, not stored): " P; echo
printf 'machine %s login %s password %s\n' "$HOST" "$CP_USER" "$P" > "$TMPH/.netrc"
chmod 600 "$TMPH/.netrc"

# One FTP login test first. The script STOPS on any login failure (no retries),
# so the legacy host's brute-force protection is never triggered.
if ! curl -s --ssl-reqd --netrc-file "$TMPH/.netrc" --list-only \
     "ftp://$HOST/$UPLOADS_PATH/" -o /dev/null; then
  echo "FTP login or folder check FAILED – stopping. Check the password; do not retry blindly."
  exit 1
fi
echo "FTP login OK (encrypted)"
echo "folders under public_html/dkul_erp (tell Mahir if one besides 'admin' holds uploads):"
curl -s --ssl-reqd --netrc-file "$TMPH/.netrc" --list-only "ftp://$HOST/public_html/dkul_erp/" | sed 's/^/   /' | head -40

# -----------------------------------------------------------------------------
step "1/6 database backup (cPanel 'Download a MySQL Database Backup')"
# -----------------------------------------------------------------------------
if [[ ${DB_FILE_PROVIDED:-no} == yes ]]; then
  # Fallback: the file was downloaded in the browser and copied to the VPS as
  # $EXP/legacy_dkul_erp.sql.gz (see the command sheet).
  [[ -s $EXP/legacy_dkul_erp.sql.gz ]] || { echo "put the browser download at $EXP/legacy_dkul_erp.sql.gz first"; exit 1; }
  gzip -t "$EXP/legacy_dkul_erp.sql.gz"
  [[ -s $EXP/backup_taken_at.txt ]] || date -r "$EXP/legacy_dkul_erp.sql.gz" '+%F %T' > "$EXP/backup_taken_at.txt"
  echo "using the browser-downloaded backup"
else
LOGIN=$(printf '%s' "$P" | curl -s -c "$TMPH/cookies" \
  --data-urlencode "user=$CP_USER" --data-urlencode "pass@-" \
  "https://$HOST:2083/login/?login_only=1")
TOKEN=$(printf '%s' "$LOGIN" | python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("security_token",""))
except Exception: print("")')
if [[ -z $TOKEN ]]; then
  echo "cPanel login FAILED – stopping (FTP worked, so this is unusual: 2-factor login?)."
  echo "Fallback: download it in the browser – see the command sheet, 'Fallback for the database'."
  exit 1
fi
if ! curl -s -f -b "$TMPH/cookies" -o "$EXP/legacy_dkul_erp.sql.gz.part" \
     "https://$HOST:2083$TOKEN/getsqlbackup/$LEGACY_SQL_DB.sql.gz"; then
  echo "database download FAILED – use the browser fallback in the command sheet."
  exit 1
fi
curl -s -o /dev/null -b "$TMPH/cookies" "https://$HOST:2083$TOKEN/logout/" || true
TOKEN=""
gzip -t "$EXP/legacy_dkul_erp.sql.gz.part" || { echo "backup file is not a valid archive"; exit 1; }
mv "$EXP/legacy_dkul_erp.sql.gz.part" "$EXP/legacy_dkul_erp.sql.gz"
date '+%F %T' > "$EXP/backup_taken_at.txt"
if zcat "$EXP/legacy_dkul_erp.sql.gz" | tail -n 5 | grep -q 'Dump completed'; then
  echo "backup OK and complete ($(du -h "$EXP/legacy_dkul_erp.sql.gz" | cut -f1))"
else
  echo "WARNING: backup has no 'Dump completed' line – tell Mahir before continuing"
fi
fi

# -----------------------------------------------------------------------------
step "2/6 load backup into $LEGACY_DB (on this VPS)"
# -----------------------------------------------------------------------------
mysql -e "DROP DATABASE IF EXISTS \`$LEGACY_DB\`;
          CREATE DATABASE \`$LEGACY_DB\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
# MariaDB -> MySQL 8: drop the MariaDB 'sandbox' header line and view/trigger
# DEFINERs naming the cPanel user (which does not exist here).
zcat "$EXP/legacy_dkul_erp.sql.gz" \
  | sed -e '/enable the sandbox mode/d' -e 's/DEFINER=`[^`]*`@`[^`]*`//g' \
  | mysql "$LEGACY_DB"
mysql -e "GRANT SELECT ON \`$LEGACY_DB\`.* TO '$APP_DB_USER'@'localhost';"
if ! grep -q '^LEGACY_DATABASE_URL=' "$ENV_FILE"; then
  echo "LEGACY_DATABASE_URL=mysql://$APP_DB_USER:$(cat /root/jd-erp/db.pass)@127.0.0.1:3306/$LEGACY_DB" >> "$ENV_FILE"
  echo "added LEGACY_DATABASE_URL to $ENV_FILE (used by the import tool only)"
fi

# -----------------------------------------------------------------------------
step "3/6 row counts of the copy + query for phpMyAdmin"
# -----------------------------------------------------------------------------
mysql -N -B "$LEGACY_DB" -e "SELECT table_name FROM information_schema.tables
  WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE' ORDER BY table_name" \
| while read -r t; do
    printf '%s\t%s\n' "$t" "$(mysql -N -B "$LEGACY_DB" -e "SELECT COUNT(*) FROM \`$t\`" </dev/null)"
  done > "$EXP/vps_counts.tsv"
echo "tables loaded: $(wc -l < "$EXP/vps_counts.tsv")"
# The query only names tables; it holds no personal data. A copy goes to Mahir's
# home folder so he can send it to you in the chat.
awk -F'\t' 'BEGIN{ORS=""} {if (NR>1) print "\nUNION ALL "; print "SELECT '\''" $1 "'\'' AS t, COUNT(*) AS n FROM `" $1 "`"} END{print ";\n"}' \
  "$EXP/vps_counts.tsv" > "$EXP/phpmyadmin_counts.sql"
install -o "$DEPLOY_USER" -g "$DEPLOY_USER" -m 644 "$EXP/phpmyadmin_counts.sql" "/home/$DEPLOY_USER/phpmyadmin_counts.sql"
echo "query for phpMyAdmin written (Mahir sends it to you now). While the files copy:"
echo "  run it in phpMyAdmin, then in a second tmux window (Ctrl-b c):"
echo "  bash /home/mahir/deploy/legacy-fetch.sh compare"

# -----------------------------------------------------------------------------
step "4/6 copy uploads over FTPS (long – about 41 GB the first time)"
# -----------------------------------------------------------------------------
# -N: only files that are new or changed since the last run are downloaded.
# .listing files (the server's own directory listings) are kept to check sizes.
HOME=$TMPH wget -r -N -l inf -nH --cut-dirs=4 --no-remove-listing \
  --secure-protocol=auto --tries=5 --waitretry=15 -nv \
  -P "$STAGE/uploads" -a "$EXP/wget.log" \
  "ftps://$HOST/$UPLOADS_PATH/" &
WPID=$!
while kill -0 $WPID 2>/dev/null; do
  sleep 60
  echo "  $(date +%H:%M)  copied so far: $(du -sh "$STAGE/uploads" | cut -f1)"
done
wait $WPID || { echo "wget stopped with errors – see $EXP/wget.log, then re-run (it resumes)"; exit 1; }

# -----------------------------------------------------------------------------
step "5/6 verify every file against the legacy server's own listing"
# -----------------------------------------------------------------------------
python3 - "$STAGE/uploads" > "$EXP/uploads_check.txt" <<'PY'
import os, sys
root = sys.argv[1]; n = b = missing = wrong = 0
for d, _, files in os.walk(root):
    if '.listing' not in files: continue
    for line in open(os.path.join(d, '.listing'), errors='replace'):
        p = line.rstrip('\r\n').split(None, 8)
        if len(p) < 9 or not p[0].startswith('-'): continue
        size, name = int(p[4]), p[8]
        n += 1; b += size
        f = os.path.join(d, name)
        if not os.path.exists(f): missing += 1; print('MISSING', f)
        elif os.path.getsize(f) != size: wrong += 1; print('SIZE', f, size, os.path.getsize(f))
print(f'legacy files: {n}  bytes: {b}  missing: {missing}  size-different: {wrong}')
PY
tail -1 "$EXP/uploads_check.txt"
chown -R root:www-data "$STAGE"
chmod -R u=rwX,g=rX,o= "$STAGE"
# the import tool (www-data) writes its reports here
if [[ -d $STAGE/reports ]]; then chown -R www-data:www-data "$STAGE/reports"; fi

# -----------------------------------------------------------------------------
step "6/6 summary"
# -----------------------------------------------------------------------------
echo "backup taken : $(cat "$EXP/backup_taken_at.txt")"
echo "tables       : $(wc -l < "$EXP/vps_counts.tsv")"
echo "uploads      : $(tail -1 "$EXP/uploads_check.txt")"
echo "staging      : $(du -sh "$STAGE" | cut -f1) in $STAGE   free disk: $(df -h / | awk 'NR==2{print $4}')"
echo "DONE. Nothing was written on the legacy host."
grep -q 'missing: 0  size-different: 0' "$EXP/uploads_check.txt" \
  || { echo "Some files differ – re-run the script (only those are fetched again)"; exit 2; }
