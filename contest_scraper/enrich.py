from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from . import extract as ex
from . import protections as pr
from .judge import hard_reasons, purchase_status, receipt_needed, regions_of, prize_count, short_summary, value_of
from .models import SCHEMA, Contest, clean_url, norm_title, normalize_url

_RULES_TEXT = re.compile(r"official (?:contest |sweepstakes )?rules|contest rules|full rules|rules and regulations|"
                         r"^rules$|terms (?:and|&) conditions|r[èe]glements?(?: officiels?)?|terms of (?:the )?contest", re.I)
_RULES_HREF = re.compile(r"rules|reglement|r%C3%A8glement|terms|conditions", re.I)


_CONTESTY = re.compile(r"contest|sweep|giveaway|promo|concours|official|draw|win", re.I)
_NOT_RULES = re.compile(r"privacy|cookie|terms of (?:use|service|sale)|site terms|accessibility|terms-of-(?:use|service|sale)|"
                        r"messaging|shipping|return|refund|loyalty|program-rules|rewards?-(?:terms|rules)|warranty|legal-notice", re.I)


def find_rules_link(html: str, base: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    best, best_score = "", 0
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("javascript:", "mailto:", "#")):
            continue
        text = a.get_text(" ", strip=True)
        both = text + " " + href
        score = 0
        if _RULES_TEXT.search(text):
            score += 2
        if re.search(r"rules|reglement|r%C3%A8glement", href, re.I):
            score += 2
        elif _RULES_HREF.search(href):
            score += 1
        if _CONTESTY.search(both):
            score += 1
        if href.lower().endswith(".pdf"):
            score += 1
        if _NOT_RULES.search(both):
            score -= 5
        if score > best_score:
            best, best_score = urljoin(base, href), score
    return best if best_score >= 3 else ""


def _doc_text(resp) -> str:
    if resp.is_pdf:
        return ex.pdf_to_text(resp.content)
    return ex.html_to_text(resp.text)


def enrich(c: Contest, fetcher, render=None) -> Contest:
    c.contest_url, c.rules_url = clean_url(c.contest_url), clean_url(c.rules_url)
    c.attempts += 1
    failed = False
    texts = []  # (kind, text) in priority order
    landing_html = ""
    if c.contest_url:
        r = fetcher.get(c.contest_url)
        if r.robots_blocked:
            c.notes.append("contest page disallowed by robots.txt (not fetched)")
        elif r.error:
            failed = True
            c.notes = [n for n in c.notes if "fetch failed" not in n] + [f"contest page fetch failed: {r.error[:120]}"]
        else:
            if r.is_pdf:
                texts.append(("rules", ex.pdf_to_text(r.content)))
            else:
                landing_html = r.text
                prot, plats = pr.detect_html(landing_html, r.headers, r.status)
                c.protections += prot
                c.platforms += plats
                if pr.looks_js_rendered(landing_html):
                    if render:
                        rendered = render(c.contest_url)
                        if rendered:
                            landing_html = rendered
                            p2, pl2 = pr.detect_html(rendered)
                            c.protections += p2
                            c.platforms += pl2
                    else:
                        c.notes.append("landing page is JavaScript-rendered; static HTML may hide the form/captcha (try --render)")
                if not c.rules_url:
                    c.rules_url = find_rules_link(landing_html, r.url)
                for src in pr.contest_iframes(landing_html, r.url):
                    fr = fetcher.get(src)
                    if fr.ok and not fr.is_pdf:
                        p3, pl3 = pr.detect_html(fr.text, fr.headers, fr.status)
                        c.protections += [f"{p} [in {urlparse(src).netloc} iframe]" for p in p3]
                        c.platforms += pl3
                        if not c.rules_url:
                            c.rules_url = find_rules_link(fr.text, fr.url)
                ltxt = ex.html_to_text(landing_html)
                texts.append(("landing", ltxt))
    if c.rules_url:
        rr = fetcher.get(c.rules_url)
        if rr.ok:
            t = _doc_text(rr)
            if t.strip():
                texts.insert(0, ("rules", t))
                c.rules_found = True
        elif rr.robots_blocked:
            c.notes.append("rules page disallowed by robots.txt")
    if not c.rules_found:
        for kind, t in texts:
            if kind == "landing" and ex.is_rules_text(t):
                c.rules_found = True
                if not c.rules_url:
                    c.rules_url = c.contest_url
    apply_extraction(c, texts)
    c.enriched = not failed or c.attempts >= 3  # retry network failures on later runs
    return c


