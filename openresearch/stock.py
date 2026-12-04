"""Product availability: whether a page says an item is in stock, how many, at which store, and
whether it can be picked up there.

Three places hold that, and each is read without guessing:

- the page's structured data (schema.org JSON-LD offers, microdata, Open Graph product tags): the
  listing's general, usually online, availability and price;
- the site's own data: the JSON its scripts load while the page is open (the inventory or
  fulfilment lookup that fills in "3 in stock at ...") and the app state embedded in the page.
  This is where per-store quantities and pickup answers are, and it is only seen in the browser;
- the text the page shows a person ("In stock", "Pick up today at Newnan").

Every value is reported with where it came from and the site's own field name and value next to
the reading of it, so nothing is inferred that the site did not say. `availability` is the tool:
it opens the page in the private browser when a store or area has to be chosen first.
"""
from __future__ import annotations

import json
import re
import time
from urllib.parse import urlsplit

from . import trace
from .dom import Node, parse, select
from .extract import jsonld
from .fetch import Fetcher, Response, normalize_url

_TTL = 600                       # stock changes quickly: a lookup is remembered for ten minutes only
_MAX_BLOB = 3_000_000

# ------------------------------------------------------------------ reading a status

_STATUSES = (
    ("discontinued", re.compile(r"discontinu|no longer (?:available|sold)|retired")),
    ("pre-order", re.compile(r"pre ?order|pre ?sale|coming soon")),
    ("backorder", re.compile(r"back ?order")),
    ("not sold in stores", re.compile(r"not sold (?:in|at) (?:this )?stores?|not carried")),
    ("out of stock", re.compile(r"out of stock|sold ?out|no stock|\boos\b|not in stock|temporarily out|"
                                r"none (?:left|available)")),
    ("unavailable", re.compile(r"un ?available|not (?:currently )?available|not eligible|ineligible")),
    ("limited stock", re.compile(r"limited|low ?stock|few left|only \d+ left|almost gone")),
    ("in store only", re.compile(r"in ?store ?only|store ?only")),
    ("online only", re.compile(r"online ?only|web ?only")),
    ("made to order", re.compile(r"made to order|special order")),
    ("in stock", re.compile(r"in ?stock|available|high ?stock|plenty|ready")),
)


def _words(s: str) -> str:
    """'OutOfStock', 'IN_STOCK' and 'https://schema.org/InStock' as plain lower-case words."""
    s = re.split(r"[/#]", str(s))[-1] if str(s).startswith(("http://", "https://")) else str(s)
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", s)
    return re.sub(r"[\W_]+", " ", s).strip().lower()


def status_of(value) -> str:
    """What a site's availability value means ('' when it is not a recognisable status)."""
    w = _words(value)
    if not w or len(w) > 80:
        return ""
    for name, rx in _STATUSES:
        if rx.search(w):
            return name
    return ""


# ------------------------------------------------------------------ structured data in the page

def _as_list(v) -> list:
    return v if isinstance(v, list) else [] if v is None else [v]


def _types(d: dict) -> set:
    return {str(t).rsplit("/", 1)[-1].lower() for t in _as_list(d.get("@type"))}


def _name(v) -> str:
    if isinstance(v, dict):
        return str(v.get("name") or v.get("branchCode") or v.get("@id") or "")
    return "" if v is None else str(v)


def _place(v) -> str:
    """A schema.org Place as 'name, street, city, region postcode'."""
    if not isinstance(v, dict):
        return _name(v)
    a = v.get("address")
    if isinstance(a, dict):
        a = ", ".join(str(a[k]) for k in ("streetAddress", "addressLocality", "addressRegion", "postalCode") if a.get(k))
    bits = [str(v.get("name") or ""), str(a or ""), f"branch {v['branchCode']}" if v.get("branchCode") else ""]
    return ", ".join(b for b in bits if b)


