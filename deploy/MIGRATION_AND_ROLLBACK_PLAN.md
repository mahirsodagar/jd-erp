# JD ERP – Data Migration and Rollback Plan

For: JD Institute IT. Version 1, 2026-12-07. Companion to `client-vps-setup.sh` and `HANDOVER_OPERATIONS.md`.

> **Scope change 2026-12-09:** only source B (legacy PHP ERP) is migrated. Source A (the Hostinger ERP) is **not** copied, so every step below that mentions Hostinger, `mysqldump` of source A or its uploads no longer applies. The commands you run are in `LEGACY_MIGRATION_COMMANDS.md`, which replaces sections 2–3 of this document. Sections 4–7 still apply. **The legacy server and database are only read, never changed**: no files, keys, scripts or settings are added there (the `find … > manifest.sha256` and `rsync` push in section 3 are replaced by the read-only FTPS + cPanel backup fetch in `legacy-fetch.sh`, run on the VPS).

## 1. What moves where

Two data sources end up on the new VPS (200.97.178.229).

| Source | What it is | Size (measured) | Method |
|---|---|---|---|
| A. Current ERP on our Hostinger VPS | The Django system staff use today (`jd_erp_db`, uploads) | DB 26 MB / 135 tables; uploads 80 MB | Straight copy: `mysqldump` + `rsync`. Same schema, no transformation. |
| B. Legacy PHP ERP on your cPanel host (69.16.249.134, account `jediiians007`) | Historical records and files | DB 146 MB / 110 tables; uploads 45 GB (assessments 27 GB, courseware 12 GB, student documents 0.8 GB, photos 0.7 GB) | Import through mapping tooling: legacy tables are translated into the new schema; files are copied into the new private-media layout and linked to the imported rows. |

Confirmed by your previous team: nothing is in Amazon S3 or any other cloud. Both sources are complete on the servers above.

Nothing is deleted or changed on either source server during the migration. Source B is read-only for us throughout. Source A stays live until you sign off.

## 2. Phases

### Phase 0 – IP-based test with dummy data (after the setup session)
- Fresh database, seed masters only (institutes, campuses, programs, roles). No real student, staff or lead data.
- Frontend pointed at `http://<server-ip>/` from a Netlify preview build.
- Outbound e-mail/SMS/WhatsApp/payments stay disabled (see `.env` in the setup script).
- Exit: smoke list (section 6) passes over HTTP. You confirm DNS hostname and we issue TLS together.

### Phase 1 – Rehearsal with real data (after DNS + HTTPS)
0. **Wipe the test data first.** Nothing from Phase 0 is kept or merged. The database is dropped and recreated empty, and the uploads folder is emptied, before any real data is loaded:
   ```
   systemctl stop jd-erp.service
   mysql -e "DROP DATABASE jd_erp_db; CREATE DATABASE jd_erp_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
   rm -rf /var/www/jd-erp/media/* && chown www-data:www-data /var/www/jd-erp/media
   ```
   The `jd_erp` user and its grant survive a drop/create. The same wipe is repeated before every rehearsal run and once more at cutover, so each load starts from zero.
1. Dump source A on Hostinger, copy to the new VPS, verify checksum, restore into the empty `jd_erp_db`.
2. `rsync` source A uploads (80 MB), verify with a checksum manifest.
3. Copy source B dump + 45 GB uploads to a staging folder on the new VPS (`/var/www/jd-erp-legacy/`, root-only). Verify checksums.
4. Run the legacy import in `--dry-run` mode: prints would-create / would-update / rejected counts per module and writes a rejects CSV. Nothing is written.
5. Run the real import module by module in dependency order (masters → employees → students → leads → fees → attendance/marks → leave → certificates). Each module is keyed on the legacy primary key, so a re-run updates rather than duplicates.
6. Run reconciliation (section 5). Differences must be zero or explained and signed off by your module owners.
7. Record the wall-clock time of every step. The cutover window is sized from these numbers.
8. Repeat the rehearsal until it runs with no manual fixes. Two consecutive clean runs required.

Rollback during rehearsal: the new VPS holds no live traffic yet, so rollback is simply "drop and restore". A `pre-import_<timestamp>.sql.gz` dump is taken before every import run.

### Phase 2 – Cutover (one agreed evening/weekend, ~4 h)

