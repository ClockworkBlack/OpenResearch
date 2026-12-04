"""How to use OpenResearch well: a playbook the calling model can read on demand (the `guide` tool).

Kept out of the tool descriptions so it costs nothing until it is asked for. The `engines` topic
is built from the server's own settings, so it lists the engines that are actually in use.
"""
from __future__ import annotations

TOPICS = ("overview", "queries", "engines", "recipes", "troubleshooting")

OVERVIEW = """\
# OpenResearch guide

Pick the tool by the job:
- A question that needs several sources: `research` with 2-5 queries of your own, each from a
  different angle. One call searches, reads the best pages and returns only relevant passages.
- One fact, or one page you already know: `search`, then `fetch` the best result with `query` set.
- A page somewhere on a known site: `map` with `search`, then `fetch`.
- A whole section of a site (docs, a blog): `crawl` with `query` and `include` globs.
- Tables, product lists, metadata as JSON: `extract`.
- What a blog, news site, project or changelog published lately: `feeds` with the sites or feed URLs.
- A page that needs a click, its own search box, a dropdown or scrolling: `browse` with `actions`.
- Whether a shop has a product in stock, how many, at which store, and pickup: `availability` with the
  product page, `location` (ZIP or city) and `store`.
- A call was slow, empty or odd: `log` with the call id printed at the end of the result.

Five rules that matter most:
1. Write queries as distinctive keywords (names, versions, error text), not as a polite sentence.
2. Several narrow queries beat one broad one; give `research` different angles, not rephrasings.
3. Pass `query` to `fetch` on long pages, so only the relevant passages come back.
4. Use `time` for anything recent, `vertical` for news, papers, code or discussions.
5. Check dates and cite sources by their [number]; say when a source is undated or an archived copy.

More: `guide` with topic queries, engines, recipes or troubleshooting.
"""

QUERIES = """\
# Writing queries

- Keywords, not sentences: `ultracode Claude Code effort` beats "can you tell me what ultracode is".
  `research` adds a keyword version of the question by itself, so spend your queries on other angles.
- Be specific: product and version names, people, places, years, model numbers, exact error text.
- One idea per query. For a comparison, search each side and then the comparison:
  `Tavily pricing`, `Brave Search API pricing`, `Tavily vs Brave search API`.
- Angles that find different pages: the official source (`site:docs.example.com topic`), a definition
  or explainer, recent news (`time: month`), criticism or problems (`topic issues`, `topic limitations`),
  numbers (`topic statistics 2026`), and discussion (vertical `discussions`).
- "Exact phrase" in quotes: engines that support it match it, and `research` ranks passages that
  contain it higher.
- `site:example.com` (or `include_domains`) keeps to one site; `-word` drops results with a word
  (DuckDuckGo, SearXNG); `exclude_domains` drops sites that block reading or are low quality.
- Recent events: `time` day/week/month/year. Without it, older well-linked pages tend to win.
- Other languages: write the query in the language the sources are written in.
- Thin results: drop a word, use the common name instead of a nickname, or try the vertical that
  fits (papers, code, news) before rewriting everything.
"""

_ENGINES = {
    "tavily": "general web search built for AI tools; understands plain questions as well as keywords; "
              "honours site: and time. Each query uses one credit, so prefer a few good queries over many.",
    "brave": "independent general web index; keywords; honours time.",
    "searxng": "your own meta-search server; combines several engines.",
    "ddg": "DuckDuckGo, largely Bing's index; keywords, \"phrases\", site:, -word. Slow or throttled from "
           "some hosts.",
    "wikipedia": "encyclopedia articles; matches names of things (people, places, concepts). Poor for news, "
                 "prices or how-to.",
    "bingnews": "news articles with publication dates, mostly the last few weeks. Good for events and "
                "announcements; not for background.",
    "hackernews": "tech community links and discussion (product launches, reception, opinions). Shows points "
                  "and comment counts.",
    "arxiv": "research preprints. Every word must appear, so use 2-4 technical terms "
             "(`retrieval augmented generation evaluation`), not a sentence.",
    "openalex": "scholarly works with citation counts; titles, topics, authors.",
    "crossref": "published papers by title, author or DOI; best for finding the exact paper.",
    "github": "repositories. Supports GitHub qualifiers: `language:python`, `stars:>500`, `topic:mcp`, "
              "`in:readme`, `pushed:>2026-01-01`.",
    "stackexchange": "Stack Overflow questions; paste the key part of an error message, or name the library "
                     "and the task.",
    "mojeek": "independent index; opt-in, often refuses automated clients.",
}


