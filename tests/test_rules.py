"""Offline tests for the filters and the Discord anti-spam policy. Run: python -m unittest discover tests"""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from contest_scraper import notify as nt
from contest_scraper.enrich import apply_extraction, merge_all
from contest_scraper.filters import Rules, exclusion_reason
from contest_scraper.models import Contest
from contest_scraper.output import Store

SOON = (date.today() + timedelta(days=20)).isoformat()


def make(title, text="", url="https://x.example/c", rules="", src="A", **kw):
    c = Contest(title=title, source=src, contest_url=url, listing_text=text, listing_url=url, end_date=kw.pop("end", SOON), **kw)
    c.add_source(src, url)
    apply_extraction(c, [("rules", rules)] if rules else [])
    return c


def why(*a, **kw):
    return exclusion_reason(make(*a, **kw), Rules())


class Filters(unittest.TestCase):
    def test_keeps_good(self):
        self.assertEqual(why("Win a trip to Zurich valued at $5,000"), "")
        self.assertEqual(why("Win a laptop valued at $1,300", "Follow us on Facebook. Enter with the online entry form."), "")

    def test_purchase(self):
        self.assertIn("Purchase", why("Win $5,000", "Buy any two participating products to enter."))
        self.assertEqual(why("Win $5,000", "Buy any two products to enter. No purchase necessary: use the online entry form."), "")
        self.assertEqual(why("Win $5,000", "Enter online. Get a bonus entry with any purchase."), "")

    def test_receipt(self):
        buy = "Buy any two products and upload your receipt to enter. "
        self.assertIn("Receipt", why("Win $5,000", buy))
        self.assertRegex(why("Win $5,000", buy + "To enter without making a purchase, mail a 3 x 5 card to the address below."), "Receipt|mail")
        self.assertIn("Receipt", why("Win $5,000", "No purchase necessary. Write your name on the back of your receipt and place it in the box."))
        self.assertEqual(why("Win $5,000", buy + "No purchase entry: complete the online entry form on the website."), "")
        self.assertEqual(why("Win $5,000", "Enter online. Entries are void upon receipt of a duplicate. Sponsor will send a prize after receipt of the release."), "")
        self.assertEqual(why("Win $5,000", "Enter online. Lost or stolen gift cards are replaced only with the original purchase receipt."), "")

    def test_value(self):
        self.assertIn("Low value", why("Win a $50 gift card"))
        self.assertEqual(why("Win a $150 gift card", instant_win=True), "")
        self.assertIn("best prize", why("Gift Card Instant Win Game", "(1,000) Winners will each receive a $5 gift card", instant_win=True))

    def test_junk(self):
        self.assertIn("Low-quality", why("Win a sticker pack"))
        self.assertIn("Low-quality", why("Win 1 of 100 mugs valued at $20"))

    def test_hard(self):
        for t in ("Tell us why you love camping in 100 words", "Upload a photo of your dog to enter", "Listen weekdays for the code word",
                  "Nominate a teacher"):
            self.assertIn("Hard", why("Win $5,000", t), t)
        mail = "Buy any two products to enter. To enter without making a purchase, hand print your name on a 3 x 5 card and send it by mail."
        self.assertIn("mail", why("Win $5,000", mail))

    def test_mail_only_free_entry(self):
        buy = "Purchase a specially-marked bag and scan the code. "
        post = ('Without purchase: hand print your name, email address and phone number on a 3" x 5" card, place in a stamped '
                "envelope and mail to: Tickets Promotion, P.O. Box 1, Rye, NY. ")
        self.assertIn("by mail only", why("Win $5,000", buy + post, instant_win=True))
        self.assertIn("by mail only", why("Win $5,000", buy + "No purchase necessary. The rules are available online at www.x.example. " + post))
        self.assertEqual(why("Win $5,000", buy + "No purchase entry: visit www.x.example and complete the online form, or mail a 3 x 5 card."), "")
        self.assertEqual(why("Win $5,000", buy + "No purchase necessary. Enter online daily. For a copy of the rules send a self-addressed stamped envelope."), "")

    def test_social_and_gleam(self):
        self.assertIn("Social", why("Win $5,000", url="https://www.instagram.com/p/1"))
        self.assertIn("Gleam", why("Win $5,000", url="https://gleam.io/abc"))
        self.assertEqual(why("Win $5,000", "You can enter through Facebook or by sending them an email."), "")

    def test_values_are_not_inflated(self):
        c = make("Win a golf driver valued at $500", "Over $17,000 in new prizes today.")
        self.assertEqual((c.value_top, c.value_total), (500, 500))
        c = make("Win a VIP game valued at $10,000", rules="PRIZES 2000 $7,780 prize value 24 prizes each $215")
        self.assertEqual(c.value_total, 10000)
        c = make("Win 1 of 3 prizes valued at $1,200, $750 and $500")
        self.assertEqual(c.value_total, 1200)
        c = make("Win 5 x", "(100) Winners will each receive a $100 Gift Card")
        self.assertEqual(c.value_total, 10000)

    def test_region(self):
        self.assertEqual(make("Win $900", "ELIGIBILITY: U.S. residents, 18+", home_region="US").regions, ["US"])
        self.assertEqual(make("Win $900", "Open to legal residents of Canada and the United States").regions, ["CA", "US"])

    def test_summary(self):
        s = make("Win a trip to Zurich valued at $5,000", num_prizes=None).summary
        self.assertTrue(s.startswith("Win a trip to Zurich · top prize $5,000"), s)


