"""Work out value, purchase requirement, difficulty, region and a short summary for a contest.

These read only entry/prize related text (title, aggregator blurb, official rules),
never whole landing pages, because shop pages mention "buy" and "$" everywhere.
"""
from __future__ import annotations

import re
from datetime import date

from .extract import _clip, sentences

OPTIONAL = re.compile(r"\b(bonus|additional|extra|optional(?:ly)?|also earn|earn more|more (?:entries|plays|chances))\b", re.I)

# ------------------------------------------------------------------ value
_AMT = r"\$\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:\s?(k|thousand|million|m)\b)?"
_AMT_RE = re.compile(_AMT, re.I)
_MONEY_NOISE = re.compile(r"\bspend|purchas|\bbuy\b|minimum|liabil|damages|attorney|court|postage|\bfees?\b|\btax|1099|"
                          r"\bcharges?\b|\bnew (?:contest )?prizes\b|prizes today|% off|\bsave\b|regular price|shipping", re.I)
_PRIZEY = re.compile(r"priz|\bwin|receiv|award|value|worth|ARV|gift ?card|cash|trip|voucher", re.I)
_TOTAL = re.compile(r"total\b[^.$]{0,90}(?:value|ARV|priz)[^.$]{0,90}" + _AMT, re.I)
_EACH = re.compile(r"\(?\b(\d[\d,]*)\)?\s+(?:[\w'-]+\s+){0,5}?(?:winners?|prizes?|packages?)\b[^$\n]{0,140}" + _AMT, re.I)
_N_TIMES = re.compile(r"(?<![$\d,.])\b(\d+(?:,\d{3})*)\s+" + _AMT, re.I)
# things worth real money even when nobody states a dollar figure
BIG_ITEM = re.compile(r"\b(trips?|vacation|getaway|cruise|flights?|airfare|all[- ]inclusive|iphone|ipad|macbook|laptop|"
                      r"gaming pc|playstation|ps5|xbox series|switch 2|e-?bike|motorcycle|vehicle|suv|pickup truck|new car|"
                      r"\d{2}[- ]?(?:inch|\") (?:\w+ ){0,2}tv|smart tv|hot tub|season tickets|for life)\b", re.I)


def _amt(num: str, suf: str | None) -> int:
    mult = {"k": 1000, "thousand": 1000, "m": 10**6, "million": 10**6}.get((suf or "").lower(), 1)
    return int(num.replace(",", "")) * mult


def _scan(text: str, multiply: bool) -> tuple[int, int]:
    top = total = summed = 0
    for s in sentences(text):
        if _MONEY_NOISE.search(s) or not _PRIZEY.search(s):
            continue
        ends = []
        for m in _TOTAL.finditer(s):
            total = max(total, _amt(m.group(1), m.group(2)))
            ends.append(m.end())
        for m in _AMT_RE.finditer(s):
            if not any(m.start() < e for e in ends):
                top = max(top, _amt(m.group(1), m.group(2)))
        if multiply:
            m = (_EACH.search(s) if re.search(r"\beach\b|ARV", s, re.I) else None) or _N_TIMES.search(s)
            if m:
                summed += int(m.group(1).replace(",", "")) * _amt(m.group(2), m.group(3))
    return top, max(total, summed)


def value_of(title: str, listing: str, rules: str) -> tuple[int, int]:
    """(best single prize, total prize pool) in dollars; 0 = not stated.

    Trust order: title, then the aggregator's blurb, then legal text. "N prizes of $X" is only
    multiplied out for listings; in rules PDFs, flattened tables make that wildly wrong.
    """
    t_top, t_total = _scan("win " + title, True)
    l_top, l_total = _scan(listing, True)
    r_top, r_total = _scan(rules, False) if rules else (0, 0)
    top = t_top or l_top or r_top
    total = max(t_total, l_total) or r_total
    return top or total, max(total, top)


def prize_count(title: str, listing: str) -> int:
    """Number of prizes as the aggregator states it (0 = not stated)."""
    m = re.search(r"\(?\b([\d,]+)\+? (?:winners?|prizes?)\b(?! per)", title, re.I) or re.search(r"\b(?:1|one) of ([\d,]+)\b(?!s| of)", title, re.I)
    if m:
        return int(m.group(1).replace(",", "") or 0)
    tiers = re.findall(r"\(([\d,]+)\)\s+(?:[\w'-]+\s+){0,4}?(?:winners?|prizes?)\b", listing, re.I)
    return sum(int(t.replace(",", "") or 0) for t in tiers)


