"""A small local website used by the tests (no internet needed)."""
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ARTICLE = """<!doctype html><html lang="en"><head><title>Solar Storage Costs Fall | Example News</title>
<meta name="description" content="Battery prices dropped again this year.">
<meta property="article:published_time" content="2026-03-14T09:00:00Z">
<meta name="author" content="Staff Writer">
<link rel="canonical" href="/article">
<script type="application/ld+json">{"@type":"NewsArticle","headline":"Solar Storage Costs Fall","datePublished":"2026-03-14"}</script>
<style>.x{color:red}</style></head><body>
<header><nav class="main-nav"><a href="/">Home</a> <a href="/docs/a">Docs</a> <a href="/about">About</a></nav></header>
<div class="cookie-banner">We use cookies. <button>Accept</button></div>
<div class="layout"><aside class="sidebar"><h3>Trending</h3><ul><li><a href="/t1">Ten weird tricks</a></li>
<li><a href="/t2">Celebrity gossip</a></li></ul></aside>
<article><h1>Solar Storage Costs Fall</h1>
<p>Grid-scale battery prices fell <strong>18 percent</strong> in 2025, according to the
<a href="/reports/annual?utm_source=x">annual survey</a>, continuing a decade-long decline.</p>
<h2>Why prices dropped</h2>
<p>Analysts point to three causes: cheaper lithium carbonate, larger factories, and a shift to
iron-phosphate chemistry, which avoids nickel and cobalt entirely.</p>
<ul><li>Lithium carbonate fell by half</li><li>Factory scale doubled<ul><li>Mostly in Asia</li></ul></li></ul>
<h2>Regional figures</h2>
<table><caption>Price per kWh</caption><thead><tr><th>Region</th><th>2024</th><th>2025</th></tr></thead>
<tbody><tr><td>Europe</td><td>$210</td><td>$172</td></tr><tr><td>Asia</td><td>$150</td><td>$123</td></tr></tbody></table>
<h2>Installing a home system</h2>
<p>A typical household needs between ten and fifteen kilowatt-hours of storage, and installers
recommend sizing the inverter before choosing the battery. Permits take about six weeks.</p>
<pre><code class="language-python">def payback(cost, saving):
    return cost / saving</code></pre>
<blockquote><p>Storage is now cheaper than peaker plants, said one grid operator.</p></blockquote>
<div class="share-buttons"><a href="https://twitter.example/share">Tweet</a></div>
</article></div>
<div class="related-posts"><h3>Related</h3><a href="/other">Other story</a></div>
<footer><p>Copyright 2026 Example News. <a href="/privacy">Privacy</a></p></footer>
<script>console.log("tracking")</script></body></html>"""

DOC_A = """<html><head><title>Docs: Install</title></head><body><nav><a href="/docs/a">Install</a>
<a href="/docs/b">Configure</a></nav><main><h1>Install</h1><p>Run the installer and then read the
<a href="/docs/b">configuration guide</a> to set the widget frequency. Unrelated <a href="/blog/cats">cat blog</a>.
This paragraph is long enough to count as real content for the extractor to keep around here.</p>
<p><a href="/private/secret">Secret</a> <a href="/logo.png">logo</a> <a href="https://elsewhere.example/x">offsite</a></p>
</main></body></html>"""

DOC_B = """<html><head><title>Docs: Configure</title></head><body><main><h1>Configure</h1>
<p>Set the widget frequency to 42 hertz in the settings file. The configuration guide covers every option
and explains how each setting changes the behaviour of the widget in normal operation.</p>
<p>Back to <a href="/docs/a">install</a>. See also <a href="/docs/c">advanced configuration</a>.</p></main></body></html>"""

DOC_C = """<html><head><title>Docs: Advanced</title></head><body><main><h1>Advanced configuration</h1>
<p>Advanced configuration lets you tune the widget damping coefficient and the frequency response curve
beyond the defaults, which most people never need to touch at all in practice.</p></main></body></html>"""

CATS = """<html><head><title>Cat blog</title></head><body><main><h1>Cats</h1><p>Cats sleep for most of the day
and prefer warm windowsills. This page has nothing to do with widgets or their settings whatsoever, truly.</p>
</main></body></html>"""

