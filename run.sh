#!/usr/bin/env bash
cd "$(dirname "$0")" || exit 1
python3 -m pip install -q -r requirements.txt
if [ -f discord_webhook.txt ]; then export DISCORD_WEBHOOK_URL="$(tr -d '[:space:]' < discord_webhook.txt)"; fi
python3 -m contest_scraper "$@"
if command -v open >/dev/null; then open output/report.html; elif command -v xdg-open >/dev/null; then xdg-open output/report.html; fi