def apply_extraction(c: Contest, texts: list[tuple[str, str]]) -> None:
    ref = date.fromisoformat(c.posted_date) if c.posted_date else date.today()
    listing = ex.normalize(c.listing_text or "")
    docs = [(k, ex.normalize(t)) for k, t in texts if t]
    rules = next((t for k, t in docs if k == "rules"), "")
    landing = next((t for k, t in docs if k == "landing"), "")
    every = "\n".join([rules, landing, listing])

    # dates: rules > landing > listing
    for kind, t in [("rules", rules), ("landing", landing), ("listing", listing)]:
        if not t:
            continue
        d = ex.extract_dates(t, ref)
        if kind == "landing" and not ex.is_rules_text(t):
            d["start"], d["draws"] = "", []
        if kind == "rules" and d["end"] and c.end_date >= date.today().isoformat() > d["end"]:
            d = {"start": "", "end": "", "draws": []}
        if d["start"] and not c.start_date:
            c.start_date, c.date_sources["start_date"] = d["start"], kind
        if d["end"] and (not c.end_date or (kind == "rules" and c.date_sources.get("end_date") != "rules")):
            if kind == "rules" or not c.end_date:
                c.end_date, c.date_sources["end_date"] = d["end"], kind
        if d["draws"] and not c.draw_dates:
            c.draw_dates = d["draws"]
            c.date_sources["draw_date"] = kind
    c.draw_date = ex.pick_draw(c.draw_dates, c.end_date)

    # prizes
    for t in (rules, ex.normalize(c.title), landing, listing):
        if not t:
            continue
        n, tiers = ex.extract_prize_count(t)
        if n:
            c.num_prizes, c.prize_tiers = n, tiers
            break
    desc = ex.describe_prizes(rules) if rules else ""
    if desc:
        c.prizes = desc
    elif not c.prizes:
        c.prizes = ex.describe_prizes(listing) or _first_sentence(listing)
    vals = [ex.extract_max_value(rules), ex.extract_max_value(c.title)]
    vals = [v for v in vals if v]
    if vals:
        c.prize_value = max(vals, key=lambda v: int(v.strip("$").replace(",", "")))
    else:
        c.prize_value = ex.extract_max_value(listing[:1500])

    # entry
    c.entry_steps = (ex.extract_entry_steps(rules) or ex.extract_entry_steps(landing, strict=True)
                     or ex.extract_entry_steps(listing, strict=True))
    c.entry_methods = ex.extract_entry_methods(every)
    if not c.entry_frequency:
        c.entry_frequency = ex.extract_frequency(rules or landing or listing)
    ev = (ex.detect_instant_win(c.title) or ex.detect_instant_win(listing[:4000])
          or ex.detect_instant_win(rules[:6000]) or ex.detect_instant_win(landing[:2500]))
    if ev and not c.instant_win:
        c.instant_win, c.instant_win_evidence = True, ev
    c.purchase_required = ex.detect_purchase(every)
    c.skill_testing_question = ex.detect_stq(every)

    # eligibility
    src = rules or landing or listing
    if not c.eligibility:
        c.eligibility = ex.extract_eligibility(src)
    if not c.min_age:
        c.min_age = ex.extract_min_age(src)
    excl = ex.extract_excluded(src) if (rules or landing) else []
    for x in excl:
        if x not in c.excluded_regions:
            c.excluded_regions.append(x)
    if not c.sponsor:
        c.sponsor = ex.extract_sponsor(rules)
    if rules:
        c.protections += pr.detect_rules(rules)
    c.protections = pr._dedupe(c.protections)
    c.platforms = pr._dedupe(c.platforms)
    rtext = rules or (landing if ex.is_rules_text(landing) else "")
    title = ex.normalize(c.title)
    c.value_top, c.value_total = value_of(title, listing, rtext)
    c.prize_value = f"${c.value_top:,}" if c.value_top else ""
    c.num_prizes = prize_count(title, listing) or c.num_prizes
    c.purchase = purchase_status("\n".join([title, listing, rtext]))
    c.purchase_required = c.purchase
    c.receipt = receipt_needed("\n".join([title, listing, rtext]))
    c.hard = hard_reasons(title, listing, c.entry_steps, rtext, c.purchase)
    c.regions = sorted(set(c.regions) | set(regions_of(c.home_region, listing, c.eligibility, rtext)))
    c.summary = short_summary(c)
    c.schema = SCHEMA


