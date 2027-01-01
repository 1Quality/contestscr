@echo off
REM Double-click: keep checking all day and night. Leave this window open; Ctrl+C stops it.
title Contest monitor
cd /d "%~dp0"
py -m pip install -q -r requirements.txt
if exist discord_webhook.txt set /p DISCORD_WEBHOOK_URL=<discord_webhook.txt
if not exist discord_webhook.txt echo No discord_webhook.txt found: results will only go to output\report.html
py -m contest_scraper --monitor %*
pause
