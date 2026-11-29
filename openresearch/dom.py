"""A small, forgiving HTML tree and CSS-selector engine built on the standard library."""
from __future__ import annotations

import re
from html.parser import HTMLParser

VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_CLOSES_P = frozenset(
    "address article aside blockquote details div dl fieldset figcaption figure footer form "
    "h1 h2 h3 h4 h5 h6 header hr main nav ol p pre section table ul".split())
_SCOPE = frozenset("table td th caption html body button object template #document".split())
_MAX_DEPTH = 300


class Node:
    __slots__ = ("tag", "attrs", "children", "parent", "data")

    def __init__(self, tag, attrs=None, parent=None, data=""):
        self.tag = tag
        self.attrs = attrs or {}
        self.children = []
        self.parent = parent
        self.data = data

    def get(self, key, default=""):
        return self.attrs.get(key, default)

    @property
    def classes(self):
        return self.attrs.get("class", "").split()

    def walk(self):
        """All descendant nodes (elements and text) in document order."""
        stack = list(reversed(self.children))
        while stack:
            n = stack.pop()
            yield n
            if n.children:
                stack.extend(reversed(n.children))

    def elements(self):
        return (n for n in self.walk() if n.tag[0] != "#")

    def find(self, *tags):
        for n in self.walk():
            if n.tag in tags:
                return n
        return None

    def find_all(self, *tags):
        return [n for n in self.walk() if n.tag in tags]

    def text(self, raw=False):
        """Text content. raw=True keeps whitespace and turns <br> into newlines."""
        if self.tag == "#text":
            parts = [self.data]
        else:
            parts = []
            for n in self.walk():
                if n.tag == "#text":
                    if n.parent.tag not in ("script", "style", "template"):
                        parts.append(n.data)
                elif n.tag == "br":
                    parts.append("\n")
        s = "".join(parts)
        return s if raw else re.sub(r"\s+", " ", s).strip()

    def remove(self):
        if self.parent is not None:
            try:
                self.parent.children.remove(self)
            except ValueError:
                pass
            self.parent = None

    def html(self, outer: bool = True) -> str:
        """The node serialized back to HTML (outer: with its own tag; else only its contents)."""
        from html import escape
        out, stack = [], [(self, outer)]           # a stack, not recursion: broken pages nest very deep
        while stack:
            n, tag = stack.pop()
            if isinstance(n, str):                 # a closing tag queued after the children
                out.append(n)
            elif n.tag == "#text":
                raw = n.parent is not None and n.parent.tag in ("script", "style")
                out.append(n.data if raw else escape(n.data, quote=False))
            else:
                if tag and n.tag[0] != "#":
                    attrs = "".join(f' {k}="{escape(v)}"' if v != "" else f" {k}" for k, v in n.attrs.items())
                    out.append(f"<{n.tag}{attrs}>")
                    if n.tag not in VOID:
                        stack.append((f"</{n.tag}>", False))
                stack.extend((c, True) for c in reversed(n.children))
        return "".join(out)

    def __repr__(self):
        return f"<{self.tag} {self.attrs}>" if self.tag != "#text" else repr(self.data[:40])


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#document")
        self.stack = [self.root]

    def _close(self, targets, stops):
        for i in range(len(self.stack) - 1, 0, -1):
            t = self.stack[i].tag
            if t in targets:
                del self.stack[i:]
                return
            if t in stops:
                return

    def _imply(self, tag):
        if tag in _CLOSES_P:
            self._close(("p",), _SCOPE | {"li", "blockquote", "div", "section", "article"})
        if tag == "li":
            self._close(("li",), _SCOPE | {"ul", "ol"})
        elif tag in ("dt", "dd"):
            self._close(("dt", "dd"), _SCOPE | {"dl"})
        elif tag == "tr":
            self._close(("tr",), {"table", "#document"})
        elif tag in ("td", "th"):
            self._close(("td", "th"), {"tr", "table", "#document"})
        elif tag in ("thead", "tbody", "tfoot"):
            self._close(("thead", "tbody", "tfoot"), {"table", "#document"})
        elif tag == "option":
            self._close(("option",), {"select", "datalist", "#document"})

    def handle_starttag(self, tag, attrs):
        self._imply(tag)
        parent = self.stack[-1]
        node = Node(tag, {k: (v if v is not None else "") for k, v in attrs}, parent)
        parent.children.append(node)
        if tag not in VOID and len(self.stack) < _MAX_DEPTH:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self._imply(tag)
        parent = self.stack[-1]
        parent.children.append(Node(tag, {k: (v if v is not None else "") for k, v in attrs}, parent))

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if data:
            parent = self.stack[-1]
            parent.children.append(Node("#text", None, parent, data))