SPA = """<html><head><title>App</title></head><body><div id="root"></div>
<script>document.getElementById('root').innerHTML = '<main><h1>Rendered headline</h1><p>' +
'This paragraph only exists after JavaScript runs, so a plain HTTP fetch sees an empty shell. '.repeat(4) +
'</p></main>';</script><script></script><script></script></body></html>"""

FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>Example Feed</title>
<item><title>First post</title><link>http://x.example/1</link><pubDate>Mon, 02 Mar 2026</pubDate>
<description>&lt;p&gt;Hello &lt;b&gt;world&lt;/b&gt;&lt;/p&gt;</description></item>
<item><title>Second post</title><link>http://x.example/2</link></item></channel></rss>"""

ATOM = """<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom"><title>Widget Blog</title>
<link href="/blog" rel="alternate"/>
<entry><title>Widget frequency tuning</title><link href="/blog/tuning" rel="alternate"/><link href="/blog/tuning#c" rel="replies"/>
<updated>2026-11-14T08:30:00Z</updated><author><name>Ada</name></author><category term="widgets"/>
<summary type="html">&lt;p&gt;How to set the widget frequency.&lt;/p&gt;</summary></entry>
<entry><title>Cat pictures</title><link href="/blog/cats"/><published>2026-11-15T10:00:00+02:00</published>
<content type="html">Cats on windowsills.</content></entry>
<entry><title>Old widget news</title><link href="/blog/old"/><updated>2020-01-01T00:00:00Z</updated></entry>
</feed>"""

RDF = """<?xml version="1.0"?><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
 xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel><title>Old School</title><link>http://rdf.example/</link></channel>
<item><title>RDF widget item</title><link>http://rdf.example/1</link><dc:date>2026-11-13T12:00:00+00:00</dc:date>
<dc:creator>Bob</dc:creator><description>Widgets, the RSS 1.0 way.</description></item></rdf:RDF>"""

JSON_FEED = """{"version": "https://jsonfeed.org/version/1.1", "title": "JSON Widgets",
 "home_page_url": "http://json.example/", "items": [
 {"id": "1", "url": "http://json.example/widget-release", "title": "Widget 2.0 released",
  "content_html": "<p>Widget <b>2.0</b> is out.</p>", "date_published": "2026-11-16T01:00:00-05:00",
  "authors": [{"name": "Cy"}], "tags": ["release"]}]}"""

BLOG = """<html><head><title>Widget Blog</title>
<link rel="alternate" type="application/atom+xml" title="Posts" href="/atom.xml"></head>
<body><main><h1>Widget Blog</h1><p>Posts about widgets.</p></main></body></html>"""


# Pages for the browser tests: each needs a click, a scroll, a search box or a cookie answer, or tries
# to leak something the browser must stop.
CONSENT = """<html><head><title>Consent wall</title></head><body>
<div id="onetrust-banner-sdk" class="cookie-consent"><p>We value your privacy.</p>
<button onclick="answer('ACCEPTED')">Accept all</button> <button onclick="answer('rejected')">Reject all</button></div>
<main id="content"><p>Loading...</p></main>
<script>function answer(v) { document.getElementById('onetrust-banner-sdk').remove();
document.getElementById('content').innerHTML = '<h1>Behind the banner</h1><p>Cookie answer: ' + v + '. ' +
'This article only appears once the cookie question has been answered one way or the other. '.repeat(8) + '</p>'; }
</script></body></html>"""

MORE = """<html><head><title>Widget catalogue</title></head><body><main><h1>Widget catalogue</h1>
<p>Every widget we make, two at a time. The catalogue lists the range with the frequency each one runs at.</p>
<ul id="list"><li>Widget one runs at 40 hertz</li><li>Widget two runs at 41 hertz</li></ul>
<button id="more">Load more</button> <a href="/docs/b" target="_blank">Configuration in a new tab</a>
<a href="/private/secret">Staff only</a> <button onclick="window.open('/docs/c')">Advanced, in a window</button>
<div><button role="tab" onclick="document.getElementById('panel').textContent =
 'Specifications: damping coefficient 0.7 for every widget in the range.'">Specifications</button></div>
<div id="panel"></div>
<label for="year">Year</label><select id="year" onchange="document.getElementById('panel').textContent =
 'Catalogue for ' + this.value + ' selected: the range changes every year.'"><option>2025</option><option>2026</option></select>
</main><script>document.getElementById('more').onclick = () => fetch('/more/items').then((r) => r.text())
  .then((t) => { document.getElementById('list').insertAdjacentHTML('beforeend', t); });</script></body></html>"""

