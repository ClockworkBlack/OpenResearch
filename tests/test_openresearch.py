"""Offline test suite: python -m unittest discover -s tests"""
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from openresearch import Config, Fetcher, crawl, extract, map_site, read, read_many, research, search  # noqa: E402
from openresearch import mcp_server, rank  # noqa: E402
from importlib import import_module  # noqa: E402

S = import_module("openresearch.search")   # the package also exports a search() function
from openresearch.dom import parse, select  # noqa: E402
from openresearch.extract import extract_html  # noqa: E402
from openresearch.tools import TOOLS, call  # noqa: E402
from fixture_site import ARTICLE, Site  # noqa: E402


def make_fetcher(tmp, **kw):
    cfg = Config(cache_dir=tmp, allow_private=True, min_delay=0, wayback_fallback=False, render="never", **kw)
    return Fetcher(cfg)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site = Site()
        cls.base = cls.site.base

    @classmethod
    def tearDownClass(cls):
        cls.site.close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.f = make_fetcher(self.tmp.name)

    def tearDown(self):
        self.f.close()
        self.tmp.cleanup()


class TestDom(unittest.TestCase):
    def test_broken_html_and_selectors(self):
        doc = parse("<ul><li>one<li>two <b>bold</ul><p>para<p>next<div id=x class='a b'><a href='/k'>k</a></div>")
        self.assertEqual([n.text() for n in select(doc, "li")], ["one", "two bold"])
        self.assertEqual(len(select(doc, "p")), 2)
        self.assertEqual(select(doc, "div#x.a > a[href^='/']")[0].get("href"), "/k")
        self.assertEqual(len(select(doc, "li:nth-child(2), p:first-child")), 1)
        self.assertEqual(select(doc, "li:contains(two)")[0].text(), "two bold")
        self.assertEqual(len(select(doc, "div:not(.zzz)")), 1)

    def test_css_selectors(self):
        doc = parse("<html><body><h2 id=t>Title</h2><p class='lead intro'>a</p><p lang='en-GB'>b</p><p></p>"
                    "<ul><li>1</li><li class=x>2</li><li>3</li><li>4</li><li>5</li></ul>"
                    "<div><span>s1</span><em>e</em><span>s2</span></div><div><b>only</b></div>"
                    "<form><input type=checkbox checked><input name=q disabled><a href='/doc.PDF'>pdf</a>"
                    "<a href='https://x.example/'>ext</a><a>no link</a></form>"
                    "<table><tr><th>Date</th><th>Item</th></tr><tr><td>Mon</td><td>Budget, 2026</td></tr></table>"
                    "</body></html>")
        texts = lambda sel: [n.text() for n in select(doc, sel)]
        self.assertEqual(texts("h2 + p"), ["a"])                           # adjacent sibling
        self.assertEqual(texts("h2 ~ p"), ["a", "b", ""])                  # any later sibling
        self.assertEqual(texts("li:nth-child(odd)"), ["1", "3", "5"])
        self.assertEqual(texts("li:nth-child(2n+2)"), ["2", "4"])
        self.assertEqual(texts("li:nth-last-child(-n+2)"), ["4", "5"])
        self.assertEqual(texts("li.x ~ li:not(:last-child)"), ["3", "4"])
        self.assertEqual(texts("div span:first-of-type, div span:last-of-type"), ["s1", "s2"])
        self.assertEqual(texts("div > :only-child"), ["only"])
        self.assertEqual(texts("div > em:nth-of-type(1)"), ["e"])
        self.assertEqual(len(select(doc, "p:empty")), 1)
        self.assertEqual(texts("p[class~=intro]"), ["a"])
        self.assertEqual(texts("p[lang|=en]"), ["b"])
        self.assertEqual(texts("a[href$='.pdf' i]"), ["pdf"])
        self.assertEqual(texts("a[href*=\"x.example\"]"), ["ext"])
        self.assertEqual(texts("form a:link"), ["pdf", "ext"])
        self.assertEqual(len(select(doc, "input:checked")), 1)
        self.assertEqual(select(doc, "input:disabled")[0].get("name"), "q")
        self.assertEqual(texts("div:has(> b)"), ["only"])
        self.assertEqual(texts("h2:has(+ p.lead)"), ["Title"])
        self.assertEqual(texts("tr:has(td:contains('Budget, 2026')) > td:first-child"), ["Mon"])
        self.assertEqual(texts(":is(h2, em):where(#t, em)"), ["Title", "e"])
        self.assertEqual(texts("th:contains(Date) ~ th"), ["Item"])
        self.assertEqual(len(select(doc, ":root")), 1)
        for bad, hint in (("p::text b", "pseudo-elements go at the very end"), ("ul >", "ends with a combinator"),
                          ("li:nth-child(x)", ":nth argument"), ("p:hover", "unsupported pseudo-class"),
                          ("div:has(b", "unbalanced")):
            with self.assertRaises(ValueError, msg=bad) as e:
                select(doc, bad)
            self.assertIn(hint, str(e.exception), bad)

    def test_html_serializer(self):
        doc = parse("<div class='a' data-x='1 < 2'><p>Fish &amp; chips<br>today</p><script>if (a < b) go()</script>"
                    "<input disabled></div>")
        div = select(doc, "div")[0]
        self.assertEqual(div.html(), '<div class="a" data-x="1 &lt; 2"><p>Fish &amp; chips<br>today</p>'
                                     '<script>if (a < b) go()</script><input disabled></div>')
        self.assertEqual(select(doc, "p")[0].html(outer=False), "Fish &amp; chips<br>today")
        deep = parse("<div>" * 3000 + "deep" + "</div>" * 3000)
        self.assertTrue(deep.html().count("<div>") >= 1)                # no recursion limit on deep pages


class TestExtract(unittest.TestCase):
    def setUp(self):
        self.d = extract_html(ARTICLE, "http://news.example/article")
        self.md = self.d["markdown"]

    def test_metadata(self):
        self.assertEqual(self.d["title"], "Solar Storage Costs Fall | Example News")
        self.assertEqual(self.d["published"], "2026-03-14")
        self.assertEqual(self.d["author"], "Staff Writer")
        self.assertEqual(self.d["lang"], "en")

    def test_boilerplate_removed(self):
        for junk in ("Trending", "weird tricks", "cookies", "Copyright", "Tweet", "Other story", "tracking", "About"):
            self.assertNotIn(junk, self.md, junk)

    def test_structure_kept(self):
        self.assertIn("# Solar Storage Costs Fall", self.md)
        self.assertIn("## Why prices dropped", self.md)
        self.assertIn("**18 percent**", self.md)
        self.assertIn("[annual survey](http://news.example/reports/annual?utm_source=x)", self.md)
        self.assertIn("- Lithium carbonate fell by half\n- Factory scale doubled\n  - Mostly in Asia", self.md)
        self.assertIn("| Region | 2024 | 2025 |\n| --- | --- | --- |\n| Europe | $210 | $172 |", self.md)
        self.assertIn("```python\ndef payback(cost, saving):\n    return cost / saving\n```", self.md)
        self.assertIn("> Storage is now cheaper", self.md)

    def test_full_mode_keeps_everything(self):
        full = extract_html(ARTICLE, "http://news.example/article", mode="full")["markdown"]
        self.assertIn("Trending", full)
        self.assertNotIn("tracking", full)

    def test_links_none(self):
        md = extract_html(ARTICLE, "http://news.example/a", link_style="none")["markdown"]
        self.assertIn("annual survey", md)
        self.assertNotIn("](", md)

    def test_no_semantic_tags(self):
        html = ("<html><body><div class='menu'><a href='/a'>A</a><a href='/b'>B</a></div><div class='wrap'><div>"
                + "".join(f"<p>Paragraph {i} has enough words, commas, and substance to be scored as content.</p>"
                          for i in range(8)) + "</div></div><div class='footer'>Footer junk here</div></body></html>")
        md = extract_html(html)["markdown"]
        self.assertIn("Paragraph 7", md)
        self.assertNotIn("Footer junk", md)


    def test_utility_hidden_classes_kept(self):
        body = "Release notes: added a feature, fixed a bug, and improved startup time for large projects. "
        html = ("<html><body><div class='wrap'>"
                + "".join(f"<div class='update'><span>Day {i}</span><div class='flex-1 overflow-hidden'>"
                          f"<p>{body}Item {i}.</p></div></div>" for i in range(6))
                + "<div class='hidden md:block'><p>Shown on wide screens, with plenty of words here.</p></div>"
                + "<div class='hidden'><p>Really hidden text that never shows.</p></div></div></body></html>")
        md = extract_html(html)["markdown"]
        self.assertIn("Item 0.", md)
        self.assertIn("Item 5.", md)
        self.assertIn("Shown on wide screens", md)
        self.assertNotIn("Really hidden", md)

    def test_react_streamed_segments(self):
        html = ('<html><head><title>Streamed</title></head><body><main><h1>Streamed article</h1>'
                '<!--$?--><template id="B:0"></template><div role="status"><span>Loading</span></div><!--/$-->'
                '</main><div hidden id="S:0"><div class="intro"><p>Intro paragraph that the server streamed '
                'in later, with enough words to count as real content.</p></div><template id="P:1"></template>'
                '</div><script>$RC("B:0","S:0")</script><div hidden id="S:1"><div class="article-body"><p>Body '
                'paragraph from a nested segment, also long enough to be kept as content.</p></div></div>'
                '</body></html>')
        md = extract_html(html, "https://x.example/a")["markdown"]
        self.assertIn("Intro paragraph", md)
        self.assertIn("Body paragraph from a nested segment", md)
        self.assertNotIn("Loading", md)
        self.assertEqual(md.count("Intro paragraph"), 1)
        full = extract_html(html, "https://x.example/a", mode="full")["markdown"]
        self.assertEqual(full.count("Body paragraph"), 1)

    def test_react_hex_and_nested_segments(self):
        html = ('<html><body><main><h1>Hex ids</h1><!--$?--><template id="B:a"></template><p>Loading</p><!--/$-->'
                '</main><div hidden id="S:a"><p>Segment a paragraph, streamed in later with enough words to count.'
                '</p><template id="P:1f"></template><div hidden id="S:1f"><p>Segment 1f paragraph, nested inside '
                'segment a, and long enough to be kept.</p></div></div><script>$RC("B:a","S:a")</script></body></html>')
        md = extract_html(html, "https://x.example/a")["markdown"]
        self.assertIn("Segment a paragraph", md)
        self.assertIn("Segment 1f paragraph", md)
        self.assertNotIn("Loading", md)
        self.assertEqual(md.count("Segment 1f"), 1)

    def test_page_builder_blocks_kept(self):
        minutes = "".join(f"<li><a href='/minutes-{i}.pdf'>Board meeting minutes, March {i}, 2026</a></li>"
                          for i in range(1, 9))
        html = ("<html><body><header><a href='/'>Home</a></header><div class='elementor elementor-42'>"
                "<div class='elementor-element elementor-widget elementor-widget-heading'><h1>Board</h1></div>"
                "<div class='elementor-element elementor-widget elementor-widget-text-editor'><p>The board meets "
                "quarterly; agendas, minutes and recordings are posted here after each meeting.</p></div>"
                + "".join(f"<div class='elementor-element elementor-widget elementor-widget-icon-list'><h2>{y}</h2>"
                          f"<ul>{minutes}</ul></div>" for y in (2026, 2025))
                + "</div><div class='footer-widget'>" + "<a href='/x'>Footer link text</a> " * 10
                + "</div></body></html>")
        md = extract_html(html, "https://board.example/")["markdown"]
        self.assertIn("Board meeting minutes, March 8, 2026", md)       # a builder's "widget" is a content block
        self.assertIn("## 2025", md)
        self.assertNotIn("Footer link text", md)                        # a real footer widget still goes

    def test_weak_class_words_judged_by_links(self):
        para = "<p>{}: the council meets on the first Monday of each month, and minutes are posted a week later.</p>"
        html = ("<html><body><div class='nav-menu'><a href='/a'>Home page</a> <a href='/b'>About the town</a></div>"
                "<div class='page_content container container-with-nav'><h1>Open Records</h1>"
                + para.format("Records") + para.format("Requests")
                + "<ul class='side-nav'><li><a href='/x'>Agendas and minutes</a></li>"
                  "<li><a href='/y'>Budget documents</a></li></ul>"
                "<div class='wsite-not-footer'>" + para.format("Hours") + "</div></div>"
                "<div class='related-posts'><p>A related story that goes, even though it is plain text.</p></div>"
                "<div class='site-footer'>" + "<a href='/p'>Privacy policy and site map</a> " * 25 + "</div>"
                "</body></html>")
        md = extract_html(html, "https://town.example/open-records")["markdown"]
        self.assertIn("Records: the council meets", md)                  # "-nav" on the content wrapper
        self.assertIn("Hours: the council meets", md)                    # "not-footer" is text, not links
        for gone in ("Home page", "Agendas and minutes", "related story", "Privacy policy"):
            self.assertNotIn(gone, md)


    def test_dates(self):
        from openresearch.extract import norm_date
        for raw, want in (("2017/06/12", "2017-06-12"), ("12 Jun 2017", "2017-06-12"), ("June 12, 2017", "2017-06-12"),
                          ("2026-11-13T02:00:00Z", "2026-11-13"), ("May 2026", ""), ("13/45/2026", "")):
            self.assertEqual(norm_date(raw), want, raw)
        page = "<html><head>{}</head><body><main><p>" + "Words, words and more words. " * 20 + "</p>{}</main></body></html>"
        meta = extract_html(page.format('<meta name="citation_online_date" content="2023/08/02">'
                                        '<meta name="citation_date" content="2017/06/12">', ""))
        self.assertEqual(meta["published"], "2017-06-12")
        ld = '<script type="application/ld+json">[{"@type":"Article","datePublished":"3 March 2024"}]</script>'
        self.assertEqual(extract_html(page.format(ld, ""))["published"], "2024-03-03")
        self.assertEqual(extract_html(page.format("", ""), "https://x.example/2025/01/09/post")["published"], "2025-01-09")
        listing = '<time datetime="2026-01-01">a</time><time datetime="2026-02-02">b</time>'
        self.assertEqual(extract_html(page.format("", listing))["published"], "")       # a listing has no one date

    def test_markdown_cleanups(self):
        para = "<p>Real paragraph text with enough words, commas, and substance to be kept as content.</p>"
        toc = ("<ul><li><a href='#one'>Section one</a></li><li><a href='#two'>Section two</a></li>"
               "<li><a href='#three'>Section three</a></li></ul>")
        html = ("<html><body><main>" + toc + "<h2>Section one<a class='headerlink' href='#one'>¶</a></h2>" + para * 3
                + "<dl><dt>setting<a href='#setting'>¶</a></dt><dd>What it does.</dd></dl>"
                + "<ul><li>A promo line long enough to matter, shown for desktop and for mobile</li></ul>" * 2
                + "<table><tr><td>1.</td><td></td><td>First story</td></tr><tr><td>2.</td><td></td>"
                  "<td>Second story</td></tr></table></main></body></html>")
        md = extract_html(html)["markdown"]
        self.assertNotIn("Section three", md)                # jump-link table of contents
        self.assertNotIn("¶", md)
        self.assertIn("## Section one\n", md)
        self.assertEqual(md.count("A promo line"), 1)        # back-to-back duplicate block
        self.assertIn("| 1. | First story |\n| --- | --- |\n| 2. | Second story |", md)   # spacer column gone


