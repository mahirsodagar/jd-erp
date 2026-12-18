# New VPS parity checklist: make it work exactly like the old VPS

Goal: before any data migration, the new VPS (api.dkul.in / erp.dkul.in) sends email, SMS and WhatsApp, runs the same scheduled jobs and takes payments **the same way the old VPS does today**. Both servers stay running. Data migration starts only after section 6 is all ticked.

Who does what: the client runs every root command and types every secret; Mahir checks the results.

Agreed 2026-12-11:
- Payment gateways stay in **sandbox / test mode**, the same as on the old VPS. Going live is a separate, later step.
- Both servers run side by side. Each one has its own database, so a lead email or website lead creates one lead **on each server**. That is expected.
- After the legacy import, fee-due reminders go out only for installments due **after cutover**. Older overdue installments do not get a reminder. This is handled at import time.

---

## 1. What the old VPS does today (inventory, 2026-12-11)

| Function | Provider | Old VPS setting |
|---|---|---|
| Email | ZeptoMail SMTP, from no-reply@dkul.in | `ZEPTOMAIL_SMTP_TOKEN` |
| SMS | BulkSMS, sender `JDEDUC`, DLT templates | `SMS_PROVIDER=bulksms`, `BULK_SMS_*`, `DLT_TPL_*` |
| WhatsApp | XIRCLS | `WHATSAPP_ENABLED=True`, `XIRCLS_*`, trigger `application_form_2026` |
| Fee payments | HDFC SmartGateway, **sandbox** merchant SG6210 | `SMARTGATEWAY_*`, JDSD_TRUST + JDIFT_MAIN live flags on |
| JDIFT registration fee | Razorpay, **test key** | `RAZORPAY_*` |
| Leads from the mailbox | Gmail IMAP leads@jdinstitute.edu.in | `LEAD_MAIL_IMAP_*` |
| Leads from the website | WordPress form → `/api/public/website-lead/` | `LEAD_INTAKE_API_KEY` |
| Scheduled jobs | www-data crontab | see section 3 |

## 2. `.env` on the new VPS

Edit `/var/www/jd-erp/.env` as root. Write plain `KEY=value` lines only: **no `# comment` after a value** (it becomes part of the value).

### 2a. Copy these exactly (not secret)

```
SMS_PROVIDER=bulksms
BULK_SMS_USER=jdinstitute
BULK_SMS_SENDER=JDEDUC
DLT_TPL_APPLICATION_LINK=1307167852052800815
DLT_TPL_FEE_LINK=1307168958796572350
MSG91_FLOW_APPLICATION_LINK=6a1e9eff477d83056b094d53
MSG91_FLOW_FEE_LINK=6a1e9f1ec8032c5f4e09a642
WHATSAPP_ENABLED=True
XIRCLS_TRIGGER_APPLICATION_FORM=application_form_2026
SMARTGATEWAY_ENABLED=True
SMARTGATEWAY_SANDBOX=True
SMARTGATEWAY_MERCHANT_ID=SG6210
SMARTGATEWAY_CLIENT_ID=hdfcmaster
SMARTGATEWAY_WEBHOOK_USERNAME=jderp_sgwh
SMARTGATEWAY_JDSD_TRUST_LIVE=True
SMARTGATEWAY_JDIFT_MAIN_LIVE=True
RAZORPAY_ENABLED=True
RAZORPAY_KEY_ID=rzp_test_TTvKyOny0UvFOi
RAZORPAY_JDIFT_ROYALTY_LIVE=True
LEAD_MAIL_IMAP_HOST=imap.gmail.com
LEAD_MAIL_IMAP_PORT=993
LEAD_MAIL_IMAP_USER=leads@jdinstitute.edu.in
LEAD_MAIL_IMAP_FOLDER=INBOX
LEAD_MAIL_DUP_WINDOW_HOURS=24
ACCESS_TOKEN_MINUTES=15
REFRESH_TOKEN_MINUTES=45
AXES_FAILURE_LIMIT=5
AXES_COOLOFF_MINUTES=15
APPLICATION_LINK_VALID_DAYS=90
MEDIA_ACCEL_PREFIX=/protected-media/
MEDIA_LINK_TTL_SECONDS=7200
DRF_NUM_PROXIES=1
```

### 2b. Secrets: the client types them in from the old server's `.env`

Copy each value from `/var/www/jd-erp/.env` on the old VPS (187.127.142.10). Do not paste them into chat or email.

```
ZEPTOMAIL_SMTP_TOKEN=
BULK_SMS_PASSWORD=
MSG91_SMS_AUTHKEY=
XIRCLS_API_KEY=
XIRCLS_WHATSAPP_PROJECT_KEY=
SMARTGATEWAY_API_KEY=
SMARTGATEWAY_RESPONSE_KEY=
SMARTGATEWAY_WEBHOOK_PASSWORD=
RAZORPAY_KEY_SECRET=
LEAD_MAIL_IMAP_PASSWORD=
LEAD_INTAKE_API_KEY=
```

⚠ The old `.env` contains `LEAD_INTAKE_API_KEY` **twice** (lines 35 and 58) with different values. The app uses the **first one (line 35)**. Copy that one.

### 2c. Must stay DIFFERENT from the old VPS (already set for the new server; do not copy)

`SECRET_KEY`, `DATABASE_URL`, `CACHE_URL`, `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS`, `FRONTEND_BASE_URL`, `STUDENT_PORTAL_LOGIN_URL`, `SECURE_SSL_REDIRECT`, and:

```
SMARTGATEWAY_PUBLIC_BASE_URL=https://api.dkul.in
```

