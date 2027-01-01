"""Low-noise Discord notifications.

* One digest a day: a single message with the best new contests, one line each.
* Immediate alerts only for contests found in this very check: instant wins and big prizes closing within 2 days,
  batched into one message per check and capped per day.
* A contest is never posted twice, even if another site lists it later.
"""
from __future__ import annotations

import json
import math
import re
import time
from datetime import date, datetime

import requests

from .enrich import same_contest
from .filters import worth_notifying
from .judge import BIG_ITEM
from .models import Contest

FLAGS = {"CA": "🇨🇦", "US": "🇺🇸"}
MAX_DESC = 3900  # Discord allows 4096 characters in an embed description


def days_left(c: Contest) -> int | None:
    return (date.fromisoformat(c.end_date) - date.today()).days if c.end_date else None


def score(c: Contest) -> float:
    s = 2 * math.log10(max(c.value_total, 10))
    if c.instant_win:
        s += 3
    if BIG_ITEM.search(c.title + " " + c.summary):
        s += 1.5
    left = days_left(c)
    if left is not None and left <= 3:
        s += 1
    if c.purchase == "no purchase necessary":
        s += 0.5
    return s + 0.5 * (len({x["name"] for x in c.sources}) - 1)


def is_urgent(c: Contest) -> bool:
    if not c.is_new:
        return False  # older finds wait for the digest
    left = days_left(c)
    return c.instant_win or (left is not None and left <= 2 and c.value_total >= 1000)


def line(c: Contest) -> str:
    text = re.sub(r"([\[\]*_`~|])", r"\\\1", c.summary)
    flags = "".join(FLAGS.get(r, "") for r in c.regions)
    url = (c.contest_url or c.listing_url).replace(")", "%29").replace(" ", "%20")
    extra = []
    if c.entry_frequency in ("daily", "hourly", "weekly"):
        extra.append(f"enter {c.entry_frequency}")
    if c.purchase == "free entry available":
        extra.append("free entry available")
    if c.excluded_regions and "CA" in c.regions:
        extra.append("no " + "/".join(c.excluded_regions[:4]))
    if c.rules_url.startswith("http") and len(c.rules_url) < 200:
        extra.append(f"[rules]({c.rules_url.replace(')', '%29')})")
    return f"{flags} **[{text}]({url})**" + (f"\n-# {' · '.join(extra)}" if extra else "")


def build(items: list[Contest], title: str, color: int) -> tuple[dict, list[Contest]]:
    """One message; returns it with the contests that fitted."""
    used, parts, size = [], [], 0
    for head, group in (("### ⚡ Instant wins", [c for c in items if c.instant_win]),
                        ("### 🎁 Contests", [c for c in items if not c.instant_win])):
        first = True
        for c in group:
            chunk = (head + "\n" if first else "") + line(c)
            if size + len(chunk) + 1 > MAX_DESC:
                continue
            parts.append(chunk)
            size += len(chunk) + 1
            used.append(c)
            first = False
    return {"username": "Contest Scout", "allowed_mentions": {"parse": []},
            "embeds": [{"title": title, "description": "\n".join(parts), "color": color}]}, used


def _post(url: str, msg: dict) -> None:
    status = "no response"
    for _ in range(5):
        try:
            r = requests.post(url, json=msg, timeout=20)
        except requests.RequestException as e:
            # never echo the exception: it contains the secret webhook URL
            raise RuntimeError(f"Discord unreachable ({type(e).__name__})") from None
        if r.ok:
            return
        status = str(r.status_code)
        if r.status_code != 429:
            break
        try:
            wait = float(r.json().get("retry_after", 2))
        except (ValueError, AttributeError):
            wait = 5
        time.sleep(min(wait, 30) + 0.25)
    raise RuntimeError(f"Discord rejected the message (HTTP {status})")


def notify(store, kept: list[Contest], webhook: str, *, digest_hour=9, digest_size=12, alerts_per_day=5,
           digest_now=False, preview_path=None) -> str:
    """Apply the anti-spam policy once. Returns a line for the log."""
    already = store.notified_active()
    pool = []
    for c in kept:
        if not worth_notifying(c) or store.was_notified(c):
            continue
        if any(same_contest(c, p) for p in already):
            store.mark_notified([c])  # posted earlier through another site
            continue
        pool.append(c)
    pool.sort(key=score, reverse=True)

    now, today = datetime.now(), date.today().isoformat()
    last = store.meta("last_digest")
    due = digest_now or not last or (last < today and now.hour >= digest_hour)
    if due and pool:
        msg, used = build(pool[:digest_size], f"Top contests · {now:%b} {now.day}", 0x2ECC71)
        kind = "digest"
    else:
        left = alerts_per_day - int(store.meta("alerts:" + today, "0"))
        urgent = [c for c in pool if is_urgent(c)][:max(left, 0)]
        if not urgent:
            return f"Discord: nothing urgent ({len(pool)} waiting for the daily digest)"
        msg, used = build(urgent, "New instant win" if all(c.instant_win for c in urgent) else "Worth entering now", 0xF1C40F)
        kind = "alert"
    if preview_path:
        with open(preview_path, "w", encoding="utf-8") as f:
            json.dump(msg, f, ensure_ascii=False, indent=2)
        return f"Discord preview: 1 {kind} with {len(used)} contests → {preview_path}"
    _post(webhook, msg)
    store.mark_notified(used)
    if kind == "digest":
        store.set_meta("last_digest", today)
    else:
        store.set_meta("alerts:" + today, int(store.meta("alerts:" + today, "0")) + len(used))
    return f"Discord: sent 1 {kind} with {len(used)} contests"
