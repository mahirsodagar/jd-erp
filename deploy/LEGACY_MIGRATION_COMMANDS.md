# JD ERP – Legacy data migration: steps for the call

For: JD Institute IT (the person with root on the new VPS and the cPanel login of the legacy ERP). Version 6, 2026-12-15.
You run the steps on a screen-share with Mahir, as in the setup session. Script: `legacy-fetch.sh`. Since 2026-12-31 it does **not** run as root: install it once with `legacy-fetch-setup.sh`, then run `sudo -u legacyfetch /usr/local/sbin/legacy-fetch`. It uses the system user `legacyfetch` and a MySQL account of the same name that is limited to `dkul_legacy`.

## 1. The rule: the legacy system is only read, never changed

A **copy** of the legacy PHP ERP's data (cPanel account `jediiians007`, server `host.invalesco.com` / 69.16.249.134) is taken to the new VPS (200.97.178.229).

On the legacy server:
- Nothing is written, uploaded, installed, deleted or configured.
- No SSH is enabled, no key is added, no setting is changed.
- Staff can keep using the legacy ERP during the copy.

The new VPS fetches everything itself, using only your existing cPanel login:

| What | How | Legacy side |
|---|---|---|
| Database | The same backup file you get from cPanel → *Files* → *Backup* → *Download a MySQL Database Backup* | read only |
| Uploads (41 GB) | Encrypted FTP (FTPS, TLS 1.3), download only | read only |
| Row counts for the check | One SELECT query you run in phpMyAdmin | read only |

The password is typed by you on the VPS, is not shown, and is deleted from the VPS when the script ends. If a login fails, the script **stops** instead of retrying, so the host's brute-force protection is never triggered.

## 2. Who does what, and when

| When | Who | What |
|---|---|---|
| Today | Mahir | Sends you this sheet; places `legacy-fetch.sh` on the VPS |
| Before Session 1 | You | The checks in section 3 (viewing only, nothing to change). Book a 3-hour evening slot |
| Session 1, first 30 min | You + Mahir | Section 4: start the copy. The database arrives in minutes, then you run the phpMyAdmin check |
| Session 1, next 1–2 h | nobody | The files copy on their own inside `tmux`. You can leave the call and come back |
| Session 1, end (10 min) | You + Mahir | Read the summary on screen. Done |
| Later (date sent by Mahir) | You + Mahir | Session 2 – rehearsal import (section 7) |
| After two clean rehearsals | You + Mahir | Session 3 – cutover (section 8) |

## 3. Before Session 1 – checks only (do not change anything)

Log in to the legacy cPanel as `jediiians007` (Jupiter theme; menu names may differ slightly).

1. **FTP login exists**
   *cPanel → Files → FTP Accounts* → scroll down to **Special FTP Accounts**. You should see `jediiians007`. This is the main account; its password is the cPanel password.
   Only look. Do not click *Configure FTP Client*, *Change Password* or *Delete*, and do not create a new FTP account.
2. **Two-factor login status**
   *cPanel → Security → Two-Factor Authentication*. Note whether it is enabled; do not change it. If it is enabled, the database comes through the browser instead (section 6).
3. **phpMyAdmin opens**
   *cPanel → Databases → phpMyAdmin*. A new tab opens; `jediiians007_dkul_erp` is listed in the left panel. Close the tab.
4. **The cPanel password** for `jediiians007` is at hand.
5. **Root console on the VPS**, the same way you logged in for the setup session.

## 4. Session 1 – on the VPS, as root

### 4.1 Start tmux, so that a dropped call does not stop the copy
```
tmux new -s legacy
```
If the call drops, log in again and run `tmux attach -t legacy`.

### 4.2 Start the copy
```
sudo -u legacyfetch /usr/local/sbin/legacy-fetch
```
It asks once: **cPanel password for jediiians007**. Nothing appears on screen while you type; press Enter.

