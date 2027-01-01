from __future__ import annotations

import argparse
import os
import random
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date, datetime

from .enrich import apply_extraction, enrich_all, merge_all
from .fetcher import DEFAULT_UA, Fetcher
from .filters import Rules, early_reason, exclusion_reason
from .models import SCHEMA, Contest
from .notify import notify, score
from .output import Store, write_csv, write_html, write_json
from .sources import SOURCES


def make_renderer(fetcher):
    """Optional Playwright renderer for JavaScript-built pages (normal page load only)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("! --render needs `pip install playwright && playwright install chromium`; continuing without it")
        return None
    import threading
    lock = threading.Lock()

    def render(url: str) -> str:
        if not fetcher.allowed(url):
            return ""
        with lock, sync_playwright() as p:
            b = p.chromium.launch()
            try:
                page = b.new_page(user_agent=fetcher.ua)
                page.goto(url, wait_until="networkidle", timeout=30000)
                return page.content()
            except Exception:
                return ""
            finally:
                b.close()
    return render


def parse_args(argv=None):
    ap = argparse.ArgumentParser(prog="contest_scraper", description="Find worthwhile US/Canada contests and instant wins.")
    g = ap.add_argument_group("what to collect")
    g.add_argument("--sources", default=",".join(SOURCES), help=f"comma list from: {', '.join(SOURCES)}")
    g.add_argument("--days", type=int, default=3, help="contests posted in the last N days (default 3)")
    g.add_argument("--instant-days", type=int, default=30, help="same, for instant-win feeds, which run longer (default 30)")
    g.add_argument("--limit", type=int, default=1000, help="safety cap per source")
    g.add_argument("--region", choices=["both", "ca", "us"], default="both", help="keep contests open to this country")
    g.add_argument("--instant-only", action="store_true")
    g = ap.add_argument_group("filters (all on by default)")
    g.add_argument("--min-value", type=int, default=500, help="minimum total prize value (default $500)")
    g.add_argument("--min-instant-value", type=int, default=100, help="same, for instant wins (default $100)")
    g.add_argument("--min-top-prize", type=int, default=25, help="best single prize must be worth this (default $25)")
    for x, h in (("social", "social-media entry"), ("gleam", "Gleam"), ("purchase", "purchase-only"),
                 ("hard", "essay/photo/radio/mail-in/in-person"), ("junk", "sticker/coupon/mug type prizes")):
        g.add_argument(f"--allow-{x}", action="store_true", help=f"keep {h} contests")
    g = ap.add_argument_group("24/7 monitor")
    g.add_argument("--monitor", action="store_true", help="keep running and check again every --interval minutes")
    g.add_argument("--interval", type=int, default=45, help="minutes between checks (default 45, minimum 15)")
    g = ap.add_argument_group("Discord")
    g.add_argument("--discord-webhook", default=os.environ.get("DISCORD_WEBHOOK_URL", "").strip(), help="or set DISCORD_WEBHOOK_URL")
    g.add_argument("--digest-hour", type=int, default=9, help="send the daily digest after this hour, 0-23 (default 9)")
    g.add_argument("--digest-size", type=int, default=8, help="max contests in the digest (default 8, at most 10)")
    g.add_argument("--alerts-per-day", type=int, default=5, help="max immediate alerts per day (default 5, 0 = digest only)")
    g.add_argument("--digest-now", action="store_true", help="send a digest now")
    g.add_argument("--discord-dry-run", action="store_true", help="write discord_preview.json instead of posting")
    g = ap.add_argument_group("technical")
    g.add_argument("--out", default="output")
    g.add_argument("--delay", type=float, default=2.0, help="seconds between requests to one host")
    g.add_argument("--workers", type=int, default=6)
    g.add_argument("--cache-hours", type=float, default=12)
    g.add_argument("--contact", default="", help="contact info added to the User-Agent")
    g.add_argument("--proxy-file", default="proxies.txt", help="your own proxies, one URL per line (default proxies.txt, if present)")
    g.add_argument("--render", action="store_true", help="render JS-heavy pages with Playwright")
    g.add_argument("--no-enrich", action="store_true", help="listings only, skip sponsor pages")
    g.add_argument("--refresh", action="store_true", help="re-process contests collected earlier")
    g.add_argument("--include-expired", action="store_true")
    g.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    unknown = [n for n in a.sources.split(",") if n.strip() not in SOURCES]
    if unknown:
        ap.error(f"unknown source(s): {', '.join(unknown)}")
    return a


def read_proxies(path: str) -> list[str]:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig") as f:
        lines = [x.strip() for x in f if x.strip() and not x.strip().startswith("#")]
    return [x if "://" in x else "http://" + x for x in lines]


def collect(a, fetcher) -> list[Contest]:
    """Read every site's listings at the same time (each site is still rate limited)."""
    names = [n.strip() for n in a.sources.split(",")]

    def one(name):
        try:
            return SOURCES[name](fetcher, limit=a.limit, since_days=a.days, instant_days=a.instant_days, verbose=a.verbose), ""
        except Exception as e:
            return [], f"{type(e).__name__}: {e}"[:150]
    items = []
    with ThreadPoolExecutor(len(names)) as pool:
        for name, (got, err) in zip(names, pool.map(one, names)):
            print(f"  {name:<18} {len(got):>3} listings" + (f"  ! failed: {err}" if err else ""), flush=True)
            items += got
    return merge_all(items)


