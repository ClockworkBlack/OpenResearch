"""Read one URL into clean Markdown: HTML, PDF, JSON, feeds and plain text, with fallbacks."""
from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit

from .extract import extract_html
from . import trace
from .fetch import Fetcher, Response, normalize_url
from .rank import est_tokens, focus, truncate

_OUT_OF_TIME = "skipped: this call's time limit was reached first"
_RENDER_TTL = 6 * 3600                # a rendered page is remembered this long: asking again is instant
_BLOCKED = frozenset((401, 403, 404, 406, 410, 429, 451, 500, 502, 503, 504))
_BROWSER_MAY_HELP = frozenset((403, 406, 503))   # refusals a real browser sometimes gets past
# No answer at all: the site is down, too slow or refusing connections. The Internet Archive may have it.
_UNANSWERED = re.compile(r"timed out|refused|reset|unreachable|no route to host|name or service not known|"
                         r"nodename nor servname|getaddrinfo failed", re.I)
_JS_HINT = re.compile(r'id=["\'](?:root|app|__next|__nuxt)["\']|ng-app|enable javascript|requires javascript|'
                      r'__NEXT_DATA__|data-reactroot', re.I)


@dataclass
class Page:
    url: str
    final_url: str = ""
    status: int = 0
    error: str = ""
    title: str = ""
    description: str = ""
    author: str = ""
    published: str = ""
    modified: str = ""
    site: str = ""
    lang: str = ""
    content_type: str = ""
    via: str = "live"
    rendered_at: float = 0.0     # when the browser rendered it (earlier than now if the render was remembered)
    snapshot: str = ""           # Wayback timestamp when via == 'wayback'
    markdown: str = ""           # full extracted document
    content: str = ""            # what to show: focused / truncated slice of markdown
    next_offset: int | None = None
    matched: bool = True         # False if a focus query matched nothing
    links: list = field(default_factory=list)
    fetched_at: float = 0.0
    steps: list = field(default_factory=list)      # browse: what each action did
    controls: list = field(default_factory=list)   # browse: buttons, fields and dropdowns on the page

    @property
    def ok(self) -> bool:
        return not self.error and bool(self.markdown)

    @property
    def domain(self) -> str:
        return domain_of(self.final_url or self.url)

    def header(self) -> str:
        bits = [f"# {self.title or self.url}", f"URL: {self.final_url or self.url}"]
        meta = []
        if self.published:
            meta.append(f"published {self.published}")
        if self.modified and self.modified != self.published:
            meta.append(f"modified {self.modified}")
        if self.author:
            meta.append(f"by {self.author}")
        if self.via == "wayback":
            meta.append(f"Internet Archive copy from {self.snapshot[:8]} (live page unavailable)")
        elif self.via in ("rendered", "browser"):
            age = int((time.time() - self.rendered_at) / 60) if self.rendered_at else 0
            meta.append(("JavaScript-rendered" if self.via == "rendered" else "opened in a private browser")
                        + (f", saved copy from {age} min ago" if age >= 1 else ""))
        elif self.via == "cache":
            meta.append(f"cached {int((time.time() - self.fetched_at) / 60)} min ago")
        meta.append(f"~{est_tokens(self.markdown)} tokens total")
        bits.append(" | ".join(meta))
        return "\n".join(bits)

    def render(self) -> str:
        """Markdown block for an LLM: short provenance header, then content."""
        steps = ["Steps: " + " | ".join(self.steps)] if self.steps else []
        if not self.ok:
            return "\n".join([f"# {self.url}", f"ERROR: {self.error or 'no readable content'}"] + steps)
        out = [self.header()] + steps + ["", self.content]
        if not self.matched:
            out.append("\n[No passage matched the focus query; showing the start of the page.]")
        if self.next_offset is not None:
            out.append(f"\n[Truncated. Continue with offset={self.next_offset}, or pass a query to pull only the relevant passages.]")
        if self.controls:
            from .browser import format_controls
            out.append("\n" + format_controls(self.controls))
        return "\n".join(out)

    def as_dict(self) -> dict:
        d = {k: getattr(self, k) for k in (
            "url", "final_url", "status", "error", "title", "description", "author", "published", "modified",
            "site", "lang", "content_type", "via", "snapshot", "content", "next_offset")}
        d["tokens_total"] = est_tokens(self.markdown)
        if self.steps:
            d["steps"] = list(self.steps)
        if self.controls:
            d["controls"] = [list(c) for c in self.controls]
        return d


