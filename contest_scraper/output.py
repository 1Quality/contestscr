from __future__ import annotations

import csv
import html
import json
import os
import sqlite3
from datetime import datetime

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


def write_html(items: list[Contest], path: str) -> None:
    data = json.dumps([c.to_dict() for c in items], ensure_ascii=False).replace("</", "<\\/")
    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    with open(path, "w", encoding="utf-8") as f:
        f.write(_TEMPLATE.replace("__DATA__", data).replace("__GENERATED__", html.escape(generated)))


_TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Contest Report</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--fg:#1d2330;--muted:#5d6678;--line:#e2e5ea;--accent:#c8102e;--chip:#eef1f5;--iw:#b7791f;--iwbg:#fdf3dc;--warn:#9b2c2c;--warnbg:#fde8e8}
@media (prefers-color-scheme:dark){:root{--bg:#12151b;--card:#1b2029;--fg:#e6e9ef;--muted:#9aa3b2;--line:#2b3240;--accent:#ff5a6e;--chip:#252c38;--iw:#f6c453;--iwbg:#3a2f12;--warn:#ffb4b4;--warnbg:#3b1d1d}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
header{padding:20px 16px 8px;max-width:1200px;margin:auto}h1{margin:0 0 4px;font-size:22px}h1 span{color:var(--accent)}
.sub{color:var(--muted)}.bar{display:flex;flex-wrap:wrap;gap:8px;padding:12px 16px;max-width:1200px;margin:auto;position:sticky;top:0;background:var(--bg);z-index:2;border-bottom:1px solid var(--line)}
input,select{font:inherit;padding:7px 10px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--fg)}input[type=search]{flex:1;min-width:180px}
label{display:flex;align-items:center;gap:6px;color:var(--muted)}
main{max-width:1200px;margin:auto;padding:12px 16px 40px;display:grid;gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px}
.top{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}.t{font-weight:650;font-size:15px}.t a{color:inherit}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}.chip{background:var(--chip);border-radius:999px;padding:2px 9px;font-size:12px}
.iw{background:var(--iwbg);color:var(--iw);font-weight:600}.pr{background:var(--warnbg);color:var(--warn)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin:8px 0}
.k{color:var(--muted);font-size:12px}.v{font-weight:550}.sum{margin:6px 0}
details{margin-top:6px}summary{cursor:pointer;color:var(--muted)}ol{margin:6px 0;padding-left:20px}
.links a{margin-right:12px;color:var(--accent)}.muted{color:var(--muted)}
</style></head><body>
<header><h1>US + Canada Contests <span>Report</span></h1><div class="sub">Generated __GENERATED__ · <span id="count"></span></div></header>
<div class="bar">
<input type="search" id="q" placeholder="Search title, sponsor, prize…">
<select id="sort"><option value="end">Closing soonest</option><option value="posted">Newest posted</option><option value="value">Highest value</option><option value="prizes">Most prizes</option></select>
<select id="reg"><option value="">US + Canada</option><option value="CA">Open to Canada</option><option value="US">Open to US</option></select>
<select id="prov"><option value="">Any province</option></select>
<label><input type="checkbox" id="nw"> New</label>
<label><input type="checkbox" id="iw"> Instant win only</label>
<label><input type="checkbox" id="open" checked> Hide expired</label>
</div>
<main id="list"></main>
<script>
const DATA=__DATA__;
const PROV=["AB","BC","MB","NB","NL","NS","NT","NU","ON","PE","QC","SK","YT"];
const $=s=>document.querySelector(s);PROV.forEach(p=>{const o=document.createElement('option');o.value=p;o.textContent='Open to '+p;$('#prov').append(o)});
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const val=c=>c.value_total||0;const FL={CA:"🇨🇦",US:"🇺🇸"};const usd=n=>n?"$"+n.toLocaleString():"";const safe=u=>/^https?:/i.test(u||"")?u:"#";const today=new Date().toISOString().slice(0,10);
function render(){
 const q=$('#q').value.toLowerCase(),iw=$('#iw').checked,nw=$('#nw').checked,reg=$('#reg').value,open=$('#open').checked,prov=$('#prov').value,sort=$('#sort').value;
 let rows=DATA.filter(c=>(!nw||c.is_new)&&(!reg||c.regions.includes(reg))&&(!iw||c.instant_win)&&(!open||!c.end_date||c.end_date>=today)&&(!prov||!c.excluded_regions.includes(prov))
  &&(!q||[c.title,c.sponsor,c.prizes,c.summary].join(' ').toLowerCase().includes(q)));
 rows.sort((a,b)=>sort=='end'?(a.end_date||'9999').localeCompare(b.end_date||'9999'):sort=='posted'?(b.posted_date||'').localeCompare(a.posted_date||''):sort=='value'?val(b)-val(a):(b.num_prizes||0)-(a.num_prizes||0));
 $('#count').textContent=rows.length+' of '+DATA.length+' contests';
 $('#list').innerHTML=rows.map(c=>{
  const prot=(c.protections||[]).filter(p=>!p.startsWith('Rules:'));const rp=(c.protections||[]).filter(p=>p.startsWith('Rules:'));
  const f=(k,v)=>v?`<div><div class="k">${k}</div><div class="v">${esc(v)}</div></div>`:'';
  return `<article class="card"><div class="top"><div class="t"><a href="${esc(safe(c.contest_url||c.listing_url))}" target="_blank" rel="noopener">${esc(c.title)}</a></div>
  <div class="muted">${esc(c.sponsor)}</div></div>
  <div class="chips">${c.is_new?'<span class="chip iw">NEW</span>':''}<span class="chip">${c.regions.map(r=>FL[r]||r).join(' ')}</span>${c.instant_win?'<span class="chip iw">⚡ Instant win</span>':''}${c.entry_frequency?`<span class="chip">${esc(c.entry_frequency)}</span>`:''}
  ${c.min_age?`<span class="chip">${esc(c.min_age)}</span>`:''}${c.excluded_regions.length?`<span class="chip">No ${esc(c.excluded_regions.join(', '))}</span>`:''}
  ${c.purchase?`<span class="chip">${esc(c.purchase)}</span>`:''}${prot.map(p=>`<span class="chip pr">🛡 ${esc(p)}</span>`).join('')}
  ${(c.platforms||[]).map(p=>`<span class="chip">${esc(p)}</span>`).join('')}</div>
  <div class="grid">${f('Start',c.start_date)}${f('Closes',c.end_date)}${f('Draw',c.draw_date)}${f('# Prizes',c.num_prizes)}${f('Best prize',usd(c.value_top))}${f('Total value',usd(c.value_total))}</div>
  <div class="sum">${esc(c.summary)}</div>
  ${c.prizes?`<details><summary>Prizes</summary><p>${esc(c.prizes)}</p></details>`:''}
  ${c.entry_steps.length?`<details><summary>Entry steps</summary><ol>${c.entry_steps.map(s=>`<li>${esc(s)}</li>`).join('')}</ol></details>`:''}
  ${(c.eligibility||rp.length)?`<details><summary>Eligibility &amp; rule restrictions</summary><p>${esc(c.eligibility)}</p><ul>${rp.map(p=>`<li>${esc(p.slice(7))}</li>`).join('')}</ul></details>`:''}
  ${c.notes.length?`<details><summary>Notes</summary><ul>${c.notes.map(n=>`<li>${esc(n)}</li>`).join('')}</ul></details>`:''}
  <div class="links" style="margin-top:8px">${c.contest_url?`<a href="${esc(safe(c.contest_url))}" target="_blank" rel="noopener">Enter</a>`:''}
  ${c.rules_url?`<a href="${esc(safe(c.rules_url))}" target="_blank" rel="noopener">Official rules</a>`:'<span class="muted">Rules not found</span>'}
  ${c.sources.map(s=>`<a href="${esc(safe(s.url))}" target="_blank" rel="noopener">${esc(s.name)}</a>`).join('')}</div></article>`}).join('')||'<p class="muted">No contests match.</p>';
}
['#q','#nw','#reg','#sort','#prov','#iw','#open'].forEach(s=>$(s).addEventListener('input',render));render();
</script></body></html>"""