def _offer(o: dict, product: dict) -> dict:
    row = {"item": str(product.get("name") or ""), "sku": str(o.get("sku") or product.get("sku") or "")}
    spec = o.get("priceSpecification") if isinstance(o.get("priceSpecification"), dict) else {}
    price = o.get("price", o.get("lowPrice", spec.get("price")))
    if price not in (None, ""):
        row["price"] = f"{price} {o.get('priceCurrency') or spec.get('priceCurrency') or ''}".strip()
        if o.get("highPrice") not in (None, "", price):
            row["price"] += f" to {o['highPrice']}"
    raw = o.get("availability")
    if raw:
        row["availability"] = str(raw)
        row["status"] = status_of(raw)
    level = o.get("inventoryLevel")
    if isinstance(level, dict):
        level = level.get("value")
    if level not in (None, ""):
        row["quantity"] = level
    where = "; ".join(p for p in (_place(x) for x in _as_list(o.get("availableAtOrFrom"))) if p)
    if where:
        row["store"] = where
    how = ", ".join(_words(x) for x in _as_list(o.get("availableDeliveryMethod")) if x)
    if how:
        row["delivery_method"] = how
    for key, name in (("seller", "seller"), ("offeredBy", "seller"), ("availabilityStarts", "from"),
                      ("priceValidUntil", "price_valid_until"), ("itemCondition", "condition")):
        if o.get(key) and name not in row:
            row[name] = _words(o[key]) if key == "itemCondition" else _name(o[key])
    return {k: v for k, v in row.items() if v not in ("", None)}


def from_jsonld(items: list) -> tuple:
    """(product, offers) from a page's JSON-LD: the product's name and identifiers, and one row per
    offer with its price, availability, stock level and the place it is available at."""
    product, offers, seen = {}, [], set()

    def walk(d, depth=0):
        if isinstance(d, list):
            for x in d[:200]:
                walk(x, depth)
            return
        if not isinstance(d, dict) or depth > 6 or id(d) in seen:
            return
        seen.add(id(d))
        kinds = _types(d)
        if kinds & {"product", "productgroup", "individualproduct", "productmodel", "vehicle", "book"}:
            if not product:
                for k in ("name", "sku", "mpn", "gtin", "gtin8", "gtin12", "gtin13", "gtin14", "productID", "model"):
                    if isinstance(d.get(k), (str, int)) and d.get(k) not in ("", None):
                        product[k] = str(d[k])
                if d.get("brand"):
                    product["brand"] = _name(d["brand"])
            for o in _as_list(d.get("offers")):
                if not isinstance(o, dict):
                    continue
                inner = [x for x in _as_list(o.get("offers")) if isinstance(x, dict)]   # an AggregateOffer
                if not inner or o.get("availability") or o.get("lowPrice") is not None:
                    offers.append(_offer(o, d))
                offers.extend(_offer(x, d) for x in inner[:60])
            walk(d.get("hasVariant"), depth + 1)
            walk(d.get("isVariantOf"), depth + 1)
            return
        for k in ("@graph", "mainEntity", "mainEntityOfPage", "itemListElement", "item"):
            if k in d:
                walk(d[k], depth + 1)

    walk(items)
    return product, [o for o in offers if len(o) > 1][:80]


def from_markup(root: Node) -> list:
    """Offers written as microdata (itemprop) or Open Graph product tags, for pages without JSON-LD."""
    def first(css):
        for n in select(root, css)[:1]:
            return (n.get("content") or n.get("href") or n.get("value") or n.text()).strip()
        return ""

    rows = []
    micro = first("[itemprop=availability]")
    if micro:
        price = first("[itemprop=price]")
        rows.append({"availability": micro, "status": status_of(micro), "source": "microdata",
                     **({"price": f"{price} {first('[itemprop=priceCurrency]')}".strip()} if price else {})})
    for prop in ("product:availability", "og:availability"):
        og = first(f'meta[property="{prop}"], meta[name="{prop}"]')
        if og:
            price = first('meta[property="product:price:amount"], meta[property="og:price:amount"]')
            cur = first('meta[property="product:price:currency"], meta[property="og:price:currency"]')
            rows.append({"availability": og, "status": status_of(og), "source": "page metadata",
                         **({"price": f"{price} {cur}".strip()} if price else {})})
            break
    return rows


_ASSIGNED = re.compile(r"(?:window\.|self\.|var |let |const |^|[;\s])(__[A-Za-z0-9_]+__|[A-Za-z_$][\w$.]*"
                       r"(?:[Ss]tate|STATE|[Dd]ata|DATA|[Pp]roduct|[Ii]nventory|[Cc]onfig))\s*=\s*(?=[{\[])")