MORE_ITEMS = "<li>Widget eleven, the hidden one, runs at 50 hertz</li><li>Widget twelve runs at 51 hertz</li>"

SCROLL = """<html><head><title>Endless widgets</title></head><body><main><h1>Endless widgets</h1>
<p>Scroll down for more widgets.</p><div style="height: 2400px">spacer</div><ul id="list"></ul></main>
<script>let loading = false;
window.addEventListener('scroll', () => {
  if (loading || innerHeight + scrollY < document.documentElement.scrollHeight - 300) return;
  loading = true;
  fetch('/more/items').then((r) => r.text()).then((t) => { document.getElementById('list').insertAdjacentHTML('beforeend', t); });
});</script></body></html>"""

FIND = """<html><head><title>Search the archive</title></head><body><main><h1>Search the archive</h1>
<p>Find any report in the widget archive by keyword. The archive holds every report since 1990.</p>
<form action="/find/results" role="search"><label for="q">Search archive</label><input id="q" name="q" type="search">
<button>Go</button></form>
<form action="/subscribe" method="post"><label>Newsletter topic <input name="topic"></label><button>Subscribe</button></form>
<form action="/signin" method="post"><input name="user" placeholder="Account"><input type="password" name="pw">
<button>Sign in</button></form>
<label>Contact <input name="contact_email"></label></main></body></html>"""

# An ASP.NET WebForms page: "Next page" posts the page's view state back to it. PORT is filled in.
GRID = """<html><head><title>Meeting archive</title></head><body><main><h1>Meeting archive</h1>
<p>Every council meeting since 2001, with its agenda and minutes, ten to a page.</p>
<form method="post" action="/grid" id="aspnetForm">
<input type="hidden" name="__EVENTTARGET" value=""><input type="hidden" name="__EVENTARGUMENT" value="">
<input type="hidden" name="__VIEWSTATE" value="dDwtMTA4MDA2NzQ0Mzs7Pg==">
<table><tr><th>Date</th><th>Meeting</th></tr><tr><td>2 March 2026</td><td>Regular session, page one</td></tr></table>
<a href="javascript:__doPostBack('ctl00$grid','Page$2')">Next page</a>
<label for="note">Leave a note</label><textarea id="note" name="ctl00$note"></textarea>
<input type="submit" name="ctl00$send" value="Send note"></form>
<form method="post" action="http://localhost:PORT/grid"><input type="hidden" name="__VIEWSTATE" value="x">
<input type="submit" value="Elsewhere"></form>
<script>function __doPostBack(t, a) { const f = document.getElementById('aspnetForm');
  f.__EVENTTARGET.value = t; f.__EVENTARGUMENT.value = a; f.submit(); }</script></main></body></html>"""

# A Drupal-style search box: the form posts the terms, and the site answers with a redirect to results.
FIND_POST = """<html><head><title>Search the library</title></head><body><main><h1>Search the library</h1>
<p>Search every report in the widget library; the form posts your terms and shows the results page.</p>
<form action="/find-post" method="post" id="ga-search-box-form"><input type="text" name="query" placeholder="Enter your keywords">
<input type="hidden" name="form_build_id" value="form-abc"><input type="hidden" name="form_id" value="ga_search_box_form">
<button>Search</button></form></main></body></html>"""

GRID_PAGE_2 = """<html><head><title>Meeting archive</title></head><body><main><h1>Meeting archive, page 2</h1>
<p>Older council meetings, with their agendas and minutes.</p>
<table><tr><th>Date</th><th>Meeting</th></tr><tr><td>12 January 2026</td><td>Regular session, page two</td></tr></table>
</main></body></html>"""

