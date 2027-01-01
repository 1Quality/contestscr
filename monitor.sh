#!/usr/bin/env bash
cd "$(dirname "$0")" || exit 1
python3 -m pip install -q -r requirements.txt
if [ -f discord_webhook.txt ]; then export DISCORD_WEBHOOK_URL="$(tr -d '[:space:]' < discord_webhook.txt)"; fi
exec python3 -m contest_scraper --monitor "$@"