# --------------------------------------------------------------- purchase
_FREE = re.compile(r"no purchase (?:is |or \w+ (?:is )?)?(?:necessary|required|needed)|no purchase entry|no[- ]purchase (?:method|entry|option)|"
                   r"without (?:making )?(?:a |any )?purchas|\bAMOE\b|altern(?:ate|ative) (?:method|means|mode) of entry|"
                   r"free (?:entry|method of entry)|enter (?:daily )?for free|aucun achat", re.I)
_BUY = re.compile(r"(?<!no )\bpurchase (?:is )?required|must (?:first )?(?:make a |be )?(?:purchas|buy)|"
                  r"\b(?:with|after|when you make) (?:the |any |every |each |a |an )?(?:qualifying |eligible |minimum )?purchase\b|"
                  r"\b(?:buy|purchase|order) (?:any|an?|one|two|\d+|participating|specially|eligible|select)\b|"
                  r"\bspend (?:at least |over )?\$|(?:upload|submit|scan|send|text|keep)\b.{0,40}\breceipts?\b(?! of)|proof of purchase|"
                  r"specially[- ]marked|inside (?:the |your )?(?:pack|package|box)|\bPIN\b|unique code", re.I)


def purchase_status(text: str) -> str:
    free = bool(_FREE.search(text))
    buy = any(_BUY.search(s) and not OPTIONAL.search(s) for s in sentences(text))
    if buy:
        return "free entry available" if free else "required"
    return "no purchase necessary" if free else ""


# a till receipt used to enter; not "upon receipt of your entry" or "proof of receipt"
_RECEIPT = re.compile(r"\b(?:upload|submit|scan|send|text|e-?mail|photo\w*|picture|image|copy|snap|provide|enter|keep|retain|include)\w*\b[^.]{0,80}"
                      r"\breceipts?\b(?! (?:of|by)\b)|\b(?:sales|store|purchase|till|cash register|itemized|original|valid|eligible|qualifying) receipts?\b(?! (?:of|by)\b)|"
                      r"\breceipts? (?:upload|submission|number|must|may|image)|\b(?:on|back of) (?:your|the|a) receipt\b(?! of)|"
                      r"\bre[çc]us? (?:de caisse|d.achat)", re.I)
# small print that mentions receipts but is not about entering
_RECEIPT_NOISE = re.compile(r"lost,? |stolen|replaced|hold harmless|\bliab|releas(?:e|ed|ing)\b|responsib|"
                            r"receipts?,? (?:or |and )?(?:use|misuse|possession|acceptance|ownership|redemption)|"
                            r"(?:possession|acceptance|delivery|use),? (?:or |and )?receipt", re.I)
_FREE_ROUTE = re.compile(r"without (?:making )?(?:a |any )?(?:purchas|receipt)|no[- ]purchase (?:method|entry|option)|"
                         r"altern(?:ate|ative) (?:method|means|mode)|AMOE|free (?:entry|method of entry)|"
                         r"no purchase (?:is |or \w+ (?:is )?)?(?:necessary|required|needed)[^.]{0,80}\bto enter", re.I)


def free_route(text: str) -> str:
    """The sentences that explain how to enter without buying anything."""
    sents = sentences(text)
    return " ".join(" ".join(sents[i:i + 4]) for i, s in enumerate(sents) if _FREE_ROUTE.search(s))


# instructions for posting something to the sponsor in order to enter
_MAIL_STEP = re.compile(r"hand[- ]?(?:print|writ)|stamped|self-addressed|envelope|postmarked|\bpostage\b|"
                        r"(?:3|three)\W{0,8}(?:\(3\)\W*)?(?:x|by|×)\W{0,4}(?:5|five)|\bmail(?: it| them)? to\b|mail-in", re.I)
_ABOUT_ENTRY = re.compile(r"\benter\b|\bentr(?:y|ies)\b|\bAMOE\b|\bPIN|\bcodes?\b|game (?:play|piece)|\brequests?\b|without (?:a |any |making a )?purchase", re.I)
_NOT_ENTRY = re.compile(r"(?:copy of|list of|request(?:ing)?) (?:the |these )?(?:\w+ )?(?:rules|winners?)|winners?'? list|names? of (?:the )?winner|"
                        r"(?:claim|affidavit|release form|declaration)", re.I)
# the free way in is a web form, as opposed to "include your email address"
_WEB_ROUTE = re.compile(r"online (?:AMOE|entry|form|alternat\w+|method)|(?:visit|go to|log ?on to) (?:the |our )?(?:\w+ )?(?:www\.|https?:|web ?site|web ?page)|"
                        r"(?:complete|fill (?:out|in)|submit) (?:the |an |our )?(?:\w+ ){0,3}(?:entry|request|registration|online|web) form|"
                        r"(?:enter|request\w*) online|click", re.I)


