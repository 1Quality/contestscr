"""Heuristic field extraction from contest rules / landing pages / listing blurbs.

Works on plain text (HTML and PDFs are converted to text first). English is the
main target; common French (Quebec) wording for dates and keywords is handled too.
"""
from __future__ import annotations

import io
import re
from datetime import date, timedelta

from bs4 import BeautifulSoup

# ---------------------------------------------------------------- text helpers

_BLOCK = ["p", "div", "br", "li", "ul", "ol", "tr", "td", "th", "table", "h1", "h2", "h3", "h4", "h5", "h6",
          "section", "article", "header", "footer", "nav", "aside", "form", "label", "dt", "dd", "blockquote", "hr"]


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "noscript", "svg", "template"]):
        t.decompose()
    for t in soup.find_all(_BLOCK):
        t.insert_before("\n")
        t.insert_after("\n")
    text = soup.get_text(" ")
    lines = [re.sub(r"[ \t\xa0]+", " ", l).strip() for l in text.splitlines()]
    text = "\n".join(l for l in lines if l)
    return re.sub(r"\n{3,}", "\n\n", text)


def pdf_to_text(data: bytes, max_pages: int = 25) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        return ""
    try:
        reader = PdfReader(io.BytesIO(data))
        parts = []
        for page in reader.pages[:max_pages]:
            parts.append(page.extract_text() or "")
        raw = "\n".join(parts)
    except Exception:
        return ""
    # join wrapped lines; keep breaks after sentence ends / headings
    lines = [l.strip() for l in raw.splitlines()]
    out = []
    for l in lines:
        if not l:
            out.append("\n")
            continue
        if out and out[-1] not in ("\n",) and not re.search(r"[.:;!?]$", out[-1]) and not _is_heading(l):
            out[-1] = out[-1] + " " + l
        else:
            out.append(l)
    return "\n".join(x for x in out if x != "\n")


def _is_heading(line: str) -> bool:
    l = line.strip()
    return bool(re.match(r"^(\d{1,2}[.)]\s+)?[A-Z][A-Z &/'’-]{3,60}:?$", l)) or bool(
        re.match(r"^\d{1,2}[.)]\s+[A-Z][\w ,&/'’-]{2,60}[:.]", l))