def embedded(root: Node) -> list:
    """(name, data) for the JSON a page carries for its own scripts: application/json blocks
    (Next.js, Shopify product data and the like) and `window.__STATE__ = {...}` assignments."""
    out, decoder = [], json.JSONDecoder()
    for i, s in enumerate(root.find_all("script")):
        raw = "".join(c.data for c in s.children if c.tag == "#text").strip()
        if not raw or len(raw) > _MAX_BLOB:
            continue
        kind = s.get("type").lower()
        if "ld+json" in kind:
            continue
        if "json" in kind:
            try:
                out.append((s.get("id") or f"embedded data {i}", json.loads(raw)))
            except ValueError:
                pass
            continue
        if kind and "javascript" not in kind and kind != "module":
            continue
        for m in list(_ASSIGNED.finditer(raw))[:6]:
            try:
                data, _ = decoder.raw_decode(raw, m.end())
            except ValueError:                 # a JavaScript object literal, not JSON
                continue
            if isinstance(data, (dict, list)) and data:
                out.append((m.group(1), data))
    return out


# ------------------------------------------------------------------ the site's own data (any JSON)

def _nk(key) -> str:
    return re.sub(r"[^a-z0-9]", "", str(key).lower())


_CORE = re.compile(r"avail|stock|inventory|onhand|soldout|backorder|preorder|purchasable|orderable|buyable|sellable|"
                   r"pickup|bopis|curbside|discontinu|instore")
_SUPPORT = re.compile(r"quantity|qty|eligib|aisle|bay$|restock|eta$|leadtime|status|message|label|deliver|ship|"
                      r"fulfil|channel|method|distance|limit|price$|unit")
_NOT_FACT = re.compile(r"url|href|image|img|icon|css|class|colou?r|style|track|analytic|schema|token|typename|"
                       r"html|template|script|uuid|hash|signature|^id$")
_QTY = re.compile(r"^(?:qty|quantity|stock|inventory|onhand|stocklevel|inventorylevel|qoh|atp|stockcount|"
                  r"inventorycount|stockquantity|inventoryquantity|unitsavailable|numavailable|available|"
                  r"availability|instock|count|units|level)$|"
                  r"(?:avail\w*|onhand|stock|inventory|pickup|instore|store|sellable|atp|location)"
                  r"(?:qty|quantity|count|level|units?|amount)$|(?:qty|quantity|units|count)(?:avail\w*|onhand|instock|instore)")
_NOT_QTY = re.compile(r"max|min|limit|cart|order|threshold|step|increment|purchas|request|select|default|per|total"
                      r"stores|review|rating|page|index|days|hours")
_NEGATIVE = re.compile(r"outofstock|soldout|unavail|notavail|isoos$|^oos$|discontinu|backorder|preorder")
_POSITIVE = re.compile(r"instock|^(?:is)?avail(?:able)?$|availab|purchasable|buyable|orderable|hasstock|sellable|"
                       r"eligib|^(?:is)?(?:pickup|bopis|curbside|delivery|shipping|instore)$")
_CHANNELS = (("ship to store", re.compile(r"ship ?to ?store|site ?to ?store")),
             ("pickup", re.compile(r"pick ?up|bopis|curbside|click ?(?:and|&) ?collect|collect")),
             ("in store", re.compile(r"in ?store|cash ?(?:and)? ?carry|store ?stock|store ?inventory|store ?only")),
             ("delivery", re.compile(r"deliver|ship|home")),
             ("online", re.compile(r"online|web|ecom")))
_STORE_PARENT = re.compile(r"store|location|branch|warehouse|node|shop|outlet|facility|pickup|classunit|site$")
_STORE_ID = re.compile(r"^(?:pickup)?(?:store|location|branch|warehouse|node|shop|outlet|facility|bu|classunit|site)"
                       r"(?:id|number|no|num|nbr|code|key)$")
_STORE_NAME = re.compile(r"^(?:pickup)?(?:store|location|branch|warehouse|shop|outlet|facility)(?:display)?name$")
_STORE_HINT = re.compile(r"store|address|city|postal|zip|latitude|phone|hours|branch|distance")
_ITEM_PARENT = re.compile(r"^(?:product|item|sku|variant|article|part)(?:s|key|info|data|ref|details)?$")
_ITEM_ID = re.compile(r"^(?:sku|skuid|skunumber|productid|productcode|productnumber|itemid|itemno|itemnumber|itemcode|"
                      r"partnumber|partno|tcin|upc|ean|gtin\d*|variantid|articlenumber|articleid|mpn|asin|usitemid|"
                      r"omsid|modelnumber|catalogid|catentryid)$")