# Writes what the page can see about the browser into the page, for the privacy test.
PROBE = """<html><head><title>Probe</title></head><body><main><h1>What the page sees</h1><p id="out">waiting</p></main>
<script>const d = navigator.userAgentData;
document.getElementById('out').textContent = [
  'agent=' + navigator.userAgent, 'brands=' + (d ? d.brands.map((b) => b.brand).join('+') : ''),
  'zone=' + Intl.DateTimeFormat().resolvedOptions().timeZone, 'webrtc=' + typeof RTCPeerConnection,
  'gpc=' + navigator.globalPrivacyControl, 'cores=' + navigator.hardwareConcurrency,
  'language=' + navigator.language, 'automation=' + navigator.webdriver,
  'filler: this sentence is here so the page has enough text to count as an article for the extractor.'].join(' ; ');
</script></body></html>"""

# Tries to reach a tracker, a private address, a service worker and a beacon; PORT is filled in.
LEAKY = """<html><head><title>Leaky page</title><script src="http://tracker.localhost:PORT/pixel.js"></script></head>
<body><main><h1>Leaky page</h1><p>This page tries to reach places it should not: a tracking script, an address on
the local network, a service worker and a beacon. The browser lets none of them through, and reads this text.</p></main>
<script>fetch('http://localhost:PORT/internal-api').catch(() => {});
if (navigator.serviceWorker) navigator.serviceWorker.register('/sw.js').catch(() => {});
if (navigator.sendBeacon) navigator.sendBeacon('/beacon', 'visit');</script></body></html>"""


def _pdf(text: str) -> bytes:
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>"]
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return out


# A shop's product page, built the way real ones are: the listing's JSON-LD says "in stock" in
# general, and what one store has comes from an inventory lookup the page makes once a shopper has
# opened the store finder, typed a ZIP code and chosen a store. A hidden template holds text for
# every state, which must not be reported as what the page says.
SHOP = """<html><head><title>Trail Lantern 400 | Example Outfitters</title>
<script type="application/ld+json">{"@context":"https://schema.org","@type":"Product","name":"Trail Lantern 400",
"sku":"TL-400","mpn":"884411","brand":{"@type":"Brand","name":"Example"},"offers":{"@type":"Offer","price":"39.99",
"priceCurrency":"USD","availability":"https://schema.org/InStock","seller":{"@type":"Organization","name":"Example Outfitters"}}}
</script>
<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"product":{"sku":"TL-400","name":"Trail Lantern 400",
"fulfillment":{"shipping":{"available":true,"availableQuantity":212}}}}}}</script></head><body>
<header><button id="pick">Select store</button> <a href="/stores">Find a store</a></header>
<main><h1>Trail Lantern 400</h1><p>A rechargeable camping lantern with four hundred lumens, a warm and a cool
setting, and a hook for hanging it inside a tent. Ships free on orders over fifty dollars.</p>
<div id="buy"><p id="status">Select a store to see pickup availability</p></div>
<template><p>Out of stock at every store</p></template><div style="display:none">Sold out online</div></main>
<div id="finder" role="dialog" aria-modal="true" hidden><h2>Find a store</h2>
<form onsubmit="find(event)"><label for="zip">ZIP code</label>
<input id="zip" name="zip" type="tel" autocomplete="postal-code"><button>Find stores</button></form>
<ul id="stores"></ul></div>
<form action="/checkout" method="post"><input name="full_name" placeholder="Full name">
<input name="ship_zip" autocomplete="postal-code" placeholder="Shipping ZIP"><button>Buy now</button></form>
<script>
document.getElementById('pick').onclick = () => { document.getElementById('finder').hidden = false; };
function find(e) { e.preventDefault();
  fetch('/api/stores?zip=' + encodeURIComponent(document.getElementById('zip').value)).then((r) => r.json()).then((d) => {
    document.getElementById('stores').innerHTML = d.stores.map((s) =>
      '<li><h3>' + s.name + '</h3><p>' + s.address + '</p><button onclick="choose(' + s.storeId + ')">Set as my store</button></li>').join('');
  }); }
function choose(id) { document.getElementById('finder').hidden = true;
  fetch('/api/inventory?sku=TL-400&store=' + id).then((r) => r.json()).then((d) => {
    const s = d.availability[0];
    document.getElementById('status').textContent = s.pickup.availableQuantity > 0 ?
      s.pickup.availableQuantity + ' in stock at ' + s.store.name + '. Pick up today.' :
      'Out of stock at ' + s.store.name + '. Not available for pickup.';
  }); }
</script></body></html>"""

