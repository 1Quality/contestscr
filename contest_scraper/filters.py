"""Exclusion filters. Each returns a readable reason; everything dropped is listed in excluded.csv."""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

from .extract import normalize, sentences
from .judge import BIG_ITEM, OPTIONAL, junk_reason
from .models import Contest

SOCIAL_HOSTS = re.compile(r"(?:^|\.)(instagram\.com|instagr\.am|facebook\.com|fb\.com|fb\.me|fb\.watch|m\.me|"
                          r"twitter\.com|x\.com|t\.co|tiktok\.com|threads\.net)$", re.I)
_SOCIAL_RE = re.compile(r"(?i:\b(?:instagram|facebook|twitter|tiktok)\b)|\bThreads\b|\bIG\b|\bFB\b|\bX\b(?= ?(?:post|account|page|\(formerly))")
_ACTION = re.compile(r"\b(follow|like|comment|tag|share|repost|retweet|dm|direct message|reply|enter|entry|entries|participate)\b", re.I)
_CONTESTY = re.compile(r"\b(enter|entry|entries|to win|giveaway|contest|sweepstakes|participate|comment|tag)\b", re.I)

# "enter on Facebook or by email": social media is not the only way in
_OTHER_WAY = re.compile(r"\bor (?:by |via |through |on |at )?(?:sending|e-?mail|online|(?:our|the|their) (?:web ?)?site)", re.I)


@dataclass
class Rules:
    min_value: int = 500          # total prize pool for ordinary contests
    min_instant_value: int = 100  # total prize pool for instant wins
    min_top_prize: int = 25       # best single prize must be worth at least this
    allow_social: bool = False
    allow_gleam: bool = False
    allow_purchase: bool = False
    allow_hard: bool = False
    allow_junk: bool = False
    region: str = "both"


def social_reason(c: Contest) -> str:
    host = urlparse(c.contest_url or "").netloc.lower()
    if host and SOCIAL_HOSTS.search(host):
        return f"entry link is on {host.removeprefix('www.')}"
    for f in c.flags:
        if f.startswith("social:"):
            return f"listed under {f[7:]}"
    m = _SOCIAL_RE.search(c.title or "")
    if m:
        return f"title mentions {m.group(0)}"
    for where, sents in (("entry steps", c.entry_steps), ("listing", sentences(normalize((c.listing_text or "")[:2000])))):
        for s in sents:
            if _SOCIAL_RE.search(s) and not OPTIONAL.search(s) and not _OTHER_WAY.search(s) and _ACTION.search(s) and _CONTESTY.search(s):
                return f'{where}: "{s[:140]}"'
    return ""


def gleam_reason(c: Contest) -> str:
    if any("gleam.io" in (u or "").lower() for u in (c.contest_url, c.rules_url)):
        return "link is on gleam.io"
    if "Gleam" in c.platforms:
        return "Gleam widget on the contest page"
    if re.search(r"gleam\.io|\b(?:via|on|through|using) gleam\b|\bGleam\b", c.listing_text or ""):
        return "listing mentions Gleam"
    return ""


def early_reason(c: Contest, r: Rules) -> str:
    """Checks that listing text alone can settle (used before visiting any sponsor page)."""
    if not r.allow_gleam and (x := gleam_reason(c)):
        return "Gleam: " + x
    if not r.allow_social and (x := social_reason(c)):
        return "Social media required: " + x
    if not r.allow_hard and c.hard:
        return "Hard to enter: " + ", ".join(c.hard)
    return ""


def exclusion_reason(c: Contest, r: Rules) -> str:
    if x := early_reason(c, r):
        return x
    if r.region != "both" and c.regions and r.region.upper() not in c.regions:
        return f"Region: open to {'/'.join(c.regions)} only"
    if not r.allow_purchase and c.receipt:
        return "Receipt needed (no simple online free entry)"
    if not r.allow_purchase and c.purchase == "required":
        return "Purchase required (no free entry found)"
    if not r.allow_junk:
        item = junk_reason(" ".join([c.title, c.summary, (c.listing_text or "")[:600]]), c.value_top)
        if item:
            return f"Low-quality prize: {item}"
    if c.value_total and not BIG_ITEM.search(c.title + " " + c.summary):
        floor = r.min_instant_value if c.instant_win else r.min_value
        if c.value_total < floor:
            return f"Low value: ${c.value_total:,} total (minimum ${floor:,})"
        if c.value_top and c.value_top < r.min_top_prize:
            return f"Low value: best prize is only ${c.value_top:,}"
    return ""


def worth_notifying(c: Contest) -> bool:
    """Discord only gets contests whose value is stated or obviously high."""
    return bool(c.value_total or BIG_ITEM.search(c.title + " " + c.summary))