_PLACE = {"city": "city", "town": "city", "addresslocality": "city", "state": "state", "statecode": "state",
          "addressregion": "state", "province": "state", "postalcode": "zip", "zipcode": "zip", "zip": "zip",
          "postcode": "zip", "address": "address", "address1": "address", "addressline1": "address",
          "street": "address", "streetaddress": "address", "line1": "address"}


def _scalar(v):
    """A value worth reporting as it is, or None."""
    if isinstance(v, bool) or (isinstance(v, (int, float)) and abs(v) < 10 ** 9):
        return v
    if isinstance(v, str):
        s = v.strip()
        if 0 < len(s) <= 140 and "<" not in s and not s.startswith(("http://", "https://", "/", "data:")):
            return s
    if isinstance(v, list) and 0 < len(v) <= 8 and all(isinstance(x, str) and 0 < len(x) <= 40 for x in v):
        return ", ".join(v)
    return None


def _identity(d: dict, parent: str, ctx: dict) -> dict:
    """The store and item this dict is about: its own name/id fields laid over what its parents said."""
    keys = {_nk(k): v for k, v in d.items() if isinstance(v, (str, int, float)) and not isinstance(v, bool)}
    storeish = bool(_STORE_PARENT.search(parent)) or any(_STORE_HINT.search(k) for k in keys)
    own = {}
    for k, v in keys.items():
        v = str(v).strip()
        if not v or len(v) > 120:
            continue
        if _STORE_ID.match(k):
            own["store_id"] = v
        elif _STORE_NAME.match(k) or (k in ("name", "displayname", "title") and storeish and not _ITEM_PARENT.match(parent)):
            own["store"] = v
        elif _ITEM_ID.match(k):
            own.setdefault("item_id", v)
        elif k in ("productname", "itemname", "producttitle") or (k in ("name", "title") and not storeish):
            own["item"] = v
        elif k in _PLACE and (storeish or k in ("postalcode", "zipcode", "zip", "postcode")):
            own[_PLACE[k]] = v
        elif k.startswith("distance"):
            own["distance"] = v
    return {**ctx, **own}


def _channel(path: list, facts: dict) -> str:
    near = _words(" ".join(str(p) for p in path[-2:] if not isinstance(p, int)))
    for name, rx in _CHANNELS:
        if rx.search(near):
            return name
    keys = _words(" ".join(facts))
    hits = [name for name, rx in _CHANNELS if rx.search(keys)]
    return hits[0] if len(hits) == 1 else ""


def _number(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v) if float(v).is_integer() else v
    if isinstance(v, str) and re.fullmatch(r"\d{1,6}\+?", v.strip()):
        return int(v.strip().rstrip("+"))
    return None


def _read(facts: dict) -> tuple:
    """(status, quantity) that a record's own fields state; '' and None for what they do not."""
    status, qty, flag = "", None, ""
    for key, v in facts.items():
        k = _nk(key)
        n = _number(v)
        if n is not None and qty is None and _QTY.search(k) and not _NOT_QTY.search(k):
            qty = n
        elif isinstance(v, bool):
            if _NEGATIVE.search(k):
                flag = "out of stock" if v and not re.search(r"backorder|preorder", k) else flag
            elif _POSITIVE.search(k) and not flag:
                flag = "in stock" if v else "out of stock"
        elif isinstance(v, str) and not status and re.search(r"avail|stock|status|inventory|message|label", k):
            status = status_of(v)
    if status in ("", "in stock", "out of stock") and qty is not None:
        status = "in stock" if qty > 0 else "out of stock"       # the count is the more exact statement
    return status or flag, qty