| Step | What you see | OK when |
|---|---|---|
| 0 | `FTP login OK (encrypted)` and a list of folders under `dkul_erp` | Mahir confirms the folder list |
| 1 | Database backup downloaded | `backup OK and complete` |
| 2 | Backup loaded into the separate database `dkul_legacy` on the VPS | no errors |
| 3 | Row counts of the copy; query for phpMyAdmin prepared | `tables loaded: ~110` → **now do 4.3** |
| 4 | Uploads copying; one progress line per minute | runs 1–2 h |
| 5 | Every file checked against the legacy server's own listing | `missing: 0  size-different: 0` |
| 6 | Summary | `DONE. Nothing was written on the legacy host.` |

### 4.3 While the files copy: compare row counts in phpMyAdmin (about 5 min)

1. Mahir sends you the query printed by `sudo -u legacyfetch /usr/local/sbin/legacy-fetch query`. It only names tables and contains no personal data.
2. *cPanel → Databases → phpMyAdmin* → in the left panel click **jediiians007_dkul_erp**.
3. Top menu → **SQL** tab → paste the query into the box → **Go** (bottom right).
4. Above the result table, tick **Show all**, so that all ~110 rows are shown and not just 25.
5. Below the result table, under **Query results operations**, click **Copy to clipboard**.
6. On the VPS, open a second tmux window with **Ctrl-b**, then **c**. Run:
   ```
   sudo -u legacyfetch /usr/local/sbin/legacy-fetch compare
   ```
   Paste, press **Enter**, then **Ctrl-d**.
7. Expected: `differences: 0`. A few differences on busy tables (leads, attendance) are normal. They only mean staff saved new records after the backup; the copy is refreshed at cutover.
8. Go back to the copy window with **Ctrl-b**, then **0**.

In phpMyAdmin, use only the **SQL** tab with Mahir's query. Do not use *Empty*, *Drop*, *Operations*, *Import*, or edit any row.

### 4.4 If the call ends before the copy finishes
Nothing to do. Next time, run `tmux attach -t legacy` to see the result. If the script stopped, run the same command from 4.2 again. Files already copied are skipped.

### What Session 1 changes – on the VPS only
- `/var/www/jd-erp-legacy/` holds the files and the backup. `export` and `uploads` belong to `legacyfetch`, `reports` to `www-data`; nginx does not serve this folder.
- A database `dkul_legacy` holds the copy of the data. The app user only gets SELECT on it.
- `/var/www/jd-erp/.env` needs the line `LEGACY_DATABASE_URL=...`. The first version of the script added it; the current one never touches `.env`.
- The ERP database `jd_erp_db` and the running ERP are not touched.

## 5. Table structure for the mapping work (no data)

You decided on 2026-12-10 that no copy of the database leaves the VPS. To write the import mapping, Mahir therefore needs the **table structure only**: table names, column names and column types, with no rows and no personal data.

Run this in the second tmux window, any time after step 3 of the copy has finished (it takes a few seconds):
```
mysqldump --no-data --skip-triggers --skip-comments dkul_legacy > /root/legacy_schema.sql
grep -c '^CREATE TABLE' /root/legacy_schema.sql   # about 110
grep -c '^INSERT' /root/legacy_schema.sql         # must be 0
install -o mahir -g mahir -m 600 /root/legacy_schema.sql /home/mahir/legacy_schema.sql
```
It only reads the copy on the VPS; the legacy server is not contacted. Because the data itself stays on the VPS, we need you on a screen-share for each test run of the import.

## 6. Fallback for the database (only if step 1 fails, e.g. two-factor login)

1. *cPanel → Files → Backup* → section **Download a MySQL Database Backup** → click **jediiians007_dkul_erp**. Your browser downloads `jediiians007_dkul_erp.sql.gz`.
   Do **not** click *Download a Full Account Backup*: that creates a file on the legacy server. Do not use any *Restore* section either.
