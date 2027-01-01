from __future__ import annotations

import hashlib
import re
from datetime import date, timedelta
from dataclasses import asdict, dataclass, field, fields
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


@dataclass
class Contest:
    title: str
    source: str                      # aggregator that first produced this row
    listing_url: str = ""            # aggregator page for the contest
    contest_url: str = ""            # sponsor / entry page
    sponsor: str = ""
    sources: list = field(default_factory=list)   # [{"name":..., "url":...}]

    # dates (ISO yyyy-mm-dd)
    posted_date: str = ""
    start_date: str = ""
    end_date: str = ""
    draw_date: str = ""
    draw_dates: list = field(default_factory=list)
    date_sources: dict = field(default_factory=dict)  # field -> "rules" | "listing" | "landing"

    # prizes
    num_prizes: int | None = None
    prize_tiers: list = field(default_factory=list)
    prizes: str = ""
    prize_value: str = ""            # largest $ value seen (ARV / "worth")

    # entry
    receipt: bool = False  # entering takes a receipt and there is no simple online free entry
    entry_frequency: str = ""
    entry_methods: list = field(default_factory=list)
    entry_steps: list = field(default_factory=list)
    instant_win: bool = False
    instant_win_evidence: str = ""
    purchase_required: str = ""      # "no (NOPN)" | "yes" | ""
    skill_testing_question: bool = False

    # eligibility
    eligibility: str = ""
    min_age: str = ""
    excluded_regions: list = field(default_factory=list)

    # rules + protections
    rules_url: str = ""
    rules_found: bool = False
    protections: list = field(default_factory=list)
    platforms: list = field(default_factory=list)

    summary: str = ""                # one line, prize first
    value_top: int = 0               # best single prize, $
    value_total: int = 0             # whole prize pool, $
    purchase: str = ""               # required | free entry available | no purchase necessary | ""
    hard: list = field(default_factory=list)
    home_region: str = "CA"          # the source's own country
    regions: list = field(default_factory=list)   # CA / US
    flags: list = field(default_factory=list)
    aliases: list = field(default_factory=list)   # ids of duplicates merged into this one
    enriched: bool = False
    attempts: int = 0
    schema: int = 0
    first_seen: str = ""
    is_new: bool = False
    excluded_reason: str = ""
    listing_text: str = ""
    notes: list = field(default_factory=list)
    scraped_at: str = ""

    @property
    def key(self) -> str:
        base = normalize_url(self.contest_url) or ("title:" + norm_title(self.title))
        return hashlib.sha1(base.encode()).hexdigest()[:12]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["id"] = self.key
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Contest":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})

    @property
    def all_ids(self) -> list[str]:
        return list(dict.fromkeys([self.key, *self.aliases]))

    def add_source(self, name: str, url: str) -> None:
        if not any(s["name"] == name and s["url"] == url for s in self.sources):
            self.sources.append({"name": name, "url": url})


_TRACKING = re.compile(r"^(utm_|fbclid|gclid|mc_|ref$|source$|_ga)", re.I)


def normalize_url(url: str) -> str:
    if not url:
        return ""
    p = urlparse(url.strip())
    if not p.netloc:
        return ""
    q = [(k, v) for k, v in parse_qsl(p.query) if not _TRACKING.match(k)]
    host = p.netloc.lower().removeprefix("www.")
    path = p.path.rstrip("/") or "/"
    return urlunparse(("https", host, path, "", urlencode(q), ""))


SCHEMA = 8  # bump when extraction changes so stored rows are re-processed


def cutoff_date(days: int) -> str:
    return (date.today() - timedelta(days=days)).isoformat()


def clean_url(url: str) -> str:
    """Drop tracking parameters (utm_*, fbclid, ...) but keep the URL otherwise intact."""
    if not url:
        return url
    p = urlparse(url.strip())
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not _TRACKING.match(k)]
    return urlunparse((p.scheme, p.netloc, p.path, p.params, urlencode(q), p.fragment))


_STOP = {"the", "a", "an", "to", "win", "contest", "giveaway", "sweepstakes", "and", "of", "for",
         "enter", "chance", "your", "with", "in", "on", "s", "canada", "canadian"}


def norm_title(t: str) -> str:
    words = re.findall(r"[a-z0-9]+", (t or "").lower())
    return " ".join(w for w in words if w not in _STOP)