def from_json(data, source: str = "", limit: int = 400) -> list:
    """Every record in a JSON document that states availability: a dict with a stock, inventory,
    availability or pickup field of its own. Each comes back with the store and item it belongs to
    (from its own and its parents' name and id fields), the fields themselves as the site wrote
    them (`facts`), and the reading of them (`status`, `quantity`, `channel`)."""
    out = []

    def walk(node, path, ctx, parent, depth):
        if len(out) >= limit or depth > 14:
            return
        if isinstance(node, list):
            for i, x in enumerate(node[:300]):
                if isinstance(x, (dict, list)):
                    walk(x, path + [i], ctx, parent, depth + 1)
            return
        if not isinstance(node, dict):
            return
        ctx = _identity(node, parent, ctx)
        for k, v in node.items():              # {"store": {...}, "availability": {...}}: the sibling names it
            nk = _nk(k)
            if isinstance(v, dict) and (_STORE_PARENT.search(nk) or _ITEM_PARENT.match(nk)) and not _CORE.search(nk):
                named = _identity(v, nk, {})
                ctx = {**ctx, **{a: b for a, b in named.items() if a not in ctx or a in ("store", "store_id")}}
        facts = {}
        for k, v in node.items():
            nk = _nk(k)
            if _NOT_FACT.search(nk) or not (_CORE.search(nk) or _SUPPORT.search(nk)):
                continue
            s = _scalar(v)
            if s is not None:
                facts[str(k)] = s
        if any(_CORE.search(_nk(k)) for k in facts) or (facts and _CORE.search(parent) and len(facts) <= 12):
            status, qty = _read(facts)
            if status or qty is not None or any(isinstance(v, bool) for v in facts.values()):
                out.append({**{k: v for k, v in ctx.items()}, "facts": dict(list(facts.items())[:10]),
                            "status": status, "quantity": qty, "channel": _channel(path, facts),
                            "path": _path(path), "source": source})
        for k, v in node.items():
            if isinstance(v, (dict, list)):
                walk(v, path + [k], ctx, _nk(k), depth + 1)

    walk(data, [], {}, "", 0)
    return out


def stores_in(data, limit: int = 25) -> list:
    """The stores a JSON document lists (a store finder's answer): name, id, address, distance."""
    out, seen = [], set()

    def walk(node, parent, depth):
        if len(out) >= limit or depth > 12:
            return
        if isinstance(node, list):
            for x in node[:200]:
                walk(x, parent, depth + 1)
        elif isinstance(node, dict):
            who = _identity(node, parent, {})
            if who.get("store") and any(who.get(k) for k in ("store_id", "address", "city", "zip")):
                key = (who["store"], who.get("store_id"))
                if key not in seen:
                    seen.add(key)
                    out.append({k: who[k] for k in ("store", "store_id", "address", "city", "state", "zip", "distance")
                                if who.get(k)})
            for k, v in node.items():
                if isinstance(v, (dict, list)):
                    walk(v, _nk(k), depth + 1)

    walk(data, "", 0)
    return out


def _path(path: list) -> str:
    out = ""
    for p in path[-5:]:
        out += f"[{p}]" if isinstance(p, int) else ("." if out else "") + str(p)[:40]
    return out


# ------------------------------------------------------------------ what the page shows

_SIGNAL = re.compile(
    r"\b(?:in stock|out of stock|sold out|unavailable|not available|available (?:today|tomorrow|now|for|at|in|to|online)|"
    r"(?:only )?\d+\+? (?:left|in stock|available|in store|on hand|units?)|limited (?:stock|availability|quantity)|"
    r"low stock|back ?order|pre-?order|pick ?up|ready (?:today|tomorrow|in|within|by|for)|curbside|ship(?:s)? to store|"
    r"same[- ]day|in[- ]store|not sold in stores?|check (?:other|nearby) stores|aisle \w+|bay \w+|my store|your store|"
    r"nearby stores?|delivery (?:available|unavailable)|discontinued|coming soon|temporarily out|click (?:&|and) collect|"
    r"stock (?:level|status|availability)|store availability|availability)\b", re.I)


def from_text(text: str, limit: int = 30) -> list:
    """The lines of a page's text that speak of availability, in order, each once. A short line
    ("In stock") is joined to the line before it, which usually names the store or the item."""
    out, seen, prev = [], set(), ""
    for line in (text or "").splitlines():
        line = re.sub(r"\s+", " ", line).strip(" \t|*#>-")
        if not line:
            continue
        if len(line) <= 180 and _SIGNAL.search(line):
            lone = len(line) <= 24 and prev and len(prev) <= 90 and prev != line and not prev.endswith((".", "!", "?"))
            shown = f"{prev} | {line}" if lone else line
            if shown.lower() not in seen:
                seen.add(shown.lower())
                out.append(shown)
                if len(out) >= limit:
                    break
        prev = line
    return out