2. Copy the file to the VPS from your computer. Use WinSCP or FileZilla (protocol **SFTP**, host `200.97.178.229`, your root login), or from a terminal:
   ```
   scp jediiians007_dkul_erp.sql.gz root@200.97.178.229:/var/www/jd-erp-legacy/export/legacy_dkul_erp.sql.gz
   ```
3. Delete the file from your computer's Downloads folder.
4. On the VPS:
   ```
   chown legacyfetch:www-data /var/www/jd-erp-legacy/export/legacy_dkul_erp.sql.gz
   sudo -u legacyfetch /usr/local/sbin/legacy-fetch db-file
   ```

## 6b. Masters and staff from the old Django server (can be done now)

Carried from the old Django server (187.127.142.10): institutes, campuses, programs, program years, semesters, departments, designations, roles with their permissions, and the 131 employees **with their logins** (same username and password). The files are already on the VPS in `/home/mahir/deploy/hostinger-masters/`. Records are matched by code, name or username, so running this twice only updates what is already there.

As with every real-data load, start from an empty database. The test data is removed.
```
systemctl stop jd-erp.service
mysql -e "DROP DATABASE jd_erp_db; CREATE DATABASE jd_erp_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
rm -rf /var/www/jd-erp/media/* && chown www-data:www-data /var/www/jd-erp/media

cd /var/www/jd-erp
A="sudo -u www-data -H env HOME=/tmp venv/bin/python manage.py"
H=/home/mahir/deploy/hostinger-masters
$A migrate --noinput && $A createcachetable
$A seed_states && $A seed_indian_cities
install -o www-data -g www-data -m 600 $H/hm.json /tmp/hm.json
tar xzf $H/hm-media.tgz -C media && chown -R www-data:www-data media
# trial run first: prints counts, then undoes everything
sudo -u www-data -H env HOME=/tmp HM_MODE=import HM_FILE=/tmp/hm.json HM_DRY=1 venv/bin/python manage.py shell < $H/hostinger_masters.py
# real run: must end with "Saved."
sudo -u www-data -H env HOME=/tmp HM_MODE=import HM_FILE=/tmp/hm.json venv/bin/python manage.py shell < $H/hostinger_masters.py
rm /tmp/hm.json
$A migrate_permissions
$A seed_website_maps && $A seed_lead_mail_rules  # leads mailbox: campus/course maps + routing rules
systemctl start jd-erp.service
```
The expected counts are 8 campuses, 60 programs, 53 program years, 21 departments, 38 designations and 131 employees. A few "created city" lines are normal: those are towns that staff addresses use but the seeded list does not include.

## 7. Session 2 – rehearsal import

Everything happens on the VPS. Every rehearsal starts from an empty ERP database: the test data there today is removed and **never** kept.
```
sudo -u legacyfetch /usr/local/sbin/legacy-fetch   # refresh the copy (minutes – only changes)

deploy-jd-erp                                    # latest code

systemctl stop jd-erp.service                    # empty the ERP database + uploads (VPS only)
mysql -e "DROP DATABASE jd_erp_db; CREATE DATABASE jd_erp_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
rm -rf /var/www/jd-erp/media/* && chown www-data:www-data /var/www/jd-erp/media

cd /var/www/jd-erp
A="sudo -u www-data -H env HOME=/tmp venv/bin/python manage.py"
$A migrate --noinput && $A createcachetable
$A seed_states && $A seed_indian_cities          # State + City lists (needs outbound HTTPS to GitHub)
# masters + staff from the old Django server – see section 6b
H=/home/mahir/deploy/hostinger-masters
install -o www-data -g www-data -m 600 $H/hm.json /tmp/hm.json
tar xzf $H/hm-media.tgz -C media && chown -R www-data:www-data media
sudo -u www-data -H env HOME=/tmp HM_MODE=import HM_FILE=/tmp/hm.json venv/bin/python manage.py shell < $H/hostinger_masters.py
rm /tmp/hm.json
$A migrate_permissions                           # add-only: new permission keys
$A seed_website_maps && $A seed_lead_mail_rules  # leads mailbox: campus/course maps + routing rules
R=/var/www/jd-erp-legacy/reports                 # lists with student names: stay on the VPS
install -d -o www-data -g www-data -m 750 $R
$A legacy_import all --dry-run --report-dir $R   # trial: does everything, then undoes it
$A legacy_import all --report-dir $R             # real import: all or nothing, then the files
$A legacy_reconcile --report-dir $R              # must end with "everything imported agrees"
systemctl start jd-erp.service
```
Look at the trial's counts and its CSV before starting the real import. If the real import stops with an error, nothing of it is saved; send Mahir the last lines. If only the file copy stops, repeat it with `$A legacy_import files --report-dir $R`.

