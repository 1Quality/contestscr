"""Polite HTTP fetcher: robots.txt aware, per-host rate limited, cached in SQLite.

This client identifies itself honestly and never tries to get past bot checks.
If a site serves a challenge page (CAPTCHA, Cloudflare, etc.), the response is
recorded as-is so it can be reported as a protection. It is never solved or
bypassed.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import urllib.robotparser
from dataclasses import dataclass, field
from urllib.parse import urlparse

import requests

LISTING_AGE = 300  # seconds a listing page may be reused
COOLDOWN = 6 * 3600   # leave a site alone this long after it blocks or rate-limits us
DEFAULT_UA = "CanadaContestScraper/1.0 (personal research; respects robots.txt)"


@dataclass
class Response:
    url: str
    status: int = 0
    headers: dict = field(default_factory=dict)
    content: bytes = b""
    encoding: str | None = None
    from_cache: bool = False
    error: str | None = None
    robots_blocked: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None and not self.robots_blocked and 200 <= self.status < 300

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").lower()

    @property
    def is_pdf(self) -> bool:
        return "pdf" in self.content_type or self.content[:5] == b"%PDF-"

    @property
    def text(self) -> str:
        enc = self.encoding or "utf-8"
        try:
            return self.content.decode(enc, errors="replace")
        except LookupError:
            return self.content.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.text)


class Fetcher:
    def __init__(
        self,
        cache_path: str = ".cache.sqlite",
        user_agent: str = DEFAULT_UA,
        delay: float = 2.0,
        ttl: float = 12 * 3600,
        timeout: float = 25,
        max_bytes: int = 10 * 1024 * 1024,
        respect_robots: bool = True,
        verbose: bool = False,
        proxies: list[str] | None = None,
    ):
        self.ua = user_agent
        self.delay = delay
        self.ttl = ttl
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.respect_robots = respect_robots
        self.verbose = verbose
        self.session = requests.Session()
        self.problems: dict[str, str] = {}  # host -> why its last failed request failed
        self._proxies = list(proxies or [])  # the user's own; the next one is used when one goes down
        self._use_proxy(0)
        self.session.headers.update({
            "User-Agent": user_agent,
            "Accept-Language": "en-CA,en;q=0.9,fr-CA;q=0.6",
        })
        self._robots: dict[str, urllib.robotparser.RobotFileParser] = {}
        self._robots_lock = threading.Lock()
        self._host_locks: dict[str, threading.Lock] = {}
        self._host_last: dict[str, float] = {}
        self._host_delay: dict[str, float] = {}  # Crawl-delay from robots.txt
        self._meta_lock = threading.Lock()
        self._db_lock = threading.Lock()
        self._db = sqlite3.connect(cache_path, check_same_thread=False)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS http_cache (url TEXT PRIMARY KEY, fetched_at REAL,"
            " status INTEGER, headers TEXT, encoding TEXT, body BLOB)"
        )
        self._db.execute("CREATE TABLE IF NOT EXISTS cooldown (host TEXT PRIMARY KEY, until REAL)")
        self._db.execute("DELETE FROM http_cache WHERE fetched_at < ?", (time.time() - ttl,))
        self._db.commit()

    def _use_proxy(self, i: int) -> bool:
        if i >= len(self._proxies):
            return False
        self._proxy_i = i
        self.session.proxies = {"http": self._proxies[i], "https": self._proxies[i]}
        return True

    def _request(self, url: str, **kw):
        """GET; if the current proxy is down, carry on with the next one.

        Only a dead proxy causes a switch. A site that blocks us goes on cooldown for every proxy.
        """
        while True:
            i = getattr(self, "_proxy_i", None)
            try:
                return self.session.get(url, timeout=self.timeout, **kw)
            except (requests.exceptions.ProxyError, requests.exceptions.ConnectTimeout) as e:
                if not self._proxies:
                    raise
                with self._meta_lock:
                    moved = self._proxy_i != i or self._use_proxy(i + 1)
                if not moved:
                    # the original message can contain the proxy address
                    raise requests.exceptions.ProxyError("every proxy in the list is down") from None
                print(f"! proxy {i + 1} is down, using proxy {self._proxy_i + 1}")

    def cooling(self) -> dict[str, float]:
        """Hosts being left alone, with the time each may be tried again."""
        with self._db_lock:
            return dict(self._db.execute("SELECT host, until FROM cooldown WHERE until > ?", (time.time(),)).fetchall())

    def _cool(self, host: str) -> None:
        with self._db_lock:
            self._db.execute("INSERT OR REPLACE INTO cooldown VALUES (?,?)", (host, time.time() + COOLDOWN))
            self._db.commit()

    def close(self) -> None:
        self._db.close()
        self.session.close()

    # ---------- robots ----------
    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        p = urlparse(url)
        origin = f"{p.scheme}://{p.netloc}"
        with self._robots_lock:
            rp = self._robots.get(origin)
            if rp is None:
                rp = urllib.robotparser.RobotFileParser()
                try:
                    self._throttle(p.netloc)
                    r = self._request(origin + "/robots.txt")
                    if r.status_code in (401, 403):
                        rp.disallow_all = True
                        self.problems[p.netloc] = f"robots.txt refused (HTTP {r.status_code})"
                    elif r.status_code >= 400:
                        rp.allow_all = True
                    else:
                        rp.parse(r.text.splitlines())
                except requests.RequestException:
                    rp.allow_all = True  # unreachable robots.txt: treat as no rules
                self._robots[origin] = rp
                try:
                    cd = rp.crawl_delay(self.ua)
                except Exception:
                    cd = None
                if cd:
                    self._host_delay[p.netloc] = min(float(cd), 60)
        return rp.can_fetch(self.ua, url)

    # ---------- rate limit ----------
    def _throttle(self, host: str) -> None:
        with self._meta_lock:
            lock = self._host_locks.setdefault(host, threading.Lock())
        with lock:
            wait = self._host_last.get(host, 0) + max(self.delay, self._host_delay.get(host, 0)) - time.time()
            if wait > 0:
                time.sleep(wait)
            self._host_last[host] = time.time()

    # ---------- cache ----------
    def _cache_get(self, url: str, max_age: float | None = None) -> Response | None:
        with self._db_lock:
            row = self._db.execute(
                "SELECT fetched_at,status,headers,encoding,body FROM http_cache WHERE url=?", (url,)
            ).fetchone()
        if not row or time.time() - row[0] > (self.ttl if max_age is None else min(max_age, self.ttl)):
            return None
        headers = json.loads(row[2])
        return Response(url=headers.get("x-final-url", url), status=row[1], headers=headers,
                        encoding=row[3], content=row[4], from_cache=True)

    def _cache_put(self, r: Response) -> None:
        with self._db_lock:
            self._db.execute(
                "INSERT OR REPLACE INTO http_cache VALUES (?,?,?,?,?,?)",
                (r.url, time.time(), r.status, json.dumps(r.headers), r.encoding, r.content),
            )
            self._db.commit()

    # ---------- main ----------
    def get(self, url: str, max_age: float | None = None) -> Response:
        """max_age (seconds) limits how old a cached copy may be; listing pages use a short one."""
        cached = self._cache_get(url, max_age)
        if cached:
            return cached
        if not url.lower().startswith(("http://", "https://")):
            return Response(url=url, error="unsupported scheme")
        if urlparse(url).netloc in self.cooling():
            return Response(url=url, error="site blocked or rate-limited us earlier; waiting before trying again")
        if not self.allowed(url):
            if self.verbose:
                print(f"  [robots] skip {url}")
            return Response(url=url, robots_blocked=True, error="disallowed by robots.txt")
        host = urlparse(url).netloc
        for attempt in range(2):
            self._throttle(host)
            try:
                with self._request(url, stream=True, allow_redirects=True) as r:
                    chunks, size = [], 0
                    for chunk in r.iter_content(65536):
                        chunks.append(chunk)
                        size += len(chunk)
                        if size > self.max_bytes:
                            break
                    resp = Response(
                        url=r.url, status=r.status_code,
                        headers={k.lower(): v for k, v in r.headers.items()},
                        content=b"".join(chunks),
                        encoding=r.encoding if "charset" in r.headers.get("content-type", "").lower() else None,
                    )
                    if resp.encoding is None and not resp.is_pdf:
                        try:
                            import charset_normalizer  # bundled with requests
                            best = charset_normalizer.from_bytes(resp.content[:200000]).best()
                            resp.encoding = best.encoding if best else "utf-8"
                        except Exception:
                            resp.encoding = "utf-8"
            except requests.RequestException as e:
                resp = Response(url=url, error=f"{type(e).__name__}: {e}"[:300])
                if attempt == 0 and max_age is not None:  # a listing page: worth a second try
                    time.sleep(3)
                    continue
                break
            if resp.status in (429, 503) and attempt == 0:
                ra = resp.headers.get("retry-after", "")
                wait = min(int(ra), 60) if ra.isdigit() else 10
                if self.verbose:
                    print(f"  [{resp.status}] backing off {wait}s for {host}")
                time.sleep(wait)
                continue
            break
        if resp.status in (403, 429):
            self._cool(host)
        if resp.error or resp.status >= 400:
            self.problems[host] = resp.error.split(":")[0] if resp.error else f"HTTP {resp.status}"
        if self.verbose:
            print(f"  GET {resp.status or resp.error} {url}")
        if resp.error is None and resp.status < 500:
            resp.headers["x-final-url"] = resp.url
            self._cache_put(resp)
            if url != resp.url:
                self._cache_put(Response(url=url, status=resp.status, headers=resp.headers,
                                         content=resp.content, encoding=resp.encoding))
        return resp
