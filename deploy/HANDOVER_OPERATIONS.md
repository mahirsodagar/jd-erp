# JD ERP – Operations Handover: Deploy, Backup, Restore, Rollback

For: JD Institute IT. Version 1, 2026-12-07. Everything here can be done by your own admin with root on the VPS; nothing depends on our accounts.

## 0. Layout

| Item | Location |
|---|---|
| Code (git checkout of YOUR repository) | `/var/www/jd-erp` (owner `www-data`) |
| Python venv | `/var/www/jd-erp/venv` |
| Settings and secrets | `/var/www/jd-erp/.env` (mode 600, owner `www-data`). No inline comments after values. |
| Uploads (private) | `/var/www/jd-erp/media` |
| Static files | `/var/www/jd-erp/staticfiles` |
| Service | `jd-erp.service` → gunicorn on `127.0.0.1:8002` |
| Web server | nginx site `/etc/nginx/sites-available/jd-erp` |
| Database | MySQL 8, `jd_erp_db`, user `jd_erp`; root uses socket auth (`mysql` as root, no password) |
| DB password copy | `/root/jd-erp/db.pass` (root only) and inside `.env` |
| GitHub deploy key (read-only) | `/var/www/jd-erp-deploy-key/id_ed25519` (owner `www-data`) |
| Logs | `journalctl -u jd-erp.service`; cron job logs in `/var/www/jd-erp/logs/` |
| Deploy history | `/var/log/jd-erp-deploys.log` |
| Backups | `/var/backups/jd-erp/` (root only) |

## 1. Deploy

```
sudo deploy-jd-erp              # latest main
sudo deploy-jd-erp v2026.12.1   # a specific tag or commit
```

What it does, in order: pre-deploy DB dump → git checkout → pip install → `migrate` → `collectstatic` → restart service → reload nginx → verify the service is running → append a line to the deploy log. It prints the previous commit for rollback. Source: `deploy/deploy-jd-erp.sh` in the repository.

Health after a deploy:

```
systemctl is-active jd-erp.service nginx mysql
curl -s -o /dev/null -w '%{http_code}\n' https://<api-host>/api/      # 401 or 404 = Django answered
journalctl -u jd-erp.service -n 50 --no-pager                        # tracebacks, if any
```

Running a Django management command (migrations, data fixes, permission sync):

```
sudo -u www-data -H env HOME=/tmp /var/www/jd-erp/venv/bin/python /var/www/jd-erp/manage.py <command>
```

Common ones: `migrate_permissions --dry-run` then `migrate_permissions` (add-only; never run `seed_permissions` on production, it resets roles), `createsuperuser`, `check --deploy`.

Changing `.env`: edit as `www-data`, then `sudo systemctl restart jd-erp.service`.

## 2. Rollback a deploy

```
sudo deploy-jd-erp <previous-commit>       # printed by the deploy that you are undoing, or see /var/log/jd-erp-deploys.log
```

If the bad deploy included a database migration that the old code cannot read, restore the pre-deploy dump first (section 3.2, file `pre-deploy_<timestamp>.sql.gz`), then run the command above.

## 3. Backups

### 3.1 What runs automatically

| What | When | Where | Kept |
|---|---|---|---|
| Full DB dump | nightly 02:15 IST (`/etc/cron.d/jd-erp-db-backup`) | `/var/backups/jd-erp/jd_erp_db_<date>.sql.gz` | 14 days |
| Pre-deploy DB dump | every `deploy-jd-erp` run | `/var/backups/jd-erp/pre-deploy_<ts>.sql.gz` | 14 days |
| Provider snapshot | Hostinger weekly snapshot (plan feature) | Hostinger panel | per plan |

Not automated yet, decide with us: **off-site copy** of `/var/backups/jd-erp` and of `/var/www/jd-erp/media` (uploads are not in the DB dump; after the legacy import they are ~45 GB and grow ~5 GB/year). Options: Hostinger object storage, a second server, or any S3-compatible bucket, via a nightly `rsync`/`rclone` cron. Until this exists, the provider snapshot is the only copy of uploads.

