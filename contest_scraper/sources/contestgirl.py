"""ContestGirl.com Canadian listings.

ContestGirl obfuscates its outbound sponsor links and routes them through
/sweepstakes/, which its robots.txt disallows. We respect that: rows from
ContestGirl keep the listing data (title, blurb, restrictions, end date) and
get their sponsor URL only when the same contest is found on another source.
"""
from __future__ import annotations

import re
from datetime import date

from bs4 import BeautifulSoup

from ..extract import extract_excluded, extract_min_age, find_dates
from ..fetcher import LISTING_AGE
from ..models import Contest, cutoff_date

BASE = "https://www.contestgirl.com/contests/contests.pl"
FEEDS = {  # f param -> entry frequency
    "s": "single", "d": "daily", "w": "weekly", "m": "monthly", "o": "odd/other",
}


def _url(f: str, i: int, blog=False) -> str:
    b = "b" if blog else "nb"
    extra = f"&i={i}" if i else ""
    return f"{BASE}?f={f}&c=ca{extra}&b={b}&sort=p&ar=na&s=_"


def contestgirl(fetcher, limit=1000, since_days=3, instant_days=14, verbose=False) -> list[Contest]:
    cutoff = cutoff_date(since_days)
    jobs = [(f, freq, False) for f, freq in FEEDS.items()] + [("sdwmo", "varies (blog giveaway)", True)]
    feeds = []
    per_feed = max(10, -(-limit // len(jobs)))
    for f, freq, blog in jobs:
        out, got, i = [], 0, 0
        while got < per_feed:
            url = _url(f, i, blog)
            r = fetcher.get(url, max_age=LISTING_AGE)
            if not r.ok:
                if verbose:
                    print(f"  ! contestgirl {url}: {r.status or r.error}")
                break
            rows = _parse(r.text, url, freq)
            if not rows:
                break
            fresh = [c for c in rows if not c.posted_date or c.posted_date >= cutoff]
            out.extend(fresh)
            got += len(fresh)
            if len(fresh) < len(rows):  # newest first, so the rest is older
                break
            i += 10
            m = re.search(r"Contests \((\d+)\)", r.text)
            if m and i >= int(m.group(1)):
                break
        feeds.append(out)
    merged = []  # round-robin so every frequency feed is represented
    while any(feeds) and len(merged) < limit:
        for fd in feeds:
            if fd and len(merged) < limit:
                merged.append(fd.pop(0))
    return merged


def _parse(html: str, page_url: str, freq: str) -> list[Contest]:
    soup = BeautifulSoup(html, "lxml")
    rows = []
    for td in soup.select("td.padded"):
        a = td.select_one("b > a[href]")
        if not a:
            continue
        name = a.get_text(" ", strip=True)
        sponsor, _, title = name.partition("--")
        divs = td.find_all("div", recursive=False)
        blurb = divs[0].get_text(" ", strip=True) if divs else ""
        txt = td.get_text("\n", strip=True)
        restr = ""
        m = re.search(r"Restrictions:\s*\n?(.+)", txt)
        if m:
            restr = m.group(1).strip()
        end = posted = ""
        m = re.search(r"End Date:\s*\n?([^\n]+)", txt)
        if m:
            ds = find_dates(m.group(1))
            end = ds[0][0] if ds else ""
        m = re.search(r"posted on ([^\n]+)", txt)
        if m:
            ds = find_dates(m.group(1))
            posted = ds[0][0] if ds else ""
        cid = ""
        cm = td.select_one("a[href*='comment.pl?i=']")
        if cm:
            cid = re.search(r"i=(\d+)", cm["href"]).group(1)
        listing = f"https://www.contestgirl.com/contests/comment.pl?i={cid}" if cid else page_url
        c = Contest(title=name.replace("--", " - "), sponsor=sponsor.strip() if title else "",
                    source="ContestGirl", listing_url=listing, posted_date=posted, end_date=end,
                    entry_frequency=freq, listing_text=f"{blurb}\nRestrictions: {restr}")
        if end:
            c.date_sources["end_date"] = "listing"
        c.add_source("ContestGirl", listing)
        excl = extract_excluded(restr.replace("--", ". "))
        if re.search(r"open worldwide|US only|U\.S\. only", restr, re.I) and "canad" not in restr.lower():
            c.notes.append(f"Restrictions: {restr}")
        c.excluded_regions = excl
        c.min_age = extract_min_age(restr)
        c.eligibility = restr
        rows.append(c)
    return rows