class TestRank(unittest.TestCase):
    def test_focus_returns_relevant_passage_only(self):
        md = extract_html(ARTICLE, "http://news.example/article")["markdown"] + "\n\n" + "\n\n".join(
            f"## Filler {i}\n\n" + "Nothing relevant lives in this padding paragraph about gardening. " * 12
            for i in range(30))
        text, matched = rank.focus(md, "how many kilowatt-hours does a household need", 300)
        self.assertTrue(matched)
        self.assertIn("ten and fifteen kilowatt-hours", text)
        self.assertLess(rank.est_tokens(text), 340)
        self.assertLess(len(text), len(md) / 5)

    def test_focus_no_match(self):
        text, matched = rank.focus("# T\n\nalpha beta gamma", "zebra", 100)
        self.assertFalse(matched)

    def test_truncate_pagination(self):
        md = "\n\n".join(f"Paragraph number {i} " + "word " * 40 for i in range(50))
        first, nxt = rank.truncate(md, 200)
        self.assertIsNotNone(nxt)
        second, _ = rank.truncate(md, 200, nxt)
        self.assertTrue(md.startswith(first))
        self.assertEqual(md[nxt:nxt + len(second)], second)

    def test_dedupe(self):
        a = rank.Chunk("the quick brown fox jumps over the lazy dog near the river bank today")
        b = rank.Chunk("The quick brown fox jumps over the lazy dog near the river bank today!")
        c = rank.Chunk("completely different words about battery storage pricing in european markets")
        self.assertEqual(len(rank.dedupe([a, b, c])), 2)


class TestFetch(Base):
    def test_read_article(self):
        p = read(self.f, self.base + "/article")
        self.assertTrue(p.ok, p.error)
        self.assertEqual(p.published, "2026-03-14")
        self.assertIn("## Regional figures", p.content)
        self.assertIn("published 2026-03-14", p.render())

    def test_cache_and_fresh(self):
        read(self.f, self.base + "/docs/c")
        p = read(self.f, self.base + "/docs/c")
        self.assertEqual(p.via, "cache")
        before = self.site.hits["/docs/c"]
        read(self.f, self.base + "/docs/c", max_age=0)
        self.assertEqual(self.site.hits["/docs/c"], before + 1)

    def test_conditional_revalidation(self):
        r1 = self.f.fetch(self.base + "/etag")
        r2 = self.f.fetch(self.base + "/etag", max_age=0)
        self.assertTrue(r1.ok and r2.ok)
        self.assertTrue(r2.from_cache)             # server said 304; body came from the cache

    def test_redirect_retry_charset(self):
        self.assertTrue(read(self.f, self.base + "/redirect").final_url.endswith("/article"))
        self.assertTrue(read(self.f, self.base + "/flaky").ok)
        self.assertIn("café crème", read(self.f, self.base + "/latin1").markdown)

    def test_robots(self):
        p = read(self.f, self.base + "/private/secret")
        self.assertIn("robots.txt", p.error)
        f2 = make_fetcher(self.tmp.name + "2", respect_robots=False)
        self.assertTrue(read(f2, self.base + "/private/secret").ok)
        f2.close()

    def test_robots_is_read_once_for_pages_asked_for_together(self):
        before = self.site.hits.get("/robots.txt", 0)
        pages = read_many(self.f, [self.base + p for p in ("/article", "/docs/a", "/docs/b", "/docs/c", "/blog")])
        self.assertTrue(all(p.ok for p in pages), [p.error for p in pages])
        self.assertEqual(self.site.hits.get("/robots.txt", 0) - before, 1)

    def test_time_wasters_are_not_repeated(self):
        import time
        n, t0 = self.site.hits.get("/slow", 0), time.monotonic()
        r = self.f.fetch(self.base + "/slow", timeout=1, retries=2)     # a timeout is not tried again
        self.assertIn("timed out", r.error)
        self.assertEqual(self.site.hits["/slow"] - n, 1)
        self.assertLess(time.monotonic() - t0, 2.5)
        import socket
        with socket.socket() as s:                                       # a port nothing listens on
            s.bind(("127.0.0.1", 0))
            closed = f"http://127.0.0.1:{s.getsockname()[1]}"
        first = self.f.fetch(closed + "/a", retries=2)
        self.assertIn("refused", first.error)
        t0 = time.monotonic()
        again = self.f.fetch(closed + "/b")                              # the same host: not asked again for now
        self.assertIn("was not asked again", again.error)
        self.assertLess(time.monotonic() - t0, 0.2)
        self.assertTrue(self.f.fetch(self.base + "/article").ok)        # other hosts are unaffected

    def test_out_of_time_is_not_blamed_on_the_site(self):
        from openresearch import trace
        self.f.cfg.min_delay = 0.5
        self.assertTrue(self.f.fetch(self.base + "/robots.txt", robots=False).ok)
        with trace.active(trace.Trace("fetch", {}, budget=1.2)):
            self.assertTrue(self.f.fetch(self.base + "/article").ok)
            r = self.f.fetch(self.base + "/docs/a")                      # its turn would come after the call ends
        self.assertEqual(r.error, "skipped: this call's time limit was reached first")

    def test_private_network_guard(self):
        f = Fetcher(Config(cache_dir=self.tmp.name + "3"))
        for url in (self.base + "/article", "http://localhost/x", "http://169.254.169.254/latest/meta-data",
                    "http://10.0.0.5/", "file:///etc/passwd", "http://[::1]/", "http://100.64.0.1/",
                    "http://[::ffff:10.0.0.5]/", "http://[::ffff:169.254.169.254]/"):
            self.assertTrue(f.fetch(url).error, url)
        f.close()

    def test_other_formats(self):
        feed = read(self.f, self.base + "/feed.xml")
        self.assertIn("- [First post](http://x.example/1) - Mon, 02 Mar 2026\n  Hello world", feed.markdown)
        self.assertIn('"sizes"', read(self.f, self.base + "/data.json").markdown)

    def test_pdf(self):
        import importlib.util
        import shutil
        if not (importlib.util.find_spec("pypdf") or importlib.util.find_spec("pdfminer") or shutil.which("pdftotext")):
            self.skipTest("no PDF backend installed")
        pdf = read(self.f, self.base + "/paper.pdf")
        self.assertTrue(pdf.ok, pdf.error)
        self.assertIn("9000 units", pdf.markdown)

    def test_errors_do_not_raise(self):
        p = read(self.f, self.base + "/missing")
        self.assertFalse(p.ok)
        self.assertIn("404", p.error)
        self.assertIn("ERROR", p.render())

    def test_javascript_shell_is_reported_not_returned_empty(self):
        p = read(self.f, self.base + "/spa")
        self.assertFalse(p.ok)
        self.assertIn("JavaScript", p.error)

    def test_browser_only_on_request_and_renders_are_remembered(self):
        import openresearch.page as P
        shell = "<html><body><main><h1>Rendered headline</h1><p>" + "Words from the browser. " * 30 + "</p></main></body></html>"
        self.f.cfg.render = "ask"                                              # the default
        with mock.patch.object(P, "_render_js", return_value=(shell, "")) as browser, \
                mock.patch.object(P, "browser_available", return_value=True):
            p = read(self.f, self.base + "/spa")                               # not asked: no browser, no wait
            self.assertEqual(browser.call_count, 0)
            self.assertIn("ask again with render: true", p.error)
            p = read(self.f, self.base + "/spa", render="always")              # asked: rendered once...
            self.assertEqual((browser.call_count, p.via), (1, "rendered"))
            self.assertIn("Words from the browser", p.markdown)
            again = read(self.f, self.base + "/spa", render="always")          # ...then remembered
            self.assertEqual((browser.call_count, again.via), (1, "rendered"))
            self.assertIn("Words from the browser", again.markdown)
            read(self.f, self.base + "/spa", render="always", max_age=0)       # fresh: renders anew
            self.assertEqual(browser.call_count, 2)
            self.f.cfg.render = "auto"                                         # auto: empty pages render by themselves
            self.assertEqual(read(self.f, self.base + "/spa", max_age=0).via, "rendered")
            self.assertEqual(browser.call_count, 3)
        import time
        two_minutes_later = time.time() + 120
        with mock.patch.object(P.time, "time", return_value=two_minutes_later):
            self.assertIn("saved copy from", read(self.f, self.base + "/spa", render="always").header())

    def test_wayback_fallback(self):
        import openresearch.page as P
        self.f.cfg.wayback_fallback = True
        real_json, real_fetch = self.f.get_json, self.f.fetch
        self.f.get_json = lambda url, **kw: {"archived_snapshots": {"closest": {"available": True, "timestamp": "20250101000000"}}}
        self.f.fetch = lambda url, **kw: real_fetch(self.base + "/docs/b", **{k: v for k, v in kw.items() if k != "robots"}) \
            if "web.archive.org" in url else real_fetch(url, **kw)
        try:
            p = read(self.f, self.base + "/missing")
            slow = read(self.f, self.base + "/slow", timeout=1)          # no answer in time: the Archive too
        finally:
            self.f.get_json, self.f.fetch = real_json, real_fetch
        self.assertTrue(p.ok, p.error)
        self.assertEqual((p.via, p.snapshot[:8]), ("wayback", "20250101"))
        self.assertIn("Internet Archive copy from 20250101", p.render())
        self.assertEqual((slow.via, slow.ok), ("wayback", True))

    def test_blocked_pages_say_why_and_fail_fast(self):
        for _ in range(2):                                               # a wall is never kept as the page
            p = read(self.f, self.base + "/walled")
            self.assertEqual(p.error, "HTTP 200 (the site blocks automated readers with a browser check)")
        self.assertEqual(self.site.hits["/walled"], 2)
        p = read(self.f, self.base + "/challenge")
        self.assertIn("HTTP 403", p.error)
        self.assertIn("browser check", p.error)
        r = self.f.fetch(self.base + "/busy")
        self.assertIn("rate limited", r.error)
        self.assertEqual(self.site.hits["/busy"], 1)          # Retry-After: 1 hour is not worth waiting for
        self.f.fetch(self.base + "/down", retries=0)
        self.assertEqual(self.site.hits["/down"], 1)

    def test_read_many_keeps_order(self):
        pages = read_many(self.f, [self.base + "/docs/b", self.base + "/missing", self.base + "/docs/a"])
        self.assertEqual([p.title for p in pages], ["Docs: Configure", "", "Docs: Install"])