def run_once(a) -> None:
    t0 = time.time()
    rules = Rules(a.min_value, a.min_instant_value, a.min_top_prize, a.allow_social, a.allow_gleam,
                  a.allow_purchase, a.allow_hard, a.allow_junk, a.region)
    ua = DEFAULT_UA.rstrip(")") + f"; {a.contact})" if a.contact else DEFAULT_UA
    fetcher = Fetcher(os.path.join(a.out, "http_cache.sqlite"), ua, a.delay, a.cache_hours * 3600, verbose=a.verbose, proxies=read_proxies(a.proxy_file))
    store = Store(os.path.join(a.out, "contests.sqlite"))
    try:
        items = collect(a, fetcher)
        if not items:
            raise RuntimeError("no site returned any contests; they may be blocking this connection")
        now = datetime.now().isoformat(timespec="seconds")
        ready, todo = [], []
        for c in items:
            prev = next((p for p in map(store.get, c.all_ids) if p), None)
            if prev and not a.refresh and prev[0].get("schema") == SCHEMA and (prev[0].get("enriched") or a.no_enrich):
                old = Contest.from_dict(prev[0])
                for s in c.sources:
                    old.add_source(s["name"], s["url"])
                old.aliases = [i for i in dict.fromkeys(old.all_ids + c.all_ids) if i != old.key]
                old.is_new, old.first_seen = False, prev[1]
                ready.append(old)
                continue
            c.is_new, c.first_seen, c.scraped_at = prev is None, prev[1] if prev else now, now
            c.attempts = prev[0].get("attempts", 0) if prev else 0
            # judge on listing text first: no need to visit pages of contests that are already out
            probe = deepcopy(c)
            apply_extraction(probe, [])
            if a.no_enrich or early_reason(probe, rules):
                ready.append(probe)
            else:
                todo.append(c)
        print(f"{len(items)} contests found; visiting {len(todo)} sponsor pages", flush=True)
        if todo:
            ready += enrich_all(todo, fetcher, a.workers, make_renderer(fetcher) if a.render else None)
        items = merge_all(ready)  # end dates are known now, so more duplicates can be matched

        today = date.today().isoformat()
        kept, dropped = [], []
        for c in items:
            c.excluded_reason = exclusion_reason(c, rules)
            if a.instant_only and not c.instant_win:
                c.excluded_reason = c.excluded_reason or "Not an instant win"
            if not a.include_expired and c.end_date and c.end_date < today:
                c.excluded_reason = "Already closed"
            (dropped if c.excluded_reason else kept).append(c)
        kept.sort(key=score, reverse=True)
        write_json(kept, os.path.join(a.out, "contests.json"))
        write_csv(kept, os.path.join(a.out, "contests.csv"))
        write_csv(dropped, os.path.join(a.out, "excluded.csv"))
        store.upsert(items)
        # the page lists everything still open, not only what the sites show today
        seen = {i for c in items for i in c.all_ids}
        earlier = [c for c in store.still_open(seen) if not exclusion_reason(c, rules) and (c.instant_win or not a.instant_only)]
        write_html(kept + earlier, os.path.join(a.out, "report.html"), dropped, store.new_since())

        listing_hosts = ("contestcanada", "contestgirl", "redflagdeals", "canadianfreestuff", "online-sweepstakes",
                         "sweetiessweeps", "freebieshark", "contestbee")
        cooling = fetcher.cooling()
        for host, why in fetcher.problems.items():
            if host not in cooling and any(h in host for h in listing_hosts):
                print(f"! {host}: a page failed to load ({why}); trying again next check")
        for host, until in cooling.items():
            if any(h in host for h in listing_hosts):
                print(f"! {host} blocked or rate-limited us; leaving it alone until {datetime.fromtimestamp(until):%b %d %H:%M}")
        print(f"Kept {len(kept)} ({sum(c.instant_win for c in kept)} instant win, {sum(c.is_new for c in kept)} new), "
              f"dropped {len(dropped)} in {time.time() - t0:.0f}s")
        for why, n in Counter(c.excluded_reason.split(":")[0].split(" (")[0] for c in dropped).most_common():
            print(f"    {n:>3}  {why}")
        if a.discord_webhook or a.discord_dry_run:
            print(notify(store, kept, a.discord_webhook, digest_hour=a.digest_hour, digest_size=a.digest_size,
                         alerts_per_day=a.alerts_per_day, digest_now=a.digest_now,
                         preview_path=os.path.join(a.out, "discord_preview.json") if a.discord_dry_run else None))
    finally:
        store.close()
        fetcher.close()


def main(argv=None):
    a = parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # a Windows log file may not be UTF-8
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    os.makedirs(a.out, exist_ok=True)
    if not a.monitor:
        try:
            run_once(a)
        except RuntimeError as e:
            print(f"! {e}")
            return 1
        return 0
    wait = max(a.interval, 15) * 60
    print(f"Monitoring every {wait // 60} minutes. Press Ctrl+C to stop.")
    try:
        while True:
            print(f"\n[{datetime.now():%Y-%m-%d %H:%M}] checking", flush=True)
            try:
                run_once(a)
            except Exception as e:  # one bad check must not end the monitor
                print(f"! check failed, will retry next time: {type(e).__name__}: {e}"[:300])
            a.digest_now = a.refresh = False
            sys.stdout.flush()
            time.sleep(wait + random.randint(0, 120))
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
