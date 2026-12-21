#!/bin/sh
# Write .env (database and backup secrets, for docker compose) and app.env (ELIMU_ settings) with random
# secrets. Never overwrites a file that is already there.
set -eu
cd "$(dirname "$0")/.."
umask 077
rnd() { od -An -N"$1" -tx1 /dev/urandom | tr -d ' \n'; }

if [ -e .env ]; then echo ".env is already there: left as it is"; else
cat > .env <<EOF
# Used by docker compose only. Keep this file private.
POSTGRES_PASSWORD=$(rnd 24)
APP_DB_PASSWORD=$(rnd 24)

# Backups are encrypted with this. WRITE IT DOWN SOMEWHERE ELSE: without it no backup can be opened.
BACKUP_PASSPHRASE=$(rnd 24)
BACKUP_HOUR=2
BACKUP_KEEP_DAYS=14
BACKUP_KEEP_MONTHS=12
# An off-site copy, e.g. offsite:elimubora-backups, with the account in rclone.env (see README, Backups)
BACKUP_REMOTE=

# Where the site listens. Use HTTP_BIND=0.0.0.0 to open it to the network without the https service.
HTTP_BIND=127.0.0.1
HTTP_PORT=8088
# For "docker compose --profile https up -d": the domain name pointing at this server
SITE_ADDRESS=localhost
# The public address of the site, e.g. https://www.your-domain.co.ke: used for Google results and WhatsApp link previews
SITE_URL=
WEB_CONCURRENCY=2
EOF
echo "Wrote .env"; fi

if [ -e app.env ]; then echo "app.env is already there: left as it is"; else
cat > app.env <<EOF
# Settings of the API and the worker; backend/.env.example lists them all. Keep this file private.
ELIMU_SECRET_KEY=$(rnd 32)
ELIMU_DEBUG=false
ELIMU_PUBLIC_BASE_URL=http://localhost:8088

# simulate = pretend payments. Use production with the Daraja keys to take real money.
ELIMU_MPESA_ENV=simulate
ELIMU_MPESA_CONSUMER_KEY=
ELIMU_MPESA_CONSUMER_SECRET=
ELIMU_MPESA_PASSKEY=
ELIMU_MPESA_CALLBACK_TOKEN=$(rnd 16)

# console = SMS only go to the log, so parents cannot get sign-in codes. Use africastalking to send them.
ELIMU_SMS_PROVIDER=console
ELIMU_AT_USERNAME=
ELIMU_AT_API_KEY=
ELIMU_AT_SENDER_ID=
ELIMU_INBOUND_SMS_TOKEN=$(rnd 16)
ELIMU_WHATSAPP_VERIFY_TOKEN=$(rnd 16)

# Claude (optional): an Anthropic API key turns on plain-language questions, comment and quiz drafts
ELIMU_AI_API_KEY=

# Who hears about errors and late backups
ELIMU_ALERT_WEBHOOK_URL=
ELIMU_ALERT_PHONES=[]
EOF
echo "Wrote app.env"; fi

echo
echo "Next:"
echo "  1. Copy BACKUP_PASSPHRASE from .env to a safe place outside this server."
echo "  2. docker compose up -d --build"
echo "  3. docker compose exec backend python -m app.manage check"
