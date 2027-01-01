"""RedFlagDeals Contests forum (forums.redflagdeals.com/contests-f34/).

Thread titles follow the forum's posting format:
    YYYY/MM/DD | Sponsor/Contest | how to enter / restrictions | prize
and the first post usually carries the contest link (a.postlink).
"""
from __future__ import annotations

import re
from datetime import date

from bs4 import BeautifulSoup

from ..extract import extract_excluded, find_dates
from ..fetcher import LISTING_AGE
from ..models import Contest, cutoff_date

FORUM = "https://forums.redflagdeals.com/contests-f34/"
ROOT = "https://forums.redflagdeals.com"
PREFIX_FREQ = {"daily": "daily", "hourly": "hourly", "weekly": "weekly", "monthly": "monthly",
               "once": "single", "other": "other"}


def redflagdeals(fetcher, limit=1000, since_days=3, instant_days=14, verbose=False, max_pages=15) -> list[Contest]:
    cutoff = cutoff_date(since_days)
    out, page, quiet = [], 1, 0
    # threads are ordered by latest reply, so page until two pages in a row have no new thread
    while len(out) < limit and page <= max_pages and quiet < 2:
        found = 0
        url = FORUM if page == 1 else f"{FORUM}{page}/"
        r = fetcher.get(url, max_age=LISTING_AGE)
        if not r.ok:
            if verbose:
                print(f"  ! rfd {url}: {r.status or r.error}")
            break
        soup = BeautifulSoup(r.text, "lxml")
        items = soup.select("li.row.topic")
        if not items:
            break
        for li in items:
            if "sticky" in (li.get("class") or []) or li.select_one(".locked"):
                continue
            a = li.select_one("a.topic_title_link")
            if not a:
                continue
            title = a.get_text(" ", strip=True)
            link = ROOT + a["href"]
            pre = li.select_one("a.topic_prefix_link")
            prefix = pre.get_text(strip=True).lower() if pre else ""
            ft = li.select_one(".first-post-time")
            posted_ds = find_dates(ft.get_text(" ", strip=True)) if ft else []
            posted = posted_ds[0][0] if posted_ds else ""
            if posted and posted < cutoff:
                continue
            found += 1
            score = li.select_one(".total_count")
            replies = li.select_one(".posts")
            clean = re.sub(r"^20[\d?]{2}(?:[/-][\d?]{1,2}[/-][\d?]{1,2})?(?:\s+\d{1,2}:?\d{0,2}\s*(?:[ap]m)?\s*(?:[EPMC][SD]?T)?)?\s*[-|:]?\s*", "", title, flags=re.I)
            c = Contest(title=clean or title, source="RedFlagDeals", listing_url=link, posted_date=posted,
                        entry_frequency=PREFIX_FREQ.get(prefix, prefix))
            c.add_source("RedFlagDeals", link)
            _parse_title(c, title, posted)
            if score:
                c.notes.append(f"RFD score {score.get_text(strip=True)}, replies {replies.get_text(strip=True) if replies else '?'}")
            out.append(c)
            if len(out) >= limit:
                break
        quiet = 0 if found else quiet + 1
        page += 1
    for c in out:
        _first_post(fetcher, c)
    return out


def _parse_title(c: Contest, title: str, posted: str) -> None:
    parts = [p.strip() for p in title.split("|")]
    if parts and re.match(r"^20[\d?]{2}([/-][\d?]{1,2}[/-][\d?]{1,2})?", parts[0]):
        d = re.match(r"^(20\d\d)[/-](\d{1,2})[/-](\d{1,2})", parts[0])
        if d:
            try:
                c.end_date = date(int(d.group(1)), int(d.group(2)), int(d.group(3))).isoformat()
                c.date_sources["end_date"] = "listing"
            except ValueError:
                pass
        parts = parts[1:]
    if parts:
        c.sponsor = re.sub(r"^\d{1,2}:\d{2}\s*(?:[ap]m)?\s*(?:[EPMC]T)?\s*", "", parts[0], flags=re.I)
    if len(parts) >= 2:
        c.prizes = parts[-1]
    c.excluded_regions = extract_excluded(title)
    c.listing_text = title


def _first_post(fetcher, c: Contest) -> None:
    r = fetcher.get(c.listing_url)
    if not r.ok:
        return
    soup = BeautifulSoup(r.text, "lxml")
    post = soup.select_one(".post_content")
    if not post:
        return
    text = post.get_text("\n", strip=True)
    c.listing_text = (c.title + "\n" + text)[:4000]
    for a in post.select("a.postlink[href], a[href^=http]"):
        h = a["href"]
        if "redflagdeals.com" in h:
            continue
        if re.search(r"rules|terms|r[èe]glement", (a.get_text(" ", strip=True) + h), re.I):
            c.rules_url = c.rules_url or h
        elif not c.contest_url:
            c.contest_url = h
    if c.excluded_regions == []:
        c.excluded_regions = extract_excluded(text)