class Spam(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.tmp.name, "s.sqlite"))
        self.posts = []
        p = mock.patch.object(nt, "_post", lambda url, msg: self.posts.append(msg))
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.store.close)

    def run_(self, items, **kw):
        self.store.upsert(items)
        return nt.notify(self.store, items, "hook", **{"digest_hour": 0, **kw})

    def batch(self, n, tag, **kw):
        return [make(f"Win $9,00{i} {tag}", url=f"https://x.example/{tag}{i}", is_new=True, **kw) for i in range(n)]

    def test_one_digest_then_quiet(self):
        items = self.batch(30, "old")
        self.run_(items)
        self.run_(items)
        self.run_(items + self.batch(5, "new"))
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(len(self.posts[0]["embeds"]), 8)

    def test_digest_order(self):
        def c(name, end, seen):
            return make(f"Win $9,000 {name}", url=f"https://x.example/{name}", end=end, first_seen=seen)
        old, new = "2027-01-01T08:00:00", "2027-01-02T08:00:00"
        items = [c("late", "2027-05-01", old), c("undated", "", old), c("fresh", "2027-06-01", new), c("soon", "2027-01-05", old)]
        order, keys = nt.digest_order(items, "2027-01-01T09:00:00")
        self.assertEqual([x.title.split()[-1] for x in order], ["fresh", "soon", "late", "undated"])
        self.assertEqual(keys, {items[2].key})
        self.assertEqual(nt.digest_order(items, "")[1], set())  # first digest ever: nothing is "new"

    def test_protections_line(self):
        x = make("Win $9,000", protections=["reCAPTCHA v3 (invisible score)", "Rules: skill-testing question"])
        self.assertEqual(nt.protections_text(x), "Page: reCAPTCHA v3\nRules: skill question")
        self.assertIn("none found", nt.protections_text(make("Win $9,000")))
        self.assertIn("couldn't check", nt.protections_text(make("Win $9,000", url="")))

    def test_message_fits_discord_limits(self):
        items = [make("Win a trip " + "very long title " * 20, url=f"https://x.example/{i}?" + "q" * 280) for i in range(15)]
        msg, used = nt.build(items, "Top")
        self.assertEqual(len(used), len(msg["embeds"]))
        self.assertLessEqual(len(used), 10)
        self.assertLessEqual(sum(nt._size(e) for e in msg["embeds"]), 6000)
        for e in msg["embeds"]:
            self.assertLessEqual(len(e["title"]), 256)
            self.assertTrue(all(0 < len(f["value"]) <= 1024 for f in e["fields"]))

    def test_backlog_does_not_alert(self):
        items = self.batch(30, "iw", instant_win=True)
        self.run_(items)
        for c in items:
            c.is_new = False
        self.run_(items)
        self.assertEqual(len(self.posts), 1)

    def test_alert_cap(self):
        self.run_(self.batch(1, "first"))
        for i in range(4):
            self.run_(self.batch(3, f"iw{i}", instant_win=True))
        self.assertEqual(sum(len(m["embeds"]) for m in self.posts[1:]), 5)

    def test_same_contest_elsewhere_not_reposted(self):
        self.run_([make("Win a Kinder Bueno Fan Cave $9,000", src="A", url="https://a.example/1", instant_win=True)])
        self.run_([make("Kinder Bueno Fan Cave Instant Win $9,000", src="B", url="https://b.example/2", instant_win=True)])
        self.assertEqual(len(self.posts), 1)

    def test_failed_post_is_retried(self):
        items = self.batch(2, "x")
        with mock.patch.object(nt, "_post", side_effect=RuntimeError("down")):
            with self.assertRaises(RuntimeError):
                self.run_(items)
        self.run_(items)
        self.assertEqual(len(self.posts), 1)

    def test_merge_keeps_ids(self):
        a = make("Win a Kinder Bueno Fan Cave", src="A", url="https://a.example/1")
        b = make("Kinder Bueno Fan Cave giveaway", src="B", url="https://b.example/2")
        ids = {a.key, b.key}
        m = merge_all([a, b])
        self.assertEqual(len(m), 1)
        self.assertEqual(set(m[0].all_ids), ids)


