"""WordPress REST API sources: ContestCanada.net and CanadianFreeStuff.com.

Both sites expose /wp-json/wp/v2/posts publicly, so we use the API
instead of scraping list pages.
"""
from __future__ import annotations

import html as htmllib
import re
from datetime import date
from urllib.parse import urlencode, urlparse

from bs4 import BeautifulSoup

from ..extract import detect_instant_win, extract_excluded, find_dates, html_to_text
from ..fetcher import LISTING_AGE
from ..models import Contest, cutoff_date

SOCIAL = re.compile(r"facebook\.com|instagram\.com|twitter\.com|//(?:www\.)?x\.com|tiktok\.com|pinterest\.|youtube\.com|tiktok\.com|"
                    r"landingmail\.com|play\.google\.com|apps\.apple\.com|linkedin\.com|amzn\.|amazon\.", re.I)


def _posts(fetcher, base: str, params: dict, limit: int, verbose=False) -> list[dict]:
    out, page = [], 1
    while len(out) < limit:
        q = dict(params, per_page=min(100, limit), page=page,
                 _fields="id,date,link,title,content,categories,tags")
        r = fetcher.get(f"{base}/wp-json/wp/v2/posts?{urlencode(q)}", max_age=LISTING_AGE)
        if not r.ok:
            if verbose:
                print(f"  ! {base} API page {page}: {r.status or r.error}")
            break
        try:
            batch = r.json()
        except ValueError:
            break
        if not batch:
            break
        out.extend(batch)
        if len(batch) < q["per_page"]:
            break
        page += 1
    return out[:limit]


def _since(days: int) -> str:
    return cutoff_date(days) + "T00:00:00"


def pick_links(html: str, own_host: str) -> tuple[str, str]:
    """(entry link, rules link) from a post body."""
    own = own_host.removeprefix("www.")
    entry, rules, social = [], "", ""
    for a in BeautifulSoup(html, "lxml").find_all("a", href=True):
        h = a["href"].strip()
        host, text = urlparse(h).netloc, a.get_text(" ", strip=True).lower()
        if not host or own in host:
            continue
        if SOCIAL.search(h):
            if re.search(r"instagram|facebook|twitter|x\.com|tiktok", h):
                social = social or h
            continue
        if re.search(r"rules|terms|r[èe]glement", text + " " + h, re.I):
            rules = rules or h
        else:
            score = 2 * bool(re.search(r"enter|play|click here", text)) + bool(
                re.search(r"sweep|promo|instant|game|contest|giveaway|win", h, re.I))
            entry.append((-score, len(entry), h))
    return (min(entry)[2] if entry else rules or social), rules


# ------------------------------------------------------------ ContestCanada

CC = "https://www.contestcanada.net"
CC_EXPIRED, CC_NEWS, CC_BLOGROLL, CC_INSTAGRAM = 205, 5, 14, 202


def contestcanada(fetcher, limit=1000, since_days=3, instant_days=14, verbose=False) -> list[Contest]:
    params = {"categories_exclude": f"{CC_EXPIRED},{CC_NEWS},{CC_BLOGROLL}", "after": _since(since_days)}
    posts = _posts(fetcher, CC, params, limit, verbose)
    # extra pass for instant-win posts that may be older than the window
    seen = {p["id"] for p in posts}
    for p in _posts(fetcher, CC, {"categories_exclude": f"{CC_EXPIRED}", "search": "instant win",
                                  "after": _since(max(since_days, instant_days))}, 100, verbose):
        if p["id"] not in seen and detect_instant_win(p["title"]["rendered"] + " " + html_to_text(p["content"]["rendered"])):
            posts.append(p)
    out = []
    for p in posts:
        title = htmllib.unescape(p["title"]["rendered"])
        body = html_to_text(p["content"]["rendered"])
        posted = p["date"][:10]
        c = Contest(title=title, source="ContestCanada", listing_url=p["link"], posted_date=posted,
                    listing_text=body)
        c.add_source("ContestCanada", p["link"])
        if CC_INSTAGRAM in p.get("categories", []):
            c.flags.append("social:ContestCanada 'Instagram Contests'")
        if "/us.png" in p["content"]["rendered"]:
            c.regions = ["CA", "US"]
        m = re.search(r"Entry Frequency:\s*([^\n]+)", body)
        if m:
            c.entry_frequency = m.group(1).strip().lower()
        m = re.search(r"Not open to:\s*([^\n]+)", body)
        if m:
            c.excluded_regions = [x.strip().upper() for x in re.split(r"[,/ ]+", m.group(1)) if x.strip()]
        ref = date.fromisoformat(posted)
        if re.search(r"ends (?:at|by|tonight|today)|ends at midnight", body, re.I):
            c.end_date, c.date_sources["end_date"] = posted, "listing"
        else:
            m = re.search(r"(?:ends?|closes?|deadline)[^.\n]{0,40}", body, re.I)
            ds = find_dates(m.group(0), ref) if m else []
            if ds:
                c.end_date, c.date_sources["end_date"] = ds[0][0], "listing"
        # outbound sponsor link lives only on the HTML page
        r = fetcher.get(p["link"])
        if r.ok:
            soup = BeautifulSoup(r.text, "lxml")
            a = soup.select_one("p.cc-contest-link a[href]") or soup.select_one(".entry-content a[rel*=nofollow][href^=http]")
            if a:
                c.contest_url = a["href"].strip()
        out.append(c)
    return out


# ------------------------------------------------------------ CanadianFreeStuff

CFS = "https://www.canadianfreestuff.com"
CFS_INSTANT = 39747
CFS_CATS = [21, 39747, 37328, 37330, 39739, 39740, 39752, 40135, 39743, 39741]


def canadianfreestuff(fetcher, limit=1000, since_days=3, instant_days=14, verbose=False) -> list[Contest]:
    posts = _posts(fetcher, CFS, {"categories": ",".join(map(str, CFS_CATS)), "after": _since(since_days)}, limit, verbose)
    seen = {p["id"] for p in posts}
    posts += [p for p in _posts(fetcher, CFS, {"categories": CFS_INSTANT, "after": _since(max(since_days, instant_days))},
                                limit, verbose) if p["id"] not in seen]
    out = []
    for p in posts:
        title = htmllib.unescape(p["title"]["rendered"])
        html = p["content"]["rendered"]
        body = html_to_text(html)
        c = Contest(title=title, source="CanadianFreeStuff", listing_url=p["link"],
                    posted_date=p["date"][:10], listing_text=body[:4000])
        c.add_source("CanadianFreeStuff", p["link"])
        if CFS_INSTANT in p.get("categories", []):
            c.instant_win, c.instant_win_evidence = True, "listed in CanadianFreeStuff 'Instant Win' category"
        c.contest_url, c.rules_url = pick_links(html, "canadianfreestuff.com")
        excl = extract_excluded(body)
        if excl:
            c.excluded_regions = excl
        out.append(c)
    return out