def engines_topic(f) -> str:
    from .search import BACKUP, engines_for
    lines = ["# Search engines", ""]
    for vertical in ("web", "news", "papers", "code", "discussions"):
        names = engines_for(f, vertical)
        backup = [] if f.cfg.engines else [e for e in BACKUP.get(vertical, []) if e not in names]
        lines.append(f"- vertical `{vertical}` asks: {', '.join(names) or 'none'}"
                     + (f"; fallbacks when those fail or find little: {', '.join(backup)}" if backup else ""))
    keyed = [k for k, v in (("tavily", f.cfg.tavily_api_key), ("brave", f.cfg.brave_api_key),
                            ("searxng", f.cfg.searxng_url)) if v]
    lines += ["", "Keyed engines configured on this server: " + (", ".join(keyed) or "none"), "",
              "What each engine is good at (name them in `engines` on `search` to use only those):"]
    for name, text in _ENGINES.items():
        lines.append(f"- `{name}`: {text}")
    lines += ["", "The default mix is usually right. Name engines when one fits the job exactly: `crossref` "
              "for a paper title, `github` for a repository, `stackexchange` for an error, `bingnews` for "
              "this week's news.", ""]
    return "\n".join(lines)


RECIPES = """\
# Recipes

**What's new with X / latest version**
`research` with `time: month`, queries like `X release notes`, `X changelog 2026`, `X new features`;
then `fetch` the official changelog with `query`. For an event, vertical `news`.

**How does X work / explain X**
`research` with queries for the official docs (`site:` the vendor), an explainer, and `X limitations`.
Prefer passages from [official] and vendor sources; use blogs for examples.

**Compare A and B**
`research` with `A pricing`, `B pricing`, `A vs B`, and `A B benchmark`. Make a table only from numbers
you saw in the passages, with each number's source.

**Check a claim**
`research` with the claim's key terms plus `include_domains` for primary sources (government,
standards bodies, the company). Report what each source says and its date; flag disagreements.

**Find a specific page on a site**
`map` with `url` = the site and `search` = what you want; then `fetch` the best URL with `query`.

**Read documentation in depth**
`crawl` from the docs index with `query` and `include: ["/docs/*"]`, `max_pages` 10-20.

**Academic question**
vertical `papers` with technical terms; `fetch` the arXiv or publisher PDF with `query` for the method or
result you need; quote numbers with the paper and year.

**Code problem or error**
vertical `code` (GitHub, Stack Overflow); quote the stable part of the error message; `fetch` the
accepted answer or the repository README with `query`.

**Opinions and reception**
vertical `discussions` (Hacker News) plus `research` with `X review`, `X problems`.

**Follow sources over time**
`feeds` with the sites (their feeds are found for you) or feed URLs, `days` for the window and `query` to
keep one topic; `per_feed` stops one busy feed crowding out the rest; `read: 3` reads the newest articles.
Useful feed URLs: GitHub releases `https://github.com/<owner>/<repo>/releases.atom`, commits
`.../commits/<branch>.atom`; arXiv category `https://rss.arxiv.org/rss/cs.IR`; most news sites, blogs and
government newsrooms (give the site and its feed is found). Reddit and YouTube feeds are closed to
automated readers by their robots.txt, so they cannot be read.

**Data in tables**
`extract` with `want: ["tables"]`, or `selectors` for repeated items; it returns JSON without guessing.
For a table built by JavaScript, add `render: true`.

**Is it in stock at a store / can it be picked up**
1. Find the product page (`search` with the product name and `site:` the shop, or `map` the shop).
2. `availability` with that `url` and `location` (a ZIP/postal code or city). It opens the shop's store
   finder, gives it the area and reads the stock lookup the page makes. The reply lists the stores the
   finder offered.
3. Call again with `store` set to one of them (part of its name or address is enough) to choose it; the
   reply then has a line per store and channel: status, quantity, pickup, each with the site's own
   field names and values, and the sentences the page showed ("7 in stock at Newnan").
Report the quantity only when a line states one; "in stock" without a number means the site did not
give a count. The "Listing" section is the page's general, usually online, availability: do not present
it as a store's stock. For a size or colour, pass `actions` such as `[{"click": "Large"}]`; they run
before the store is chosen. If a step failed, the reply says which and lists the page's controls: pass
the exact clicks as `actions`. Each lookup is remembered for 10 minutes (`fresh: true` looks again).
Shops that block automated readers (the reply says "browser check", or times out) cannot be read:
say so, and give the store's phone number or the product page instead of guessing.

**Use a site's own search, filters or "Load more"**
`browse` with `actions`, in order: `{"type": "terms"}` fills the page's search box and presses Enter
(`into` names another field), `{"click": "Load more"}` or `{"click": "Next"}` by the visible text,
`{"select": "2025", "into": "Year"}` for a dropdown, `{"scroll": 5}` for pages that load as you scroll,
`{"wait": "Results"}` for slow content. The reply lists each step's outcome and the page's buttons,
fields and dropdowns, so the next call can pick up from there; each call starts from a fresh, empty
browser. Type search terms only: personal-detail and sign-in fields are refused (a ZIP code may go into a store
or delivery-area finder, not into an address form), and forms that post
data are stopped, except on the same site the postbacks that ASP.NET and JSF sites (many government and
court portals) use for "Next", tabs and dropdowns, and search forms that post the terms you typed (as
georgia.gov's do). Many sites' robots.txt disallow their search pages; the step then says so.
"""