class Page(unittest.TestCase):
    def test_page_is_safe_and_keeps_open_contests(self):
        from contest_scraper.output import write_html
        with tempfile.TemporaryDirectory() as d:
            store = Store(os.path.join(d, "s.sqlite"))
            old = make("Win $9,000 earlier", url="https://x.example/old")
            closed = make("Win $9,000 closed", url="https://x.example/closed", end="2020-01-01")
            store.upsert([old, closed])
            self.assertEqual([c.title for c in store.still_open(set())], [old.title])
            self.assertEqual(store.still_open({old.key}), [])
            self.assertGreater(store.new_since(), old.first_seen or "2000")  # the very first check is not "new"
            store.close()
            out = os.path.join(d, "r.html")
            write_html([make("Win $9,000 </script><script>alert(1)</script>")], out)
            with open(out, encoding="utf-8") as f:
                page = f.read()
            self.assertNotIn("<script>alert", page)
            self.assertNotIn("__DATA__", page)


class Cooldown(unittest.TestCase):
    def test_blocked_site_is_left_alone(self):
        from contest_scraper.fetcher import Fetcher
        calls = []

        class Resp:
            status_code, url, headers, encoding = 403, "https://b.example/x", {"content-type": "text/html"}, "utf-8"
            text = ""
            def iter_content(self, n): return [b"blocked"]
            def __enter__(self): return self
            def __exit__(self, *a): pass
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "c.sqlite")
            f = Fetcher(path, delay=0, respect_robots=False)
            f.session.get = lambda url, **k: calls.append(url) or Resp()
            f.get("https://b.example/x")
            self.assertTrue(f.get("https://b.example/y").error)
            f.close()
            f = Fetcher(path, delay=0, respect_robots=False)  # survives a restart
            self.assertIn("b.example", f.cooling())
            f.close()
        self.assertEqual(len(calls), 1)


class Problems(unittest.TestCase):
    def test_dropped_connection_is_retried_then_reported(self):
        import requests
        from contest_scraper import fetcher as fm
        with tempfile.TemporaryDirectory() as d, mock.patch.object(fm.time, "sleep"):
            f = fm.Fetcher(os.path.join(d, "c.sqlite"), delay=0, respect_robots=False)
            f.session.get = mock.Mock(side_effect=requests.exceptions.ReadTimeout("slow"))
            self.assertTrue(f.get("https://b.example/x", max_age=300).error)
            self.assertEqual(f.session.get.call_count, 2)
            self.assertEqual(f.problems, {"b.example": "ReadTimeout"})
            f.close()


class Proxies(unittest.TestCase):
    def test_next_proxy_when_one_is_down(self):
        import requests
        from contest_scraper.fetcher import Fetcher
        with tempfile.TemporaryDirectory() as d:
            f = Fetcher(os.path.join(d, "c.sqlite"), delay=0, proxies=["http://one", "http://two"])

            def get(url, **k):
                if f.session.proxies["https"] == "http://one":
                    raise requests.exceptions.ProxyError("http://user:secret@one")
                return "ok"
            f.session.get = get
            self.assertEqual(f._request("https://a.example"), "ok")
            f.session.get = mock.Mock(side_effect=requests.exceptions.ProxyError("http://user:secret@two"))
            with self.assertRaises(requests.exceptions.ProxyError) as e:
                f._request("https://a.example")
            self.assertNotIn("secret", str(e.exception))
            f.close()


if __name__ == "__main__":
    unittest.main()
