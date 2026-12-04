#!/bin/sh
# Call one of the application's /cron/ endpoints with the installation's shared
# secret. The first argument is the curl --max-time, the rest is the URL.
max_time="$1"
shift
secret="$(cat /app_secrets/cron_secret 2>/dev/null || true)"
exec /usr/bin/curl -s --connect-timeout 10 --max-time "$max_time" \
    -H "X-Cron-Secret: $secret" "$@"