def parse(html: str) -> Node:
    b = _Builder()
    try:
        b.feed(html)
        b.close()
    except Exception:  # html.parser is lenient, but never let a bad page crash a batch
        pass
    return b.root


# ---------------------------------------------------------------- CSS selectors
#
# Supported: tag, *, #id, .class, [attr], [attr=v] with = ~= ^= $= *= |= and an optional i flag,
# the combinators (space) > + ~, selector lists (a, b), and the pseudo-classes :first-child,
# :last-child, :only-child, :nth-child(), :nth-last-child(), :first-of-type, :last-of-type,
# :nth-of-type(), :empty, :not(), :is(), :where(), :has() and :contains(text).

_SIMPLE = re.compile(r"""
    (?P<tag>(?:[a-zA-Z][\w-]*|\*))
  | \#(?P<id>[\w-]+)
  | \.(?P<cls>[\w-]+)
""", re.X)
_ATTR = re.compile(r"""\[\s*(?P<attr>[\w:-]+)\s*(?:(?P<op>[~^$*|]?=)\s*
                      (?:"(?P<dq>[^"]*)"|'(?P<sq>[^']*)'|(?P<bare>[^\s\]]+)))?\s*(?P<flag>[iIsS])?\s*\]""", re.X)


def _split(selector, seps):
    """Split on separator chars that sit outside [], () and quotes."""
    out, cur, depth, quote = [], [], 0, ""
    for ch in selector:
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'":
            quote = ch
        elif ch in "[(":
            depth += 1
        elif ch in "])":
            depth -= 1
        if depth == 0 and ch in seps:
            out.append(("".join(cur), ch))
            cur = []
        else:
            cur.append(ch)
    out.append(("".join(cur), ""))
    return out


def _balanced(text, pos):
    """text[pos] is '(': return (inside, index after the matching ')')."""
    depth, quote, i = 0, "", pos
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[pos + 1:i], i + 1
        i += 1
    raise ValueError(f"unbalanced parentheses in selector: {text!r}")


def _compile_compound(text):
    checks, pos = [], 0
    text = text.strip()
    while pos < len(text):
        ch = text[pos]
        if ch == "[":
            m = _ATTR.match(text, pos)
            if not m:
                raise ValueError(f"unsupported selector: {text!r}")
            val = next((v for v in (m["dq"], m["sq"], m["bare"]) if v is not None), None)
            checks.append(("attr", m["attr"].lower(), m["op"], val, bool(m["flag"] and m["flag"] in "iI")))
            pos = m.end()
        elif ch == ":":
            if text.startswith("::", pos):
                raise ValueError(f"unsupported selector: {text!r} (pseudo-elements go at the very end: "
                                 "::text, ::html, ::outerhtml, ::attr(name))")
            m = re.compile(r":([\w-]+)").match(text, pos)
            if not m:
                raise ValueError(f"unsupported selector: {text!r}")
            name, pos, arg = m.group(1).lower(), m.end(), ""
            if pos < len(text) and text[pos] == "(":
                arg, pos = _balanced(text, pos)
            checks.append(("pseudo", name, arg.strip()))
        else:
            m = _SIMPLE.match(text, pos)
            if not m or m.end() == pos or (m["tag"] and pos != 0):
                raise ValueError(f"unsupported selector: {text!r}")
            if m["tag"]:
                if m["tag"] != "*":
                    checks.append(("tag", m["tag"].lower()))
            elif m["id"]:
                checks.append(("id", m["id"]))
            else:
                checks.append(("cls", m["cls"]))
            pos = m.end()
    return checks