| Time | Step | Rollback point |
|---|---|---|
| T-7 d | You lower DNS TTL for the API hostname to 300 s. Vendor contacts (HDFC SmartGateway, Razorpay, BulkSMS, XIRCLS) confirmed available. | – |
| T0 | Staff stop data entry. Hostinger API put into maintenance (HTTP 503 page). Hostinger snapshot taken. | **R0**: turn maintenance off, nothing changed |
| T0+15 min | Final dump of source A + rsync of its uploads to the new VPS. Checksums compared. | R0 |
| T0+30 min | Wipe (Phase 1 step 0), then restore dump into the empty `jd_erp_db`, copy uploads. Run migrations. `migrate_permissions` (add-only). | R0 |
| T0+45 min | Re-run the legacy import on top (idempotent; only rows changed since rehearsal are touched). Reconciliation. Module owners confirm counts. | R0 |
| T0+2 h | Enable crontab jobs, switch `.env` to live e-mail/SMS/gateway settings, restart service. | R0 |
| T0+2.5 h | DNS A record → new VPS. Webhooks re-registered (SmartGateway both merchants, Razorpay, website lead form). Netlify env `VITE_API_URL` updated and redeployed. | **R1**: DNS back to Hostinger, webhooks back, maintenance off. Anything entered on the new system after this point is lost. |
| T0+3 h | Smoke list (section 6) against the live hostname. | R1 |
| T0+4 h | Go / no-go. Hostinger stays in maintenance mode (not deleted). | R1 for 7 days |
| T+7 d | Daily check of cron logs and error reports. | R1 |
| T+14 d (your sign-off) | Hostinger deployment decommissioned. | none – new VPS is the only copy; nightly backups in place |

## 3. Transfer mechanics for the 45 GB

Preferred: `rsync` over SSH from the cPanel account to the new VPS, resumable, run inside `tmux`:

```
rsync -aHv --partial --info=progress2 -e ssh \
  ~/public_html/dkul_erp/admin/uploads/  root@<new-vps>:/var/www/jd-erp-legacy/uploads/
```

If outbound SSH is blocked on the cPanel host, fallback: cPanel "Backup → Download a Home Directory Backup" (or `tar` in cPanel Terminal) split into ≤10 GB parts, downloaded to the VPS with `curl -C -` (resumable). Either way, the copy is verified before anything is imported:

```
# on cPanel                                   # on the new VPS
find uploads -type f -exec sha256sum {} + \   sha256sum -c manifest.sha256 --quiet
  | sort -k2 > manifest.sha256                 # must print nothing (all OK)
```

Expected time at ~20 MB/s: about 40 minutes for 45 GB; allow 2 hours. Disk after everything: ~50 GB of 193 GB.

## 4. Database restore verification

Before any restore is accepted:

1. `gunzip -t dump.sql.gz` – archive intact.
2. `sha256sum` matches the value recorded at the source.
3. Restore into a scratch database first (`jd_erp_verify`), then compare row counts per table against the source (`SELECT table_name, table_rows FROM information_schema.tables`). Counts must match.
4. Only then restore into `jd_erp_db`.
5. `manage.py check --deploy` and `manage.py migrate --check` pass.
6. Log in as an admin and open one record of each kind (student, lead, receipt, employee).

## 5. Reconciliation of the legacy import

`manage.py legacy_reconcile` prints, side by side (legacy vs new):

- row count per imported table
- students per batch, employees per campus
- receipt count and sum of amounts per institute per financial year
- number of files linked vs files found in the uploads folder, and bytes

Every non-zero difference is either fixed and re-run, or written into the mapping sheet with the module owner's sign-off. Known decisions you will be asked to make: legacy receipt numbering, the duplicate rule when a person exists in both source A and source B (proposed: source A row wins, legacy fills blanks only), and the cut-off year per module.

## 6. Smoke list (run after Phase 0, each rehearsal, and at cutover)

| # | Check | Expected |
|---|---|---|
| 1 | `GET /api/` | 401/404 from Django, not 502 |
| 2 | Staff login; student portal login | both succeed |
| 3 | Dashboard, Today's Sessions table | no errors |
| 4 | Upload a student photo, open via its signed link; open the raw `/media/...` path | opens; raw path 404 |
| 5 | Fee receipt PDF, ID card PDF, transcript PDF | download, fonts correct |
| 6 | Test e-mail from a lead (live phases only) | arrives from no-reply@dkul.in |
| 7 | Sandbox payment request → webhook (live phases only) | receipt e-mailed |
| 8 | Website lead form test post (live phases only) | lead appears, assigned per campus |
| 9 | `fetch_lead_emails` run by hand (live phases only) | cursor advances, no exception |
| 10 | `legacy_reconcile` | all zero or signed off |

## 7. Rollback summary

| Situation | Action | Data loss |
|---|---|---|
| Setup script fails midway | Re-run the same command; every step resumes. | none |
| Bad deploy after go-live | `deploy-jd-erp <previous-commit>` (printed by every deploy). If a migration must be undone, restore `pre-deploy_<ts>.sql.gz` first. | entries since that dump |
| Legacy import produced wrong data (rehearsal) | restore `pre-import_<ts>.sql.gz`, fix mapping, re-run | none (no live traffic) |
| Cutover fails before DNS switch | R0: maintenance off on Hostinger | none |
| Cutover fails after DNS switch | R1: DNS + webhooks + Netlify back to Hostinger | entries made on the new VPS after the switch |
| New VPS lost after decommission | restore latest nightly dump + off-site media copy (see `HANDOVER_OPERATIONS.md` §3) | up to 24 h |