def _first_sentence(t: str) -> str:
    s = ex.sentences(t)
    return s[0][:300] if s else ""


# ------------------------------------------------------------ merge

_GENERIC = set("""travel voucher vouchers gift card cards cash valued value trip trips vacation package packages prize prizes
winner winners instant daily weekly holiday holidays christmas summer winter spring fall year years free tickets ticket
worth night nights game games flights hotel accommodation canada canadian thousands more over million play enter share
open online contest sweepstakes giveaway sweeps mastercard visa prepaid family bundle ultimate grand set for two four""".split())


def _names(c: Contest) -> set[str]:
    return {w for w in norm_title(c.sponsor + " " + c.title).split() if len(w) >= 4 and w.isalpha() and w not in _GENERIC}


def same_contest(a: Contest, b: Contest) -> bool:
    """Same promotion listed on different sites (possibly through different links)."""
    if set(a.all_ids) & set(b.all_ids):
        return True
    if {s["name"] for s in a.sources} == {s["name"] for s in b.sources}:
        return False  # one site rarely lists the same contest twice
    na, nb = _names(a), _names(b)
    shared = na & nb
    if len(shared) < 2:
        return False
    overlap = len(shared) / min(len(na), len(nb))
    if a.contest_url and b.contest_url and overlap >= 0.8 and not (a.end_date and b.end_date and a.end_date != b.end_date) \
            and urlparse(a.contest_url).netloc == urlparse(b.contest_url).netloc:
        return True
    if a.end_date and b.end_date:
        return a.end_date == b.end_date and overlap >= 0.5
    return len(shared) >= 3 and overlap >= 0.8


def merge_all(items: list[Contest]) -> list[Contest]:
    merged: list[Contest] = []
    # rows with a sponsor link first, so link-less rows fold into them
    for c in sorted(items, key=lambda c: not c.contest_url):
        for m in merged:
            if same_contest(m, c):
                _merge(m, c)
                break
        else:
            merged.append(c)
    return merged


def _merge(a: Contest, b: Contest) -> None:
    ids = a.all_ids + b.all_ids
    a.value_top, a.value_total = max(a.value_top, b.value_top), max(a.value_total, b.value_total)
    a.regions = sorted(set(a.regions) | set(b.regions))
    a.hard = list(dict.fromkeys(a.hard + b.hard))
    a.flags = list(dict.fromkeys(a.flags + b.flags))
    if a.purchase in ("", "required") and b.purchase:
        a.purchase = b.purchase
    for s in b.sources:
        a.add_source(s["name"], s["url"])
    for f in ("sponsor", "end_date", "start_date", "rules_url", "entry_frequency", "eligibility", "min_age",
              "contest_url", "posted_date", "prizes"):
        if not getattr(a, f) and getattr(b, f):
            setattr(a, f, getattr(b, f))
            if f in b.date_sources:
                a.date_sources[f] = b.date_sources[f]
    if b.instant_win and not a.instant_win:
        a.instant_win, a.instant_win_evidence = True, b.instant_win_evidence
    for x in b.excluded_regions:
        if x not in a.excluded_regions:
            a.excluded_regions.append(x)
    if b.listing_text and b.listing_text not in a.listing_text:
        a.listing_text = (a.listing_text + "\n---\n" + b.listing_text)[:8000]
    a.notes += [n for n in b.notes if n not in a.notes]
    a.aliases = [i for i in dict.fromkeys(ids) if i != a.key]


def enrich_all(items, fetcher, workers=6, render=None, progress=None):
    def job(c):
        try:
            enrich(c, fetcher, render)
        except Exception as e:  # keep going; record the failure on the row
            c.notes.append(f"enrich error: {type(e).__name__}: {e}"[:200])
            apply_extraction(c, [])
        if progress:
            progress(c)
        return c
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(job, items))