def _compile_complex(group):
    """'a > b + c ~ d e' -> [(' ', checks_a), ('>', checks_b), ('+', checks_c), ('~', checks_d), (' ', checks_e)].
    The combinator stored with a part says how it relates to the part before it."""
    parts, cur, comb = [], [], " "
    depth, quote = 0, ""
    text = group.strip()

    def flush():
        nonlocal cur
        piece = "".join(cur).strip()
        cur = []
        if piece:
            parts.append((comb, _compile_compound(piece)))
            return True
        return False

    for ch in text:
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'":
            quote = ch
        elif ch in "[(":
            depth += 1
        elif ch in "])":
            depth -= 1
        if depth == 0 and ch in " >+~\t\n":
            had = flush()
            if ch in ">+~":
                comb = ch              # also a leading combinator, which only :has() gives meaning
            elif had:
                comb = " "
            continue
        cur.append(ch)
    flush()
    if text and text[-1] in ">+~":
        raise ValueError(f"selector ends with a combinator: {group.strip()!r}")
    return parts


def _compile(selector):
    groups = []
    for group, _ in _split(selector, ","):
        if group.strip():
            parts = _compile_complex(group)
            if parts:
                groups.append(parts)
    if not groups:
        raise ValueError(f"empty selector: {selector!r}")
    return groups


_CACHE: dict = {}


def _compiled(selector):
    got = _CACHE.get(selector)
    if got is None:
        got = _CACHE[selector] = _compile(selector)
        if len(_CACHE) > 512:
            _CACHE.clear()
    return got


def _elem_children(node):
    return [c for c in node.children if c.tag[0] != "#"]


def _nth(arg, idx):
    """Does position idx (1-based) satisfy an+b, odd, even or a number?"""
    arg = arg.replace(" ", "").lower()
    if arg == "odd":
        return idx % 2 == 1
    if arg == "even":
        return idx % 2 == 0
    if re.fullmatch(r"[+-]?\d+", arg):
        return idx == int(arg)
    m = re.fullmatch(r"([+-]?\d*)n([+-]\d+)?", arg)
    if not m:
        raise ValueError(f"unsupported :nth argument: {arg!r}")
    a = int(m.group(1)) if m.group(1) not in ("", "+", "-") else (-1 if m.group(1) == "-" else 1)
    b = int(m.group(2) or 0)
    if a == 0:
        return idx == b
    return (idx - b) % a == 0 and (idx - b) // a >= 0


def _attr_ok(node, name, op, val, nocase):
    if name not in node.attrs:
        return False
    if op is None:
        return True
    have = node.attrs[name]
    if nocase:
        have, val = have.lower(), (val or "").lower()
    val = val or ""
    if op == "=":
        return have == val
    if op == "^=":
        return bool(val) and have.startswith(val)
    if op == "$=":
        return bool(val) and have.endswith(val)
    if op == "*=":
        return bool(val) and val in have
    if op == "~=":
        return val in have.split()
    if op == "|=":
        return have == val or have.startswith(val + "-")
    return False


def _has(node, arg):
    """:has(): a relative selector; it may start with > + or ~ (default: descendant)."""
    for parts in _compiled(arg):
        first = parts[0][0]
        if first == ">":
            starts = _elem_children(node)
        elif first in "+~":
            sibs = _elem_children(node.parent) if node.parent is not None else []
            i = sibs.index(node) if node in sibs else -1
            starts = sibs[i + 1:i + 2] if first == "+" else sibs[i + 1:]
        else:
            starts = list(node.elements())
        # the whole relative chain must sit below (or beside) this node
        for cand in starts:
            pool = [cand] + (list(cand.elements()) if len(parts) > 1 else [])
            for el in pool:
                if _matches(el, parts, len(parts) - 1, anchor=cand, first_from=first):
                    return True
    return False


