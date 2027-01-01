# Contest Scraper (US + Canada)

Finds worthwhile contests and instant-win games, filters out the junk, and sends a quiet daily summary to Discord.

## Run it

| | Windows | Mac / Linux |
|---|---|---|
| Check once and open the report | `run.bat` | `bash run.sh` |
| Monitor 24/7 (every 45 minutes) | `monitor.bat` | `bash monitor.sh` |

For Discord, put your webhook URL in `discord_webhook.txt` next to these files. The monitor only works while the computer is on and awake.

## Run it 24/7 without a PC (GitHub Actions)

`.github/workflows/monitor.yml` checks twice an hour on GitHub's servers.

1. In the repository: Settings > Secrets and variables > Actions > New repository secret. Name `DISCORD_WEBHOOK_URL`, value your webhook URL.
2. Actions tab > Contest monitor > Run workflow, to start the first check now. Tick "Send a digest now" to get one without waiting for the morning.

- To pause it: Actions > Contest monitor > "..." > Disable workflow.
- The full report and the list of dropped contests are attached to each run (kept 3 days).
- GitHub can start scheduled runs late, and sometimes skips one.
- Optional secret `PROXIES`: your own proxies, one per line.
- Times use `TZ` in the workflow file (Toronto by default).
- Don't also run `monitor.bat` with the same webhook: each keeps its own memory, so you would get everything twice.

## Web page

Every check rebuilds `report.html`: all giveaways that are still open, new ones first, then closing soonest, with search and filters, plus what was filtered out and why.

To have it online and updating by itself, turn on GitHub Pages: Settings > Pages > Source: **GitHub Actions**. The next check publishes it at `https://<your user name>.github.io/<repository>/`. On GitHub's free plan this needs a public repository. The page itself is public either way; the Discord webhook stays secret. In a public repository, GitHub pauses scheduled runs after 60 days without changes to the code; it emails you first, and the Actions tab has a button to turn them back on.

## What Discord gets

- **One digest a day** (after 9:00 by default): a single message with up to 8 contests, each a short card: prize, closing date, number of prizes, who can enter, protections (captchas etc.), links. The best 8 are picked, then contests found since the last digest come first (marked 🆕) and the rest run from closing soonest to latest.
- **Immediate alerts** only for contests that have just appeared: instant wins, and prizes of $1,000+ closing within 2 days. At most 5 contests a day.
- Nothing is posted twice, even when a second site lists the same contest later.
- Contests with no stated value stay in the report but are not posted, unless the prize is obviously big (trip, console, car...).
- The first run sends a digest straight away so you can see that it works.

## What is filtered out

Everything dropped is listed with the reason in `output/excluded.csv`.

| Filter | Rule | Change it with |
|---|---|---|
| Purchase | buying something is the only way in (free-entry contests are kept and labelled) | `--allow-purchase` |
| Receipt | entering takes a receipt, unless the free entry is an online form | `--allow-purchase` |
| Low value | total prizes under $500, or $100 for instant wins; best prize under $25 | `--min-value`, `--min-instant-value`, `--min-top-prize` |
| Junk prizes | stickers, coupons, samples, mugs, T-shirts, ebooks... worth under $100 | `--allow-junk` |
| Hard to enter | essays, photo/video, voting, radio code words, nominations, in-person, mail-in-only free entry | `--allow-hard` |
| Social media | Instagram, Facebook, X, TikTok, Threads needed to enter | `--allow-social` |
| Gleam | | `--allow-gleam` |

Other options: `--region ca|us`, `--instant-only`, `--days 3`, `--instant-days 30`, `--interval 45`, `--digest-hour 9`, `--digest-size 8` (at most 10), `--alerts-per-day 5`, `--digest-now`, `--refresh`. See `python -m contest_scraper --help`.

## Sources

Canada: ContestCanada, ContestGirl, RedFlagDeals, CanadianFreeStuff. US instant wins: OnlineSweepstakes, SweetiesSweeps, FreebieShark, ContestBee.

The scraper follows robots.txt (including crawl delays) and identifies itself honestly. If a site blocks or rate-limits it, that site is left alone for 6 hours and the rest carry on.

ContestGirl hides its sponsor links behind a path its robots.txt disallows, so those rows link to ContestGirl and cannot be checked against the official rules.

## Proxies

To use your own, rename `proxies.example.txt` to `proxies.txt` and list them one per line. The first is used until it goes down, then the next. Switching proxies does not skip a site's 6-hour cooldown.

## Accuracy

Values, dates and entry steps are read from text with patterns, so some will be wrong. Check the official rules before entering. Dollar amounts are not converted between US and Canadian dollars.

## Files

`output/report.html` (searchable), `contests.csv`, `contests.json`, `excluded.csv`, `contests.sqlite` (its memory; keep it between runs).
Tests: `python -m unittest discover tests`