TROUBLESHOOTING = """\
# When results disappoint

Every result ends with `[call <id>: <seconds>, <n> problem(s)]`. `log` with that id shows which engine
failed, which pages could not be read and why, and suggestions. `log` with `stats` covers many calls.

- **Nothing relevant**: the engines answered a different question. Use fewer, more distinctive words; add
  the product or field name; try another vertical; or name a fitting engine.
- **Pages failed with "bot check" or "forbidden"**: the site refuses automated readers. Do not retry it;
  add it to `exclude_domains` and use other sources. The search snippet in "Gaps and leads" often holds
  the fact anyway.
- **"time limit" in the gaps**: the call ran out of time. Ask again with `depth: quick`, fewer queries,
  or `fetch` the two or three pages you need.
- **Truncated page**: `fetch` again with the `offset` given, or better, with a `query`.
- **Old information**: add `time`, put the year in the query, and check each source's date.
- **An engine keeps failing**: the call note and `log` say which; the others still run. A keyed engine
  (Tavily, Brave) on the server makes search dependable.
- **Empty page, "loading", or "built by JavaScript"**: `fetch` the same URL with `render: true`. It opens
  a private browser, which takes 10-45s the first time; the page is then remembered for 6 hours, so asking
  again is instant. Nothing is rendered unless you ask, so other pages are never slowed down. Or look for
  the same content elsewhere.
- **"HTTP 403" on a page you need**: some sites refuse anything that is not a browser. `fetch` with
  `render: true` tries the private browser once, before the archived copy; if that fails too, move on.
- **The content is behind a button, tab, "Load more" or the site's own search**: `browse` with `actions`.
  When a step fails, the reply says why and lists the controls the page does have.
- **A shop page says "select a store" or shows no stock**: stock per store is loaded only once a store
  is chosen. Use `availability` with `location` and `store`, not `fetch`.
- **`availability` found no per-store data**: read the Steps line. If the store was not chosen, name a
  `store` from the list in the reply, or pass the clicks as `actions`. If the steps worked, the shop may
  not publish store stock for that product.
- **Meeting, agenda and records portals** (BoardDocs, Simbli, Legistar, Granicus, CivicClerk and
  similar) build their lists with JavaScript: `fetch` with `render: true`, or `browse` to choose a year
  or a board, or to go to the next page.
- **Slow sites**: small government and city sites often take 20-50s a page. `fetch` two or three of
  their pages per call, each with `query`, rather than ten at once; the call's time limit cuts off the
  rest.
- **Old, moved or vanished pages**: `fetch` the page itself. When it is blocked, gone or does not
  answer, the Internet Archive's copy is tried for you and labelled with its date. Read
  `web.archive.org` yourself only for an older version of a page, and stop when it refuses connections.
- **Sites closed to automated readers**: reddit.com, facebook.com, instagram.com, x.com and linkedin.com
  disallow readers like this one in robots.txt, so neither their pages nor their feeds can be read.
  Use the search snippet, or the same news from other sources. YouTube limits readers (HTTP 429) and
  its pages hold little text; look for coverage of the video instead.
"""


def guide(f, topic: str = "") -> str:
    topic = (topic or "overview").strip().lower()
    if topic == "all":
        return "\n\n".join(guide(f, t) for t in TOPICS)
    if topic == "engines":
        return engines_topic(f)
    text = {"overview": OVERVIEW, "queries": QUERIES, "recipes": RECIPES,
            "troubleshooting": TROUBLESHOOTING}.get(topic)
    if text is None:
        raise ValueError(f"unknown guide topic: {topic} (choose from {', '.join(TOPICS)} or all)")
    return text