def _test(node, checks):
    for c in checks:
        kind = c[0]
        if kind == "tag":
            if node.tag != c[1]:
                return False
        elif kind == "id":
            if node.attrs.get("id") != c[1]:
                return False
        elif kind == "cls":
            if c[1] not in node.attrs.get("class", "").split():
                return False
        elif kind == "attr":
            if not _attr_ok(node, *c[1:]):
                return False
        else:
            _, name, arg = c
            if name in ("first-child", "last-child", "only-child", "nth-child", "nth-last-child",
                        "first-of-type", "last-of-type", "only-of-type", "nth-of-type", "nth-last-of-type"):
                if node.parent is None:
                    return False
                sibs = _elem_children(node.parent)
                if name.endswith("of-type"):
                    sibs = [x for x in sibs if x.tag == node.tag]
                idx, last = sibs.index(node) + 1, len(sibs) - sibs.index(node)
                ok = {"first-child": idx == 1, "first-of-type": idx == 1,
                      "last-child": last == 1, "last-of-type": last == 1,
                      "only-child": len(sibs) == 1, "only-of-type": len(sibs) == 1}.get(name)
                if ok is None:
                    ok = _nth(arg, last if "last" in name else idx)
                if not ok:
                    return False
            elif name == "empty":
                if any(ch.tag[0] != "#" or (ch.tag == "#text" and ch.data.strip()) for ch in node.children):
                    return False
            elif name == "contains":
                if arg.strip("\"'").lower() not in node.text().lower():
                    return False
            elif name == "not":
                if any(_matches(node, parts, len(parts) - 1) for parts in _compiled(arg)):
                    return False
            elif name in ("is", "where", "matches", "any"):
                if not any(_matches(node, parts, len(parts) - 1) for parts in _compiled(arg)):
                    return False
            elif name == "has":
                if not _has(node, arg):
                    return False
            elif name in ("link", "any-link"):
                if not (node.tag in ("a", "area") and "href" in node.attrs):
                    return False
            elif name == "checked":
                if "checked" not in node.attrs and "selected" not in node.attrs:
                    return False
            elif name in ("disabled", "enabled"):
                if ("disabled" in node.attrs) != (name == "disabled"):
                    return False
            elif name == "root":
                if node.parent is None or node.parent.tag != "#document":
                    return False
            else:
                raise ValueError(f"unsupported pseudo-class :{name}")
    return True


def _prev_siblings(node):
    if node.parent is None:
        return []
    sibs = _elem_children(node.parent)
    i = sibs.index(node) if node in sibs else 0
    return list(reversed(sibs[:i]))


def _matches(node, parts, i, anchor=None, first_from=" "):
    """Does node match parts[i], with parts[:i] matched by the right relatives?
    anchor/first_from: inside :has(), parts[0] must be `anchor` itself (reached via first_from)."""
    if not _test(node, parts[i][1]):
        return False
    if i == 0:
        return anchor is None or node is anchor or first_from == " " and _is_inside(node, anchor)
    comb = parts[i][0]
    if comb == ">":
        p = node.parent
        return p is not None and p.tag[0] != "#" and _matches(p, parts, i - 1, anchor, first_from)
    if comb == "+":
        prev = _prev_siblings(node)
        return bool(prev) and _matches(prev[0], parts, i - 1, anchor, first_from)
    if comb == "~":
        return any(_matches(s, parts, i - 1, anchor, first_from) for s in _prev_siblings(node))
    p = node.parent
    while p is not None and p.tag[0] != "#":
        if _matches(p, parts, i - 1, anchor, first_from):
            return True
        if anchor is not None and p is anchor:
            break
        p = p.parent
    return False


def _is_inside(node, anchor):
    p = node
    while p is not None:
        if p is anchor:
            return True
        p = p.parent
    return False


def select(root: Node, selector: str) -> list:
    """Descendants of root matching a CSS selector (see the list of supported syntax above)."""
    groups = _compiled(selector)
    out = []
    for n in root.elements():
        for parts in groups:
            if _matches(n, parts, len(parts) - 1):
                out.append(n)
                break
    return out


def select_one(root: Node, selector: str):
    groups = _compiled(selector)
    for n in root.elements():
        if any(_matches(n, parts, len(parts) - 1) for parts in groups):
            return n
    return None