Stage 1 (now): campuses, programs, batches, subjects, staff, students, logins, fees, photos and student documents. Timetable, attendance, marks, assignments, courseware, leads, leaves and reports follow in the next stages.

Your module owners then check their data in https://erp.dkul.in. Rehearsals repeat until two run clean with no manual fixes.

## 7b. Bringing in later changes (staff keep working in the old ERP)

The old ERP stays in use during the test weeks. The database of the new ERP is **not** emptied again. A repeated import adds new rows and updates only the fields that changed in the old ERP; settings, roles and other work done in the new ERP stay. If the same field changed in both, the old ERP wins.

**While testing, the installment reminder must be off on the new VPS.** It would send SMS and e-mail to real students and parents. `crontab -u www-data -l | grep notify_installments_due` must show the line starting with `#`. Turn it on again on the final day (section 8).

**Once, after deploying this version and before the next `legacy-fetch.sh`** – remembers what the old ERP looked like at the first import:
```bash
systemctl stop jd-erp.service
$A legacy_import all --report-dir $R             # "first fingerprint" counts, "Changed since the last import: 0"
systemctl start jd-erp.service
```
Every later refresh (as often as you like, and on the final day after staff stop entering data in the old ERP):
```bash
sudo -u legacyfetch /usr/local/sbin/legacy-fetch   # fresh copy; only new or changed files are downloaded
systemctl stop jd-erp.service
$A legacy_import all --dry-run --report-dir $R   # trial
$A legacy_import all --report-dir $R
$A legacy_reconcile --report-dir $R
systemctl start jd-erp.service
```
Records deleted in the old ERP are only listed ("Deleted in the old ERP; still here"). After checking the list, repeat the import with `--remove-deleted` to remove them here too. One that other records depend on is never removed. Until then `legacy_reconcile` can show a difference for them.

## 7c. Is everything here? What is not, and why?

Run after `legacy_reconcile`, on the same old copy. It repeats the import as a trial and undoes it, compares every imported record field by field, and accounts for each old row and table.

```bash
cd /var/www/jd-erp
A="sudo -u www-data -H env HOME=/tmp venv/bin/python manage.py"
systemctl stop jd-erp.service
$A legacy_left_out                               # should end with "every old row is imported, or listed with the reason"
systemctl start jd-erp.service
systemctl is-active jd-erp.service
```

- What it prints holds no names and may be pasted into a chat.
- The lists with names are written to `/var/www/jd-erp-legacy/reports/left_out` and shown under Admin → Legacy Archive → "Not brought over by the import". They stay on the VPS.

## 7d. Test week: saved state before, restored after

Test records must not reach the live data. A test receipt is the worst case: it takes the next number, the old ERP issues the same number to a real student, and the import then has to rename the real one. So the state before the tests is saved and put back afterwards. Settings made during the test week are lost: note them, or make them before saving.

Both blocks stop at the first error. If one does not end with its `... OK` line, send Mahir the output before doing anything else.