(If this still points at dkul.jediiians.com, fee links created on the new server open the old one and fail with "Link not recognised".)

Apply: `sudo systemctl restart jd-erp`

### 2d. Check it matches

Run on the new VPS as root: `sudo bash /home/mahir/deploy/env-fingerprint.sh`. The output shows a 10-character hash per key, never the value. Mahir compares it with the old VPS fingerprint: every key in 2a and 2b must have the same hash.

## 3. Scheduled jobs (www-data crontab)

The old VPS clock is **UTC** and the new VPS clock is **IST**. The old reminder job (`30 3 * * *`) therefore really runs at **09:00 IST**. To keep the same time, the new VPS uses `0 9 * * *`.

First load the leads mailbox maps and rules. Without them every lead email shows "No campus mapping for ...":

```
cd /var/www/jd-erp
sudo -u www-data -H env HOME=/tmp venv/bin/python manage.py seed_website_maps
sudo -u www-data -H env HOME=/tmp venv/bin/python manage.py seed_lead_mail_rules
```

`sudo crontab -u www-data -e`, then remove the leading `#` from these three lines:

```
*/5 * * * * cd /var/www/jd-erp && venv/bin/python manage.py fetch_lead_emails >> /var/www/jd-erp/logs/lead_mail.log 2>&1
*/10 * * * * cd /var/www/jd-erp && venv/bin/python manage.py process_notifications >> /var/www/jd-erp/logs/notifications.log 2>&1
0 9 * * * cd /var/www/jd-erp && venv/bin/python manage.py notify_installments_due >> /var/www/jd-erp/logs/installments_due.log 2>&1
```

Both servers can read the leads mailbox at the same time. The new server opens it read-only and does not mark mail as read, so the old server still sees every email.

## 4. Provider dashboards (client)

Do these while both servers run:

| Provider | Action now | Why |
|---|---|---|
| Razorpay (test mode) → Settings → Webhooks | **Add** a second webhook: `https://api.dkul.in/api/public/razorpay/webhook/`, the same events as the existing one. Keep the old one. | Razorpay allows several webhooks, so both servers get events. |
| HDFC SmartGateway (sandbox) | **No change yet.** Keep the webhook on the old server. | Only one webhook URL is allowed. Payments started on the new server still complete through their return URL, which points at the new server. Move the webhook to `https://api.dkul.in/api/public/smartgateway/webhook/` at cutover. |
| BulkSMS | Ask whether sending is limited to whitelisted IPs. If it is, add **200.97.178.229**. | Otherwise SMS from the new server is rejected. |
| XIRCLS | Ask whether API calls are limited to whitelisted IPs. If they are, add **200.97.178.229**. | Same reason. |
| ZeptoMail | No change. | Mail is authenticated by token, not by IP. |
| Gmail (leads@) | No change. Approve any "new sign-in" alert that comes from 200.97.178.229. | Google may block the first login from a new IP. |
| Website form (WordPress) | **No change yet.** Keep posting to the old server. | Only one URL is allowed. At cutover, change it to `https://api.dkul.in/api/public/website-lead/`. |

## 5. Tests on the new VPS

Run as `sudo -u www-data` from `/var/www/jd-erp`. Use **staff test numbers and addresses only**.

| # | Test | Command / step | Pass when |
|---|---|---|---|
| T1 | Email | `venv/bin/python manage.py send_test_mail you@example.com` | Mail arrives from no-reply@dkul.in |
| T2 | SMS | `venv/bin/python manage.py send_test_sms 9XXXXXXXXX --show` | SMS arrives from JDEDUC |
| T3 | WhatsApp | `venv/bin/python manage.py send_test_wa 9XXXXXXXXX --template lead.application_link.wa --var name=Test --var url=https://erp.dkul.in` | WhatsApp arrives |
| T4 | Notification queue | Create a test lead in erp.dkul.in that triggers the welcome mail/SMS, then wait 10 min | Message delivered; `logs/notifications.log` shows it SENT |
| T5 | Leads mailbox | Send an email to leads@jdinstitute.edu.in, then wait 5 min | A lead appears on the new **and** old server; `logs/lead_mail.log` has no error |
| T6 | Website lead | `curl -X POST https://api.dkul.in/api/public/website-lead/ -H "X-API-Key: <key>" ...` (Mahir supplies the full body) | Lead created on the new server |
| T7 | SmartGateway (sandbox) | Create a fee link on the new server, then pay with the HDFC sandbox test card | Receipt created and receipt mail sent |
| T8 | Razorpay (test) | JDIFT application form → registration fee → Razorpay test card | Payment settled; receipt mail sent; new webhook shows "delivered" in Razorpay |
| T9 | Reminder job | `venv/bin/python manage.py notify_installments_due` with one test student whose installment is due | SMS + email to the test student/parent only |
| T10 | Cron clock | The next morning, check that `logs/installments_due.log` has an entry at about 09:00 IST | Ran on time |

## 6. Sign-off before data migration

- [ ] 2d: fingerprints match for every key in 2a + 2b
- [ ] 3: three cron jobs active, reminder at 0 9
- [ ] 4: Razorpay second webhook added; BulkSMS/XIRCLS IP whitelist confirmed
- [ ] T1–T10 passed
- [ ] Test leads and test payments from section 5 noted, so the database is dropped and recreated before the real import (migration rule)

## 7. At cutover (later, for reference)

1. Move the HDFC SmartGateway webhook and the website form URL to api.dkul.in.
2. Turn off the old VPS's three cron jobs (comment them out), so reminders do not go out twice.
3. Remove the old Razorpay webhook.
