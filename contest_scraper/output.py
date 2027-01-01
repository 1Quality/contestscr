from __future__ import annotations

import csv
import json
import os
import re
import sqlite3
from datetime import datetime, timedelta

from .models import Contest

CSV_FIELDS = [
    "summary", "excluded_reason", "title", "regions", "instant_win", "value_top", "value_total", "purchase", "hard", "sponsor", "start_date", "end_date", "draw_date", "num_prizes",
    "prizes", "entry_frequency", "entry_methods", "entry_steps", "eligibility", "min_age", "excluded_regions",
    "skill_testing_question", "protections", "platforms", "rules_found", "rules_url",
    "contest_url", "listing_url", "sources", "posted_date", "is_new", "first_seen", "id", "notes", "date_sources", "scraped_at",
]


def _flat(v):
    if isinstance(v, list):
        return " | ".join(s["name"] + ": " + s["url"] if isinstance(s, dict) else str(s) for s in v)
    if isinstance(v, dict):
        return json.dumps(v)
    return "" if v is None else v


def write_json(items: list[Contest], path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump([c.to_dict() for c in items], f, ensure_ascii=False, indent=2)


def write_csv(items: list[Contest], path: str) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        for c in items:
            w.writerow({k: _flat(v) for k, v in c.to_dict().items()})


class Store:
    """SQLite memory: what was collected, what was posted to Discord, and when."""

    def __init__(self, path: str):
        self.db = sqlite3.connect(path, timeout=30)
        self.db.execute("""CREATE TABLE IF NOT EXISTS contests (
            id TEXT PRIMARY KEY, title TEXT, end_date TEXT, instant_win INTEGER, contest_url TEXT,
            first_seen TEXT, last_seen TEXT, notified_at TEXT, data TEXT)""")
        self.db.execute("CREATE TABLE IF NOT EXISTS aliases (id TEXT PRIMARY KEY, canonical TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def meta(self, k: str, default: str = "") -> str:
        row = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return row[0] if row else default

    def set_meta(self, k: str, v) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (k, str(v)))
        self.db.commit()

    def get(self, cid: str) -> tuple[dict, str] | None:
        """(stored data, first_seen) for an id or any duplicate merged into it."""
        q = "SELECT data, first_seen FROM contests WHERE id=?"
        row = self.db.execute(q, (cid,)).fetchone()
        alias = self.db.execute("SELECT canonical FROM aliases WHERE id=?", (cid,)).fetchone()
        if alias:
            row = self.db.execute(q, (alias[0],)).fetchone() or row
        return (json.loads(row[0]), row[1]) if row else None

    def upsert(self, items: list[Contest]) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        for c in items:
            self.db.execute(
                "INSERT INTO contests (id,title,end_date,instant_win,contest_url,first_seen,last_seen,data) VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET title=excluded.title, end_date=excluded.end_date, instant_win=excluded.instant_win,"
                " contest_url=excluded.contest_url, last_seen=excluded.last_seen, data=excluded.data",
                (c.key, c.title, c.end_date, int(c.instant_win), c.contest_url, c.first_seen or now, now, json.dumps(c.to_dict())))
            self.db.executemany("INSERT OR REPLACE INTO aliases VALUES (?,?)", [(x, c.key) for x in c.aliases])
        self.db.commit()

    def new_since(self) -> str:
        """Contests first seen after this count as new: the last 24 hours, but not the very first check."""
        first = self.db.execute("SELECT MIN(first_seen) FROM contests").fetchone()[0]
        if not first:
            return "9999"
        hour = timedelta(hours=1)
        return max(datetime.now() - 24 * hour, datetime.fromisoformat(first) + hour).isoformat(timespec="seconds")

    def still_open(self, seen: set[str]) -> list[Contest]:
        """Contests found earlier that have scrolled off the sites' latest posts but have not closed."""
        now = datetime.now()
        rows = self.db.execute("SELECT data, first_seen FROM contests WHERE end_date>=? OR (end_date='' AND last_seen>=?)",
                               (now.date().isoformat(), (now - timedelta(days=14)).isoformat())).fetchall()
        out = []
        for data, first in rows:
            c = Contest.from_dict(json.loads(data))
            if not seen.intersection(c.all_ids):
                c.first_seen, c.is_new = first, False
                out.append(c)
        return out

    def was_notified(self, c: Contest) -> bool:
        marks = ",".join("?" * len(c.all_ids))
        return bool(self.db.execute(f"SELECT 1 FROM contests WHERE notified_at IS NOT NULL AND id IN ({marks})", c.all_ids).fetchone())

    def notified_active(self) -> list[Contest]:
        today = datetime.now().date().isoformat()
        rows = self.db.execute("SELECT data FROM contests WHERE notified_at IS NOT NULL AND (end_date='' OR end_date>=?)", (today,))
        return [Contest.from_dict(json.loads(r[0])) for r in rows]

    def mark_notified(self, items: list[Contest]) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        self.db.executemany("UPDATE contests SET notified_at=? WHERE id=?", [(now, c.key) for c in items])
        self.db.commit()


def _page_row(c: Contest, new_since: str) -> dict:
    """Only what the page shows; it may be public, so no raw scraped text beyond short excerpts."""
    from .notify import protections_text
    clip = lambda t, n: t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"
    prize = c.summary.split(" · ")[0]
    plain = lambda t: " ".join(re.findall(r"\w+", t.lower()))
    freq = {"single": "Once", "once": "Once", "other": ""}.get(c.entry_frequency.lower(), c.entry_frequency.capitalize())
    who = " and ".join({"CA": "Canada", "US": "US"}.get(r, r) for r in c.regions) or "See rules"
    if c.excluded_regions and "CA" in c.regions:
        who += " (not " + ", ".join(c.excluded_regions) + ")"
    return {"title": c.title, "sponsor": c.sponsor, "win": "" if not prize.startswith("Win ") or plain(prize) in plain(c.title) else prize,
            "url": c.contest_url, "rules": c.rules_url, "src": c.sources[:3], "end": c.end_date, "start": c.start_date, "draw": c.draw_date,
            "posted": c.posted_date, "top": c.value_top, "n": c.num_prizes or 0, "iw": c.instant_win, "regs": c.regions,
            "not": c.excluded_regions, "who": who, "freq": freq, "prot": protections_text(c),
            "prizes": clip(c.prizes or "", 350), "steps": [clip(x, 180) for x in c.entry_steps[:3]],
            "isnew": bool(new_since and c.first_seen > new_since)}


def write_html(items: list[Contest], path: str, dropped: list[Contest] = (), new_since: str = "") -> None:
    data = {"built": datetime.now().astimezone().isoformat(timespec="seconds"),
            "items": [_page_row(c, new_since) for c in items],
            "dropped": [{"title": c.title, "url": c.contest_url or c.listing_url, "why": c.excluded_reason}
                        for c in sorted(dropped, key=lambda c: c.excluded_reason) if c.excluded_reason != "Already closed"]}
    with open(os.path.join(os.path.dirname(__file__), "page.html"), encoding="utf-8") as f:
        page = f.read()
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    with open(path, "w", encoding="utf-8") as f:
        f.write(page.replace("__DATA__", blob, 1))