class TestBrowserOffline(Base):
    """The browser's rules and bookkeeping, without starting a browser."""

    def test_actions_are_checked_before_anything_opens(self):
        from openresearch.browser import describe, parse_actions
        steps = parse_actions(["Load more", {"type": " heat pumps ", "into": "Search"}, {"scroll": 99},
                               {"wait": "2"}, {"wait": "Results"}, {"select": "2026", "into": "Year"},
                               {"type": "x", "submit": False}])
        self.assertEqual(steps, [{"click": "Load more"}, {"type": "heat pumps", "into": "Search", "submit": True},
                                 {"scroll": 20}, {"wait": 2.0}, {"wait": "Results"},
                                 {"select": "2026", "into": "Year"}, {"type": "x", "submit": False}])
        self.assertEqual([describe(x) for x in steps[:4]], ['click "Load more"',
                         'type "heat pumps" into "Search" and press Enter', "scroll 20 screens", "wait 2s"])
        for bad in ([{"click": "a", "type": "b"}], [{}], [{"scroll": "lots"}], [{"click": ""}], [{"click": "a", "into": "b"}],
                    [{"hover": "x"}], [{"click": str(i)} for i in range(11)], "not a list of steps".split()):
            with self.assertRaises(ValueError, msg=bad):
                parse_actions(bad if bad != ["not", "a", "list", "of", "steps"] else 5)
        with self.assertRaises(ValueError):                       # the tool says what is wrong
            call(self.f, "browse", {"url": self.base + "/more", "actions": [{"push": "Load more"}]})

    def test_personal_detail_fields_are_refused(self):
        from openresearch.browser import refuse_field
        refused = [{"type": "password"}, {"type": "email"}, {"type": "tel"}, {"type": "text", "signin": True},
                   {"type": "text", "autocomplete": "cc-number"}, {"type": "text", "autocomplete": "shipping street-address"},
                   {"type": "text", "name": "user_email"}, {"type": "text", "id": "billingPhone"},
                   {"type": "text", "label": "Date of birth"}, {"type": "text", "placeholder": "Username"}]
        for info in refused:
            self.assertTrue(refuse_field(info), info)
        allowed = [{"type": "search", "name": "q"}, {"type": "text", "placeholder": "Search phones"},
                   {"type": "text", "label": "Search emails and newsletters"}, {"type": "text", "autocomplete": "off"},
                   {"type": "text", "name": "topic", "label": "Newsletter topic"}]
        for info in allowed:
            self.assertEqual(refuse_field(info), "", info)

    def test_a_zip_code_goes_into_a_store_finder_but_not_an_address_form(self):
        from openresearch.browser import location_field, refuse_field
        finder = [{"type": "tel", "autocomplete": "postal-code", "label": "ZIP code", "company": 0},
                  {"type": "text", "autocomplete": "postal-code", "name": "q", "company": 0},
                  {"type": "tel", "placeholder": "Enter postcode"}, {"type": "search", "label": "Search by location"},
                  {"type": "text", "placeholder": "City, state or ZIP"}]
        for info in finder:
            self.assertEqual(refuse_field(info), "", info)
            self.assertTrue(location_field(info), info)
        # the same field among name, street, email or phone fields is part of someone's address
        for info in ({"type": "text", "autocomplete": "postal-code", "label": "ZIP code", "company": 2},
                     {"type": "tel", "label": "ZIP code", "company": 1}, {"type": "tel", "label": "Mobile"},
                     {"type": "tel", "label": "Phone or ZIP"}, {"type": "text", "autocomplete": "postal-code", "signin": True},
                     {"type": "text", "autocomplete": "shipping postal-code street-address"}):
            self.assertTrue(refuse_field(info), info)
            self.assertFalse(location_field(info), info)
        for info in ({"type": "search", "name": "q"}, {"type": "textarea", "label": "Delivery notes for your area"}):
            self.assertFalse(location_field(info), info)          # not a place to type an area

    def test_postbacks_on_the_same_site_and_message_boxes(self):
        import openresearch.browser as B
        for body in ("__EVENTTARGET=ctl00%24grid&__EVENTARGUMENT=Page%242&__VIEWSTATE=abc",
                     "form1=form1&j_id1%3Ajavax.faces.ViewState%3A0=-123%3A456", "jakarta.faces.ViewState=1",
                     '--b\r\nContent-Disposition: form-data; name="__VIEWSTATE"\r\n\r\nabc'):
            self.assertTrue(B.is_postback(body), body)
        for body in ("topic=widgets", "q=__VIEWSTATE", ""):
            self.assertFalse(B.is_postback(body), body)
        self.assertTrue(B.message_field({"type": "textarea", "name": "ctl00$note"}))
        self.assertTrue(B.message_field({"type": "text", "label": "Your comment"}))
        self.assertFalse(B.message_field({"type": "textarea", "label": "Search the archive"}))
        self.assertFalse(B.message_field({"type": "search", "name": "q"}))
        self.assertEqual([B._site(h) for h in ("www.city.gov", "127.0.0.1", "::1")], ["city.gov", "127.0.0.1", "::1"])
        g, page, state = B._Guard(self.f, False), self.base + "/grid", "__VIEWSTATE=abc&__EVENTTARGET=x"
        self.assertEqual(g.verdict(page, "document", True, True, "GET"), "")
        self.assertEqual(g.verdict(page, "document", True, True, "POST", body=state), "")
        self.assertEqual(g.verdict(page, "document", True, True, "POST", body="topic=widgets"), "form")
        self.assertEqual(g.verdict("http://localhost:9/grid", "document", True, True, "POST", body=state), "form")
        g.searched = "heat pumps"                                        # after typing into a search box
        search = "query=heat+pumps&form_build_id=form-abc&form_id=ga_search_box_form"
        self.assertEqual(g.verdict(page, "document", True, True, "POST", body=search), "")
        self.assertEqual(g.verdict(page, "document", True, True, "POST", body="query=other&x=1"), "form")
        g.wrote = True                                                   # after typing into a message box
        self.assertEqual(g.verdict(page, "document", True, True, "POST", body=state), "form")
        self.assertEqual(g.verdict(page, "document", True, True, "POST", body=search), "form")
        self.assertEqual(g.postbacks, 2)
        self.assertTrue(B.search_field({"type": "text", "name": "query"}))
        self.assertTrue(B.search_field({"type": "text", "name": "keys", "in_search": True}))
        self.assertFalse(B.search_field({"type": "text", "name": "topic", "label": "Newsletter topic"}))

    def test_trackers_and_a_plain_browser_identity(self):
        from openresearch.browser import client_hints, is_tracker, plain_user_agent
        self.assertTrue(is_tracker("www.google-analytics.com"))
        self.assertTrue(is_tracker("stats.g.doubleclick.net."))
        self.assertFalse(is_tracker("analytics.example.com"))
        self.assertFalse(is_tracker("example.com"))
        ua = plain_user_agent("158.0.8127.36")
        self.assertIn("Chrome/158.0.0.0", ua)
        self.assertNotIn("Headless", ua)
        hints = client_hints("158.0.8127.36")       # what Chromium 158 itself sends, minus "HeadlessChrome"
        self.assertEqual(hints["brands"], [{"brand": "Not.A/Brand", "version": "24"}, {"brand": "Chromium", "version": "158"}])
        self.assertNotIn("Headless", json.dumps(hints))

    def test_a_visit_is_remembered_and_shown_with_its_steps(self):
        import openresearch.browser as B
        visit = B.Visit(url=self.base + "/more", html="<html><body><main><h1>Catalogue</h1><p>" + "Widget text. " * 40
                        + "</p></main></body></html>", status=200, consent="reject all",
                        steps=['1. click "Load more": done'], controls=[("button", "Load more", ""), ("dropdown", "Year", "2025, 2026")])
        self.f.cfg.render = "ask"
        with mock.patch.object(B, "visit", return_value=visit) as opened, mock.patch.object(B, "available", return_value=True):
            text = call(self.f, "browse", {"url": self.base + "/more", "actions": [{"click": "Load more"}]})
            self.assertIn('Steps: cookie banner: pressed "reject all" | 1. click "Load more": done', text)
            self.assertIn("opened in a private browser", text)
            self.assertIn('- Dropdowns: "Year" (2025, 2026)', text)
            call(self.f, "browse", {"url": self.base + "/more", "actions": [{"click": "Load more"}]})
            self.assertEqual(opened.call_count, 1)                       # the same visit again: remembered
            call(self.f, "browse", {"url": self.base + "/more", "actions": [{"click": "Load more"}], "fresh": True})
            call(self.f, "browse", {"url": self.base + "/more", "actions": [{"scroll": 2}]})
            self.assertEqual(opened.call_count, 3)                       # fresh, or other steps: opened anew
            self.assertIn("robots.txt", call(self.f, "browse", {"url": self.base + "/private/secret"}))
            self.assertEqual(opened.call_count, 3)                       # refused before a browser starts
        self.f.cfg.render = "never"
        self.assertIn("switched off", call(self.f, "browse", {"url": self.base + "/more"}))

    def test_extract_from_a_rendered_page(self):
        import openresearch.page as P
        shell = "<html><body><main><h1>Agendas</h1><a href='/a.pdf'>View Agenda</a><a href='/m.pdf'>View Minutes</a></main></body></html>"
        self.f.cfg.render = "ask"
        with mock.patch.object(P, "_render_js", return_value=(shell, "")), \
                mock.patch.object(P, "browser_available", return_value=True):
            out = json.loads(call(self.f, "extract", {"url": self.base + "/spa", "render": True, "selectors": {
                "minutes": {"selector": "a:contains('View Minutes')::attr(href)", "all": True}}}).split("\n[call ")[0])
        self.assertEqual(out["data"]["minutes"], [self.base + "/m.pdf"])
        with mock.patch.object(P, "_render_js", return_value=(None, "skipped: the browser was busy")), \
                mock.patch.object(P, "browser_available", return_value=True), self.assertRaises(ValueError) as e:
            call(self.f, "extract", {"url": self.base + "/spa", "render": True, "fresh": True})
        self.assertIn("the browser could not open it (skipped: the browser was busy)", str(e.exception))

    def test_a_refused_page_is_tried_in_a_browser_when_asked(self):
        import openresearch.page as P
        shell = "<html><body><main><h1>Let in</h1><p>" + "The browser was let in. " * 30 + "</p></main></body></html>"
        with mock.patch.object(P, "_render_js", return_value=(shell, "")) as browser:
            self.assertIn("browser check", read(self.f, self.base + "/challenge").error)
            self.assertEqual(browser.call_count, 0)                      # not asked: no browser
            p = read(self.f, self.base + "/challenge", render="always")
            self.assertEqual((p.via, p.status, browser.call_count), ("rendered", 200, 1))
            self.assertIn("The browser was let in", p.markdown)
            self.assertFalse(read(self.f, self.base + "/missing", render="always").ok)   # 404: gone, not refused
            self.assertEqual(browser.call_count, 1)
        with mock.patch.object(P, "_render_js", return_value=(None, "the browser returned no page")):
            p = read(self.f, self.base + "/challenge", render="always", max_age=0)
            self.assertIn("a browser could not open it either (the browser returned no page)", p.error)
        busy = "skipped: the browser was busy with another page until time ran short"
        with mock.patch.object(P, "_render_js", return_value=(None, busy)), \
                mock.patch.object(P, "browser_available", return_value=True):
            p = read(self.f, self.base + "/spa", render="always", max_age=0)
            self.assertIn("the browser was not opened: the browser was busy with another page", p.error)
            self.assertNotIn("loaded it", p.error)


def _chromium_starts() -> bool:
    from openresearch import browser
    if not browser.available():
        return False
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser._launch(p).close()
        return True
    except Exception:
        return False