def normalize(text: str) -> str:
    t = text.replace("\xa0", " ").replace("’", "'").replace("‘", "'")
    t = t.replace("“", '"').replace("”", '"').replace("–", "-").replace("—", "-")
    # protect abbreviations that would break sentence splitting
    t = re.sub(r"\b([ap])\.\s?m\.", r"\1m", t, flags=re.I)
    t = re.sub(r"\b(Inc|Ltd|Corp|Co|St|No|approx|Mr|Mrs|Ms|Dr|U\.S|e\.g|i\.e|vs|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.",
               lambda m: m.group(1).replace(".", "") , t)
    t = re.sub(r"[ \t]+", " ", t)
    return t


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?;])\s+(?=[A-Z0-9(\"])|\n+", text)
    return [p.strip() for p in parts if len(p.strip()) > 3]


# ---------------------------------------------------------------- dates

_MONTHS = {
    "january": 1, "jan": 1, "janvier": 1, "february": 2, "feb": 2, "février": 2, "fevrier": 2,
    "march": 3, "mar": 3, "mars": 3, "april": 4, "apr": 4, "avril": 4, "may": 5, "mai": 5,
    "june": 6, "jun": 6, "juin": 6, "july": 7, "jul": 7, "juillet": 7, "august": 8, "aug": 8,
    "août": 8, "aout": 8, "september": 9, "sep": 9, "sept": 9, "septembre": 9, "october": 10,
    "oct": 10, "octobre": 10, "november": 11, "nov": 11, "novembre": 11, "december": 12,
    "dec": 12, "décembre": 12, "decembre": 12,
}
_MON = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATE_RE = re.compile(
    rf"(?P<a>\b(?P<m1>{_MON})\.?\s+(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<y1>20\d\d))?\b)"
    rf"|(?P<b>\b(?P<d2>\d{{1,2}})(?:er|st|nd|rd|th)?\s+(?:de\s+)?(?P<m2>{_MON})\.?(?:,?\s+(?P<y2>20\d\d))?\b)"
    rf"|(?P<c>\b(?P<y3>20\d\d)[-/.](?P<m3>\d{{1,2}})[-/.](?P<d3>\d{{1,2}})\b)",
    re.I,
)


def find_dates(text: str, ref: date | None = None) -> list[tuple[str, int]]:
    """Return [(iso_date, char_offset)] for each date in text."""
    ref = ref or date.today()
    out = []
    for m in _DATE_RE.finditer(text):
        try:
            if m.group("a"):
                mo, d, y = _MONTHS[m.group("m1").lower()], int(m.group("d1")), m.group("y1")
            elif m.group("b"):
                mo, d, y = _MONTHS[m.group("m2").lower()], int(m.group("d2")), m.group("y2")
            else:
                y, mo, d = m.group("y3"), int(m.group("m3")), int(m.group("d3"))
            if y:
                dt = date(int(y), mo, d)
            else:
                dt = date(ref.year, mo, d)
                if dt < ref - timedelta(days=120):
                    dt = date(ref.year + 1, mo, d)
            out.append((dt.isoformat(), m.start()))
        except (ValueError, KeyError):
            continue
    return out


_START_KW = re.compile(r"\b(begins?|beginning|starts?|starting|commences?|commencing|opens?|launch(?:es)?|start date|d[ée]bute|commence)\b", re.I)
_END_KW = re.compile(r"\b(ends?|ending|closes?|closing|end date|deadline|until|through|expires?|terminates?|prend fin|se termine|jusqu)\b", re.I)
_DRAW_KW = re.compile(r"\b(draws?|drawn|random(?:ly)? (?:select\w*|chosen)|selection of (?:the )?winners?|tirage)\b", re.I)
_PERIOD_KW = re.compile(r"\b(contest|promotion|sweepstakes?|giveaway|entry|promotional|concours) period\b|\bp[ée]riode du concours\b", re.I)


def extract_dates(text: str, ref: date | None = None) -> dict:
    res = {"start": "", "end": "", "draws": []}
    sents = sentences(text)
    period_hits, start_hits, end_hits, draw_hits = [], [], [], []
    for s in sents:
        ds = find_dates(s, ref)
        if not ds:
            continue
        is_draw = bool(_DRAW_KW.search(s))
        has_period = bool(_PERIOD_KW.search(s))
        sm, em = _START_KW.search(s), _END_KW.search(s)
        if (has_period or sm) and len(ds) >= 2 and em and not (is_draw and _DRAW_KW.search(s).start() < ds[1][1]):
            period_hits.append((ds[0][0], ds[1][0], has_period))
        elif is_draw:
            kw = _DRAW_KW.search(s).start()
            after = [d for d, off in ds if off > kw] or [ds[-1][0]]
            draw_hits.extend(after[:2] if "grand" not in s.lower() else after[:1])
        elif sm and not em:
            start_hits.append(ds[0][0])
        elif em and not sm:
            after = [d for d, off in ds if off > em.start()]
            end_hits.append((after or [d for d, _ in ds])[0])
    if period_hits:
        period_hits.sort(key=lambda h: not h[2])  # explicit "Contest Period" first
        res["start"], res["end"] = period_hits[0][0], period_hits[0][1]
    if not res["start"] and start_hits:
        res["start"] = start_hits[0]
    if not res["end"] and end_hits:
        res["end"] = end_hits[0]
    res["draws"] = sorted(set(draw_hits))
    return res


def pick_draw(draws: list[str], end: str) -> str:
    if not draws:
        return ""
    if end:
        after = [d for d in draws if d >= end]
        if after:
            return after[0]
    return draws[-1]


# ---------------------------------------------------------------- prizes

_NUMWORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "twenty-five": 25, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "eighty": 80, "ninety": 90, "hundred": 100, "a hundred": 100, "one hundred": 100,
    "a thousand": 1000, "one thousand": 1000, "a": 1, "un": 1, "une": 1, "deux": 2, "trois": 3,
    "quatre": 4, "cinq": 5, "dix": 10,
}
_NUMW = "|".join(sorted((k for k in _NUMWORDS if k not in ("a",)), key=len, reverse=True))
_NUM = rf"(?:[\d][\d,]*|{_NUMW})"


def _to_int(word: str, paren: str | None = None) -> int | None:
    if paren:
        word = paren
    w = word.lower().replace(",", "").strip()
    if w.isdigit():
        return int(w)
    return _NUMWORDS.get(w)


_TOTAL_RE = re.compile(
    rf"\b(?:a total of|total of|up to|over|more than|there (?:are|is|will be)(?: a total of)?(?: up to)?)\s+"
    rf"(?P<n>{_NUM})(?:\s*\((?P<p>[\d,]+)\))?\s+(?:[\w$-]+\s+){{0,5}}?(?:prizes?|winners?|gagnants?|prix)\b",
    re.I,
)
_TIER_RE = re.compile(
    rf"\b(?P<n>{_NUM})\s*\((?P<p>[\d,]+)\)\s+(?:[\w$-]+\s+){{0,5}}?(?:prizes?|winners?|gagnants?|prix)\b", re.I)
_ONEOF_RE = re.compile(rf"\b(?:one|1) of (?P<n>[\d,]+|{_NUMW})\b(?!\s+(?:participating|eligible|select|featured))(?:\s+[\w$-]+){{0,5}}?\s+(?:prizes?|winners?|\w+s)\b", re.I)
_WINNERS_RE = re.compile(rf"\b(?P<n>[\d,]+|{_NUMW})\s+(?:lucky\s+)?(?:winners?|prizes?)\b", re.I)

_MONEY_RE = re.compile(r"(?:CA?D?\s?|C)?\$\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{2})?(?:\s?(?:CAD|CDN))?", re.I)
_ARV_RE = re.compile(
    r"(?:approximate|approx|estimated|total)?\s*(?:retail\s+)?(?:value|ARV|valued at|worth|valeur)[^$\n]{0,60}?\$\s?(\d{1,3}(?:,\d{3})+|\d+)", re.I)


def extract_prize_count(text: str) -> tuple[int | None, list[str]]:
    tiers, seen = [], set()
    for m in _TOTAL_RE.finditer(text):
        n = _to_int(m.group("n"), m.group("p"))
        if n and n < 50_000_000:
            return n, [_ctx(text, m)]
    total = 0
    for m in _TIER_RE.finditer(text):
        noun = re.search(r"(prizes?|winners?|gagnants?|prix)\b", m.group(0), re.I).group(1).lower().rstrip("s")
        sig = m.group(0).lower() if noun == "prize" else (m.group("p") or m.group("n"), noun)
        if sig in seen:
            continue
        seen.add(sig)
        n = _to_int(m.group("n"), m.group("p"))
        if n:
            total += n
            tiers.append(_ctx(text, m))
    if total:
        return total, tiers
    m = _ONEOF_RE.search(text)
    if m:
        n = _to_int(m.group("n"))
        if n:
            return n, [_ctx(text, m)]
    m = _WINNERS_RE.search(text)
    if m:
        n = _to_int(m.group("n"))
        if n and n < 1_000_000:
            return n, [_ctx(text, m)]
    return None, []


def _ctx(text: str, m: re.Match, pad: int = 60) -> str:
    s = max(0, m.start() - pad)
    e = min(len(text), m.end() + pad)
    return re.sub(r"\s+", " ", text[s:e]).strip()


def extract_max_value(text: str) -> str:
    vals = []
    for m in _ARV_RE.finditer(text):
        vals.append(int(m.group(1).replace(",", "")))
    if not vals:
        for m in _MONEY_RE.finditer(text):
            vals.append(int(m.group(1).replace(",", "")))
    vals = [v for v in vals if 0 < v < 100_000_000]
    return f"${max(vals):,}" if vals else ""


def section(text: str, names: tuple[str, ...], max_len: int = 1200) -> str:
    """Return the text of the first rules section whose heading matches one of names."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        l = line.strip().lower().rstrip(":. ")
        l = re.sub(r"^\d{1,2}[.)]\s*", "", l)
        l = re.sub(r"^the\s+", "", l)
        hit = any(l == n or l.startswith(n + ":") or (l.startswith(n) and len(l) <= len(n) + 14) for n in names)
        inline = None
        if not hit:
            for n in names:
                m = re.match(rf"^(?:\d{{1,2}}[.)]\s*)?(?:the\s+)?{re.escape(n)}\s*[:.\-]\s+(.{{20,}})", line.strip(), re.I)
                if m:
                    inline = m.group(1)
                    break
        if hit or inline:
            buf = [inline] if inline else []
            for nxt in lines[i + 1:]:
                if _is_heading(nxt) and buf:
                    break
                buf.append(nxt.strip())
                if sum(len(b) for b in buf) > max_len:
                    break
            out = " ".join(b for b in buf if b)
            if len(out) > 30:
                return out[:max_len]
    return ""


def describe_prizes(text: str) -> str:
    sec = section(text, ("prizes", "prize", "prize description", "prizes and odds", "grand prize",
                         "prize details", "the prizes", "prix"))
    if sec:
        return _clip(sec, 600)
    picks = [s for s in sentences(text)
             if re.search(r"\bprizes?\b", s, re.I)
             and re.search(r"consist|valued|value|includ|win |winner will receive|will receive|comprised|\$", s, re.I)]
    return _clip(" ".join(picks[:3]), 600)


def _clip(s: str, n: int) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[: n - 1].rsplit(" ", 1)[0] + "…"


# ---------------------------------------------------------------- entry

_ACTION = re.compile(
    r"\b(visit|go to|navigate|complete|fill|submit|register|sign up|log ?in|create|follow|like|comment|tag|share|"
    r"repost|text|send|call|listen|upload|purchase|buy|scan|enter (?:the|your)|answer|click|download|subscribe|"
    r"refer|post|mail|hand[- ]?print|watch|vote|spin|play|reveal)\b", re.I)


_ENTER_TALK = re.compile(r"\bto enter\b|\benter (?:by|via|online|now|here|daily|once)\b|\bto participate\b|\bentries? (?:can|may|must) be\b|"
                         r"\bhow to enter\b|\b(?:visit|go to|follow|comment|tag|text|listen|upload|complete|fill out)\b.*\b(?:enter|entry|win)\b", re.I)


def extract_entry_steps(text: str, limit: int = 7, strict: bool = False) -> list[str]:
    sec = section(text, ("how to enter", "to enter", "method of entry", "methods of entry", "entry", "entries",
                         "how to participate", "entering the contest", "comment participer", "participation"),
                  max_len=2500)
    pool = sentences(sec) if sec else [s for s in sentences(text) if re.search(r"\bto enter\b|\benter by\b|\bto participate\b", s, re.I)]
    steps = []
    for s in pool:
        if strict and not _ENTER_TALK.search(s):
            continue
        if _ACTION.search(s) and 15 < len(s) < 450:
            steps.append(_clip(s, 300))
        if len(steps) >= limit:
            break
    return steps


_METHODS = [
    ("online form", r"entry form|registration form|fill (?:out|in)|complete (?:the|all) (?:required|mandatory)? ?(?:fields|information)|submit (?:the|your) (?:form|entry)"),
    ("email verification", r"(?:verify|confirm|validate) (?:your )?e-?mail|verification (?:e-?mail|link)|confirmation e-?mail"),
    ("account / login", r"(?:sign|log) ?in to (?:enter|participate)|create an? (?:free )?account|must be (?:a )?(?:registered )?member|rewards? (?:program )?member"),
    ("Instagram action", r"instagram|\bIG\b"),
    ("Facebook action", r"facebook"),
    ("TikTok action", r"tiktok"),
    ("X/Twitter action", r"twitter|\bon x\b|x\.com"),
    ("social follow/like/comment", r"\bfollow (?:@|us|the)|\blike (?:the|this) post|\bcomment (?:on|below|with)|\btag (?:a|two|\d|one)"),
    ("text/SMS", r"\btext (?:the )?(?:keyword|word|code)|send a text|\bSMS\b|short ?code"),
    ("radio keyword / listen", r"\blisten (?:for|to|every)|keyword|code ?word|cash word|on[- ]air"),
    ("purchase / receipt upload", r"receipt|proof of purchase|with (?:a|any|the) purchase|purchase (?:a|any|an) "),
    ("PIN / product code", r"\bPIN\b|unique code|game ?piece|under ?the ?cap|inside the (?:pack|package)|UPC|promo(?:tional)? code"),
    ("no-purchase alternative (mail-in / NOPE)", r"no purchase (?:entry|method)|without (?:making a )?purchase|hand[- ]?printed|mail[- ]in|\bNOPE\b|no purchase necessary"),
    ("mobile app", r"download (?:the|our) (?:\w+ )?app|mobile app|in the app"),
    ("newsletter opt-in", r"subscribe to (?:our|the) (?:e-?mail|newsletter)|newsletter sign[- ]?up"),
    ("referral / bonus entries", r"refer(?:ral)? a friend|referral|bonus entr"),
    ("quiz / answer question", r"answer (?:the|a) (?:question|trivia)|trivia|quiz"),
    ("creative submission (photo/video/essay)", r"upload (?:a|your) (?:photo|picture|video|image)|submit (?:a|your) (?:photo|video|essay|story|recipe)|essay|in \d+ words or less"),
    ("in-store", r"in[- ]store|participating (?:restaurant|location|store)s?"),
    ("phone call", r"\bcall (?:in|the station|us at)|be caller"),
]


def extract_entry_methods(text: str) -> list[str]:
    return [name for name, pat in _METHODS if re.search(pat, text, re.I)]


def extract_frequency(text: str) -> str:
    t = text.lower()
    pats = [
        ("hourly", r"\bhourly\b|per hour|every hour"),
        ("daily", r"per (?:calendar )?day|per 24[- ]hour|every 24 hours|once (?:a|per) day|\bdaily\b|each day|par jour"),
        ("weekly", r"per (?:calendar )?week|once (?:a|per) week|\bweekly\b|par semaine"),
        ("monthly", r"per (?:calendar )?month|\bmonthly\b"),
        ("unlimited", r"unlimited entries|enter as (?:often|many times) as"),
        ("single", r"(?:limit(?:ed)? (?:of )?|maximum of )?one \(1\) entry per (?:person|e-?mail|household|individual)(?! per)|one entry per (?:person|e-?mail|household)(?! per)|single entry|limit one entry"),
    ]
    for name, p in pats:
        if re.search(p, t):
            return name
    return ""


# ---------------------------------------------------------------- eligibility

_PROV = {  # code -> (full-name regex, case-insensitive; abbreviation regex, case-sensitive)
    "QC": (r"qu[ée]bec", r"\bQC\b|\bPQ\b"), "ON": (r"ontario", r"\bON\b"),
    "BC": (r"british columbia", r"\bB\.?C\b"), "AB": (r"alberta", r"\bAB\b"),
    "MB": (r"manitoba", r"\bMB\b"), "SK": (r"saskatchewan", r"\bSK\b"),
    "NS": (r"nova scotia", r"\bNS\b"), "NB": (r"new brunswick", r"\bNB\b"),
    "NL": (r"newfoundland", r"\bNL\b"), "PE": (r"prince edward island", r"\bPEI?\b"),
    "NT": (r"northwest territories", r"\bNWT?\b"), "YT": (r"yukon", r"\bYT\b"),
    "NU": (r"nunavut", r"\bNU\b"),
}
_EXCL_RE = re.compile(
    r"(?:exclud\w*|except(?: for)?|not open to|void in|\bno\b|not (?:available|eligible|valid) (?:to|in)|other than)"
    r"\s+(?:residents? of\s+)?(?:the\s+)?(?:province of\s+)?([^.;)\n]{2,80})", re.I)


def extract_excluded(text: str) -> list[str]:
    out = []
    for m in _EXCL_RE.finditer(text):
        chunk = m.group(1)
        for code, (name, abbr) in _PROV.items():
            if (re.search(name, chunk, re.I) or re.search(abbr, chunk)) and code not in out:
                out.append(code)
    return out


def extract_min_age(text: str) -> str:
    m = re.search(r"\b(1[6-9]|2[01])\s*(?:\+|years? (?:of age )?(?:or|and) (?:older|over)|years of age)", text, re.I)
    if m:
        return m.group(1) + "+"
    if re.search(r"age of majority|majeur", text, re.I):
        return "age of majority"
    return ""


def extract_eligibility(text: str) -> str:
    for s in sentences(text):
        if re.search(r"\bopen (?:only )?to\b|\beligib|\blegal residents?\b|\bouvert\b", s, re.I) and len(s) > 25:
            return _clip(s, 320)
    return ""


# ---------------------------------------------------------------- misc flags

_INSTANT = re.compile(
    r"instant[- ]?win|instantly win|win instantly|instant prize|scratch(?:[- ]and[- ]win|[- ]to[- ]win| card)|"
    r"spin(?:[- ]the[- ]wheel|[- ]to[- ]win)|winning (?:time|moment)s?|prize moments?|time[- ]stamped|"
    r"seeded (?:winning )?(?:times|moments)|gagnez instantan|instantan[ée]", re.I)


def detect_instant_win(text: str) -> str:
    m = _INSTANT.search(text)
    return _ctx(text, m, 50) if m else ""


def detect_stq(text: str) -> bool:
    return bool(re.search(r"skill[- ]testing|mathematical (?:skill )?(?:testing )?question|question d'habilet|question réglementaire", text, re.I))


def detect_purchase(text: str) -> str:
    if re.search(r"no purchase (?:is )?(?:necessary|required)|aucun achat", text, re.I):
        return "no (NOPN)"
    if re.search(r"purchase (?:is )?required|must (?:make a )?purchase|with (?:the )?purchase of", text, re.I):
        return "yes"
    return ""


def extract_sponsor(text: str) -> str:
    m = re.search(r"([A-Z][\w&.,'’ -]{2,80}?)\s*\((?:the\s+|collectively,?\s+)?\"?(?:Sponsor|Promoter|Organizer)s?\"?\)", text)
    if m:
        return m.group(1).strip(" ,")
    m = re.search(r"\b(?:sponsored|presented|organized) by\s+([A-Z][\w&.'’ -]{2,60})", text)
    return m.group(1).strip() if m else ""


def is_rules_text(text: str) -> bool:
    hits = sum(bool(re.search(p, text, re.I)) for p in (
        r"official rules|rules and regulations|terms and conditions|r[èe]glement", r"no purchase necessary|skill[- ]testing",
        r"eligib", r"(?:contest|promotion) period", r"odds of (?:winning|being selected)", r"released? (?:of|from) liability|indemnif"))
    return hits >= 3
