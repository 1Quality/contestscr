"""Passive detection of anti-bot / anti-fraud measures on contest entry pages.

Detection only, for research and reporting: this module reads the HTML,
headers and rules text a normal visitor receives and names the mechanisms it
sees. It never solves, evades or works around any of them.

Limits: only static HTML is inspected (plus iframes from known contest
platforms). A CAPTCHA injected later by JavaScript will be missed unless the
page is rendered (--render).
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

# (label, regex over raw HTML)
_HTML_SIGNATURES = [
    ("reCAPTCHA Enterprise", r"recaptcha/enterprise\.js|grecaptcha\.enterprise"),
    ("reCAPTCHA v3 (invisible score)", r"recaptcha/api\.js\?[^\"']*render=(?!explicit)[\w-]{10,}|grecaptcha\.execute\("),
    ("reCAPTCHA v2 (checkbox/invisible)", r"class=[\"'][^\"']*g-recaptcha|recaptcha/api\.js(?![^\"']*render=[\w-]{10,})|www\.recaptcha\.net"),
    ("hCaptcha", r"hcaptcha\.com/1/api\.js|class=[\"'][^\"']*h-captcha|js\.hcaptcha\.com"),
    ("Cloudflare Turnstile", r"challenges\.cloudflare\.com/turnstile|class=[\"'][^\"']*cf-turnstile"),
    ("Arkose Labs / FunCaptcha", r"arkoselabs\.com|funcaptcha"),
    ("Friendly Captcha", r"friendlycaptcha|frc-captcha"),
    ("MTCaptcha", r"mtcaptcha"),
    ("GeeTest", r"geetest"),
    ("AWS WAF CAPTCHA/challenge", r"awswaf|captcha\.awswaf|token\.awswaf"),
    ("DataDome", r"datadome|captcha-delivery\.com"),
    ("HUMAN / PerimeterX", r"perimeterx|px-captcha|/px/client|human-security|pxchk"),
    ("Akamai Bot Manager", r"/akam/\d+/|akamai-bm|_abck"),
    ("Imperva / Incapsula", r"_Incapsula_Resource|incapsula"),
    ("Kasada", r"kpsdk|kasada"),
    ("F5 / Shape", r"shapesecurity|f5_cspm"),
    ("Honeypot field (likely)", r"name=[\"'](?:honeypot|hp_?field|website_url|ak_hp)[\"']|class=[\"'][^\"']*honeypot"),
    ("Age gate", r"age[-_ ]?gate|agegate|legal drinking age|verify your age|enter your (?:date of )?birth"),
    ("Social login required", r"(?:sign|log) ?in with (?:facebook|google|apple)|connect with facebook to enter"),
    ("Account login required", r"(?:sign|log) ?in to (?:enter|participate|play)|create an account to (?:enter|play)"),
    ("Phone / SMS verification", r"(?:sms|text message|phone) verification|verification code (?:sent|via) (?:to your phone|sms|text)"),
    ("Device fingerprinting (FingerprintJS)", r"fingerprintjs|fpjs\.io|openfpcdn"),
]

_RULES_SIGNATURES = [
    ("Rules: automated/bot entries prohibited", r"(?:automated|robotic|script|macro|bot|programmed)[\w ,/-]{0,40}(?:entr|means|methods)[\w ,]{0,60}(?:prohibit|void|not permitted|disqualif)|"
                                                r"(?:prohibit|void|disqualif)[\w ,]{0,60}(?:automated|robotic|script|macro|bot)"),
    ("Rules: email verification required", r"(?:verify|confirm|validate) (?:your|their|the) e-?mail|verification (?:e-?mail|link)|confirmation e-?mail"),
    ("Rules: one entry per IP/device", r"per (?:IP|I\.P\.) address|per device|same IP address"),
    ("Rules: SMS/phone verification", r"verification code[^.]{0,60}(?:text|sms|phone|mobile)|(?:text|sms)[^.]{0,40}verification"),
    ("Rules: receipt/PIN validation", r"(?:valid|unique) (?:PIN|code)|receipt (?:will be )?(?:validated|verified)|proof of purchase"),
    ("Rules: skill-testing question", r"skill[- ]testing|mathematical (?:skill )?(?:testing )?question"),
    ("Rules: winner identity/eligibility verification", r"declaration and release|release form|proof of (?:identity|age)|government[- ]issued"),
]

PLATFORMS = [
    ("Gleam", r"gleam\.io"), ("Woobox", r"woobox\.com"), ("ViralSweep", r"viralsweep\.com"),
    ("ShortStack", r"shortstack(?:page)?\.com|shortstack\.page"), ("Rafflecopter", r"rafflecopter"),
    ("KingSumo", r"kingsumo"), ("Snipp", r"snipp\.com|snippinteractive"), ("Wishpond", r"wishpond"),
    ("Votigo", r"votigo"), ("Second Street", r"secondstreetapp|secondstreet\.com"),
    ("UpViral", r"upviral"), ("Typeform", r"typeform\.com"), ("Google Forms", r"docs\.google\.com/forms|forms\.gle"),
    ("Jotform", r"jotform"), ("HubSpot Forms", r"hsforms\.net|hs-scripts|hbspt\.forms"),
    ("Wufoo", r"wufoo\.com"), ("Cognito Forms", r"cognitoforms"), ("Formstack", r"formstack"),
    ("SurveyMonkey", r"surveymonkey"), ("Easypromos", r"easypromosapp|easypromos"),
    ("Strutta", r"strutta"), ("Qualifio", r"qualifio"), ("Qualtrics", r"qualtrics"), ("Klaviyo", r"klaviyo"),
    ("Mailchimp", r"list-manage\.com|mailchimp"), ("Shopify", r"cdn\.shopify\.com"),
    ("WordPress", r"wp-content/"), ("Instagram post", r"instagram\.com/p/"),
    ("Facebook post", r"facebook\.com/[^\"']+/posts/"), ("Promotion agency (Launch/Mosaic/Adfarm)", r"launchpromotions|mosaic\.ca|contestfactory"),
]

CONTEST_IFRAME_HOSTS = re.compile(
    r"gleam\.io|woobox\.com|viralsweep\.com|shortstack|rafflecopter|kingsumo|snipp|wishpond|votigo|"
    r"secondstreet|upviral|typeform|docs\.google\.com/forms|jotform|hsforms|wufoo|cognitoforms|formstack|"
    r"easypromos|strutta|qualtrics|qualifio", re.I)


def detect_html(html: str, headers: dict | None = None, status: int = 200) -> tuple[list[str], list[str]]:
    """Return (protections, platforms) visible in a page."""
    headers = headers or {}
    prot, plats = [], []
    for label, pat in _HTML_SIGNATURES:
        if re.search(pat, html, re.I):
            prot.append(label)
    # reCAPTCHA: v2 regex also matches v3 pages that load api.js; keep the more specific one
    if "reCAPTCHA v3 (invisible score)" in prot and "reCAPTCHA v2 (checkbox/invisible)" in prot and not re.search(r"g-recaptcha", html):
        prot.remove("reCAPTCHA v2 (checkbox/invisible)")

    server = headers.get("server", "").lower()
    if headers.get("cf-mitigated") == "challenge" or (status in (403, 503) and re.search(r"cf-chl|challenge-platform|Just a moment", html)):
        prot.append("Cloudflare bot challenge (blocked this client)")
    elif "cloudflare" in server or "cf-ray" in headers:
        prot.append("Cloudflare CDN/WAF in front (no challenge served)")
    if "x-iinfo" in headers or "incap_ses" in headers.get("set-cookie", "").lower():
        if "Imperva / Incapsula" not in prot:
            prot.append("Imperva / Incapsula")
    if "akamai" in server or "_abck" in headers.get("set-cookie", ""):
        if "Akamai Bot Manager" not in prot:
            prot.append("Akamai Bot Manager")
    if status in (401, 403, 429) and not any("Cloudflare bot" in p for p in prot):
        prot.append(f"HTTP {status} served to this client (possible WAF / bot block)")

    for label, pat in PLATFORMS:
        if re.search(pat, html, re.I):
            plats.append(label)
    return _dedupe(prot), _dedupe(plats)


def detect_rules(text: str) -> list[str]:
    return [label for label, pat in _RULES_SIGNATURES if re.search(pat, text, re.I)]


def looks_js_rendered(html: str) -> bool:
    """Page with little visible text but app-style JS: content is likely built client-side."""
    soup = BeautifulSoup(html, "lxml")
    scripts = len(soup.find_all("script"))
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    visible = len(soup.get_text(" ", strip=True))
    return visible < 600 and (scripts >= 3 or re.search(r'id=["\'](?:root|app|__next|__nuxt)["\']', html) is not None)


def contest_iframes(html: str, base_url: str) -> list[str]:
    from urllib.parse import urljoin
    soup = BeautifulSoup(html, "lxml")
    out = []
    for f in soup.find_all("iframe", src=True):
        src = urljoin(base_url, f["src"])
        if CONTEST_IFRAME_HOSTS.search(src) and src not in out:
            out.append(src)
    return out[:3]


def _dedupe(xs):
    seen, out = set(), []
    for x in xs:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out