class TestBrowser(Base):
    """The real browser against the local test site. Skipped where Playwright or Chromium is missing."""

    @classmethod
    def setUpClass(cls):
        if not _chromium_starts():
            raise unittest.SkipTest("Playwright with Chromium is not installed")
        super().setUpClass()

    def setUp(self):
        super().setUp()
        self.f.cfg.render = "ask"

    def browse(self, path, *actions):
        return call(self.f, "browse", {"url": self.base + path, "actions": list(actions)})

    def test_nothing_about_the_host_reaches_the_site(self):
        text = self.browse("/probe")
        for seen in ("zone=UTC", "webrtc=undefined", "gpc=true", "cores=8", "language=en-US",
                     "automation=true"):                                  # automation is not hidden
            self.assertIn(seen, text)
        # "Chromium" plus the decoy brand Chromium derives from its version ("Not_A Brand", "Not.A/Brand"...)
        self.assertRegex(text, r"brands=(?:Not.A.Brand\+Chromium|Chromium\+Not.A.Brand) ;")
        self.assertNotIn("Headless", text)
        sent = {k.lower(): v for k, v in self.site.headers["/probe"].items()}
        self.assertEqual(sent["sec-gpc"], "1")
        self.assertNotIn("Headless", sent["user-agent"] + sent["sec-ch-ua"])

    def test_cookie_banners_are_rejected_never_accepted(self):
        p = read(self.f, self.base + "/consent", render="always")         # fetch with render: true
        self.assertIn("Cookie answer: rejected", p.markdown)
        self.assertNotIn("ACCEPTED", p.markdown)
        self.assertIn('cookie banner: pressed "reject all"', self.browse("/consent"))

    def test_clicks_tabs_dropdowns_and_new_tab_links(self):
        text = self.browse("/more", {"click": "Load more"}, {"click": "Specifications"})
        self.assertIn("Widget eleven, the hidden one", text)
        self.assertIn("damping coefficient 0.7", text)
        self.assertIn('- Buttons: "Load more", "Advanced, in a window", "Specifications"', text)
        self.assertIn("Catalogue for 2026 selected", self.browse("/more", {"select": "2026", "into": "Year"}))
        text = self.browse("/more", {"click": "Configuration in a new tab"})  # target=_blank opens in place
        self.assertIn("now at " + self.base + "/docs/b", text)
        self.assertIn("42 hertz", text)
        self.assertIn('click "Nothing like this": not found', self.browse("/more", {"click": "Nothing like this"}))
        text = self.browse("/more", {"click": "Advanced, in a window"})        # a pop-up is read in the main tab
        self.assertIn("now at " + self.base + "/docs/c", text)
        self.assertIn("damping coefficient and the frequency response", text)
        self.assertEqual(self.site.hits["/docs/c"], 1)                         # the pop-up itself loaded nothing

    def test_site_search_and_what_it_will_not_type(self):
        text = self.browse("/find", {"type": "damping"})
        self.assertIn("Results for damping", text)
        text = self.browse("/find-post", {"type": "heat pumps"})          # a search form that posts its terms
        self.assertIn("Results for heat pumps", text)
        text = self.browse("/find", {"type": "me", "into": "Account"})
        self.assertIn("refused: it is part of a sign-in form", text)
        self.assertNotIn('"Account"', text.split("Controls on this page")[1])   # refused fields are not offered
        text = self.browse("/find", {"type": "widgets", "into": "Newsletter topic"})
        self.assertIn("stopped: that form would post data", text)
        self.assertIn("Find any report in the widget archive", text)     # the page as it was before the step
        self.assertFalse([path for path, *_ in self.site.posts if path in ("/subscribe", "/signin")])

    def test_robots_trackers_and_private_addresses_are_stopped(self):
        from urllib.parse import urlsplit
        import openresearch.browser as B
        text = self.browse("/more", {"click": "Staff only"})
        self.assertIn("stopped: robots.txt does not allow", text)
        self.assertIn("Widget catalogue", text)
        self.assertNotIn("/private/secret", self.site.hits)
        real = self.f.check_url
        self.f.check_url = lambda u: "private-network address blocked" if urlsplit(u).hostname == "localhost" else real(u)
        with mock.patch.object(B, "TRACKERS", frozenset({"tracker.localhost"})):
            text = self.browse("/leaky")
        self.assertIn("The browser lets none of them through", text)
        for path in ("/pixel.js", "/internal-api", "/sw.js", "/beacon"):
            self.assertNotIn(path, self.site.hits)
        timeline = trace_text = call(self.f, "log", {"id": self.f.log.recent(1)[0]["id"]})
        self.assertIn("stopped_tracker=1", timeline)
        self.assertIn("stopped_private=1", trace_text)

    def test_postbacks_page_through_but_never_send_a_message(self):
        posts = lambda: [path for path, *_ in self.site.posts if path == "/grid"]
        text = self.browse("/grid", {"click": "Next page"})
        self.assertIn("Regular session, page two", text)
        self.assertEqual(len(posts()), 1)
        text = self.browse("/grid", {"click": "Elsewhere"})                 # posting to another site: stopped
        self.assertIn("stopped: that form would post data", text)
        text = self.browse("/grid", {"type": "Hello", "into": "Leave a note", "submit": False}, {"click": "Send note"})
        self.assertIn("browse never sends messages", text)
        self.assertIn("Regular session, page one", text)
        self.assertEqual(len(posts()), 1)                                  # nothing more reached the site

    def test_stock_at_a_chosen_store(self):
        url = self.base + "/shop/lantern"
        text = call(self.f, "availability", {"url": url, "location": "30263"})
        self.assertIn('1. open the store finder ("Select store"): done | 2. type "30263" into "ZIP code": done', text)
        self.assertIn("## Stores the site's finder offered", text)
        self.assertIn("- Newnan (store 118): 1100 Bullsboro Dr, Newnan, GA 30263, 2.1 mi away", text)
        self.assertIn("Ask again with `store` set to one of the stores listed.", text)
        self.assertNotIn("Sold out online", text)                          # hidden text is not what the page says
        self.assertNotIn("Out of stock at every store", text)
        text = call(self.f, "availability", {"url": url, "location": "30263", "store": "Newnan"})
        self.assertIn('3. choose the store "Newnan": clicked "Newnan -> Set as my store"', text)
        self.assertIn("- Newnan (store 118), 30263; item TL-400 | pickup: in stock, quantity 7 | "
                      'availabilityStatus="IN_STOCK", availableQuantity=7, isPickupEligible=true, aisle="Aisle 14"', text)
        self.assertIn("- 7 in stock at Newnan. Pick up today.", text)
        self.assertIn("- Trail Lantern 400 TL-400: in stock, price 39.99 USD", text)
        text = call(self.f, "availability", {"url": url, "location": "30263", "store": "Peachtree"})
        self.assertIn("- Peachtree City (store 204), 30269; item TL-400 | pickup: out of stock, quantity 0", text)
        self.assertIn("- Out of stock at Peachtree City. Not available for pickup.", text)
        text = call(self.f, "availability", {"url": url, "location": "30263", "store": "Atlantis"})
        self.assertIn('choose the store "Atlantis": no store with that text is offered', text)
        self.assertIn("Not every step worked", text)
        self.assertNotIn("quantity 7", text)
        # only the area went to the site, and only to its store finder; nothing was posted
        self.assertEqual({q["zip"] for path, q in self.site.queries if path == "/api/stores"}, {"30263"})
        self.assertFalse([path for path, *_ in self.site.posts if path == "/checkout"])
        # browse may type a ZIP into the finder too, but not into the checkout form's ZIP field
        text = call(self.f, "browse", {"url": url, "mode": "full", "actions": [
            {"click": "Select store"}, {"type": "30263", "into": "ZIP code"}]})
        self.assertIn("Peachtree City", text)
        text = self.browse("/shop/lantern", {"type": "30263", "into": "Shipping ZIP"})
        self.assertIn("refused: it asks for personal details", text)

    def test_stock_where_stores_are_a_list_of_buttons(self):
        url = self.base + "/shop/shelf"                                    # no ZIP form: a panel of stores
        text = call(self.f, "availability", {"url": url, "store": "Atlanta"})
        self.assertIn('1. open the store finder ("Select store"): done | 2. choose the store "Atlanta": '
                      'clicked "Atlanta, GA 441 16th Street, Atlanta"', text)
        self.assertIn("- store 257; item 20522046 | in store: in stock, quantity 14 | quantity=14", text)
        self.assertIn("In stock at Atlanta, GA", text)
        text = call(self.f, "availability", {"url": url, "location": "Baltimore", "store": "Honeygo"})
        self.assertIn('2. type "Baltimore" into "Search by location": done', text)
        self.assertIn('clicked "Baltimore, MD 8352 Honeygo Boulevard, Baltimore"', text)   # not the page's own button
        self.assertIn("- store 211; item 20522046 | in store: out of stock, quantity 0", text)
        self.assertNotIn("/stores", self.site.hits)                        # a link to another page is not a finder
        self.assertIn("ERROR: HTTP 404", call(self.f, "availability", {"url": self.base + "/shop/none", "store": "x"}))

    def test_scrolling_loads_more(self):
        text = self.browse("/scroll", {"scroll": 5})
        self.assertIn("Widget eleven", text)


class TestAvailability(Base):
    """Reading stock, quantity and pickup out of a page and a site's own data, without a browser."""

    def test_statuses_are_read_as_the_site_states_them(self):
        from openresearch.stock import status_of
        for value, status in (("https://schema.org/InStock", "in stock"), ("OutOfStock", "out of stock"),
                              ("IN_STOCK", "in stock"), ("SOLD_OUT", "out of stock"), ("LimitedAvailability", "limited stock"),
                              ("http://schema.org/PreOrder", "pre-order"), ("BackOrder", "backorder"),
                              ("NOT_SOLD_IN_STORE", "not sold in stores"), ("UNAVAILABLE", "unavailable"),
                              ("Discontinued", "discontinued"), ("InStoreOnly", "in store only"),
                              ("Only 3 left", "limited stock"), ("shopify", ""), ("", ""), (None, "")):
            self.assertEqual(status_of(value), status, value)

    def test_offers_in_json_ld_microdata_and_metadata(self):
        from openresearch.stock import from_jsonld, from_markup
        product, offers = from_jsonld([{"@graph": [{"@type": "Product", "name": "Kettle", "sku": "K-1", "offers": {
            "@type": "AggregateOffer", "lowPrice": 20, "highPrice": 25, "priceCurrency": "EUR", "offers": [
                {"@type": "Offer", "price": "20", "priceCurrency": "EUR", "availability": "https://schema.org/InStoreOnly",
                 "inventoryLevel": {"@type": "QuantitativeValue", "value": 4},
                 "availableAtOrFrom": {"@type": "Place", "name": "Leeds", "branchCode": "L7",
                                       "address": {"addressLocality": "Leeds", "postalCode": "LS1"}},
                 "availableDeliveryMethod": "http://purl.org/goodrelations/v1#DeliveryModePickUp"},
                {"@type": "Offer", "price": "25", "priceCurrency": "EUR", "availability": "OutOfStock"}]}}]}])
        self.assertEqual(product, {"name": "Kettle", "sku": "K-1"})
        self.assertEqual(offers[0]["price"], "20 EUR to 25")
        self.assertEqual({k: offers[1][k] for k in ("status", "quantity", "store", "delivery_method")},
                         {"status": "in store only", "quantity": 4, "store": "Leeds, Leeds, LS1, branch L7",
                          "delivery_method": "delivery mode pick up"})
        self.assertEqual(offers[2]["status"], "out of stock")
        rows = from_markup(parse('<div itemprop="offers"><link itemprop="availability" href="http://schema.org/OutOfStock">'
                                 '<meta itemprop="price" content="9.50"><meta itemprop="priceCurrency" content="GBP"></div>'
                                 '<meta property="product:availability" content="instock">'))
        self.assertEqual([(r["status"], r["source"]) for r in rows], [("out of stock", "microdata"),
                                                                     ("in stock", "page metadata")])
        self.assertEqual(rows[0]["price"], "9.50 GBP")

    def test_store_stock_is_read_from_a_sites_own_data(self):
        from openresearch.stock import from_json, stores_in
        target = {"data": {"product": {"tcin": "76150374", "fulfillment": {
            "shipping_options": {"availability_status": "IN_STOCK", "available_to_promise_quantity": 25.0},
            "store_options": [{"location_name": "Newnan", "location_id": "1798",
                               "location_available_to_promise_quantity": 3.0,
                               "order_pickup": {"availability_status": "IN_STOCK", "pickup_date": "2026-12-04"},
                               "ship_to_store": {"availability_status": "UNAVAILABLE"},
                               "in_store_only": {"availability_status": "NOT_SOLD_IN_STORE"}}]}}}}
        rows = {r["path"]: r for r in from_json(target, "api")}
        store = rows["data.product.fulfillment.store_options[0]"]
        self.assertEqual((store["store"], store["store_id"], store["item_id"], store["status"], store["quantity"]),
                         ("Newnan", "1798", "76150374", "in stock", 3))
        pickup = rows["product.fulfillment.store_options[0].order_pickup"]
        self.assertEqual((pickup["store"], pickup["channel"], pickup["status"]), ("Newnan", "pickup", "in stock"))
        self.assertEqual(pickup["facts"], {"availability_status": "IN_STOCK", "pickup_date": "2026-12-04"})
        self.assertEqual(rows["product.fulfillment.store_options[0].ship_to_store"]["status"], "unavailable")
        self.assertEqual(rows["product.fulfillment.store_options[0].ship_to_store"]["channel"], "ship to store")
        self.assertEqual(rows["product.fulfillment.store_options[0].in_store_only"]["status"], "not sold in stores")
        self.assertEqual(rows["data.product.fulfillment.shipping_options"]["quantity"], 25)
        self.assertNotIn("store", rows["data.product.fulfillment.shipping_options"])
        # a store named by a sibling object, flags that disagree with nothing, and a count that decides
        depot = {"locations": [{"locationId": "0121", "storeName": "Newnan", "inventory": {
            "quantity": 0, "isInStock": True, "isOutOfStock": False}}]}
        (r,) = from_json(depot)
        self.assertEqual((r["store"], r["store_id"], r["status"], r["quantity"]), ("Newnan", "0121", "out of stock", 0))
        ikea = {"availabilities": [{"availableForCashCarry": True, "classUnitKey": {"classUnitCode": "257"},
                                    "itemKey": {"itemNo": "20522046"},
                                    "buyingOption": {"cashCarry": {"availability": {"quantity": 14}}}}]}
        rows = from_json(ikea)
        self.assertEqual([(r["store_id"], r["item_id"], r["channel"], r["quantity"]) for r in rows],
                         [("257", "20522046", "in store", None), ("257", "20522046", "in store", 14)])
        shop = {"title": "Tee", "variants": [{"title": "Large", "sku": "T-L", "available": True, "inventory_quantity": 5},
                                             {"title": "Small", "sku": "T-S", "available": False}]}
        self.assertEqual([(r["item"], r["item_id"], r["status"], r["quantity"]) for r in from_json(shop)],
                         [("Large", "T-L", "in stock", 5), ("Small", "T-S", "out of stock", None)])
        # a basket, a review that mentions stock and navigation are not availability
        self.assertEqual(from_json({"cart": {"quantity": 2, "maxOrderQuantity": 10}, "nav": [{"label": "Stores"}],
                                    "reviews": [{"title": "came back in stock", "rating": 5}]}), [])
        found = stores_in({"stores": [{"storeId": 118, "name": "Newnan", "address": "1100 Bullsboro Dr", "distance": "2 mi"},
                                      {"storeId": 118, "name": "Newnan"}], "product": {"name": "Lantern", "sku": "x"}})
        self.assertEqual(found, [{"store": "Newnan", "store_id": "118", "address": "1100 Bullsboro Dr", "distance": "2 mi"}])

    def test_page_text_and_embedded_data(self):
        from openresearch.stock import embedded, from_text
        lines = from_text("Trail Lantern 400\nNewnan\nIn stock\n\nA long paragraph about camping.\n"
                          "Pick up today at Newnan\nIn stock\n" + "A review said it came back in stock. " * 9)
        self.assertEqual(lines, ["Newnan | In stock", "Pick up today at Newnan", "Pick up today at Newnan | In stock"])
        self.assertEqual(from_text("Ships fast.\nIn stock"), ["In stock"])   # a sentence before it is not its label
        root = parse('<script>window.__INITIAL_STATE__ = {"sku": {"stockLevel": 2}}; var x = {not: json};</script>'
                     '<script type="application/json" data-product>{"available": true}</script>')
        self.assertEqual([d for _, d in embedded(root)], [{"sku": {"stockLevel": 2}}, {"available": True}])

    def test_the_tool_reads_a_listing_without_a_browser(self):
        text = call(self.f, "availability", {"url": self.base + "/shop/plain"})
        self.assertIn("# Availability: Trail Lantern 400", text)
        self.assertIn("read without a browser", text)
        self.assertIn("Product: brand Example, sku TL-400, mpn 884411", text)
        self.assertIn("- Trail Lantern 400 TL-400: in stock, price 39.99 USD, sold by Example Outfitters", text)
        self.assertIn("delivery: in stock, quantity 212 | available=true, availableQuantity=212", text)
        self.assertIn("ask again with `location`", text)
        # a store was asked for but the browser is off: the listing is still read, and the reply says what is missing
        text = call(self.f, "availability", {"url": self.base + "/shop/plain", "location": "30263"})
        self.assertIn("switched off", text)
        self.assertNotIn("in stock, price", text)
        with self.assertRaises(ValueError):
            call(self.f, "availability", {"url": self.base + "/shop/plain", "actions": [{"push": "x"}]})

    def test_a_store_lookup_may_take_longer_than_other_calls(self):
        from openresearch.tools import time_limit
        self.assertEqual((time_limit(self.f.cfg, "fetch"), time_limit(self.f.cfg, "availability")), (50.0, 90.0))
        self.f.cfg.tool_timeout = 0
        self.assertEqual(time_limit(self.f.cfg, "availability"), 0)        # no limit stays no limit

    def test_a_lookup_is_remembered_briefly_and_never_from_a_private_address(self):
        import openresearch.browser as B
        import openresearch.stock as K
        self.f.cfg.render = "ask"
        url, opened = self.base + "/shop/lantern", []

        def visit(f, u, actions=(), **kw):
            opened.append(kw)
            return B.Visit(url=u, html="<title>Lantern</title>", text="Newnan\n7 in stock\n", steps=["1. choose: done"],
                           data=[(self.base + "/api/inventory?store=118&key=secret",
                                  {"store": {"storeId": 118, "name": "Newnan"}, "pickup": {"availableQuantity": 7}})])

        with mock.patch.object(B, "available", return_value=True), mock.patch.object(B, "visit", side_effect=visit):
            text = call(self.f, "availability", {"url": url, "location": "30263", "store": "Newnan"})
            self.assertEqual(opened[0]["locate"], {"location": "30263", "store": "Newnan"})
            self.assertTrue(opened[0]["capture"])
            self.assertIn("- Newnan (store 118) | pickup: in stock, quantity 7 | availableQuantity=7 | at pickup", text)
            self.assertIn("From 127.0.0.1/api/inventory:", text)
            self.assertNotIn("secret", text)                               # a data address is named without its query
            self.assertIn("- Newnan | 7 in stock", text)
            again = call(self.f, "availability", {"url": url, "location": "30263", "store": "Newnan"})
            self.assertIn("quantity 7", again)
            call(self.f, "availability", {"url": url, "location": "30263", "store": "Peachtree City"})
            call(self.f, "availability", {"url": url, "location": "30263", "store": "Newnan", "fresh": True})
        self.assertEqual(len(opened), 3)
        with mock.patch.object(B, "available", return_value=True):
            self.assertIn("robots.txt", call(self.f, "availability", {"url": self.base + "/private/secret", "store": "x"}))
        with mock.patch.object(K, "_TTL", 0), mock.patch.object(B, "available", return_value=True), \
                mock.patch.object(B, "visit", return_value=B.Visit(url=url, error="blocked: private")):
            self.assertIn("ERROR: blocked: private", call(self.f, "availability", {"url": url, "store": "Newnan"}))