Before the first test:
```bash
( set -euo pipefail
F=/root/jd-erp-states/before-tests.sql.gz
[ ! -e $F ] || { echo "Already saved: $F. Nothing done."; exit 1; }
install -d -m 700 /root/jd-erp-states
umask 077
systemctl stop jd-erp.service
trap 'systemctl start jd-erp.service' EXIT
mysqldump --single-transaction --routines --triggers jd_erp_db | gzip > $F.part
zcat $F.part | tail -1 | grep "Dump completed"
mv $F.part $F
ls -lh $F
echo "SAVE OK" )
```
After the last test (removes everything entered in the new ERP since):
```bash
( set -euo pipefail
F=/root/jd-erp-states/before-tests.sql.gz
zcat $F | tail -1 | grep "Dump completed"
umask 077
systemctl stop jd-erp.service
mysqldump --single-transaction --routines --triggers jd_erp_db | gzip > /root/jd-erp-states/after-tests_$(date +%Y%m%d-%H%M%S).sql.gz
mysql -e "DROP DATABASE jd_erp_db; CREATE DATABASE jd_erp_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
zcat $F | mysql jd_erp_db
cd /var/www/jd-erp
sudo -u www-data -H env HOME=/tmp venv/bin/python manage.py migrate --noinput
systemctl start jd-erp.service
echo "RESTORE OK" )
```
Then section 7b (fresh copy and import) and 7c.

## 8. Session 3 – final day

| Step | Who | Action | Rollback |
|---|---|---|---|
| T-1 d | you | Tell staff the legacy ERP stops being used at T0. This is an instruction to staff only; the server is not changed | – |
| T0 | you | Staff stop entering data in the legacy ERP | – |
| T0 | both | Section 7b commands (the database is not emptied). The refresh picks up everything up to T0 | Staff keep using the legacy ERP, which is unchanged |
| T0+2 h | both | phpMyAdmin check (4.3) gives `differences: 0`; module owners confirm `legacy_reconcile` | same |
| T0+2.5 h | both | Live settings in `.env` (mail, SMS, WhatsApp, payment gateways). Remove `SECURE_COOKIES=False` and the IP entry. Turn on the crontab jobs. Re-register the payment and website-lead webhooks. `systemctl restart jd-erp.service` | same |
| T0+3 h | both | Smoke checks (MIGRATION_AND_ROLLBACK_PLAN.md §6) | same |
| T0+4 h | you | Go / no-go. Staff switch to https://erp.dkul.in | Up to 7 days: staff go back to the legacy ERP. Anything entered in the new ERP is lost |
| T+14 d | you | Sign-off. `dkul_legacy` is **never deleted**: imported data is removed from it, archived data stays (Admin → Legacy Archive). From then on do not run `legacy-fetch.sh` again, it would reload the full copy. On the VPS only: keep or delete `/var/www/jd-erp-legacy`, as you decide | – |

The legacy server is not changed by this migration, before, during or after. What happens to it after sign-off is your decision alone.

## 9. If something fails

| Message | Meaning | Action |
|---|---|---|
| `FTP login or folder check FAILED` | Wrong password, or the uploads folder is elsewhere | Check the password **once** and re-run. Do not keep retrying, or the host may block the VPS IP |
| `cPanel login FAILED` | Two-factor login, or cPanel refused the login | Use section 6 |
| `WARNING: backup has no 'Dump completed' line` | The backup may be cut short | Stop and tell Mahir |
| SQL error at step 2 | Part of the MariaDB backup is not accepted by MySQL 8 | Send the error line to Mahir. Re-running is safe |
| `wget stopped with errors` | Network break during the file copy | Re-run the same command; it continues |
| `missing: N` or `size-different: N` at step 5 | Some files did not arrive complete | Re-run; only those files are fetched again |
| Progress under ~300 MB per minute | The legacy host is slow or throttling | Leave it running; it resumes if interrupted |