def mail_only(text: str) -> bool:
    """True if the only way in without a purchase is to post something."""
    steps = [x for x in sentences(text) if _MAIL_STEP.search(x) and _ABOUT_ENTRY.search(x) and not _NOT_ENTRY.search(x)]
    route = free_route(text)
    return bool(steps) and (not _WEB_ROUTE.search(route) or bool(re.search(r"\bthen\b[^.]{0,60}\bmail a\b", route, re.I)))


def receipt_needed(text: str) -> bool:
    """True if entering takes a receipt, unless the free way in is clearly a web form."""
    if not any(_RECEIPT.search(s) and not _RECEIPT_NOISE.search(s) and not OPTIONAL.search(s) for s in sentences(text)):
        return False
    route = free_route(text)
    return mail_only(text) or not (_WEB_ROUTE.search(route) and not _BY_MAIL.search(route))


# ------------------------------------------------------------- difficulty
_HARD = [
    ("essay / written answer", r"\bessay\b|\bin \d+ words\b|\d+[- ]words? or (?:less|more|fewer)|write (?:a|us|about|an)\b.{0,40}\b(?:story|letter|paragraph|why)|tell us (?:why|about|how)|submit (?:a|your) (?:story|recipe|poem)"),
    ("photo / video submission", r"(?:upload|submit|send|share|post|take|snap)\b.{0,25}\b(?:photo|picture|selfie|video|artwork|drawing)s?\b|\b(?:photo|video|colou?ring|art|design) contest\b"),
    ("needs public voting", r"\b(?:most|public|online) vot(?:es|ing)\b|vote for (?:your|a|the)\b"),
    ("radio: must listen / call in", r"\blisten(?:ing)?\b.{0,80}\b(?:hourly|weekdays?|every|keyword|code|call|station|radio|[ap]m|win)\b|\bcode ?words?\b|\b(?:cash|ca\$h) ?(?:words?|call)\b|\bbe (?:the )?(?:\w+ )?caller\b|secret sound"),
    ("must refer friends", r"must refer|refer(?:ring)? (?:a|\d+|two|three) friends? to (?:enter|win|qualify)"),
    ("nomination needed", r"\bnominate\b"),
    ("must visit in person", r"visit (?:a|any|your|one of the|our) (?:\w+ ){0,3}(?:store|location|restaurant|booth|dealership)|in[- ]store only|ballot box"),
    ("must spot something in person", r"\bspot (?:the|our|a) (?:\w+ )?(?:truck|van|car|vehicle|bus|sign|mascot)"),
    ("mail-in entry", r"mail[- ]in (?:entry )?only|entries by mail only"),
]
_HARD = [(n, re.compile(p, re.I)) for n, p in _HARD]
_BY_MAIL = re.compile(r"\b(?:3|three)\W{0,8}(?:\(3\)\W*)?(?:x|by)\W{0,4}(?:5|five)|hand[- ]?(?:print|writ)|self-addressed|"
                      r"\b(?:by|via|regular|first[- ]class|postal)\s+(?:\w+\s)?mail\b|postage", re.I)


def hard_reasons(title: str, listing: str, steps: list[str], rules: str, purchase: str) -> list[str]:
    out = []
    for s in [title] + sentences(listing) + list(steps):
        if OPTIONAL.search(s):
            continue
        for name, pat in _HARD:
            if name not in out and pat.search(s):
                out.append(name)
    if purchase == "free entry available":
        text = listing + "\n" + rules
        route = free_route(text)
        if re.search(_HARD[0][1], route):
            out.append("free entry needs an essay")
        elif mail_only(text):
            out.append("free entry is by mail only")
    return list(dict.fromkeys(out))


# ------------------------------------------------------------------ junk
_JUNK = re.compile(r"\b(stickers?|decals?|coupons?|vouchers? for \d+% off|discount codes?|promo codes?|samples?|e-?books?|"
                   r"key ?chains?|magnets?|enamel pins?|buttons?|posters?|wallpapers?|bookmarks?|tote bags?|mugs?|tumblers?|"
                   r"water bottles?|koozies?|lanyards?|t-?shirts?|hats?|toques?|socks|swag|greeting cards?|ornaments?|"
                   r"(?:paperback|kindle|advance|signed)?\s?(?:copy|copies) of (?:the )?(?:book|novel)|novels?|colou?ring books?|dvds?|"
                   r"free (?:drink|coffee|donut|taco|fries)|digital downloads?|nfts?)\b", re.I)