def domain_of(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


# ------------------------------------------------------------------ converters

def pdf_to_markdown(data: bytes) -> tuple:
    """(markdown, title). Uses pypdf, then pdfminer, then the pdftotext binary - whichever exists."""
    try:
        from pypdf import PdfReader  # type: ignore
        reader = PdfReader(io.BytesIO(data))
        pages = []
        for i, p in enumerate(reader.pages, 1):
            text = (p.extract_text() or "").strip()
            if text:
                pages.append(f"[page {i}]\n\n{text}")
        title = ""
        try:
            title = (reader.metadata.title or "") if reader.metadata else ""
        except Exception:
            pass
        if pages:
            return "\n\n".join(pages), str(title).strip()
    except ImportError:
        pass
    except Exception:
        pass
    try:
        from pdfminer.high_level import extract_text  # type: ignore
        text = extract_text(io.BytesIO(data)).strip()
        if text:
            return text.replace("\f", "\n\n---\n\n"), ""
    except ImportError:
        pass
    except Exception:
        pass
    if shutil.which("pdftotext"):
        try:
            out = subprocess.run(["pdftotext", "-layout", "-", "-"], input=data, capture_output=True, timeout=60)
            text = out.stdout.decode("utf-8", "replace").strip()
            if text:
                return text.replace("\f", "\n\n---\n\n"), ""
        except (OSError, subprocess.SubprocessError):
            pass
    return "", ""


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _strip_tags(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


def xml_to_markdown(text: str, base_url: str = "") -> tuple:
    """RSS/Atom feeds and sitemaps become link lists; other XML is returned as-is."""
    from .feeds import feed_markdown
    md, title = feed_markdown(text, base_url)
    if md:
        return md, title
    try:
        root = ET.fromstring(text.encode("utf-8"))
    except ET.ParseError:
        return text, ""
    kind = _local(root.tag)
    if kind in ("rss", "feed", "rdf"):
        title, items = "", []
        for el in root.iter():
            name = _local(el.tag)
            if name == "title" and not title:
                title = (el.text or "").strip()
            if name in ("item", "entry"):
                f = {}
                for ch in el:
                    n = _local(ch.tag)
                    if n == "link":
                        f.setdefault("link", ch.get("href") or (ch.text or "").strip())
                    elif n in ("title", "pubdate", "published", "updated", "description", "summary", "date"):
                        f.setdefault(n, (ch.text or "").strip())
                when = f.get("pubdate") or f.get("published") or f.get("updated") or f.get("date") or ""
                desc = _strip_tags(f.get("description") or f.get("summary") or "")[:300]
                items.append(f"- [{f.get('title') or f.get('link', '')}]({f.get('link', '')})"
                             + (f" - {when}" if when else "") + (f"\n  {desc}" if desc else ""))
        return f"# {title or 'Feed'}\n\n" + "\n".join(items), title
    if kind in ("urlset", "sitemapindex"):
        locs = [(el.text or "").strip() for el in root.iter() if _local(el.tag) == "loc"]
        return f"# Sitemap ({len(locs)} URLs)\n\n" + "\n".join(f"- {u}" for u in locs), "Sitemap"
    return text, ""


def _convert(r: Response, mode: str, links: str, images: bool) -> dict:
    ct = r.content_type
    path = urlsplit(r.final_url or r.url).path.lower()
    if r.body[:5] == b"%PDF-" or ct == "application/pdf":
        md, title = pdf_to_markdown(r.body)
        if not md:
            return {"error": "PDF has no extractable text (scanned image, or install pypdf)"}
        return {"markdown": md, "title": title or path.rsplit("/", 1)[-1]}
    if "json" in ct or path.endswith(".json"):
        if b"jsonfeed.org" in r.body[:2000]:
            from .feeds import feed_markdown
            md, title = feed_markdown(r.text, r.final_url or r.url)
            if md:
                return {"markdown": md, "title": title}
        try:
            pretty = json.dumps(r.json(), indent=1, ensure_ascii=False)
        except ValueError:
            pretty = r.text
        return {"markdown": f"```json\n{pretty}\n```", "title": path.rsplit("/", 1)[-1] or "JSON"}
    text = r.text
    head = text[:600].lstrip().lower()
    if "html" in ct or head.startswith(("<!doctype html", "<html")) or ("<body" in head or "<head" in head):
        return extract_html(text, r.final_url or r.url, mode, links, images)
    if "xml" in ct or head.startswith("<?xml") or path.endswith((".xml", ".rss", ".atom")):
        md, title = xml_to_markdown(text, r.final_url or r.url)
        return {"markdown": md, "title": title}
    if ct.startswith("text/") or not ct or path.endswith((".md", ".txt", ".csv", ".rst")):
        if "\x00" in text[:2000]:
            return {"error": f"binary content ({ct or 'unknown type'}) is not readable as text"}
        return {"markdown": text.strip(), "title": path.rsplit("/", 1)[-1]}
    return {"error": f"unsupported content type: {ct}"}


def _wayback(f: Fetcher, url: str):
    """Closest Internet Archive snapshot of a URL, as (Response, timestamp) or (None, '')."""
    info = f.get_json("https://archive.org/wayback/available?url=" + quote(url, safe=""), max_age=3600, timeout=8,
                      retries=0)
    snap = ((info or {}).get("archived_snapshots") or {}).get("closest") or {}
    ts = snap.get("timestamp")
    if not ts or not snap.get("available"):
        return None, ""
    r = f.fetch(f"https://web.archive.org/web/{ts}id_/{url}", robots=False, max_age=86400, timeout=12, retries=0)
    return (r, ts) if r.ok else (None, "")


def browser_available() -> bool:
    from .browser import available
    return available()


def _render_js(f: Fetcher, url: str) -> tuple:
    """(HTML of the page after its scripts ran, '') from a private headless browser (see browser.py), or
    (None, why not). Only `render_concurrency` browsers run at once."""
    from .browser import render
    return render(f, url)


def _rendered(f: Fetcher, url: str, max_age: int | None) -> tuple:
    """(html or None, rendered_at, opened_browser, why_not) for a page as a browser shows it. A render
    from the last 6 hours is reused unless max_age is 0, so asking again is instant."""
    key = "rendered:" + url
    if max_age != 0:
        saved = f.cache.get(key)
        if saved is not None and time.time() - saved.fetched_at <= _RENDER_TTL:
            trace.event("render", url=url, cached=True, chars=len(saved.body))
            return saved.text, saved.fetched_at, False, ""
    if trace.remaining(99) <= 10:
        return None, 0.0, False, "skipped: too little of this call's time was left to open the browser"
    t0 = time.monotonic()
    html, why = _render_js(f, url)
    if not html:                              # failures are logged by the browser with the reason
        return None, 0.0, not why.startswith("skipped"), why
    now = time.time()
    trace.event("render", url=url, ms=int((time.monotonic() - t0) * 1000), chars=len(html))
    f.cache.put(key, Response(url=key, final_url=url, status=200, headers={"content-type": "text/html; charset=utf-8"},
                              body=html.encode("utf-8"), fetched_at=now))
    return html, now, True, ""


# ------------------------------------------------------------------ public

def read(f: Fetcher, url: str, **kw) -> Page:
    """Fetch a URL and return it as a Page with token-budgeted Markdown in .content.

    query      keep only the passages relevant to this question (big token saver)
    max_tokens budget for .content; offset continues a truncated page
    mode       'main' strips navigation/boilerplate, 'full' keeps the whole page
    Also: links, images, max_age, render, fallback, timeout, delay, retries, max_wait.
    """
    t0 = time.monotonic()
    try:
        page = _read(f, url, **kw)
    except Exception as e:                    # a page must never take the whole call down with it
        page = Page(url=url, error=f"could not process the page ({type(e).__name__}: {e})"[:300])
    if trace.current() is not None:
        trace.event("page", url=url, ms=int((time.monotonic() - t0) * 1000), chars=len(page.markdown),
                    via=page.via, status=page.status, error=page.error)
    return page


def _read(f: Fetcher, url: str, *, query: str = "", max_tokens: int = 6000, offset: int = 0,
          mode: str = "main", links: str = "inline", images: bool = False, max_age: int | None = None,
          render: str | None = None, fallback: bool | None = None, timeout: float | None = None,
          delay: float | None = None, retries: int | None = None, max_wait: float | None = None) -> Page:
    render = render or f.cfg.render
    fallback = f.cfg.wayback_fallback if fallback is None else fallback
    r = f.fetch(url, max_age=max_age, timeout=timeout, delay=delay, retries=retries, max_wait=max_wait)
    page = Page(url=url, final_url=r.final_url or r.url, status=r.status, via=r.via,
                content_type=r.content_type, fetched_at=r.fetched_at)
    data = None
    rendered_once, wanted, browser_why = False, False, ""
    if r.ok and trace.expired():              # no time left to parse it: say so instead of running over
        page.error = _OUT_OF_TIME
        return page
    if r.ok:
        data = _convert(r, mode, links, images)
        thin = len(data.get("markdown", "")) < 400
        is_html = "links" in data
        wanted = render == "always" or (render == "auto" and thin and bool(_JS_HINT.search(r.text)))
        html = None
        if is_html and wanted:                    # rendered in the last 6 hours: that copy, no browser, no wait
            html, page.rendered_at, rendered_once, browser_why = _rendered(f, r.final_url or url, max_age)
        if html:                                  # freshly rendered or remembered
            rendered = extract_html(html, r.final_url or url, mode, links, images)
            if len(rendered.get("markdown", "")) > len(data.get("markdown", "")):
                data, page.via = rendered, "rendered"
    retry = "robots.txt" not in r.error and "private-network" not in r.error
    walled = "browser check" in r.error           # also a bot wall served as "200 OK"
    # Refused a plain request (some sites turn away anything that is not a browser): when asked to
    # render, see whether a browser is let in, before falling back to an archived copy.
    if not r.ok and render == "always" and (r.status in _BROWSER_MAY_HELP or walled) and retry:
        where = r.final_url or r.url
        html, page.rendered_at, rendered_once, browser_why = _rendered(f, where, max_age)
        got = extract_html(html, where, mode, links, images) if html else {}
        if got.get("markdown", "").strip() and not got.get("empty"):
            data, page.via, page.status, page.content_type = got, "rendered", 200, "text/html"
    gone = r.status in _BLOCKED or walled or (r.status == 0 and bool(_UNANSWERED.search(r.error)))
    if data is None and fallback and gone and retry and trace.remaining(99) > 6:
        wr, ts = _wayback(f, url)
        if wr is not None:
            data = _convert(wr, mode, links, images)
            if data.get("markdown"):
                page.via, page.snapshot, page.status, page.content_type = "wayback", ts, 200, wr.content_type
                r = wr
            else:
                data = None
    if data is None:
        page.error = (r.error or f"HTTP {r.status}") + (
            f"; a browser could not open it either ({browser_why or 'the log says why'})" if rendered_once else
            f"; the browser was not tried ({browser_why.removeprefix('skipped: ')})" if browser_why else "")
        return page
    if data.get("error"):
        page.error = data["error"]
        return page
    _fill(page, data)
    if not page.markdown.strip() or data.get("empty"):
        page.markdown = ""
        js = _JS_HINT.search(r.text)
        if page.via == "rendered" or (rendered_once and not browser_why):
            why = " (the browser loaded it, but no article text appeared: the site may need longer, or hide its text from automated readers)"
        elif browser_why:
            why = (f" (it is built by JavaScript, and the browser "
                   f"{'could not load it: ' + browser_why if rendered_once else 'was not opened: ' + browser_why.removeprefix('skipped: ')})")
        elif js and browser_available() and render != "never" and not wanted:
            why = (" (it is built by JavaScript: ask again with render: true to load it in a browser; that takes "
                   "10-45s the first time, then the page is remembered for 6 hours)")
        elif js and browser_available() and render != "never":
            why = " (it is built by JavaScript and the browser could not render it: the log says why)"
        elif js:
            why = " (it is built by JavaScript: install Playwright to render it)"
        else:
            why = ""
        page.error = "page has no readable text" + why
        return page
    return _slice(page, query, max_tokens, offset)


def _fill(page: Page, data: dict):
    for k in ("title", "description", "author", "published", "modified", "site", "lang", "links"):
        if data.get(k):
            setattr(page, k, data[k])
    page.markdown = data.get("markdown", "")


def _slice(page: Page, query: str, max_tokens: int, offset: int) -> Page:
    """What to show: the passages relevant to `query`, else `max_tokens` of the page from `offset`."""
    if query and not offset:
        page.content, page.matched = focus(page.markdown, query, max_tokens)
    else:
        page.content, page.next_offset = truncate(page.markdown, max_tokens, offset)
    return page


def _browser_refusal(f: Fetcher, url: str) -> str:
    """Why the browser must not open this URL ('' when it may)."""
    from .browser import NOT_INSTALLED, SWITCHED_OFF
    if f.check_url(url):
        return f.check_url(url)
    if f.cfg.render == "never":
        return SWITCHED_OFF
    if not browser_available():
        return NOT_INSTALLED
    if f.cfg.respect_robots and not f.allowed(url):
        return "disallowed by the site's robots.txt"
    return ""


def rendered_html(f: Fetcher, url: str, max_age: int | None = None) -> tuple:
    """(html, url, error): a page as a browser shows it, for `extract` on pages built by JavaScript."""
    try:
        url = normalize_url(url)
    except ValueError as e:
        return "", url, f"bad URL: {e}"
    err = _browser_refusal(f, url)
    if err:
        return "", url, err
    html, _, _, why = _rendered(f, url, max_age)
    return (html, url, "") if html else ("", url, f"the browser could not open it ({why or 'the log says why'})")


def browse(f: Fetcher, url: str, actions: list | None = None, **kw) -> Page:
    """Open a URL in a private browser, act on it (see browser.parse_actions), and read the result.

    Keywords: query, max_tokens, offset, mode, links, max_age. Never raises for a bad page."""
    t0 = time.monotonic()
    try:
        page = _browse(f, url, actions or [], **kw)
    except Exception as e:                    # a page must never take the whole call down with it
        page = Page(url=url, error=f"could not process the page ({type(e).__name__}: {e})"[:300])
    if trace.current() is not None:
        trace.event("page", url=url, ms=int((time.monotonic() - t0) * 1000), chars=len(page.markdown),
                    via=page.via, status=page.status, error=page.error)
    return page


def _browse(f: Fetcher, url: str, actions: list, *, query: str = "", max_tokens: int = 6000, offset: int = 0,
            mode: str = "main", links: str = "inline", max_age: int | None = None) -> Page:
    from . import browser
    try:
        url = normalize_url(url)
    except ValueError as e:
        return Page(url=url, error=f"bad URL: {e}")
    err = _browser_refusal(f, url)
    if err:
        return Page(url=url, error=err)
    key = "browsed:" + url + ("|" + json.dumps(actions, sort_keys=True, ensure_ascii=False) if actions else "")
    saved = f.cache.get(key) if max_age != 0 else None
    if saved is not None and time.time() - saved.fetched_at <= _RENDER_TTL:
        meta = json.loads(saved.headers.get("x-visit") or "{}")
        v = browser.Visit(url=meta.get("url") or url, html=saved.text, status=meta.get("status") or 200,
                          consent=meta.get("consent", ""), steps=meta.get("steps", []),
                          controls=[tuple(c) for c in meta.get("controls", [])])
        fetched_at = saved.fetched_at
        trace.event("render", url=url, cached=True, chars=len(saved.body))
    else:
        if trace.remaining(99) <= 10:
            return Page(url=url, error=_OUT_OF_TIME)
        v, fetched_at = browser.visit(f, url, actions, styles=True, controls=True), time.time()
        if v.html and not v.error and v.complete:
            meta = {"url": v.url, "status": v.status, "consent": v.consent, "steps": v.steps, "controls": v.controls}
            f.cache.put(key, Response(url=key, final_url=v.url, status=200, fetched_at=fetched_at,
                                      body=v.html.encode("utf-8"), headers={"content-type": "text/html; charset=utf-8",
                                                                            "x-visit": json.dumps(meta)}))
    if v.not_html and not actions:            # a PDF, feed or JSON: the ordinary reader handles those
        return _read(f, url, query=query, max_tokens=max_tokens, offset=offset, mode=mode, links=links,
                     max_age=max_age)
    page = Page(url=url, final_url=v.url, status=v.status, via="browser", content_type="text/html",
                fetched_at=fetched_at, rendered_at=fetched_at)
    page.steps = ([f'cookie banner: pressed "{v.consent}"'] if v.consent else []) + list(v.steps)
    page.controls = list(v.controls)
    if v.error or not v.html:
        page.error = v.error or "the browser returned no page"
        return page
    data = extract_html(v.html, v.url or url, mode, links, False)
    _fill(page, data)
    if not page.markdown.strip() or data.get("empty"):
        page.markdown = ""
        page.error = (f"HTTP {v.status}" if v.status >= 400 else
                      "page has no readable text (the browser loaded it, but no article text appeared)")
    elif v.status >= 400 and len(page.markdown) < 1500:
        page.error = f"HTTP {v.status}"
    if page.error:
        page.markdown = ""
        return page
    return _slice(page, query, max_tokens, offset)


def read_many(f: Fetcher, urls: list, workers: int = 8, wait_for: float | None = None, **kw) -> list:
    """Read several URLs in parallel; results come back in input order.

    wait_for  seconds to wait at most. A page still loading then comes back as a failed Page saying so,
              instead of holding up the rest. Inside a tool call the default is the call's time left."""
    urls = list(dict.fromkeys(urls))
    if not urls:
        return []
    if wait_for is None:
        left = trace.remaining()
        wait_for = None if left is None else max(left - 1.0, 0.5)
    pool = ThreadPoolExecutor(max_workers=min(workers, len(urls)))
    try:
        futures = [pool.submit(trace.bind(read), f, u, **kw) for u in urls]
        done, _ = wait(futures, timeout=wait_for)
        pages = []
        for u, fut in zip(urls, futures):
            if fut in done:
                pages.append(fut.result())
            else:
                trace.event("timeout", url=u, error=_OUT_OF_TIME)
                pages.append(Page(url=u, error=_OUT_OF_TIME))
        return pages
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