### 3.2 Restore the database

```
# 1. pick a dump
ls -lh /var/backups/jd-erp/
# 2. check it is intact
gunzip -t /var/backups/jd-erp/jd_erp_db_20261207.sql.gz
# 3. stop writes
systemctl stop jd-erp.service
# 4. restore (replaces all tables in jd_erp_db)
gunzip < /var/backups/jd-erp/jd_erp_db_20261207.sql.gz | mysql jd_erp_db
# 5. start and verify
systemctl start jd-erp.service
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/api/
```

To verify a dump without touching production, restore into a scratch DB first:

```
mysql -e 'CREATE DATABASE jd_erp_verify'
gunzip < dump.sql.gz | mysql jd_erp_verify
mysql -e 'SELECT COUNT(*) FROM admissions_student' jd_erp_verify
mysql -e 'DROP DATABASE jd_erp_verify'
```

### 3.3 Restore uploads

Uploads are plain files. Copy them back into `/var/www/jd-erp/media/` preserving paths, then `chown -R www-data:www-data /var/www/jd-erp/media`. The DB rows reference files by relative path, so files and DB must come from the same point in time or some links will show "file missing".

### 3.4 Full rebuild on a new server

1. Run `client-vps-setup.sh` on the new box (same repository, same steps).
2. Copy the latest dump and the media folder from off-site storage.
3. Restore as in 3.2 and 3.3; copy the old `.env` secrets into the new `.env` (keep the new DB password line).
4. Point DNS at the new box; re-run `certbot --nginx -d <api-host>`.

## 4. Scheduled jobs (disabled until cutover)

`sudo crontab -u www-data -l` shows three commented jobs: leads mailbox poller (every 5 min), notification sender (every 10 min), fee reminders (09:00 IST daily). Enable by removing the leading `#` with `sudo crontab -u www-data -e`. Logs go to `/var/www/jd-erp/logs/`.

## 5. Outbound channels (disabled until cutover)

In `.env`: `EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend` writes e-mails to the service log instead of sending. Switch on by deleting that line (SMTP via ZeptoMail is the default) and filling `ZEPTOMAIL_SMTP_TOKEN`. SMS needs `BULK_SMS_PASSWORD`; WhatsApp needs `WHATSAPP_ENABLED=True` plus the XIRCLS keys; payments need `SMARTGATEWAY_ENABLED=True` / `RAZORPAY_ENABLED=True` and the merchant keys. Restart the service after each change.

## 6. TLS, firewall, SSH (root-only, done together when you are ready)

```
# DNS A record for <api-host> must already point here
sed -i 's/server_name _;/server_name <api-host>;/' /etc/nginx/sites-available/jd-erp
nginx -t && systemctl reload nginx
certbot --nginx -d <api-host>          # adds 443 + redirect; renewal is automatic (certbot.timer)
# then add https://<api-host> to ALLOWED_HOSTS / CSRF_TRUSTED_ORIGINS in .env and restart

ufw allow 22/tcp && ufw allow 80/tcp && ufw allow 443/tcp && ufw enable
# sshd: PermitRootLogin no, PasswordAuthentication no  -> systemctl reload ssh  (keep a second session open while testing)
```

## 7. Who can do what after handover

| Action | Needs | Without the opt-in sudoers file |
|---|---|---|
| Deploy / rollback | root, or the sudoers rule 1 | your admin runs `sudo deploy-jd-erp` |
| Restart service, read log | root, or rules 2–3 | your admin |
| Django management commands | `www-data`, or rule 4 | your admin runs the `sudo -u www-data …` line |
| Edit `.env` | `www-data`, or rule 5 | your admin |
| Backups, restore, TLS, firewall, packages | root always | your admin |

The repository, the deploy key, the server and every credential in `.env` are yours. We hold no access that you cannot revoke by removing our SSH key from `/home/mahir/.ssh/authorized_keys` and, if installed, `/etc/sudoers.d/jd-erp`.