class TestCrawl(Base):
    def test_map(self):
        items = map_site(self.f, self.base + "/docs/a", search="configuration guide")
        urls = [i["url"] for i in items]
        self.assertEqual(urls[0], self.base + "/docs/b")
        self.assertIn(self.base + "/article", urls)
        self.assertEqual(next(i for i in items if i["url"].endswith("/article"))["lastmod"], "2026-01-01")
        self.assertFalse(any("elsewhere" in u or u.endswith(".png") for u in urls))

    def test_map_explores_when_start_page_lacks_the_answer(self):
        with mock.patch("openresearch.crawl.sitemap_urls", return_value=[]):
            urls = [i["url"] for i in map_site(self.f, self.base + "/nomap/", search="html parser")]
            self.assertEqual(urls[0], self.base + "/nomap/library/html.parser")    # found one level down
            only_start = [i["url"] for i in map_site(self.f, self.base + "/nomap/", search="html parser", explore=0)]
        self.assertNotIn(self.base + "/nomap/library/html.parser", only_start)

    def test_crawl_scope_and_robots(self):
        pages = crawl(self.f, self.base + "/docs/a", max_pages=20, delay=0)
        got = {p.url.replace(self.base, ""): p for p in pages}
        self.assertEqual({k for k, p in got.items() if p.ok}, {"/docs/a", "/docs/b", "/docs/c", "/blog/cats"})
        self.assertIn("robots.txt", got["/private/secret"].error)
        self.assertNotIn("/logo.png", got)

    def test_crawl_include_and_limit(self):
        pages = crawl(self.f, self.base + "/docs/a", include=["/docs/*"], delay=0)
        self.assertEqual({p.url.replace(self.base, "") for p in pages}, {"/docs/a", "/docs/b", "/docs/c"})
        self.assertEqual(len(crawl(self.f, self.base + "/docs/a", max_pages=2, delay=0)), 2)

    def test_focused_crawl_goes_to_relevant_pages_first(self):
        pages = crawl(self.f, self.base + "/docs/a", query="widget frequency configuration", max_pages=2,
                      workers=1, delay=0)
        self.assertEqual([p.url.replace(self.base, "") for p in pages], ["/docs/a", "/docs/b"])
        self.assertIn("42 hertz", pages[1].content)


class TestStructured(unittest.TestCase):
    def test_table_spans(self):
        html = ("<table><tr><th rowspan='2'>Name</th><th colspan='2'>Height</th><th rowspan='2'>City</th></tr>"
                "<tr><th>m</th><th>ft</th></tr>"
                "<tr><td>Alpha</td><td>828</td><td>2,717</td><td rowspan='2'>Dubai</td></tr>"
                "<tr><td>Beta</td><td>400</td><td>1,312</td></tr></table>")
        t = import_module("openresearch.structured").extract(html, want=("tables",))["tables"][0]
        self.assertEqual(t["header"], ["Name", "Height m", "Height ft", "City"])
        self.assertEqual(t["records"][1], {"Name": "Beta", "Height m": "400", "Height ft": "1,312", "City": "Dubai"})

    def test_extract(self):
        d = extract(ARTICLE, "http://news.example/article", {
            "headline": "article h1", "first_link": "article a::attr(href)",
            "sections": {"selector": "article h2", "all": True},
            "rows": {"selector": "tbody tr", "all": True, "fields": {"region": "td:nth-child(1)", "y2025": "td:nth-child(3)"}},
        })
        self.assertEqual(d["data"]["headline"], "Solar Storage Costs Fall")
        self.assertEqual(d["data"]["first_link"], "http://news.example/reports/annual?utm_source=x")
        self.assertEqual(len(d["data"]["sections"]), 3)
        self.assertEqual(d["data"]["rows"][1], {"region": "Asia", "y2025": "$123"})
        self.assertEqual(d["tables"][0]["records"][0], {"Region": "Europe", "2024": "$210", "2025": "$172"})
        self.assertEqual(d["tables"][0]["caption"], "Price per kWh")
        self.assertEqual(d["jsonld"][0]["headline"], "Solar Storage Costs Fall")
        self.assertEqual(d["meta"]["author"], "Staff Writer")

    def test_selector_suffixes(self):
        html = ("<html><body><div class='card'><h3>Alpha</h3><p>Fish &amp; <b>chips</b></p>"
                "<a data-id='7' href='/a'>more</a></div></body></html>")
        d = extract(html, "http://shop.example/", {
            "outer": ".card p::outerhtml", "inner": ".card p::innerhtml", "md": ".card p::markdown",
            "id": ".card a::attr(\"data-id\")", "link": ".card a::attr(href)", "text": ".card h3::text",
        })["data"]
        self.assertEqual(d["outer"], "<p>Fish &amp; <b>chips</b></p>")
        self.assertEqual(d["inner"], "Fish &amp; <b>chips</b>")
        self.assertEqual(d["md"], "Fish & **chips**")
        self.assertEqual((d["id"], d["link"], d["text"]), ("7", "http://shop.example/a", "Alpha"))
        big = "<div id='b'>" + "<p>word</p>" * 5000 + "</div>"
        self.assertIn("more characters -->", extract(big, "", {"x": "#b::outerhtml"})["data"]["x"])


# Markup below is modelled on each engine's result page; it is not a live capture.
DDG_HTML = """<div class="result results_links results_links_deep web-result"><div class="links_main">
<h2 class="result__title"><a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fpage%3Fa%3D1%26utm_source%3Dddg&amp;rut=abc">Example <b>Page</b></a></h2>
<a class="result__snippet" href="#">A <b>snippet</b> here.</a></div></div>
<div class="result result--ad"><a class="result__a" href="//duckduckgo.com/y.js?ad=1">Ad</a></div>
<div class="result"><a class="result__a" href="https://direct.example/x">Direct</a></div>"""
DDG_LITE = """<table><tr><td><a rel="nofollow" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Flite.example%2F" class="result-link">Lite one</a></td></tr>
<tr><td class="result-snippet">Lite snippet</td></tr></table>"""
MOJEEK = """<ul class="results-standard"><li><a class="ob" href="https://m.example/a">m.example</a>
<h2><a class="title" href="https://m.example/a">Mojeek title</a></h2><p class="s">Mojeek snippet</p></li></ul>"""