# ------------------------------------------------------------------ putting a page together

def _compact(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def gather(html: str, url: str = "", data: list = (), text: str | None = None, want: tuple = ()) -> dict:
    """Everything a page says about availability. `data` is the JSON the browser saw the page load,
    as (url, parsed) pairs; `text` the text the page showed (taken from the HTML when None);
    `want` the store or area asked for, whose records are listed first."""
    root = parse(html or "")
    product, offers = from_jsonld(jsonld(root))
    offers = [dict(o, source="JSON-LD") for o in offers] + from_markup(root)
    records, offered = [], []
    for src, blob in data or ():
        records += from_json(blob, _short_url(src))
        offered += [s for s in stores_in(blob) if s not in offered]
    for name, blob in embedded(root):
        records += from_json(blob, f"page data ({name})")
    ids = {_compact(product[k]) for k in product if k not in ("name", "brand")}
    ids |= set(re.findall(r"\d{5,}", urlsplit(url).path))
    ids = {i for i in ids if len(i) >= 4}
    wanted = [_compact(w) for w in want if _compact(w)]

    def score(r):
        blob = _compact(" ".join(str(r.get(k, "")) for k in ("store", "store_id", "city", "state", "zip", "address")))
        item = _compact(str(r.get("item_id", "")) + str(r.get("item", "")))
        return (-(2 if any(w in blob for w in wanted) else 0) - (1 if r.get("store") or r.get("store_id") else 0)
                - (1 if any(i in item for i in ids) else 0) - (0 if r["source"].startswith("page data") else 1)
                - (1 if r["quantity"] is not None else 0))

    seen, unique = set(), []
    for r in sorted(records, key=score):       # stable: the site's own order within a rank
        key = json.dumps([r.get("store"), r.get("store_id"), r.get("item_id"), r["facts"], r["channel"]],
                         sort_keys=True, default=str)
        if key not in seen:
            seen.add(key)
            unique.append(r)
    if text is None:
        for n in root.find_all("script", "style", "noscript", "template"):
            n.children = []
        text, hidden = root.text(), True
    else:
        hidden = False
    return {"product": product, "offers": offers, "records": unique, "text": from_text(text), "stores": offered[:25],
            "text_from_source": hidden, "title": (root.find("title").text() if root.find("title") is not None else "")}


def _short_url(u: str) -> str:
    s = urlsplit(u)
    return (s.hostname or "") + (s.path if len(s.path) <= 70 else s.path[:67] + "...")


def _fmt(v) -> str:
    return json.dumps(v, ensure_ascii=False) if isinstance(v, (str, bool)) else str(v)


def _record_line(r: dict) -> str:
    who = []
    place = ", ".join(str(r[k]) for k in ("address", "city", "state", "zip") if r.get(k))
    if r.get("store") or r.get("store_id") or place:
        store = str(r.get("store") or "")
        if r.get("store_id"):
            store += f" (store {r['store_id']})" if store else f"store {r['store_id']}"
        who.append((store + (", " if store and place else "") + place)
                   + (f", {r['distance']} away" if r.get("distance") else ""))
    item = " ".join(str(r[k]) for k in ("item", "item_id") if r.get(k))
    if item:
        who.append("item " + item[:80])
    said = []
    if r["status"]:
        said.append(r["status"])
    if r["quantity"] is not None:
        said.append(f"quantity {r['quantity']}")
    head = (f"{r['channel']}: " if r["channel"] else "") + (", ".join(said) or "see fields")
    facts = ", ".join(f"{k}={_fmt(v)}" for k, v in r["facts"].items())
    return "- " + " | ".join(x for x in ("; ".join(who), head, facts, f"at {r['path']}" if r["path"] else "") if x)


def _offer_line(o: dict) -> str:
    bits = [o.get("status") or "availability not stated"]
    if o.get("availability") and _words(o["availability"]) != o.get("status"):
        bits[0] += f" ({o['availability']})"
    for key, label in (("quantity", "quantity {}"), ("price", "price {}"), ("store", "at {}"),
                       ("delivery_method", "by {}"), ("seller", "sold by {}"), ("from", "from {}"),
                       ("price_valid_until", "price valid until {}"), ("condition", "{}")):
        if o.get(key) not in (None, ""):
            bits.append(label.format(o[key]))
    name = " ".join(str(o[k]) for k in ("item", "sku") if o.get(k))
    return "- " + (name[:90] + ": " if name else "") + ", ".join(bits)


def report(found: dict, *, url: str, via: str, location: str = "", store: str = "", steps: list = (),
           controls: list = (), notes: list = (), max_tokens: int = 4000, age: float = 0) -> str:
    """The reply: what was asked, what the listing, the site's data and the page text each say."""
    p = found.get("product") or {}
    ident = ", ".join(f"{k} {p[k]}" for k in ("brand", "sku", "mpn", "gtin", "gtin12", "gtin13", "productID") if p.get(k))
    out = [f"# Availability: {p.get('name') or found.get('title') or url}", f"URL: {url}",
           via + (f", saved lookup from {int(age / 60)} min ago" if age >= 60 else "")]
    if ident:
        out.append("Product: " + ident)
    if location or store:
        out.append("Asked for: " + ", ".join(x for x in (f'store "{store}"' if store else "",
                                                         f'area "{location}"' if location else "") if x))
    if steps:
        out.append("Steps: " + " | ".join(steps))
    budget = max_tokens * 4
    offers, records, lines = found.get("offers") or [], found.get("records") or [], found.get("text") or []
    if offers:
        out += ["", "## Listing (structured data in the page; usually the online or general availability)"]
        rows = [_offer_line(o) + (f" [{o['source']}]" if o.get("source") != "JSON-LD" else "") for o in offers]
        out += rows[:25] + ([f"- ... {len(rows) - 25} more offers"] if len(rows) > 25 else [])
    if records:
        stores = [r for r in records if r.get("store") or r.get("store_id")]
        rest = [r for r in records if not (r.get("store") or r.get("store_id"))]
        used = sum(len(x) for x in out)
        for title, group, cap in (("## Stores (the site's own data)", stores, 40),
                                  ("## Other availability data from the site", rest, 20 if stores else 30)):
            if not group:
                continue
            out += ["", title]
            last, shown = None, 0
            for r in group[:cap]:
                line = _record_line(r)
                if used + len(line) > budget * 0.8:
                    break
                if r["source"] != last:
                    out.append(f"From {r['source']}:")
                    last = r["source"]
                out.append(line)
                used += len(line)
                shown += 1
            if shown < len(group):
                out.append(f"- ... {len(group) - shown} more records not shown (raise max_tokens, or name a `store`)")
    stores_found = any(r.get("store") or r.get("store_id") for r in records)
    if found.get("stores") and not stores_found:
        out += ["", "## Stores the site's finder offered (name one as `store` to see its stock)"]
        for s in found["stores"]:
            place = ", ".join(str(s[k]) for k in ("address", "city", "state", "zip") if s.get(k))
            out.append("- " + s["store"] + (f" (store {s['store_id']})" if s.get("store_id") else "")
                       + (f": {place}" if place else "") + (f", {s['distance']} away" if s.get("distance") else ""))
    if lines:
        out += ["", "## On the page" + (" (from the page source, which can include text that is not shown)"
                                        if found.get("text_from_source") else " (text the page showed)")]
        out += ["- " + ln for ln in lines]
    if not (offers or records or lines):
        out += ["", "No availability information was found on this page."]
    notes = list(notes)
    if (location or store) and not stores_found and not any(n.startswith("ERROR") for n in notes):
        notes.append("No per-store stock data was seen for the store or area asked for: the values above are what "
                     "the page said in general. " + (
                         "Ask again with `store` set to one of the stores listed." if found.get("stores") and not store
                         else "The controls below show what the page offers for choosing a store."))
    elif not (location or store) and not stores_found and (offers or lines):
        notes.append("This is the page's general availability. For one store's stock or pickup, ask again with "
                     "`location` (a ZIP/postal code or city) and, to pick among several, `store`.")
    if notes:
        out += ["", "Notes:"] + ["- " + n for n in notes]
    if controls:
        from .browser import format_controls
        out += ["", format_controls(controls)]
    text = "\n".join(out)
    return text if len(text) <= budget else text[:budget] + "\n[...truncated: raise max_tokens]"


# ------------------------------------------------------------------ the tool

def availability(f: Fetcher, url: str, *, location: str = "", store: str = "", actions: list | None = None,
                 max_tokens: int = 4000, max_age: int | None = None) -> str:
    """What `url` (a product page) says about stock, quantity and pickup, optionally at a store.

    location   a ZIP/postal code or city to give the page's store finder
    store      the store to choose among those offered (part of its name or address)
    actions    `browse` steps to run first, e.g. choosing a size or colour
    Never raises for a bad page: the reply says what went wrong."""
    try:
        url = normalize_url(url)
    except ValueError as e:
        raise ValueError(f"bad URL: {e}") from None
    location, store, actions = (location or "").strip()[:80], (store or "").strip()[:80], list(actions or [])
    interactive = bool(location or store or actions)
    notes, plain = [], None
    if not interactive:                        # the listing itself often answers, with no browser needed
        r = f.fetch(url, max_age=max_age, timeout=min(f.cfg.timeout, 12), retries=0)   # leave time for the browser
        if r.ok and "html" in (r.content_type or "html"):
            plain = gather(r.text, r.final_url or url)
            if plain["offers"] or any(x.get("store") or x.get("store_id") for x in plain["records"]):
                trace.note(offers=len(plain["offers"]), records=len(plain["records"]))
                return report(plain, url=r.final_url or url, via="read without a browser", max_tokens=max_tokens)
        elif not r.ok:
            notes.append(f"a plain request was refused ({r.error or 'HTTP ' + str(r.status)})")
    from .page import _browser_refusal
    why = _browser_refusal(f, url)
    if why:
        if plain is not None:
            notes.append(f"the browser was not used ({why}), so data the page loads with JavaScript is missing")
            return report(plain, url=url, via="read without a browser", location=location, store=store,
                          notes=notes, max_tokens=max_tokens)
        return f"# {url}\nERROR: {why}" + (f" ({'; '.join(notes)})" if notes else "")
    key = "stock:" + url + "|" + json.dumps([location, store, actions], sort_keys=True, ensure_ascii=False)
    saved = f.cache.get(key) if max_age != 0 else None
    if saved is not None and time.time() - saved.fetched_at <= _TTL:
        kept = json.loads(saved.text)
        trace.event("render", url=url, cached=True, chars=len(saved.body))
        return report(kept["found"], url=kept["url"], via="opened in a private browser", location=location,
                      store=store, steps=kept["steps"], controls=[tuple(c) for c in kept["controls"]],
                      notes=kept["notes"], max_tokens=max_tokens, age=time.time() - saved.fetched_at)
    if trace.remaining(99) <= 10:
        return f"# {url}\nERROR: skipped: this call's time limit was reached first"
    from . import browser
    v = browser.visit(f, url, actions, styles=True, controls=True, capture=True,
                      locate={"location": location, "store": store} if (location or store) else None)
    steps = ([f'cookie banner: pressed "{v.consent}"'] if v.consent else []) + list(v.steps)
    if v.error or not v.html:
        err = v.error or "the browser returned no page"
        if plain is not None and (plain["offers"] or plain["records"] or plain["text"]):
            notes.append(f"ERROR in the browser: {err}; only the page source was read")
            return report(plain, url=url, via="read without a browser", location=location, store=store,
                          steps=steps, notes=notes, max_tokens=max_tokens)
        return "\n".join([f"# {url}", f"ERROR: {err}"] + (["Steps: " + " | ".join(steps)] if steps else []))
    found = gather(v.html, v.url or url, v.data, v.text, want=(store, location))
    if v.status >= 400 and not (found["offers"] or found["records"]):
        return "\n".join([f"# {url}", f"ERROR: HTTP {v.status}"] + (["Steps: " + " | ".join(steps)] if steps else []))
    if not v.complete:
        notes.append("Not every step worked (see Steps), so the store or area asked for may not be the one shown.")
    trace.note(offers=len(found["offers"]), records=len(found["records"]), responses=len(v.data))
    if v.complete and (found["offers"] or found["records"] or found["text"]):
        body = json.dumps({"found": found, "url": v.url or url, "steps": steps, "controls": v.controls,
                           "notes": notes}, default=str)
        f.cache.put(key, Response(url=key, final_url=v.url or url, status=200, fetched_at=time.time(),
                                  body=body.encode("utf-8"), headers={"content-type": "application/json"}))
    return report(found, url=v.url or url, via="opened in a private browser", location=location, store=store,
                  steps=steps, controls=v.controls, notes=notes, max_tokens=max_tokens)