# Another common layout: a panel that lists every store as a button, with a box that narrows the
# list by place. No ZIP form, no "set as my store" button, and the stock data names the store only
# by its number.
SHELF = """<html><head><title>Plain Shelf, white</title></head><body>
<header><button onclick="document.getElementById('sheet').hidden = false">Select store</button>
<a href="/stores">Find a location</a> <input type="search" aria-label="Search by product" name="q"></header>
<main><h1>Plain Shelf, white</h1><p>A plain white shelf with five adjustable boards, eighty centimetres wide and two
metres tall, which can be fixed to the wall with the bracket that comes in the box.</p>
<div id="stock">Choose a store to check in-store stock</div></main>
<div id="sheet" hidden><h2>Select store</h2><input type="search" aria-label="Search by location" oninput="narrow(this.value)">
<button>Use your current location</button><ul>
<li><button onclick="choose(257, this)">Atlanta, GA 441 16th Street, Atlanta</button></li>
<li><button onclick="choose(211, this)">Baltimore, MD 8352 Honeygo Boulevard, Baltimore</button></li>
<li><button onclick="choose(399, this)">Brooklyn, NY 1 Beard Street, Brooklyn</button></li></ul></div>
<script>
function narrow(v) { document.querySelectorAll('#sheet li').forEach((li) => {
  li.hidden = !li.innerText.toLowerCase().includes(v.toLowerCase()); }); }
function choose(id, b) { document.getElementById('sheet').hidden = true;
  fetch('/api/shelf?store=' + id).then((r) => r.json()).then((d) => {
    const q = d.availabilities[0].buyingOption.cashCarry.availability.quantity;
    document.getElementById('stock').innerHTML = '<b>Store</b><p>' + (q ? 'In stock at ' : 'Out of stock at ') +
      b.innerText.split(' ').slice(0, 2).join(' ') + '</p>';
  }); }
</script></body></html>"""

SHOP_STORES = {"stores": [
    {"storeId": 118, "name": "Newnan", "address": "1100 Bullsboro Dr, Newnan, GA 30263", "distance": "2.1 mi"},
    {"storeId": 204, "name": "Peachtree City", "address": "200 Market Pl, Peachtree City, GA 30269", "distance": "11.4 mi"}]}


def shop_inventory(store: str) -> dict:
    stores = {s["storeId"]: s for s in SHOP_STORES["stores"]}
    s = stores.get(int(store or 0), SHOP_STORES["stores"][0])
    qty = 7 if s["storeId"] == 118 else 0
    return {"sku": "TL-400", "availability": [{
        "store": {"storeId": s["storeId"], "name": s["name"], "postalCode": s["address"][-5:]},
        "pickup": {"availabilityStatus": "IN_STOCK" if qty else "OUT_OF_STOCK", "availableQuantity": qty,
                   "isPickupEligible": bool(qty), "aisle": "Aisle 14" if qty else ""},
        "delivery": {"availabilityStatus": "IN_STOCK", "sameDayEligible": False}}]}


class _QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        import sys
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):   # a browser hanging up is normal
            super().handle_error(request, client_address)


