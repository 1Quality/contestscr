@echo off
REM Double-click: check every site once, then open the report.
REM Optional files in this folder: discord_webhook.txt (one line), proxies.txt (one proxy per line)
cd /d "%~dp0"
py -m pip install -q -r requirements.txt
if exist discord_webhook.txt set /p DISCORD_WEBHOOK_URL=<discord_webhook.txt
py -m contest_scraper %*
if exist "output\report.html" start "" "output\report.html"
pause