class TestSearch(Base):
    def test_parsers(self):
        r = S.parse_ddg_html(DDG_HTML)
        self.assertEqual([(x.title, x.url) for x in r],
                         [("Example Page", "https://example.org/page?a=1&utm_source=ddg"), ("Direct", "https://direct.example/x")])
        self.assertEqual(r[0].snippet, "A snippet here.")
        lite = S.parse_ddg_lite(DDG_LITE)
        self.assertEqual((lite[0].title, lite[0].url, lite[0].snippet), ("Lite one", "https://lite.example/", "Lite snippet"))
        m = S.parse_mojeek(MOJEEK)
        self.assertEqual((m[0].title, m[0].url, m[0].snippet), ("Mojeek title", "https://m.example/a", "Mojeek snippet"))

    def test_bing_news_feed(self):
        feed = (b'<rss version="2.0" xmlns:News="https://www.bing.com/news/search"><channel>'
                b'<item><title>Widget sales &amp; profits rise</title><link>http://www.bing.com/news/apiclick.aspx?'
                b'ref=FexRss&amp;url=https%3a%2f%2fnews.example%2fwidgets%3fa%3d1&amp;c=1</link>'
                b'<description>Sales rose.</description><pubDate>Thu, 12 Nov 2026 12:17:00 GMT</pubDate>'
                b'<News:Source>Example News</News:Source></item>'
                b'<item><title>Old story</title><link>https://old.example/x</link>'
                b'<pubDate>Mon, 01 Jan 2001 00:00:00 GMT</pubDate></item></channel></rss>')
        rows = S.parse_bingnews(feed)
        self.assertEqual((rows[0].title, rows[0].url, rows[0].date, rows[0].extra),
                         ("Widget sales & profits rise", "https://news.example/widgets?a=1", "2026-11-12", "Example News"))
        self.assertEqual(len(rows), 2)
        self.assertNotIn("Old story", [r.title for r in S.parse_bingnews(feed, days=7)])
        with self.assertRaises(RuntimeError):
            S.parse_bingnews(b"<html>not a feed")
        self.assertEqual(S.engines_for(self.f, "news")[0], "bingnews")

    def test_tavily(self):
        with mock.patch.object(S, "_TAVILY_URL", self.base + "/tavily"):
            with self.assertRaises(RuntimeError) as cm:
                S.tavily(self.f, "widgets", 5, {})
            self.assertIn("no TAVILY_API_KEY", str(cm.exception))
            self.assertNotIn("tavily", S.engines_for(self.f, "web"))
            self.f.cfg.tavily_api_key = "tvly-good"
            self.assertEqual(S.engines_for(self.f, "web")[0], "tavily")           # used first once a key is set
            rows = S.tavily(self.f, "widgets site:w.example", 5, {"time": "week"})
            self.assertEqual((rows[0].title, rows[0].url, rows[0].date), ("Widget guide", "https://w.example/guide", "2026-11-12"))
            path, auth, body = self.site.posts[-1]
            self.assertEqual(body, {"query": "widgets", "max_results": 5, "search_depth": "basic",
                                    "include_domains": ["w.example"], "time_range": "week"})
            self.f.cfg.tavily_api_key = "tvly-bad"
            with self.assertRaises(RuntimeError) as cm:
                S.tavily(self.f, "other widgets", 5, {})
            self.assertIn("401", str(cm.exception))

    def test_ddg_is_a_fallback_once_a_keyed_engine_is_set(self):
        self.assertEqual(S.engines_for(self.f, "web"), ["ddg", "wikipedia"])     # no key: ddg is still a default
        self.f.cfg.tavily_api_key = "tvly-good"
        self.assertEqual(S.engines_for(self.f, "web"), ["tavily", "wikipedia"])
        self.assertEqual(S.engines_for(self.f, "news"), ["tavily", "bingnews", "hackernews"])
        self.assertIn("ddg", S.engines_for(self.f, "code"))                      # no keyed engine serves code
        self.assertEqual(S.engines_for(self.f, "web", ["ddg"]), ["ddg"])         # named by the caller
        asked = []

        def engine(name, rows):
            def run(f, q, n, o):
                asked.append(name)
                if rows is None:
                    raise RuntimeError("down")
                return [S.Result(f"{name} widget {i}", f"https://{name}{i}.example/w", "widget frequency", name)
                        for i in range(rows)]
            return run

        old = dict(S.ENGINES)
        try:
            S.ENGINES.update(tavily=engine("tavily", 5), wikipedia=engine("wikipedia", 1), ddg=engine("ddg", 3),
                             bingnews=engine("bingnews", 0), hackernews=engine("hackernews", 0))
            results, report = search(self.f, "widget frequency")
            self.assertNotIn("ddg", asked)                                       # enough without it
            self.assertNotIn("ddg", report)
            asked.clear()
            S.ENGINES["tavily"] = engine("tavily", None)                         # Tavily down: ddg steps in
            results, report = search(self.f, "widget frequency")
            self.assertIn("ddg", asked)
            self.assertEqual(report["ddg"], 3)
            self.assertIn("down", report["tavily"])
            self.assertTrue(any(r.engines == ["ddg"] for r in results))
        finally:
            S.ENGINES.clear()
            S.ENGINES.update(old)

    def test_guide(self):
        overview = call(self.f, "guide", {})
        self.assertIn("Five rules", overview)
        self.assertIn("vertical `web` asks: ddg, wikipedia", call(self.f, "guide", {"topic": "engines"}))
        self.f.cfg.tavily_api_key = "tvly-x"                                   # reflects this server's settings
        engines = call(self.f, "guide", {"topic": "engines"})
        self.assertIn("vertical `web` asks: tavily, wikipedia; fallbacks when those fail or find little: ddg", engines)
        self.assertIn("Keyed engines configured on this server: tavily", engines)
        everything = call(self.f, "guide", {"topic": "all"})
        for heading in ("# Writing queries", "# Recipes", "# When results disappoint"):
            self.assertIn(heading, everything)
        with self.assertRaises(ValueError):
            call(self.f, "guide", {"topic": "nonsense"})
        self.assertEqual(self.f.log.recent(5), [])                             # reading the guide is not logged
        r = mcp_server.Server(self.f).handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                              "params": {"name": "guide", "arguments": {"topic": "queries"}}})
        self.assertIn("Keywords, not sentences", r["result"]["content"][0]["text"])

    def test_fallbacks_are_not_waited_for_once_the_main_engines_deliver(self):
        import time

        def slow_main(f, q, n, o):              # Tavily on a slow day: past the first wait
            time.sleep(6.5)
            return [S.Result(f"Widget {i}", f"https://m{i}.example/w", "widget frequency", "tavily") for i in range(4)]

        def hung(f, q, n, o):
            time.sleep(8)
            return []

        old = dict(S.ENGINES)
        self.f.cfg.tavily_api_key = "tvly-x"
        try:
            S.ENGINES.update(tavily=slow_main, wikipedia=lambda f, q, n, o: [], ddg=hung,
                             bingnews=lambda f, q, n, o: [], hackernews=lambda f, q, n, o: [])
            t0 = time.monotonic()
            results, report = search(self.f, "widget frequency")
            took = time.monotonic() - t0
        finally:
            S.ENGINES.clear()
            S.ENGINES.update(old)
        self.assertLess(took, 9.5)                                               # not the 12s engine limit
        self.assertEqual(len(results), 4)
        self.assertNotIn("ddg", report)                                          # not reported as a failure
        self.assertEqual(self.f.engine_health.get("ddg"), None)                  # and no strike against it

    def test_quick_links_match_the_full_parser(self):
        from openresearch.extract import links, quick_links
        html = ("<html><head><base href='/docs/'></head><body><a href='a.html'>A <b>page</b></a>"
                "<a href=\"b.html#part\" class=x>B</a><a href=c.html>C</a><a href='#top'>top</a>"
                "<a href='mailto:x@y'>m</a><a href='a.html'>A page, longer text</a>"
                "<a href='https://other.example/x?a=1&amp;b=2'>O</a></body></html>")
        self.assertEqual(quick_links(html, "https://s.example/index.html"), links(parse(html), "https://s.example/index.html"))

    def test_mojeek_is_opt_in(self):
        self.assertNotIn("mojeek", S.engines_for(self.f, "web"))
        self.assertEqual(S.engines_for(self.f, "web", ["mojeek"]), ["mojeek"])

    def _fake_engines(self):
        base = self.base

        def one(f, q, n, o):
            return [S.Result("Solar", base + "/article?utm_source=a", "short", "one"),
                    S.Result("Install", base + "/docs/a", "", "one"),
                    S.Result("Spam", "https://spam.example/x", "", "one")]

        def two(f, q, n, o):
            return [S.Result("Configure", base + "/docs/b", "", "two"),
                    S.Result("Solar story", base + "/article", "a longer snippet", "two"),
                    S.Result("Cats", base + "/blog/cats", "", "two")]

        def broken(f, q, n, o):
            raise RuntimeError("engine down")

        return {"one": one, "two": two, "broken": broken}

    def test_engine_errors_name_the_cause(self):
        with self.assertRaises(RuntimeError) as cm:
            S._json(self.f, self.base + "/busy")
        self.assertIn("429", str(cm.exception))
        with self.assertRaises(RuntimeError) as cm:
            S._json(self.f, self.base + "/article")
        self.assertIn("not JSON", str(cm.exception))

    def test_fusion(self):
        old = dict(S.ENGINES)
        S.ENGINES.update(self._fake_engines())
        try:
            results, report = search(self.f, "x", 10, engines=["one", "two", "broken"],
                                     exclude_domains=["spam.example"], per_domain=10)
        finally:
            S.ENGINES.clear()
            S.ENGINES.update(old)
        self.assertEqual(results[0].url, self.base + "/article")       # found by both engines -> first
        self.assertEqual(results[0].engines, ["one", "two"])
        self.assertEqual(results[0].snippet, "a longer snippet")
        self.assertEqual(len(results), 4)
        self.assertEqual(report["one"], 3)
        self.assertIn("engine down", report["broken"])
        self.assertIn("FAILED", S.format_results(results, report))

    def test_research_end_to_end(self):
        old = dict(S.ENGINES)
        S.ENGINES.update(self._fake_engines())
        self.f.cfg.engines = ["one", "two", "broken"]
        try:
            out = research(self.f, "what widget frequency should I set", depth="quick",
                           queries=["widget frequency", "widget settings"])
        finally:
            S.ENGINES.clear()
            S.ENGINES.update(old)
        text = out["text"]
        self.assertIn("42 hertz", text)
        self.assertIn("## Sources", text)
        self.assertIn("[1] Docs: Configure", text)                     # best passage's source is numbered first
        self.assertIn("broken FAILED", text)
        self.assertIn("Could not read:\n- https://spam.example/x", text)
        self.assertNotIn("Cats sleep", text)                           # irrelevant page contributes nothing
        self.assertLess(rank.est_tokens(text), 3200)


    def test_results_for_a_different_search_are_caught(self):
        q = "heat pump cold climate COP field study"
        junk = [S.Result("Heat (1995 film) - Wikipedia", "https://en.wikipedia.org/wiki/Heat_(1995_film)", "LAPD detective"),
                S.Result("Miami Heat Scores - ESPN", "https://www.espn.com/nba/team/_/name/mia/miami-heat", "live scores"),
                S.Result("Heat (1995) - IMDb", "https://www.imdb.com/title/tt0113277/", "Directed by Michael Mann"),
                S.Result("Heat - Wikipedia", "https://en.wikipedia.org/wiki/Heat", "energy in transfer")]
        good = [S.Result("Cold climate heat pump field study", "https://nrel.example/report", "measured COP at -15C"),
                S.Result("Air source heat pump", "https://en.wikipedia.org/wiki/Air_source_heat_pump", "COP in cold weather")]
        self.assertTrue(S.off_topic(q, junk))
        self.assertFalse(S.off_topic(q, good))
        self.assertFalse(S.off_topic(q, good + junk[:2]))
        self.assertFalse(S.off_topic("heat", junk))                    # too short to judge
        self.assertFalse(S.off_topic("ヒートポンプ 寒冷地 性能 調査", junk))   # no word boundaries to compare
        self.assertFalse(S.off_topic("python asyncio site:docs.python.org -tutorial", [
            S.Result("asyncio", "https://docs.python.org/3/library/asyncio.html", "Python library")]))

        old = dict(S.ENGINES)
        S.ENGINES.update({"junk": lambda f, q, n, o: list(junk), "good": lambda f, q, n, o: list(good)})
        try:                                   # the engine listing junk first must not put it on top
            results, _ = search(self.f, q, 6, engines=["junk", "good"])
        finally:
            S.ENGINES.clear()
            S.ENGINES.update(old)
        self.assertEqual({r.domain for r in results[:2]}, {"nrel.example", "en.wikipedia.org"})
        self.assertIn("Air_source", results[1].url + results[0].url)

        fake = mock.Mock()                     # the ddgs library answering for the first word only
        fake.DDGS.return_value.text.return_value = [{"title": r.title, "href": r.url, "body": r.snippet} for r in junk]
        with mock.patch.dict(sys.modules, {"ddgs": fake}), \
                mock.patch.object(self.f, "fetch", return_value=mcp_server.Fetcher.fetch(self.f, "ftp://x")):
            with self.assertRaises(RuntimeError):
                S.ddg(self.f, q, 5, {})
        self.assertEqual(fake.DDGS.return_value.text.call_args.kwargs["region"], "us-en")

    def test_research_widens_a_search_that_found_almost_nothing(self):
        base, asked = self.base, []

        def picky(f, q, n, o):                 # like a real engine: nothing for a long sentence
            asked.append(q)
            if len(q.split()) > 3:
                return []
            return [S.Result("Configure", base + "/docs/b", "", "picky"), S.Result("Solar", base + "/article", "", "picky"),
                    S.Result("Elsewhere", "http://localhost:1/x", "", "picky")]
        old = dict(S.ENGINES)
        S.ENGINES["picky"] = picky
        self.f.cfg.engines = ["picky"]
        try:
            out = research(self.f, "what widget frequency should I set", depth="quick",
                           queries=["what is the right widget frequency to set"])
        finally:
            S.ENGINES.clear()
            S.ENGINES.update(old)
        self.assertIn("right widget frequency set", asked)             # the same query as plain keywords
        self.assertIn("42 hertz", out["text"])
        self.assertIn("| right widget frequency set", out["text"])     # the reply says what was searched

    def test_widening_skips_engines_that_failed(self):
        base, calls = self.base, []

        def thin(f, q, n, o):
            calls.append(("thin", q))
            return [S.Result("Configure", base + "/docs/b", "", "thin")] if len(q.split()) <= 3 else []

        def hangs(f, q, n, o):
            calls.append(("hangs", q))
            raise RuntimeError("timed out")
        old = dict(S.ENGINES)
        S.ENGINES.update({"thin": thin, "hangs": hangs})
        self.f.cfg.engines = ["thin", "hangs"]
        try:
            out = research(self.f, "what widget frequency should I set", depth="quick",
                           queries=["what is the right widget frequency to set"])
        finally:
            S.ENGINES.clear()
            S.ENGINES.update(old)
        self.assertEqual([q for name, q in calls if name == "hangs"], ["what is the right widget frequency to set"])
        self.assertIn(("thin", "right widget frequency set"), calls)
        self.assertIn("hangs FAILED", out["text"])
        self.assertIn("42 hertz", out["text"])

    def test_research_replaces_failed_pages(self):
        base, dead = self.base, "http://127.0.0.1:1/gone"

        def flaky(f, q, n, o):
            return [S.Result("Gone", dead, "The widget frequency is 42 hertz by default.", "flaky", "2026-01-02"),
                    S.Result("Configure", base + "/docs/b", "", "flaky", "2026-02-03")]

        old = dict(S.ENGINES)
        S.ENGINES["flaky"] = flaky
        self.f.cfg.engines = ["flaky"]
        self.f.cfg.retries = 0
        try:
            out = research(self.f, "widget frequency", queries=["widget frequency"], max_pages=1)
        finally:
            S.ENGINES.clear()
            S.ENGINES.update(old)
        text = out["text"]
        self.assertIn("42 hertz in the settings file", text)            # the next result took the dead page's slot
        self.assertIn("2026-02-03 (date from search listing)", text)    # undated page borrows the listing's date
        self.assertIn(f"- {dead} (", text)
        self.assertIn('search snippet: "The widget frequency is 42 hertz by default."', text)
        self.assertEqual(out["unread"], [])


