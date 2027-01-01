"""Low-noise Discord notifications.

* One digest a day: a single message with the best new contests, one short card each.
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
MAX_CARDS = 10    # Discord limits for one message
MAX_CHARS = 5900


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


def _esc(text: str) -> str:
    return re.sub(r"([\[\]*_`~|])", r"\\\1", text)


def _link(label: str, url: str) -> str:
    url = (url or "").replace(")", "%29").replace(" ", "%20")
    return f"[{label}]({url})" if url.startswith("http") and len(url) < 300 else ""


def _closes(c: Contest) -> str:
    left = days_left(c)
    if left is None:
        return "Not stated"
    d = date.fromisoformat(c.end_date)
    when = "today!" if left <= 0 else "tomorrow" if left == 1 else f"{left} days left"
    return f"{d:%b} {d.day}" + (f", {d.year}" if d.year != date.today().year else "") + f"\n{when}"


def _prizes(c: Contest) -> str:
    out = []
    if c.value_top:
        out.append(f"Top: ${c.value_top:,}")
    if c.num_prizes:
        out.append(f"{c.num_prizes:,} prize{'s' if c.num_prizes != 1 else ''}")
    return "\n".join(out) or "See rules"


def _entry(c: Contest) -> str:
    freq = {"single": "Once", "once": "Once"}.get((c.entry_frequency or "").lower(), (c.entry_frequency or "").capitalize())
    freq = "" if freq == "Other" else freq
    who = " ".join(FLAGS[r] for r in c.regions if r in FLAGS)
    if c.excluded_regions and "CA" in c.regions:
        who += " no " + "/".join(c.excluded_regions[:3])
    return "\n".join(x for x in (who, freq) if x) or "See rules"


_SHORT = [("Cloudflare CDN", "Cloudflare (no challenge)"), ("Cloudflare bot challenge", "Cloudflare bot check"),
          ("skill-testing", "skill question"), ("identity", "winner ID check"), ("SMS/phone", "phone verification"),
          ("receipt/PIN", "code/PIN check"), ("automated", "no bots"), ("email verification", "email verification"),
          ("IP/device", "one entry per device")]


def protections_text(c: Contest) -> str:
    """Two short lines: what the entry page uses, and what the rules ask for."""
    page, rules = [], []
    for p in c.protections:
        short = next((s for k, s in _SHORT if k in p), re.sub(r"^Rules: |\s*\((?!v\d).*\)$", "", p))
        (rules if p.startswith("Rules:") else page).append(short)
    notes = " ".join(c.notes)
    if not page:
        unseen = not c.contest_url or "contest page disallowed" in notes or "JavaScript-rendered" in notes
        page = ["couldn't check" if unseen else "none found"]
    out = "Page: " + ", ".join(dict.fromkeys(page))
    if rules:
        out += "\nRules: " + ", ".join(dict.fromkeys(rules))
    return out[:300]


def card(c: Contest, new: bool = False) -> dict:
    """One contest as a compact Discord card: title, prize, three quick facts, links."""
    title = re.sub(r"\s*[\[(](?:all canada|no \w\w\b|\w\w(?:[,/]\w\w)* only|canada)[^\])]*[\])]", "", c.title, flags=re.I).strip()
    title = title if len(title) <= 110 else title[:109].rsplit(" ", 1)[0] + "…"
    prize = c.summary.split(" · ")[0]
    plain = lambda t: re.sub(r"\W+", " ", t.lower()).strip()
    words = set(plain(re.sub(r"[\[(].*", "", prize)).split()) - {"win", "a", "an", "the", "and"}
    lines = []
    if prize.lower().startswith("win ") and words and len(words & set(plain(title).split())) < 0.8 * len(words):  # don't repeat the title
        lines.append(f"**{_esc(prize)}**")
    source = c.sources[0] if c.sources else {"name": "", "url": ""}
    enter = _link("Enter here", c.contest_url)
    links = [enter, _link("Official rules", c.rules_url), _link(source["name"], source["url"])]
    fields = [{"name": "📅 Closes", "value": _closes(c), "inline": True},
              {"name": "🏆 Prizes", "value": _prizes(c), "inline": True},
              {"name": "🎟️ Entry", "value": _entry(c), "inline": True},
              {"name": "🛡️ Protections", "value": protections_text(c), "inline": False},
              {"name": "\u200b", "value": "🔗 " + " · ".join(x for x in links if x), "inline": False}]
    if not any(links):
        fields.pop()
    embed = {"title": ("🆕 " if new else "") + ("⚡ " if c.instant_win else "🎁 ") + _esc(title), "color": 0xF1C40F if c.instant_win else 0x2ECC71, "fields": fields}
    url = c.contest_url or c.listing_url
    if url.startswith("http"):
        embed["url"] = url.replace(" ", "%20")
    if lines:
        embed["description"] = "\n".join(lines)
    return embed


def _size(e: dict) -> int:
    return len(e["title"]) + len(e.get("description", "")) + sum(len(f["name"]) + len(f["value"]) for f in e["fields"])


def digest_order(items: list[Contest], last_digest_at: str) -> tuple[list[Contest], set[str]]:
    """New finds since the last digest first (best first), then the rest by closing date, soonest first."""
    new = [c for c in items if last_digest_at and c.first_seen > last_digest_at]
    keys = {c.key for c in new}
    rest = sorted((c for c in items if c.key not in keys), key=lambda c: c.end_date or "9999")
    return new + rest, keys


def build(items: list[Contest], heading: str, new: set[str] = frozenset()) -> tuple[dict, list[Contest]]:
    """One message with a card per contest, in the order given; returns it with the contests that fitted."""
    used, cards, size = [], [], 0
    for c in items:
        e = card(c, c.key in new)
        if len(cards) == MAX_CARDS or size + _size(e) > MAX_CHARS:
            continue
        cards.append(e)
        size += _size(e)
        used.append(c)
    return {"username": "Contest Scout", "allowed_mentions": {"parse": []}, "content": f"## {heading}", "embeds": cards}, used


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


def notify(store, kept: list[Contest], webhook: str, *, digest_hour=9, digest_size=8, alerts_per_day=5,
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
        # a digest sent before times were recorded counts as the end of that day
        since = store.meta("last_digest_at") or (last + "T23:59:59" if last else "")
        picked, new = digest_order(pool[:digest_size], since)
        msg, used = build(picked, f"Top contests · {now:%b} {now.day}", new)
        kind = "digest"
    else:
        left = alerts_per_day - int(store.meta("alerts:" + today, "0"))
        urgent = [c for c in pool if is_urgent(c)][:max(left, 0)]
        if not urgent:
            return f"Discord: nothing urgent ({len(pool)} waiting for the daily digest)"
        msg, used = build(urgent, "New instant win" if all(c.instant_win for c in urgent) else "Worth entering now")
        kind = "alert"
    if preview_path:
        with open(preview_path, "w", encoding="utf-8") as f:
            json.dump(msg, f, ensure_ascii=False, indent=2)
        return f"Discord preview: 1 {kind} with {len(used)} contests → {preview_path}"
    _post(webhook, msg)
    store.mark_notified(used)
    if kind == "digest":
        store.set_meta("last_digest", today)
        store.set_meta("last_digest_at", now.isoformat(timespec="seconds"))
    else:
        store.set_meta("alerts:" + today, int(store.meta("alerts:" + today, "0")) + len(used))
    return f"Discord: sent 1 {kind} with {len(used)} contests"