_GOOD = re.compile(r"\b(cash|gift ?cards?|prepaid|visa|mastercard|tickets?|console|nintendo|jewel\w*|furniture|appliance|"
                   r"bikes?|cameras?|watch|headphones|airpods|tv|tools?|grill|bbq|mattress|scholarship|shopping spree)\b", re.I)


def junk_reason(text: str, top: int) -> str:
    m = _JUNK.search(text)
    if m and top < 100 and not _GOOD.search(text) and not BIG_ITEM.search(text):
        return m.group(0).strip().lower()
    return ""


# ---------------------------------------------------------------- region
def regions_of(default: str, listing: str, eligibility: str, rules: str) -> list[str]:
    found = {default} if default else set()
    elig = [s for s in sentences(listing + "\n" + eligibility + "\n" + rules[:8000])
            if re.search(r"open\b.{0,40}\bto\b|eligib|residents?\b|open worldwide|void (?:in|where)|restrictions", s, re.I)]
    for s in elig:
        if re.search(r"worldwide|international(?:ly)? open|open international", s, re.I):
            found |= {"CA", "US"}
        pos = re.split(r"\b(?:exclud\w*|void|except|not open|not eligible)\b", s, maxsplit=1, flags=re.I)[0]
        if re.search(r"\bcanad", pos, re.I):
            found.add("CA")
        if re.search(r"(?i:\bunited states\b)|\bUSA?\b(?!\s?\$)", re.sub(r"\bU\.S\.?(?:A\.?)?", "US", pos)):
            found.add("US")
    return sorted(found)


# --------------------------------------------------------------- summary
_NOT_PRIZE = re.compile(r"^(?:games?\b|sweep|contests?\b|it\b|with\b|a prize|prizes?\b|instant|&|and\b|weekly\b|the (?:physical|prize|contest))|"
                        r"\bentr(?:y|ies)\b|\bPIN\b|\bcontest \(|^\$?[\d,]+ contest", re.I)
_WIN = re.compile(r"(?<!instant )(?<!instant-)(?<!instantly )\bwin\s+(?!big\b)([^.!?\n|]{3,140})", re.I)
_WIN_A = re.compile(r"(?<!instant )(?<!instant-)\bwin\s+((?:(?:an?|the|one|two|your|free|up to|tickets)\b|[$\d])[^.!?\n|]{3,140})", re.I)
_GETS = re.compile(r"\b(?:will )?(?:each )?(?:receive|score|snag)\s+((?:(?:an?|the|one|two)\b|[$\d])[^.!?\n|]{3,140})", re.I)


def prize_phrase(title: str, listing: str) -> str:
    title = title.replace("\u201c", '"').replace("\u201d", '"')
    for q in re.findall(r'"([^"]{6,})"', title):  # RedFlagDeals style: Sponsor "prize + prize" (region)
        if "$" in q or _GOOD.search(q) or BIG_ITEM.search(q):
            return _clip(re.sub(r"^win (?:an? )?", "", q, flags=re.I), 80)
    for pat, text in ((_WIN, title), (_WIN_A, listing), (_GETS, listing)):
        for m in pat.finditer(text or ""):
            p = re.sub(r"\s+", " ", m.group(1)).strip(" ,;:-–()\"")
            p = re.sub(r"\s*[(\[](?:\d|IG|no |all |CA|US|ends?|[A-Z]{2} only)[^)\]]*[)\]]?$", "", p, flags=re.I)
            p = re.split(r",?\s+(?:valued (?:at|up)|worth|ARV|when you|by entering|courtesy|sponsored|plus instant)\b", p, flags=re.I)[0]
            p = p.strip(" ,;:-–(\"")
            if len(p) >= 4 and not _NOT_PRIZE.search(p):
                return _clip(p, 80)
    return ""


def short_summary(c) -> str:
    phrase = prize_phrase(c.title, c.listing_text)
    bits = ["Win " + phrase if phrase else _clip(c.title, 90)]
    if c.value_top and "$" not in bits[0]:
        bits.append(f"top prize ${c.value_top:,}")
    elif c.value_total > c.value_top:
        bits.append(f"${c.value_total:,} in prizes")
    if c.num_prizes and not (c.num_prizes == 1 and c.instant_win) and "1 of " not in bits[0]:
        bits.append(f"{c.num_prizes:,} prize{'s' if c.num_prizes != 1 else ''}")
    if c.end_date:
        d = date.fromisoformat(c.end_date)
        bits.append(f"closes {d:%b} {d.day}" + (f", {d.year}" if d.year != date.today().year else ""))
    return " · ".join(bits)