class TestMcp(Base):
    def setUp(self):
        super().setUp()
        self.srv = mcp_server.Server(self.f)

    def test_handshake_and_tools(self):
        r = self.srv.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
        self.assertEqual(r["result"]["protocolVersion"], "2025-03-26")
        self.assertIsNone(self.srv.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        tools = self.srv.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
        self.assertEqual({t["name"] for t in tools}, {"research", "search", "fetch", "crawl", "map", "extract", "feeds",
                                                      "browse", "availability", "log", "guide"})
        for t in tools:
            self.assertEqual(t["inputSchema"]["type"], "object")
            # browse clicks and types on sites, so clients are not told it leaves them unchanged
            self.assertEqual(t["annotations"]["readOnlyHint"], t["name"] not in ("browse", "availability"))
            json.dumps(t)
        self.assertEqual(self.srv.handle({"jsonrpc": "2.0", "id": 3, "method": "nope"})["error"]["code"], -32601)

    def test_tool_calls(self):
        def tool(name, **args):
            return self.srv.handle({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                    "params": {"name": name, "arguments": args}})["result"]
        r = tool("fetch", urls=[self.base + "/article", self.base + "/missing"], query="lithium price")
        self.assertFalse(r["isError"])
        self.assertIn("Lithium carbonate", r["content"][0]["text"])
        self.assertIn("ERROR: HTTP 404", r["content"][0]["text"])
        self.assertIn("/docs/c", tool("map", url=self.base + "/")["content"][0]["text"])
        self.assertIn("Crawled 3 pages", tool("crawl", url=self.base + "/docs/a", include=["/docs/*"])["content"][0]["text"])
        ex = json.loads(tool("extract", url=self.base + "/article", selectors={"h": "h1"})["content"][0]["text"])
        self.assertEqual(ex["data"]["h"], "Solar Storage Costs Fall")
        self.assertTrue(tool("fetch")["isError"])
        self.assertTrue(tool("bogus")["isError"])

    def test_stdio_transport(self):
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                 "params": {"name": "fetch", "arguments": {"urls": [self.base + "/docs/b"]}}}]
        out = io.BytesIO()
        out.close = lambda: None
        mcp_server.serve_stdio(self.srv, io.BytesIO(("\n".join(json.dumps(m) for m in msgs) + "\nnot json\n").encode()), out)
        replies = [json.loads(line) for line in out.getvalue().decode().splitlines()]
        by_id = {r["id"]: r for r in replies}
        self.assertEqual(by_id[1]["result"]["serverInfo"]["name"], "openresearch")
        self.assertIn("42 hertz", by_id[2]["result"]["content"][0]["text"])
        self.assertEqual(by_id[None]["error"]["code"], -32700)

    def test_http_transport_with_token(self):
        import threading
        http = mcp_server.serve_http("127.0.0.1", 0, "s3cret", self.srv)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{http.server_port}/mcp"
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()

        def post(u, headers=None):
            req = urllib.request.Request(u, data=body, headers={"Content-Type": "application/json", **(headers or {})})
            try:
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=10) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, None
        try:
            self.assertEqual(post(url)[0], 404)
            self.assertEqual(post(url + "/wrong")[0], 404)
            self.assertEqual(len(post(url, {"Authorization": "Bearer s3cret"})[1]["result"]["tools"]), 11)
            self.assertEqual(post(url + "/s3cret")[0], 200)
        finally:
            http.shutdown()
            http.server_close()


    def test_http_rejected_request_does_not_poison_keepalive(self):
        import http.client
        srv = mcp_server.serve_http("127.0.0.1", 0, "goodtoken", self.srv)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"})
            statuses = []
            for path in ("/mcp/wrong", "/mcp/goodtoken", "/mcp", "/mcp/goodtoken"):
                c.request("POST", path, body, {"Content-Type": "application/json"})
                r = c.getresponse()
                r.read()
                statuses.append(r.status)
            self.assertEqual(statuses, [404, 200, 404, 200])      # same connection throughout
        finally:
            srv.shutdown()
            srv.server_close()


    def _serve(self, **kw):
        srv = mcp_server.serve_http("127.0.0.1", 0, kw.pop("token", ""), self.srv)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def post(path, method="ping", headers=None, **params):
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
            req = urllib.request.Request(f"http://127.0.0.1:{srv.server_port}{path}", data=body,
                                         headers={"Content-Type": "application/json", **(headers or {})})
            try:
                with opener.open(req, timeout=10) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                e.read()
                return e.code, None
        post.port = srv.server_port
        return post

    def test_web_pages_cannot_drive_a_local_server(self):
        post = self._serve()                                           # no secret: this machine only
        self.assertEqual(post("/mcp")[0], 200)
        self.assertEqual(post("/mcp", headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(post("/mcp", headers={"Origin": "null"})[0], 403)
        self.assertEqual(post("/mcp", headers={"Origin": "http://localhost:6274"})[0], 200)
        self.assertEqual(post("/mcp", headers={"Origin": "http://[::1]:6274"})[0], 200)
        post = self._serve(token="s3cret")                             # a secret is proof enough
        self.assertEqual(post("/mcp/s3cret", headers={"Origin": "https://claude.ai"})[0], 200)
        import socket                                                  # a path that is not ASCII is refused, not a crash
        with socket.create_connection(("127.0.0.1", post.port), timeout=10) as raw:
            raw.sendall("POST /mcp/caf\u00e9 HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\n\r\n{}".encode())
            self.assertIn(b" 404 ", raw.recv(200))


class TestFeeds(Base):
    def test_every_format_parses_to_one_shape(self):
        from openresearch.feeds import parse_feed
        from fixture_site import ATOM, FEED, JSON_FEED, RDF
        atom = parse_feed(ATOM, "http://blog.example/atom.xml")
        self.assertEqual((atom["kind"], atom["title"]), ("Atom", "Widget Blog"))
        first = atom["items"][0]
        self.assertEqual((first["title"], first["link"], first["author"], first["tags"]),
                         ("Widget frequency tuning", "http://blog.example/blog/tuning", "Ada", ["widgets"]))
        self.assertEqual(first["summary"], "How to set the widget frequency.")
        self.assertEqual(first["date"].isoformat(), "2026-11-14T08:30:00+00:00")
        self.assertEqual(atom["items"][1]["date"].isoformat(), "2026-11-15T08:00:00+00:00")   # +02:00 to UTC
        rss = parse_feed(FEED)
        self.assertEqual((rss["kind"], rss["items"][0]["summary"], rss["items"][1]["date"]), ("RSS", "Hello world", None))
        self.assertEqual(rss["items"][0]["date"].isoformat(), "2026-03-02T00:00:00+00:00")     # a date with no time
        rdf = parse_feed(RDF)
        self.assertEqual((rdf["kind"], rdf["items"][0]["author"], rdf["items"][0]["date"].day), ("RSS 1.0", "Bob", 13))
        js = parse_feed(JSON_FEED)
        self.assertEqual((js["kind"], js["items"][0]["summary"], js["items"][0]["date"].hour),
                         ("JSON Feed", "Widget 2.0 is out.", 6))
        from openresearch.feeds import is_feed
        self.assertTrue(is_feed(b'<rss version="2.0"><channel></channel></rss>', "text/xml"))   # no declaration
        self.assertTrue(is_feed(b'<?xml version="1.0"?>\n<?xml-stylesheet href="s.xsl"?>\n<feed xmlns="x">', ""))
        self.assertFalse(is_feed(b"<html><body>An article about <feed> formats</body></html>", "text/html"))
        for bad in ("<html><body>no</body></html>", '{"a": 1}', "not xml at all <"):
            with self.assertRaises(ValueError):
                parse_feed(bad)

    def test_discovery(self):
        from openresearch.feeds import discover
        self.assertEqual(discover(self.f, self.base + "/blog")[0], [self.base + "/atom.xml"])     # <link rel=alternate>
        self.assertEqual(discover(self.f, self.base + "/rdf.xml")[0], [self.base + "/rdf.xml"])  # already a feed
        urls, note = discover(self.f, self.base + "/")                                         # names none: guessed
        self.assertEqual(urls, [self.base + "/feed.xml"])
        self.assertIn("found at /feed.xml", note)
        self.assertEqual(discover(self.f, self.base + "/missing")[0], [])

    def test_feeds_tool_merges_filters_and_reads(self):
        text = call(self.f, "feeds", {"urls": [self.base + "/blog", self.base + "/rdf.xml", self.base + "/feed.json"]})
        order = [text.index(t) for t in ("Widget 2.0 released", "Cat pictures", "Widget frequency tuning",
                                         "RDF widget item", "Old widget news")]
        self.assertEqual(order, sorted(order))                                   # newest first across feeds
        self.assertIn("5 item(s) from 3 feed(s)", text)
        self.assertIn("2026-11-14 08:30 UTC | Widget Blog | Ada", text)
        about = call(self.f, "feeds", {"urls": [self.base + "/blog"], "query": "widget frequency"})
        self.assertIn("Widget frequency tuning", about)
        self.assertNotIn("Cat pictures", about)
        recent = call(self.f, "feeds", {"urls": [self.base + "/blog"], "days": 365})
        self.assertNotIn("Old widget news", recent)                              # 2020: older than a year
        self.assertIn("Cat pictures", recent)
        one = call(self.f, "feeds", {"urls": [self.base + "/blog", self.base + "/rdf.xml"], "per_feed": 1})
        self.assertIn("2 item(s)", one)
        broken = call(self.f, "feeds", {"urls": [self.base + "/missing", self.base + "/rdf.xml"]})
        self.assertIn("Problems:", broken)
        self.assertIn("/missing: could not open", broken)
        self.assertIn("RDF widget item", broken)
        with self.assertRaises(ValueError):
            call(self.f, "feeds", {"urls": []})
        last_ok = next(e for e in self.f.log.recent(5) if e["status"] == "ok")      # the call with /missing
        self.assertEqual((last_ok["metrics"]["feeds"], last_ok["metrics"]["feeds_failed"]), (1, 1))

    def test_reading_articles_from_a_feed(self):
        text = call(self.f, "feeds", {"urls": [self.base + "/docs.rss"], "query": "configure", "read": 1})
        self.assertIn("1. [Configure]", text)
        self.assertIn("## Articles", text)
        self.assertIn("42 hertz", text)                                          # the article itself was read

    def test_fetch_renders_feeds(self):
        self.assertIn("- [Widget 2.0 released](http://json.example/widget-release) - Mon, 16 Nov 2026",
                      read(self.f, self.base + "/feed.json").markdown)
        atom = read(self.f, self.base + "/atom.xml").markdown
        self.assertIn(f"- [Widget frequency tuning]({self.base}/blog/tuning) - Sat, 14 Nov 2026", atom)


class TestLog(Base):
    """The per-call log, and the time limits that keep a call from hanging."""

    def test_call_is_logged_with_its_problems(self):
        text = call(self.f, "fetch", {"urls": [self.base + "/article", self.base + "/missing"]})
        self.assertIn("Solar Storage", text)
        entry = self.f.log.recent(1)[0]
        self.assertEqual((entry["tool"], entry["status"]), ("fetch", "ok"))
        self.assertGreaterEqual(entry["problems"], 1)
        pages = {e["url"]: e for e in entry["events"] if e["kind"] == "page"}
        self.assertIn("HTTP 404", pages[self.base + "/missing"]["error"])
        self.assertGreater(pages[self.base + "/article"]["chars"], 100)
        listing = call(self.f, "log", {})
        self.assertIn(entry["id"], listing)
        detail = call(self.f, "log", {"id": entry["id"]})
        self.assertIn("/missing -> FAILED - HTTP 404", detail)
        self.assertIn("/article -> read", detail)
        only = call(self.f, "log", {"id": entry["id"], "problems_only": True})
        self.assertNotIn("/article -> read", only)
        self.assertIn("No call with id", call(self.f, "log", {"id": "nope"}))
        self.assertEqual(len(self.f.log.recent(5)), 1)                 # looking at the log is not itself logged

    def test_crash_is_captured(self):
        with mock.patch("openresearch.tools.research", side_effect=ZeroDivisionError("boom")):
            with self.assertRaises(ZeroDivisionError):
                call(self.f, "research", {"question": "anything"})
        entry = self.f.log.recent(1)[0]
        self.assertEqual(entry["status"], "error")
        self.assertIn("ZeroDivisionError: boom", entry["error"])
        self.assertIn("Traceback", call(self.f, "log", {"id": entry["id"]}))
        self.assertEqual(len(self.f.log.recent(5, problems_only=True)), 1)

    def test_log_keeps_only_the_newest(self):
        from openresearch import trace
        log = trace.Log(self.tmp.name + "/small", keep=3)
        for i in range(6):
            t = trace.Trace("search", {"query": f"q{i}"})
            t.finish("ok")
            log.save(t)
        self.assertEqual([e["args"]["query"] for e in log.recent(10)], ["q5", "q4", "q3"])
        log.close()

    def test_hung_engine_is_not_waited_for(self):
        import time

        def fast(f, q, n, o):
            return [S.Result("Widget guide", "https://a.example/widgets", "widget frequency", "fast")]

        def hung(f, q, n, o):
            time.sleep(4)
            return []

        old = dict(S.ENGINES)
        S.ENGINES.update(fast=fast, hung=hung)
        self.f.cfg.engine_timeout = 0.5
        try:
            t0 = time.monotonic()
            results, report = search(self.f, "widget frequency", engines=["fast", "hung"])
        finally:
            S.ENGINES.clear()
            S.ENGINES.update(old)
        self.assertLess(time.monotonic() - t0, 2.5)
        self.assertEqual([r.url for r in results], ["https://a.example/widgets"])
        self.assertIn("no answer within", report["hung"])

    def test_backup_engines_step_in(self):
        def empty(f, q, n, o):
            raise RuntimeError("throttled")

        def backup(f, q, n, o):
            return [S.Result("Widget news", "https://news.example/widgets", "widget frequency", "bingnews")]

        old = dict(S.ENGINES)
        S.ENGINES.update(ddg=empty, wikipedia=lambda f, q, n, o: [], bingnews=backup, hackernews=lambda f, q, n, o: [])
        try:
            results, report = search(self.f, "widget frequency")
            named, named_report = search(self.f, "widget frequency", engines=["ddg"])
        finally:
            S.ENGINES.clear()
            S.ENGINES.update(old)
        self.assertEqual([r.url for r in results], ["https://news.example/widgets"])
        self.assertIn("throttled", report["ddg"])
        self.assertEqual(report["bingnews"], 1)
        self.assertEqual((named, list(named_report)), ([], ["ddg"]))      # engines named by the caller: no backups

    def test_time_limit_returns_what_there_is(self):
        import time
        self.f.cfg.tool_timeout = 2.0
        t0 = time.monotonic()
        text = call(self.f, "research", {"question": "solar storage battery prices", "queries": [],
                                         "urls": [self.base + "/article", self.base + "/slow"]})
        self.assertLess(time.monotonic() - t0, 2.9)                      # /slow takes 3 seconds
        self.assertIn("18 percent", text)                                # the page that was ready is used
        self.assertIn("Stopped at the time limit", text)
        self.assertIn("/slow (skipped: this call's time limit", text)
        entry = self.f.log.recent(1)[0]
        self.assertTrue(any(e["kind"] == "timeout" for e in entry["events"]))

    def test_log_is_copied_to_github(self):
        import base64
        from openresearch.logship import GitHubLogShipper, repo_name
        self.assertEqual(repo_name("https://github.com/ClockworkBlack/LogView.git"), "ClockworkBlack/LogView")
        self.assertEqual(repo_name("ClockworkBlack/LogView"), "ClockworkBlack/LogView")
        self.assertEqual(repo_name("not a repo"), "")
        cfg = Config(cache_dir=self.tmp.name + "/gh", allow_private=True, min_delay=0, wayback_fallback=False,
                     render="never", log_github_repo="https://github.com/me/LogView.git", log_github_token="tok",
                     log_github_api=self.base)
        f = Fetcher(cfg)
        self.site.puts.clear()
        call(f, "fetch", {"urls": [self.base + "/article"]})
        call(f, "fetch", {"urls": [self.base + "/missing"]})
        self.assertEqual(self.site.puts, [])                              # batched: nothing sent yet
        self.assertIn("2 waiting", call(f, "log", {}))
        f.close()                                                         # shutting down sends what is waiting
        (path, auth, body), = self.site.puts
        self.assertRegex(path, r"^/repos/me/LogView/contents/openresearch/\d{4}-\d\d-\d\d/\d{6}-fetch-\w{8}-and-1-more\.md$")
        self.assertEqual(auth, "Bearer tok")
        text = base64.b64decode(body["content"]).decode()
        self.assertIn("/article -> read", text)
        self.assertIn("/missing -> FAILED - HTTP 404", text)
        self.assertIn("1 problem(s)", body["message"])

        entry = {"id": "abcd1234", "tool": "search", "status": "ok", "duration": 1.0, "problems": 0,
                 "started": 1_800_000_000.0, "args": {"query": "q"}, "events": []}
        down = GitHubLogShipper("me/LogView", "tok", api="http://127.0.0.1:1", delay=60)
        down.add(entry)
        self.assertFalse(down.flush())                                    # GitHub unreachable: the call is kept
        self.assertIn("1 waiting", down.status())
        self.assertIn("could not reach GitHub", down.status())
        down.api = self.base
        self.assertTrue(down.flush())
        self.assertIn("1 call(s) saved", down.status())
        denied = GitHubLogShipper("me/denied", "tok", api=self.base, delay=60)
        denied.add(entry)
        denied.flush()
        self.assertIn("may not write", denied.status())
        off = GitHubLogShipper("me/LogView", "", api=self.base)
        off.add(entry)
        self.assertEqual(off.status(), "off")

    def test_engine_that_keeps_hanging_is_rested(self):
        import time
        calls = []

        def fast(f, q, n, o):
            return [S.Result("Widget guide", "https://a.example/widgets", "widget frequency", "fast")]

        def hung(f, q, n, o):
            calls.append(q)
            time.sleep(3.6)
            return []

        old, old_web = dict(S.ENGINES), S.VERTICALS["web"]
        S.ENGINES.update(fast=fast, hung=hung)
        S.VERTICALS["web"] = ["fast", "hung"]
        self.f.cfg.engine_timeout = 3.1
        try:
          with mock.patch.dict(S.BACKUP, {}, clear=True):                 # keep the test offline
              search(self.f, "widget frequency")
              search(self.f, "widget frequency")                          # second time-out in a row
              t0 = time.monotonic()
              results, report = search(self.f, "widget frequency")          # third call: not asked, not waited for
              self.assertLess(time.monotonic() - t0, 1)
              self.assertEqual(len(calls), 2)
              self.assertIn("skipped: no answer the last 2 times", report["hung"])
              self.assertEqual(len(results), 1)
              search(self.f, "widget frequency", engines=["hung", "fast"])  # named by the caller: always asked
              self.assertEqual(len(calls), 3)
        finally:
            S.ENGINES.clear()
            S.ENGINES.update(old)
            S.VERTICALS["web"] = old_web

    def test_research_entry_measures_its_work(self):
        def one(f, q, n, o):
            return [S.Result("Configure", self.base + "/docs/b", "widget frequency 42 hertz", "one"),
                    S.Result("Gone", self.base.replace("127.0.0.1", "localhost") + "/missing",
                             "widget frequency page", "one")]

        def two(f, q, n, o):
            return [S.Result("Configure", self.base + "/docs/b", "widget frequency", "two"),
                    S.Result("Cats", self.base + "/blog/cats", "widget cats", "two")]

        old = dict(S.ENGINES)
        S.ENGINES.update(one=one, two=two)
        self.f.cfg.engines = ["one", "two"]
        try:
            call(self.f, "research", {"question": "widget frequency setting", "queries": ["widget frequency"],
                                      "depth": "quick"})
        finally:
            S.ENGINES.clear()
            S.ENGINES.update(old)
        e = self.f.log.recent(1)[0]
        s = e["summary"]
        # two sites only, so research widens its search (one more query) before reading
        self.assertEqual((s["queries"], s["candidates"], s["widened"]), (2, 3, True))
        self.assertGreaterEqual(s["sources"], 1)
        self.assertGreaterEqual(s["source_engines"].get("one", 0), 1)          # credit goes to the engines that
        self.assertGreaterEqual(s["source_engines"].get("two", 0), 1)          # found the pages used
        self.assertEqual(s["engines"]["one"]["results"], 4)                     # 2 results x 2 queries
        self.assertEqual(s["page_failures"], {"not found": 1})
        self.assertEqual(s["failed_sites"], [{"domain": "localhost", "why": "not found"}])
        self.assertIn("search_seconds", s)
        self.assertEqual(e["env"]["version"], __import__("openresearch").__version__)
        text = call(self.f, "log", {"id": e["id"]})
        self.assertIn("Summary:", text)
        self.assertIn("Engine one: 4 results from 2 queries", text)
        self.assertIn("Research: 2 queries (widened), 3 results", text)

    def test_stats_and_suggestions(self):
        from openresearch import insights

        def entry(i, tool, status, secs, engines, pages, sources=None):
            ev = []
            for name, (results, err, timeout) in engines.items():
                if timeout:
                    ev.append({"t": 12, "kind": "timeout", "engine": name, "ms": 12000, "error": "no answer"})
                else:
                    ev.append({"t": 1, "kind": "engine", "engine": name, "results": results, "ms": 900,
                               "error": err})
            for url, err in pages:
                ev.append({"t": 2, "kind": "page", "url": url, "chars": 0 if err else 900, "error": err})
            return {"id": f"c{i}", "tool": tool, "status": status, "duration": secs, "budget": 50, "started": i,
                    "events": ev, "metrics": {"source_engines": sources or {}}, "result_chars": 4000}

        entries = [entry(i, "research", "ok", 48 if i < 2 else 20,
                         {"ddg": (0, "", True), "tavily": (10, "", False), "wikipedia": (5, "", False)},
                         [("https://blocked.example/a", "HTTP 403 (the site blocks automated readers with a browser check)"),
                          ("https://ok.example/a", "")], {"tavily": 3})
                   for i in range(6)]
        stats = insights.aggregate(entries)
        self.assertEqual(stats["tools"]["research"]["calls"], 6)
        self.assertEqual(stats["engines"]["ddg"]["answered_pct"], 0)
        self.assertEqual(stats["engines"]["tavily"]["sources"], 18)
        self.assertEqual(stats["page_success_pct"], 50)
        self.assertEqual(stats["worst_domains"][0], {"domain": "blocked.example", "failures": 6, "why": "bot check"})
        tips = "\n".join(insights.suggest(stats))
        self.assertIn("ddg answered only 0%", tips)
        self.assertIn("wikipedia returned 30 results but none became a research source", tips)
        self.assertIn("blocked.example failed 6 times (bot check)", tips)
        self.assertIn("ran close to the time limit", tips)
        self.assertNotIn("tavily", tips)                                     # the engine doing the work is fine
        text = insights.format_stats(stats, insights.suggest(stats))
        self.assertIn("tavily        answered 100% of 6 queries", text)
        self.assertEqual(insights.cause("HTTP 419"), "refused")
        self.assertEqual(insights.cause("skipped: this call's time limit was reached first"), "time limit")

    def test_stats_from_server_log_and_github_copies(self):
        from openresearch import insights
        from openresearch.logship import GitHubLogShipper
        call(self.f, "fetch", {"urls": [self.base + "/article"]})
        call(self.f, "fetch", {"urls": [self.base + "/missing"]})
        text = call(self.f, "log", {"stats": True})
        self.assertIn("Statistics over 2 call(s)", text)
        self.assertIn("Pages: 1 read, 1 failed (50% success)", text)
        folder = self.tmp.name + "/logview/openresearch/2026-11-16"
        os.makedirs(folder)
        shipper = GitHubLogShipper("me/LogView", "tok", render=__import__("openresearch").trace.format_entry)
        entries = self.f.log.recent(2)
        with open(folder + "/031500-fetch-abc.md", "w", encoding="utf-8") as fh:
            fh.write(shipper._document(list(reversed(entries))))
        loaded = insights.load_dir(self.tmp.name + "/logview")
        self.assertEqual([e["id"] for e in loaded], [e["id"] for e in entries])   # newest first, intact
        self.assertEqual(insights.aggregate(loaded)["pages_failed"], 1)

    def test_long_rate_limit_wait_is_skipped_not_slept(self):
        import time
        from urllib.parse import urlsplit
        url = self.base + "/article"
        self.f._host_last[urlsplit(url).netloc] = time.monotonic()
        t0 = time.monotonic()
        r = self.f.fetch(url, delay=30, max_wait=1, max_age=0, robots=False)
        self.assertLess(time.monotonic() - t0, 1)
        self.assertIn("asks for 30s between requests", r.error)

    def test_mcp_abandons_a_call_that_overruns(self):
        import time
        srv = mcp_server.Server(self.f)
        srv.grace = 0.2
        self.f.cfg.tool_timeout = 0.2
        with mock.patch("openresearch.tools._dispatch", side_effect=lambda *a: time.sleep(1.5) or "late"):
            r = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                            "params": {"name": "search", "arguments": {"query": "x"}}})["result"]
            self.assertTrue(r["isError"])
            self.assertIn("gave up", r["content"][0]["text"])
            time.sleep(1.6)                                              # let the abandoned worker finish
        entries = self.f.log.recent(5)
        self.assertEqual([e["status"] for e in entries], ["timeout"])    # logged once, and not rewritten as ok

    def test_mcp_result_carries_the_call_id(self):
        srv = mcp_server.Server(self.f)
        r = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": "fetch", "arguments": {"urls": [self.base + "/missing"]}}})["result"]
        note = r["content"][1]["text"]
        entry = self.f.log.recent(1)[0]
        self.assertIn(f"[call {entry['id']}:", note)
        self.assertIn("1 problem(s)", note)
        listed = srv.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                             "params": {"name": "log", "arguments": {}}})["result"]
        self.assertIn(entry["id"], listed["content"][0]["text"])

    def test_log_page_and_encoded_token(self):
        token = "a+b/c="
        srv = mcp_server.serve_http("127.0.0.1", 0, token, mcp_server.Server(self.f))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def get(path, method="GET", body=None):
            req = urllib.request.Request(base + path, data=body, method=method,
                                         headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return resp.status, resp.read().decode()
            except urllib.error.HTTPError as e:
                return e.code, e.read().decode()
        try:
            call(self.f, "fetch", {"urls": [self.base + "/article"]})
            ping = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode()
            self.assertEqual(get("/mcp/a+b/c=", "POST", ping)[0], 200)
            self.assertEqual(get("/mcp/a%2Bb%2Fc%3D", "POST", ping)[0], 200)      # the same token, percent-encoded
            self.assertEqual(get("/mcp/a%2Bb", "POST", ping)[0], 404)
            status, text = get("/log/a%2Bb%2Fc%3D")
            self.assertEqual(status, 200)
            self.assertIn("fetch", text)
            call_id = self.f.log.recent(1)[0]["id"]
            self.assertIn("/article -> read", get(f"/log/a+b/c=?id={call_id}")[1])
            self.assertEqual(get("/log")[0], 404)
            self.assertEqual(get("/log/wrong")[0], 404)
            health = json.loads(get("/health")[1])
            self.assertIn("OPENRESEARCH_LOG_GITHUB_TOKEN are not set", health["log_copy"])   # names only, no values
            self.assertEqual(health["search_keys"], [])
            self.assertEqual(health["browser"], "off (OPENRESEARCH_RENDER=never)")    # the tests turn rendering off
            self.assertEqual((health["web_engines"], health["web_fallbacks"]),
                             (["ddg", "wikipedia"], ["bingnews", "hackernews"]))
        finally:
            srv.shutdown()
            srv.server_close()


class TestCli(Base):
    def test_cli_fetch_and_extract(self):
        from contextlib import redirect_stdout
        from openresearch.cli import main
        os.environ["OPENRESEARCH_CACHE_DIR"] = self.tmp.name
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--allow-private", "fetch", self.base + "/article", "--query", "inverter sizing", "--max-tokens", "200"])
        self.assertEqual(code, 0)
        self.assertIn("sizing the inverter", buf.getvalue())
        buf = io.StringIO()
        with redirect_stdout(buf):
            main(["--allow-private", "extract", self.base + "/article", "-s", "heads*=article h2", "--want", "meta"])
        self.assertEqual(len(json.loads(buf.getvalue())["data"]["heads"]), 3)
        with tempfile.TemporaryDirectory() as out, redirect_stdout(io.StringIO()):
            main(["--allow-private", "crawl", self.base + "/docs/a", "--include", "/docs/*", "--out", out])
            files = sorted(os.listdir(out))
            self.assertEqual(len(files), 4)
            self.assertIn("index.jsonl", files)
        del os.environ["OPENRESEARCH_CACHE_DIR"]


if __name__ == "__main__":
    unittest.main()
