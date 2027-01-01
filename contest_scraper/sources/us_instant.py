"""US instant-win feeds, read through each site's public WordPress API."""
from __future__ import annotations

import html as htmllib
import re
from urllib.parse import urlparse

from ..extract import find_dates, html_to_text
from ..models import Contest
from .wordpress import _posts, _since, pick_links

SITES = {  # name: (base url, instant-win category ids)
    "OnlineSweepstakes": ("https://www.online-sweepstakes.com", "13"),
    "SweetiesSweeps": ("https://www.sweetiessweeps.com", "8,11752"),
    "FreebieShark": ("https://www.freebieshark.com", "101"),
    "ContestBee": ("https://www.contestbee.com", "77"),
}


def _make(name: str):
    base, cats = SITES[name]

    def collect(fetcher, limit=1000, since_days=3, instant_days=14, verbose=False) -> list[Contest]:
        out = []
        for p in _posts(fetcher, base, {"categories": cats, "after": _since(max(since_days, instant_days))}, limit, verbose):
            html = p["content"]["rendered"]
            body = html_to_text(html)[:5000]
            c = Contest(title=htmllib.unescape(p["title"]["rendered"]), source=name, listing_url=p["link"],
                        posted_date=p["date"][:10], listing_text=body, home_region="US",
                        instant_win=True, instant_win_evidence=f"{name} instant-win category")
            c.add_source(name, p["link"])
            c.contest_url, c.rules_url = pick_links(html, urlparse(base).netloc)
            m = re.search(r"\b(?:end date|ends?|ending|expires?)\b\W{0,4}(?:on )?([^\n]{4,40})", body, re.I)
            ds = find_dates(m.group(1)) if m else []
            if ds:
                c.end_date, c.date_sources["end_date"] = ds[0][0], "listing"
            out.append(c)
        return out
    return collect


US_SOURCES = {n.lower(): _make(n) for n in SITES}
