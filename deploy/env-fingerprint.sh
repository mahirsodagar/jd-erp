#!/usr/bin/env bash
# Prints a SAFE fingerprint of the jd-erp config so the old and new VPS can be
# compared without showing any secret. Run as root on each server:
#     sudo bash env-fingerprint.sh > /tmp/fp-$(hostname).txt
# Output: one line per .env key = first 10 hex chars of sha256(value),
# then the server time zone and the www-data crontab. No value is printed.
set -euo pipefail
ENV_FILE="${1:-/var/www/jd-erp/.env}"

echo "## env ($ENV_FILE)"
grep -vE '^\s*(#|$)' "$ENV_FILE" | while IFS= read -r line; do
  key="${line%%=*}"
  val="${line#*=}"
  val="${val%\"}"; val="${val#\"}"
  if [ -z "$val" ]; then
    printf '%s\t(empty)\n' "$key"
  else
    printf '%s\t%s\n' "$key" "$(printf '%s' "$val" | sha256sum | cut -c1-10)"
  fi
done | sort

echo "## timezone"
timedatectl show -p Timezone --value

echo "## www-data crontab (active lines)"
crontab -l -u www-data 2>/dev/null | grep -vE '^\s*(#|$)' || echo "(none)"