class Site:
    def __init__(self):
        self.hits = {}
        self.headers = {}
        self.puts = []
        self.posts = []
        site = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body, ctype="text/html; charset=utf-8", extra=None):
                body = body.encode() if isinstance(body, str) else body
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):                    # stands in for a search API that takes a JSON body
                import json
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                try:
                    body = json.loads(raw or b"{}")
                except ValueError:                # a form post: recorded, so a test can say none arrived
                    body = raw.decode("utf-8", "replace")
                site.posts.append((self.path, self.headers.get("Authorization", ""), body))
                if self.path.split("?")[0] == "/find-post":    # the search form: on to the results
                    from urllib.parse import parse_qs, quote
                    q = (parse_qs(body).get("query") or [""])[0] if isinstance(body, str) else ""
                    self.send_response(303)
                    self.send_header("Location", "/find/results?q=" + quote(q))
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if self.path.split("?")[0] == "/grid":     # an ASP.NET postback
                    from urllib.parse import parse_qs
                    form = parse_qs(body) if isinstance(body, str) else {}
                    if form.get("__EVENTARGUMENT") == ["Page$2"] and form.get("__VIEWSTATE"):
                        return self._send(200, GRID_PAGE_2)
                    return self._send(200, "<html><body><main><h1>Note sent</h1></main></body></html>")
                if self.headers.get("Authorization") != "Bearer tvly-good":
                    return self._send(401, '{"detail": "bad key"}', "application/json")
                self._send(200, json.dumps({"results": [
                    {"title": "Widget <b>guide</b>", "url": "https://w.example/guide", "content": "All about widgets.",
                     "published_date": "Thu, 12 Nov 2026 12:17:00 GMT", "score": 0.9}]}), "application/json")

            def do_PUT(self):                     # stands in for GitHub's "create a file" API
                import json
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                site.puts.append((self.path, self.headers.get("Authorization", ""), body))
                if "denied" in self.path:
                    return self._send(403, "{}", "application/json")
                self._send(201, "{}", "application/json")

            def do_GET(self):
                path = self.path.split("?")[0]
                n = site.hits[path] = site.hits.get(path, 0) + 1
                site.headers[path] = dict(self.headers)
                base = f"http://127.0.0.1:{self.server.server_port}"
                if path == "/robots.txt":
                    return self._send(200, f"User-agent: *\nDisallow: /private/\nSitemap: {base}/sitemap.xml\n", "text/plain")
                if path == "/sitemap.xml":
                    locs = "".join(f"<url><loc>{base}{p}</loc><lastmod>2026-01-0{i}</lastmod></url>"
                                   for i, p in enumerate(("/article", "/docs/a", "/docs/b", "/docs/c"), 1))
                    return self._send(200, f'<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{locs}</urlset>', "application/xml")
                pages = {"/article": ARTICLE, "/docs/a": DOC_A, "/docs/b": DOC_B, "/docs/c": DOC_C,
                         "/blog/cats": CATS, "/spa": SPA, "/private/secret": "<html><body><p>secret</p></body></html>",
                         "/": "<html><body><main><h1>Home</h1><p><a href='/article'>Article</a> <a href='/docs/a'>Docs</a></p></main></body></html>"}
                pages.update({"/consent": CONSENT, "/more": MORE, "/more/items": MORE_ITEMS, "/scroll": SCROLL,
                              "/find": FIND, "/probe": PROBE,
                              "/leaky": LEAKY.replace("PORT", str(self.server.server_port)),
                              "/grid": GRID.replace("PORT", str(self.server.server_port)), "/find-post": FIND_POST})
                pages["/shop/lantern"], pages["/shop/shelf"] = SHOP, SHELF
                pages["/shop/plain"] = SHOP.split("<header>")[0] + "<main><h1>Trail Lantern 400</h1></main></body></html>"
                if path in pages:
                    return self._send(200, pages[path])
                if path == "/api/shelf":
                    import json
                    store = self.path.split("store=")[-1]
                    return self._send(200, json.dumps({"availabilities": [{
                        "availableForCashCarry": store == "257", "availableForClickCollect": store == "257",
                        "buyingOption": {"cashCarry": {"availability": {"quantity": 14 if store == "257" else 0}}},
                        "classUnitKey": {"classUnitCode": store, "classUnitType": "STO"},
                        "itemKey": {"itemNo": "20522046"}}]}), "application/json")
                if path in ("/api/stores", "/api/inventory"):
                    import json
                    from urllib.parse import parse_qs, urlsplit
                    q = parse_qs(urlsplit(self.path).query)
                    site.queries = getattr(site, "queries", []) + [(path, {k: v[0] for k, v in q.items()})]
                    data = SHOP_STORES if path == "/api/stores" else shop_inventory(q.get("store", ["0"])[0])
                    return self._send(200, json.dumps(data), "application/json")
                if path == "/find/results":
                    from html import escape
                    from urllib.parse import parse_qs, urlsplit
                    q = escape(parse_qs(urlsplit(self.path).query).get("q", [""])[0])
                    return self._send(200, f"<html><head><title>Results for {q}</title></head><body><main>"
                                           f"<h1>Results for {q}</h1><p>Three reports mention {q}: the 2019 survey, "
                                           f"the 2023 review and the 2026 forecast, each with a chapter on it.</p>"
                                           f"</main></body></html>")
                if path == "/walled":             # Imperva's wall says "200 OK"; its message is in a frame
                    return self._send(200, '<html><head><script src="/_Incapsula_Resource?SWJIYLWA=719d"></script>'
                                      '</head><body><iframe id="main-iframe" src="/_Incapsula_Resource?SWUDNSAI=31&amp;'
                                      'xinfo=x">Request unsuccessful. Incapsula incident ID: 5340001502</iframe>'
                                      '</body></html>')
                if path == "/redirect":
                    return self._send(302, "", extra={"Location": "/article"})
                if path == "/flaky":
                    return self._send(503, "busy") if n < 3 else self._send(200, CATS)
                if path == "/etag":
                    if self.headers.get("If-None-Match") == '"v1"':
                        return self._send(304, "")
                    return self._send(200, CATS, extra={"ETag": '"v1"'})
                if path in ("/feed.xml", "/nomap/feed"):          # /nomap/ names no feed: found by guessing
                    return self._send(200, FEED, "application/rss+xml")
                if path == "/atom.xml":
                    return self._send(200, ATOM, "application/atom+xml")
                if path == "/rdf.xml":
                    return self._send(200, RDF, "application/rdf+xml")
                if path == "/feed.json":
                    return self._send(200, JSON_FEED, "application/feed+json")
                if path == "/docs.rss":
                    return self._send(200, '<?xml version="1.0"?><rss version="2.0"><channel><title>Docs</title>'
                                      f'<item><title>Configure</title><link>{base}/docs/b</link>'
                                      '<pubDate>Mon, 16 Nov 2026 01:00:00 GMT</pubDate></item></channel></rss>',
                                      "application/rss+xml")
                if path == "/blog":
                    return self._send(200, BLOG)
                if path == "/data.json":
                    return self._send(200, '{"name":"widget","sizes":[1,2,3]}', "application/json")
                if path == "/paper.pdf":
                    return self._send(200, _pdf("Quarterly widget output rose to 9000 units"), "application/pdf")
                if path == "/latin1":
                    return self._send(200, "<html><body><main><p>caf\xe9 cr\xe8me</p></main></body></html>".encode("latin-1"),
                                      "text/html; charset=iso-8859-1")
                if path.startswith("/nomap/"):
                    nomap = {
                        "/nomap/": "<html><body><a href='/nomap/about'>About us</a> <a href='/nomap/library/'>Library "
                                   "reference</a> <a href='/nomap/blog'>Blog</a></body></html>",
                        "/nomap/library/": "<html><body><a href='/nomap/library/json'>json</a> "
                                           "<a href='/nomap/library/html.parser'>html.parser - parse HTML</a></body></html>",
                    }
                    if path in nomap:
                        return self._send(200, nomap[path])
                    return self._send(200, "<html><body><p>Leaf page.</p></body></html>")
                if path == "/slow":
                    import time
                    time.sleep(3)
                    return self._send(200, CATS)
                if path == "/challenge":
                    return self._send(403, "<html><head><title>Just a moment...</title></head><body></body></html>",
                                      extra={"cf-mitigated": "challenge"})
                if path == "/busy":
                    return self._send(429, "slow down", extra={"Retry-After": "3600"})
                if path == "/down":
                    return self._send(503, "down")
                self._send(404, "<html><body>not found</body></html>")

        self.server = _QuietServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
