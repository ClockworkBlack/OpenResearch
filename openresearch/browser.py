"""A private, throwaway browser for pages that need JavaScript, a click, a scroll or a search box.

Playwright drives headless Chromium (optional: `pip install playwright`, then
`python -m playwright install chromium`). It is built to give nothing away about the person or the
machine using it, and then to read the page as a person would see it:

- Every page gets a new browser with an empty profile that is deleted when it closes. No cookies,
  storage, cache or history carry over from one call to the next, and the host's own browsers and
  profiles are never touched.
- It looks like an ordinary Chromium and reveals nothing local: a common user agent without
  "Headless", client hints that agree with it, US English, UTC, a standard window and common hardware
  figures, so the host's timezone, language, core count and memory never reach a site.
- WebRTC is removed, because it can reveal local and public IP addresses even through a proxy.
  Service workers and downloads are refused, pop-ups are closed (one a step opened is followed in the
  main tab instead), and link-tracking pings and beacons are not sent.
- Requests to ad and tracking networks are dropped before they leave. Every request carries the
  Global Privacy Control signal. Cookie banners are answered "reject" where possible and never "accept".
- Every request the page makes, including its scripts' requests, passes the private-network guard, so a
  page cannot reach localhost or the local network. Content that arrives from a private address after a
  redirect is discarded. Pages open only where robots.txt allows.
- It reads and hands nothing over. It will not type into password, email, phone, payment or other
  personal-detail fields, or into sign-in forms, and a form that would POST to a new page is stopped.
  Two exceptions, both on the same site: a postback (ASP.NET and JSF sites page through tables,
  switch tabs and run their search by posting the page's state back to themselves), and a search
  form that posts the search terms a step typed into its search box (Drupal sites, georgia.gov among
  them, search that way). Neither is followed once a step typed into a message box (a comment or
  contact field), so a message is never sent.

It does not solve CAPTCHAs or bot checks, or hide that it is automated (`navigator.webdriver` stays
true). A site that refuses automated readers is reported as such.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from urllib.parse import parse_qs, unquote, urlsplit

from . import trace

VERBS = ("click", "type", "select", "scroll", "wait")
MAX_ACTIONS = 10
NOT_INSTALLED = "the browser is not installed (pip install playwright, then python -m playwright install chromium)"
SWITCHED_OFF = "the browser is switched off on this server (OPENRESEARCH_RENDER=never)"
BOT_CHECK = "the site blocks automated readers with a browser check"

# Ad, analytics and tracking networks. Requests from a page to these hosts and their subdomains are
# dropped (opening one of these sites itself still works). Only networks whose loss never hides an
# article are listed: consent managers, paywalls and the sites' own scripts are left alone.
TRACKERS = frozenset("""
google-analytics.com googletagmanager.com googletagservices.com doubleclick.net googlesyndication.com
googleadservices.com adservice.google.com 2mdn.net connect.facebook.net pixel.facebook.com an.facebook.com
scorecardresearch.com quantserve.com chartbeat.com chartbeat.net parsely.com parse.ly hotjar.com hotjar.io
fullstory.com mouseflow.com clarity.ms luckyorange.com crazyegg.com inspectlet.com segment.io cdn.segment.com
mixpanel.com amplitude.com heap.io heapanalytics.com kissmetrics.com nr-data.net omtrdc.net demdex.net
everesttech.net adnxs.com rubiconproject.com pubmatic.com openx.net criteo.com criteo.net taboola.com
outbrain.com amazon-adsystem.com adsrvr.org casalemedia.com indexww.com moatads.com doubleverify.com
adsafeprotected.com adform.net smartadserver.com teads.tv sharethrough.com 33across.com media.net
contextweb.com bidswitch.net lijit.com sovrn.com gumgum.com triplelift.com yieldmo.com rlcdn.com bluekai.com
krxd.net exelator.com agkn.com mathtag.com tapad.com crwdcntrl.net id5-sync.com liveintent.com
permutive.com permutive.app zeotap.com onetag-sys.com adroll.com bat.bing.com ads.linkedin.com
px.ads.linkedin.com snap.licdn.com analytics.tiktok.com ads-twitter.com analytics.twitter.com
ct.pinterest.com sc-static.net tr.snapchat.com mc.yandex.ru top-fwz1.mail.ru hm.baidu.com hs-analytics.net
""".split())

# Answers to a cookie banner that refuse everything optional, most specific first. Never "accept".
REJECT = (
    "reject all", "reject all cookies", "reject optional cookies", "reject non-essential cookies",
    "reject additional cookies", "reject cookies", "reject", "decline all", "decline all cookies",
    "decline optional cookies", "decline cookies", "decline", "deny all", "deny", "refuse all", "refuse",
    "disagree", "i do not accept", "do not accept", "only necessary", "only necessary cookies",
    "necessary only", "necessary cookies only", "use necessary cookies only", "allow only necessary cookies",
    "accept only necessary cookies", "only essential", "only essential cookies", "essential only",
    "essential cookies only", "use essential cookies only", "accept only essential cookies",
    "continue without accepting", "continue without agreeing", "continue without consent",
    "alle ablehnen", "optionale cookies ablehnen", "ablehnen", "nur notwendige cookies", "nur notwendige",
    "nur essenzielle cookies", "nur erforderliche cookies", "weiter ohne einwilligung",
    "tout refuser", "refuser tout", "refuser les cookies", "refuser", "continuer sans accepter",
    "rechazar todo", "rechazar todas", "rechazar cookies", "rechazar", "solo necesarias",
    "rifiuta tutto", "rifiuta tutti", "rifiuta", "continua senza accettare", "solo necessari",
    "alles weigeren", "alles afwijzen", "weigeren", "afwijzen", "alleen noodzakelijke cookies",
    "alleen noodzakelijk", "rejeitar tudo", "rejeitar todos", "rejeitar", "recusar tudo", "recusar",
    "odrzuć wszystkie", "odrzuć", "avvisa alla", "neka alla", "afvis alle", "avvis alle", "hylkää kaikki",
)

# Chromium settings: small enough for a 512 MB container, and nothing that phones home or leaks.
BROWSER_ARGS = [
    "--disable-dev-shm-usage", "--disable-gpu", "--no-first-run", "--no-zygote", "--renderer-process-limit=1",
    "--disable-extensions", "--disable-background-networking", "--disable-default-apps", "--disable-sync",
    "--mute-audio", "--js-flags=--max-old-space-size=192",
    "--no-pings", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--webrtc-ip-handling-policy=disable_non_proxied_udp", "--disable-breakpad", "--disable-component-update",
    "--disable-domain-reliability", "--disable-client-side-phishing-detection", "--metrics-recording-only",
    "--no-default-browser-check",
]
_SKIP_TYPES = frozenset(("image", "media", "font", "ping", "cspviolationreport", "beacon"))

# Runs in every frame before the page's own scripts.
_PRIVACY_JS = r"""(() => {
  const define = (obj, key, value) => {
    try { Object.defineProperty(obj, key, {get: () => value, configurable: true}); } catch (e) {}
  };
  define(Navigator.prototype, 'globalPrivacyControl', true);   // "do not sell or share"; the header says so too
  define(Navigator.prototype, 'hardwareConcurrency', 8);       // common figures, not this machine's
  define(Navigator.prototype, 'deviceMemory', 8);
  for (const name of ['RTCPeerConnection', 'webkitRTCPeerConnection', 'RTCDataChannel', 'RTCRtpSender',
                      'RTCRtpReceiver', 'RTCRtpTransceiver', 'RTCSessionDescription', 'RTCIceCandidate']) {
    try { delete window[name]; } catch (e) {}                   // WebRTC can reveal IP addresses
  }
  try { Navigator.prototype.sendBeacon = function () { return true; }; } catch (e) {}
  // links and forms that would open a new tab open in this one. (window.open is left alone: some sites
  // wait seconds when it is replaced; a pop-up is followed or closed by the browser code instead.)
  const sameTab = (e) => {
    const t = e.target, el = t && t.closest ? t.closest('a[target], area[target], form[target]') : null;
    if (el) el.target = '_self';
    if (t && t.form && t.form.target) t.form.target = '_self';
  };
  document.addEventListener('click', sameTab, true);
  document.addEventListener('submit', (e) => { if (e.target && e.target.target) e.target.target = '_self'; }, true);
})();"""

# The page's HTML with open shadow-DOM content (web components, as on MSN) copied in, which
# page.content() leaves out. The copies are removed again, so the page carries on unchanged.
_FLATTEN_SHADOW = """() => {
  const holders = [];
  const flatten = (root) => {
    root.querySelectorAll('*').forEach((el) => {
      if (el.shadowRoot) {
        flatten(el.shadowRoot);
        const holder = document.createElement('div');
        holder.setAttribute('data-shadow-root', '');
        holder.innerHTML = el.shadowRoot.innerHTML;
        el.appendChild(holder);
        holders.push(holder);
      }
    });
  };
  flatten(document);
  const html = '<!doctype html>' + document.documentElement.outerHTML;
  holders.forEach((h) => h.remove());
  return html;
}"""
# How much text the page shows, shadow DOM included: used to wait until a page has finished filling in.
_TEXT_LENGTH = """() => {
  let n = 0;
  const walk = (root) => {
    root.querySelectorAll('*').forEach((el) => { if (el.shadowRoot) { n += el.shadowRoot.textContent.length; walk(el.shadowRoot); } });
  };
  n += (document.body ? document.body.innerText.length : 0);
  walk(document);
  return n;
}"""
_SUMMARY = """() => [document.title || '', document.body ? document.body.innerText.length : 0,
                    document.body ? document.body.innerText.slice(0, 2000) : '']"""

# Presses the most refusing button of a cookie banner, in this frame and its open shadow roots. A
# button counts only inside something that looks like a consent box, or in a consent frame.
_REJECT_JS = r"""(phrases) => {
  const box = /consent|cookie|gdpr|privacy|cmp|onetrust|didomi|usercentrics|cookiebot|truste|quantcast|sp_message|osano|iubenda|klaro|tarteaucitron|borlabs|complianz|cookieyes|termly|axeptio/i;
  const consentFrame = window !== window.top && box.test(location.href);
  const norm = (s) => (s || '').replace(/\s+/g, ' ').trim().toLowerCase();
  const items = [];
  const collect = (root) => {
    root.querySelectorAll('button, [role=button], a, input[type=button], input[type=submit]').forEach((el) => {
      const t = norm(el.innerText || el.value || el.getAttribute('aria-label'));
      if (t && t.length <= 60) items.push([el, t]);
    });
    root.querySelectorAll('*').forEach((el) => { if (el.shadowRoot) collect(el.shadowRoot); });
  };
  collect(document);
  const inBox = (el) => {
    if (consentFrame) return true;
    for (let n = el, i = 0; n && i < 15; i++) {
      const cls = typeof n.className === 'string' ? n.className : '';
      const attrs = n.getAttribute ? (n.getAttribute('aria-label') || '') + ' ' + (n.getAttribute('data-testid') || '') : '';
      if (box.test((n.id || '') + ' ' + cls + ' ' + attrs)) return true;
      n = n.parentElement || (n.getRootNode && n.getRootNode().host) || null;
    }
    return false;
  };
  for (const exact of [true, false]) {
    for (const p of phrases) {
      for (const [el, t] of items) {
        if (exact ? t !== p : !t.startsWith(p + ' ')) continue;
        const r = el.getBoundingClientRect();
        if ((!r.width && !r.height) || !inBox(el)) continue;
        el.click();
        return t;
      }
    }
  }
  return '';
}"""

# What a field is, so personal-detail fields can be refused before anything is typed.
_FIELD_INFO = """(el) => {
  const form = el.form || (el.closest && el.closest('form'));
  const label = (el.labels && el.labels[0] ? el.labels[0].innerText : '') || el.getAttribute('aria-label') || '';
  return {type: (el.getAttribute('type') || el.tagName || '').toLowerCase(), autocomplete: el.getAttribute('autocomplete') || '',
          name: el.getAttribute('name') || '', id: el.id || '', label: label, placeholder: el.getAttribute('placeholder') || '',
          signin: !!(form && form.querySelector('input[type=password]')), role: el.getAttribute('role') || '',
          in_search: !!(el.closest && el.closest('[role=search], form[action*=search i], form[id*=search i], form[class*=search i]'))};
}"""

# Buttons, fields and dropdowns the page shows, for the caller's next step.
_CONTROLS_JS = r"""() => {
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim().slice(0, 60);
  const shown = (el) => {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none';
  };
  const label = (el) => clean((el.labels && el.labels[0] && el.labels[0].innerText) || el.getAttribute('aria-label') ||
                              el.getAttribute('placeholder') || el.getAttribute('title') || el.getAttribute('name') || '');
  const info = (el) => {
    const form = el.form || el.closest('form');
    return {type: (el.getAttribute('type') || el.tagName).toLowerCase(), autocomplete: el.getAttribute('autocomplete') || '',
            name: el.getAttribute('name') || '', id: el.id || '', label: label(el), placeholder: el.getAttribute('placeholder') || '',
            signin: !!(form && form.querySelector('input[type=password]'))};
  };
  const out = [], seen = new Set();
  const add = (kind, name, extra) => {
    const key = kind + '|' + name;
    if (!name || seen.has(key)) return;
    seen.add(key);
    out.push([kind, name, extra || '']);
  };
  const skip = ['button', 'submit', 'reset', 'image', 'checkbox', 'radio', 'range', 'color', 'file', 'hidden',
                'password', 'email', 'tel'];
  for (const el of document.querySelectorAll('button, [role=button], [role=tab], summary, input, select, textarea')) {
    if (out.length >= 40) break;
    if (!shown(el)) continue;
    const tag = el.tagName.toLowerCase(), type = (el.getAttribute('type') || '').toLowerCase();
    if (tag === 'select') {
      add('dropdown', label(el), [...el.options].slice(0, 8).map((o) => clean(o.label)).filter(Boolean).join(', '));
    } else if (tag === 'textarea' || (tag === 'input' && !skip.includes(type))) {
      add(type === 'search' || el.getAttribute('role') === 'searchbox' ? 'search box' : 'field', label(el), info(el));
    } else if (tag !== 'input' || ['button', 'submit'].includes(type)) {
      add('button', clean(el.getAttribute('aria-label') || el.innerText || el.value || el.getAttribute('title')));
    }
  }
  return out;
}"""

_CHALLENGE = re.compile(r"just a moment|attention required|verify(?:ing)? (?:that )?you are (?:a )?human|are you a robot|"
                        r"unusual traffic|captcha|press (?:&|and) hold|checking (?:if the site connection is secure|"
                        r"your browser)|enable javascript and cookies|access denied|request blocked|"
                        r"pardon our interruption", re.I)
_PERSONAL_AUTOCOMPLETE = re.compile(
    r"\b(?:name|honorific-\w+|given-name|additional-name|family-name|nickname|username|new-password|"
    r"current-password|one-time-code|street-address|address-line\d|address-level\d|postal-code|cc-[\w-]+|"
    r"transaction-[\w-]+|bday(?:-\w+)?|sex|tel(?:-[\w-]+)?|email|impp|webauthn)\b")
# Matched against a field's name, id, label and placeholder split into words, so "user_email" and
# "billingPhone" count but a "Search phones" box does not.
_PERSONAL_NAME = re.compile(r"\bpass ?(?:word|wd|code)\b|\be ?mail\b|\bphone(?: number)?\b|\bmobile ?number\b|\btel\b|"
                            r"\bcard ?(?:number|no)\b|\bcvv\b|\bcvc\b|\bsecurity ?code\b|\biban\b|\bssn\b|"
                            r"\bsocial ?security\b|\bdate ?of ?birth\b|\bbirthday\b|\blog ?in\b|\buser ?name\b")

_slots: dict = {}
_slots_lock = threading.Lock()


def available() -> bool:
    try:
        import playwright  # type: ignore  # noqa: F401
        return True
    except ImportError:
        return False


# ------------------------------------------------------------------ pure helpers (tested offline)

def is_tracker(host: str) -> bool:
    parts = (host or "").lower().rstrip(".").split(".")
    return any(".".join(parts[i:]) in TRACKERS for i in range(len(parts) - 1))


def _site(host: str) -> str:
    host = (host or "").lower().rstrip(".")
    if ":" in host or host.replace(".", "").isdigit():      # an IP address is a site of its own
        return host
    return ".".join(host.split(".")[-2:])


# The page's own state, posted back to it: how ASP.NET WebForms and JSF pages page through a table,
# switch a tab, sort or search (form-encoded, or multipart with name="...").
_POSTBACK = re.compile(r'(?:^|&|name=")(?:__EVENTTARGET|__VIEWSTATE|[^=&"]*(?:javax|jakarta)\.faces\.ViewState[^=&"]*)(?:=|")')
_MESSAGE_NAME = re.compile(r"\b(?:comments?|message|messages|feedback|review|reply|replies|subject|notes?|"
                           r"question|enquiry|inquiry|description|post ?body|your ?text)\b")
_SEARCHY = re.compile(r"\b(?:search|find|query|q|keywords?|look ?up|filter)\b")


def is_postback(body: str) -> bool:
    """A form post that carries an ASP.NET or JSF page's view state back to it."""
    return bool(_POSTBACK.search(body or ""))


def carries(body: str, terms: str) -> bool:
    """The post sends these search terms as one of its fields (form-encoded or multipart)."""
    if not terms or not body:
        return False
    try:
        if terms in (v for vs in parse_qs(body, keep_blank_values=True).values() for v in vs):
            return True
    except Exception:
        pass
    return f"\r\n\r\n{terms}\r\n" in body


def search_field(info: dict) -> bool:
    """A site's own search box: typed search terms may be posted to the site."""
    words = " ".join(str(info.get(k) or "") for k in ("name", "id", "label", "placeholder"))
    words = re.sub(r"[\W_]+", " ", re.sub(r"([a-z])([A-Z])", r"\1 \2", words)).lower()
    return (str(info.get("type") or "").lower() == "search" or info.get("role") == "searchbox"
            or bool(info.get("in_search")) or bool(_SEARCHY.search(words)))


def message_field(info: dict) -> bool:
    """A box for writing to the site (a comment, a contact message) rather than for searching it."""
    words = " ".join(str(info.get(k) or "") for k in ("name", "id", "label", "placeholder"))
    words = re.sub(r"[\W_]+", " ", re.sub(r"([a-z])([A-Z])", r"\1 \2", words)).lower()
    if _SEARCHY.search(words):
        return False
    return str(info.get("type") or "").lower() == "textarea" or bool(_MESSAGE_NAME.search(words))


def refuse_field(info: dict) -> str:
    """Why `browse` must not type into a field ('' when it may): it never signs in or gives personal details."""
    kind = str(info.get("type") or "").lower()
    if kind in ("password", "email", "tel", "file"):
        return f"it is a{'n' if kind[0] in 'aeiou' else ''} {kind} field"
    if info.get("signin"):
        return "it is part of a sign-in form"
    if _PERSONAL_AUTOCOMPLETE.search(str(info.get("autocomplete") or "").lower()):
        return "it asks for personal details"
    words = " ".join(str(info.get(k) or "") for k in ("name", "id", "label", "placeholder"))
    words = re.sub(r"[\W_]+", " ", re.sub(r"([a-z])([A-Z])", r"\1 \2", words)).lower()
    if _PERSONAL_NAME.search(words):
        return "it asks for personal details"
    return ""


def plain_user_agent(version: str) -> str:
    """The user agent an ordinary Chromium of this version sends on this kind of system (no "Headless")."""
    major = (version or "").split(".")[0] or "0"
    if sys.platform == "darwin":
        system = "Macintosh; Intel Mac OS X 10_15_7"
    elif sys.platform.startswith("win"):
        system = "Windows NT 10.0; Win64; x64"
    else:
        system = "X11; Linux x86_64"
    return f"Mozilla/5.0 ({system}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"


def client_hints(version: str) -> dict:
    """Client hints that agree with plain_user_agent: brand "Chromium" plus the "Not A Brand" entry
    Chromium itself derives from its major version, without the "HeadlessChrome" brand."""
    major = (version or "").split(".")[0] or "0"
    seed = int(major) if major.isdigit() else 0
    chars = " (:-./);=?_"
    grease = {"brand": f"Not{chars[seed % 11]}A{chars[(seed + 1) % 11]}Brand", "version": ("8", "99", "24")[seed % 3]}
    brands = [grease, {"brand": "Chromium", "version": major}]
    if seed % 2:
        brands.reverse()
    full = [{"brand": b["brand"], "version": version if b["brand"] == "Chromium" else b["version"] + ".0.0.0"}
            for b in brands]
    platform = "macOS" if sys.platform == "darwin" else "Windows" if sys.platform.startswith("win") else "Linux"
    return {"brands": brands, "fullVersionList": full, "platform": platform, "platformVersion": "",
            "architecture": "x86", "model": "", "mobile": False, "bitness": "64", "wow64": False}


def parse_actions(actions) -> list:
    """Check and normalize `browse` actions. Raises ValueError saying what is wrong."""
    if actions in (None, "", []):
        return []
    if isinstance(actions, str) and actions.strip()[:1] in ("[", "{"):   # some clients send JSON as text
        try:
            actions = json.loads(actions)
        except ValueError:
            pass
    if isinstance(actions, (str, dict)):
        actions = [actions]
    if not isinstance(actions, list):
        raise ValueError('actions must be a list, e.g. [{"click": "Load more"}]')
    if len(actions) > MAX_ACTIONS:
        raise ValueError(f"at most {MAX_ACTIONS} actions per call")
    out = []
    for i, a in enumerate(actions, 1):
        if isinstance(a, str):
            a = {"click": a}
        if not isinstance(a, dict):
            raise ValueError(f'action {i} must be an object such as {{"click": "Load more"}}')
        verbs = [v for v in VERBS if v in a]
        if len(verbs) != 1:
            raise ValueError(f"action {i} needs exactly one of {', '.join(VERBS)} (got {', '.join(sorted(a)) or 'none'})")
        verb, value = verbs[0], a[verbs[0]]
        extra = set(a) - {verb, "into", "submit"}
        if extra or ("into" in a and verb not in ("type", "select")) or ("submit" in a and verb != "type"):
            raise ValueError(f"action {i}: {', '.join(sorted(extra or set(a) - {verb}))} does not go with {verb}")
        if verb == "scroll":
            try:
                n = 1 if value in (True, None, "") else int(value)
            except (TypeError, ValueError):
                raise ValueError(f"action {i}: scroll takes a number of screens") from None
            out.append({"scroll": max(1, min(n, 20))})
            continue
        if verb == "wait":
            if isinstance(value, bool) or value in (None, ""):
                raise ValueError(f"action {i}: wait takes text to wait for, or a number of seconds")
            if isinstance(value, (int, float)) or re.fullmatch(r"\s*\d+(?:\.\d+)?\s*", str(value)):
                out.append({"wait": min(float(value), 10.0)})
            else:
                out.append({"wait": str(value).strip()[:200]})
            continue
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"action {i}: {verb} needs text")
        step = {verb: value.strip()[:500]}
        if verb in ("type", "select") and str(a.get("into") or "").strip():
            step["into"] = str(a["into"]).strip()[:200]
        if verb == "type":
            step["submit"] = bool(a.get("submit", True))
        out.append(step)
    return out


def describe(step: dict) -> str:
    if "click" in step:
        return f'click "{step["click"]}"'
    if "type" in step:
        where = f' into "{step["into"]}"' if step.get("into") else ""
        return f'type "{step["type"]}"{where}' + (" and press Enter" if step.get("submit", True) else "")
    if "select" in step:
        return f'choose "{step["select"]}"' + (f' in "{step["into"]}"' if step.get("into") else "")
    if "scroll" in step:
        return f"scroll {step['scroll']} screen{'s' if step['scroll'] != 1 else ''}"
    w = step.get("wait")
    return f"wait {w:g}s" if isinstance(w, float) else f'wait for "{w}"'


def format_controls(controls: list) -> str:
    """One line per kind: what the caller can click, type into or choose on its next call."""
    groups: dict = {}
    for kind, name, extra in controls:
        groups.setdefault(kind, []).append(f'"{name}"' + (f" ({extra})" if extra else ""))
    groups = {k: v for k, v in groups.items() if v}
    names = {"button": "Buttons", "search box": "Search boxes", "field": "Fields", "dropdown": "Dropdowns"}
    lines = [f"{names.get(k, k)}: " + ", ".join(v) for k, v in groups.items()]
    return "Controls on this page (for browse actions):\n" + "\n".join("- " + ln for ln in lines) if lines else ""


# ------------------------------------------------------------------ the browser

@dataclass
class Visit:
    url: str                     # where the browser ended up
    html: str = ""
    status: int = 0
    content_type: str = ""
    error: str = ""
    not_html: bool = False       # the address is a file or data, not a web page: read it without the browser
    consent: str = ""            # the button pressed on a cookie banner
    steps: list = field(default_factory=list)
    complete: bool = True        # every action ran and worked
    controls: list = field(default_factory=list)


class _Guard:
    """Decides, request by request, what the page may load, and counts what it stopped."""

    def __init__(self, f, styles: bool):
        self.f = f
        self.skip = _SKIP_TYPES if styles else _SKIP_TYPES | {"stylesheet"}
        self.site = ""                     # the page being read: its own requests are never "trackers"
        self.allow_post_until = 0.0        # a cookie banner's "reject" may post a form
        self.wrote = False                 # a step typed into a message box: no postback is followed after it
        self.searched = ""                 # what a step typed into a search box: a post that sends it is a search
        self.postbacks = 0
        self.stopped = Counter()
        self.robots: list = []             # page addresses robots.txt does not allow
        self.tainted = ""                  # something arrived from a private address after a redirect
        self.inflight: set = set()
        self.popups: list = []
        self.opened = ""                   # where the newest pop-up was going (it is stopped before it loads)
        self.page = None                   # the main tab
        self._hosts: dict = {}

    def _blocked_host(self, url: str) -> str:
        s = urlsplit(url)
        key = (s.scheme, s.hostname)
        if key not in self._hosts:
            self._hosts[key] = self.f.check_url(url)
        return self._hosts[key]

    def verdict(self, url: str, kind: str, navigation: bool, top: bool, method: str, main: bool = True,
                body: str = "") -> str:
        """'' to let a request through, else the reason it is stopped. `top`: a tab's own page rather
        than a frame in it; `main`: the main tab rather than a pop-up; `body`: what a POST sends."""
        if self._blocked_host(url):
            return "private"
        if top and navigation and not main:   # a pop-up: noted, and opened in the main tab if a step asked for it
            self.opened = url
            return "popup"
        if top and navigation:
            posted = False
            if method not in ("GET", "HEAD") and time.monotonic() > self.allow_post_until:
                if (self.wrote or _site(urlsplit(url).hostname) != self.site
                        or not (is_postback(body) or carries(body, self.searched))):
                    return "form"
                posted = True
            if self.f.cfg.respect_robots and not self.f.allowed(url):
                self.robots.append(url)
                return "robots"
            self.postbacks += posted
            self.site = _site(urlsplit(url).hostname)
            return ""
        if kind in self.skip and not navigation:
            return "media"
        host = urlsplit(url).hostname or ""
        if self.f.cfg.browser_block_trackers and is_tracker(host) and _site(host) != self.site:
            return "tracker"
        return ""

    def route(self, route, *_):
        try:
            req = route.request
            navigation = req.is_navigation_request()
            try:
                top = req.frame.parent_frame is None
                main = req.frame.page is self.page
            except Exception:              # no frame yet: a navigation like that is a new tab opening
                top, main = navigation, False
            body = ""
            if navigation and req.method == "POST":
                try:
                    body = (req.post_data_buffer or b"")[:200000].decode("utf-8", "replace")
                except Exception:
                    pass
            why = self.verdict(req.url, req.resource_type, navigation, top, req.method, main, body)
            if why:
                self.stopped[why] += 1
                return route.abort("blockedbyclient")
            return route.continue_()
        except Exception:
            try:
                route.abort()
            except Exception:
                pass

    def websocket(self, ws, *_):
        url = ws.url
        if self._blocked_host("http" + url[2:] if url.startswith("ws") else url):
            self.stopped["private"] += 1
            return ws.close()
        ws.connect_to_server()

    def popup(self, page):
        if page is not self.page:
            self.popups.append(page)

    def close_popups(self) -> str:
        """Close every pop-up; returns the web address the newest one was going to, if any."""
        for p in self.popups:
            try:
                p.close()
            except Exception:
                pass
        url, self.popups, self.opened = self.opened, [], ""
        return url

    def started(self, req):
        self.inflight.add(req)

    def ended(self, req):
        self.inflight.discard(req)

    def response(self, resp):
        if not self.tainted and self._blocked_host(resp.url):
            self.tainted = resp.url


def _ms(seconds: float) -> int:
    return int(seconds * 1000)


def _why(e: Exception) -> str:
    first = (str(e).splitlines() or [""])[0]
    return f"browser failed: {type(e).__name__}: {first[:200]}"


def _slot(concurrency: int):
    n = max(1, concurrency)
    with _slots_lock:
        return _slots.setdefault(n, threading.BoundedSemaphore(n))


def _launch(p):
    kw = {"headless": True, "args": list(BROWSER_ARGS)}
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if proxy:                              # the same proxy as plain requests; Chromium wants its login apart
        s = urlsplit(proxy if "://" in proxy else "http://" + proxy)
        kw["proxy"] = {"server": f"{s.scheme}://{s.hostname}" + (f":{s.port}" if s.port else ""),
                       "bypass": os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""}
        if s.username:
            kw["proxy"].update(username=unquote(s.username), password=unquote(s.password or ""))
    try:
        return p.chromium.launch(**kw)
    except Exception:
        return p.chromium.launch(channel="chrome", **kw)


def _settle(page, guard: _Guard, seconds: float, patient: bool = True) -> int:
    """Wait until requests have finished and the page's text stops growing, at most `seconds`.
    Returns the text length. Scripts often keep filling a page in after the network goes quiet, and a
    page that has only a "Loading..." line so far is given longer (`patient`) before it counts as done."""
    start = time.monotonic()
    budget = trace.clamp(seconds, 1)
    last, steady = -1, 0
    while time.monotonic() - start < budget:
        page.wait_for_timeout(300)
        try:
            n = page.evaluate(_TEXT_LENGTH)
        except Exception:                  # a new page is loading
            last, steady = -1, 0
            continue
        quiet = not guard.inflight or time.monotonic() - start > budget / 2   # some pages never go quiet
        steady = steady + 1 if n == last and quiet else 0
        last = n
        if steady >= (6 if patient and n <= 500 else 3):
            break
    return max(last, 0)


def _quiet(page, guard: _Guard, seconds: float):
    """Wait, at most `seconds`, until no request has been open for a moment."""
    until, calm = time.monotonic() + trace.clamp(seconds, 0.5), 0
    while time.monotonic() < until and calm < 2:
        page.wait_for_timeout(200)
        calm = calm + 1 if not guard.inflight else 0


def _walled(page) -> bool:
    """A bot wall whose message is in a frame or a script, so the page's own text says nothing."""
    from .fetch import BLOCK_PAGE
    try:
        return bool(BLOCK_PAGE.search(page.content()[:50000]))
    except Exception:
        return False


def _text_length(page) -> int:
    try:
        return page.evaluate(_TEXT_LENGTH)
    except Exception:
        return 0


def _reject_cookies(page, guard: _Guard) -> str:
    """Answer a cookie banner with its most refusing button; returns that button's text."""
    for frame in [page.main_frame] + [fr for fr in page.frames if fr is not page.main_frame][:12]:
        try:
            guard.allow_post_until = time.monotonic() + 6     # some consent pages post the answer
            hit = frame.evaluate(_REJECT_JS, list(REJECT))
        except Exception:
            continue
        if hit:
            _settle(page, guard, 6)
            return hit
    guard.allow_post_until = 0.0
    return ""


def _first_visible(locators):
    for loc in locators:
        try:
            shown = loc.filter(visible=True)
            if shown.count():
                return shown.first
        except Exception:                  # e.g. the text is not a valid CSS selector
            continue
    return None


_CLICK_ROLES = ("button", "link", "tab", "menuitem", "option", "checkbox", "radio", "switch", "treeitem")


def _clickable(page, target: str):
    return _first_visible([page.get_by_role(r, name=target, exact=True) for r in _CLICK_ROLES]
                          + [page.get_by_text(target, exact=True)]
                          + [page.get_by_role(r, name=target) for r in ("button", "link", "tab")]
                          + [page.get_by_text(target), page.locator(target)])


def _field(page, into: str, select: bool = False):
    if into:
        return _first_visible([page.get_by_label(into, exact=True), page.get_by_placeholder(into, exact=True),
                               page.get_by_role("combobox" if select else "searchbox", name=into),
                               page.get_by_role("listbox" if select else "textbox", name=into),
                               page.get_by_label(into), page.get_by_placeholder(into), page.locator(into)])
    if select:
        return None
    plain = ":not([type=hidden]):not([type=submit]):not([type=button]):not([type=checkbox]):not([type=radio])"
    return _first_visible([page.get_by_role("searchbox"), page.locator("input[type=search]"),
                           page.locator(", ".join(f"input[name={n}]{plain}" for n in
                                                  ("q", "query", "search", "s", "keywords", "k", "term", "text"))),
                           page.locator(f"[role=search] input{plain}, form[action*=search] input{plain}"),
                           page.locator("input[type=text], input:not([type])")])


def _click(page, guard, target):
    el = _clickable(page, target)
    if el is None:
        return False, "not found on the page"
    try:
        el.click(timeout=_ms(trace.clamp(5, 1)))
    except Exception:                      # covered by an overlay, or never "stable": click it directly
        el.evaluate("(e) => e.click()")
    return None


def _type(page, guard, step):
    into = step.get("into", "")
    el = _field(page, into)
    if el is None:
        return False, f'no field "{into}" on the page' if into else "no search box on the page"
    info = el.evaluate(_FIELD_INFO)
    why = refuse_field(info)
    if why:
        return False, f"refused: {why} (browse never signs in or types personal details)"
    if message_field(info):                # typing is fine; sending it to the site is not
        guard.wrote = True
    guard.searched = step["type"] if search_field(info) and not guard.wrote else ""
    el.fill(step["type"], timeout=_ms(trace.clamp(5, 1)))
    if step.get("submit", True):
        el.press("Enter", timeout=_ms(trace.clamp(5, 1)))
    return None


def _select(page, guard, step):
    choice, into = step["select"], step.get("into", "")
    el = _field(page, into, select=True)
    if el is None and not into:            # no field named: the first dropdown that offers this option
        lists = page.locator("select").filter(visible=True)
        for i in range(min(lists.count(), 20)):
            labels = lists.nth(i).evaluate("(e) => [...e.options].map((o) => o.label.trim().toLowerCase())")
            if choice.lower() in labels:
                el = lists.nth(i)
                break
    if el is None:
        return False, f'no dropdown "{into}" on the page' if into else f'no dropdown offers "{choice}"'
    try:
        el.select_option(label=choice, timeout=_ms(trace.clamp(4, 1)))
    except Exception:
        try:
            el.select_option(value=choice, timeout=_ms(trace.clamp(2, 1)))
        except Exception:
            return False, f'"{choice}" is not one of its options'
    return None


def _scroll(page, guard, screens):
    page.mouse.move(640, 400)
    for _ in range(screens):
        if trace.remaining(99) < 6:
            break
        height = page.evaluate("document.documentElement.scrollHeight")
        page.mouse.wheel(0, 720)
        page.wait_for_timeout(250)
        _quiet(page, guard, 3)
        at_end = page.evaluate("innerHeight + scrollY >= document.documentElement.scrollHeight - 2")
        if at_end and page.evaluate("document.documentElement.scrollHeight") == height:
            break                          # the bottom, and nothing more loaded
    return None


def _wait(page, guard, what):
    if isinstance(what, float):
        page.wait_for_timeout(_ms(min(what, max(trace.remaining(99) - 5, 0))))
        return None
    el = None
    until = time.monotonic() + trace.clamp(10, 1)
    while el is None and time.monotonic() < until:
        el = _first_visible([page.get_by_text(what), page.locator(what)])
        if el is None:
            page.wait_for_timeout(400)
    return None if el is not None else (False, "did not appear within 10s")


_ACTIONS = {"click": _click, "type": _type, "select": _select, "scroll": _scroll, "wait": _wait}


def _act(page, guard: _Guard, step: dict) -> tuple:
    verb = next(v for v in VERBS if v in step)
    url0, before = page.url, _text_length(page)
    robots0, forms0 = len(guard.robots), guard.stopped["form"]
    guard.close_popups()
    try:
        failed = _ACTIONS[verb](page, guard, step if verb in ("type", "select") else step[verb])
        if not failed and verb in ("click", "type"):
            page.wait_for_timeout(300)
            opened = guard.close_popups()
            if opened and opened != page.url:          # it opened a new tab: read that page here instead
                page.goto(opened, wait_until="domcontentloaded", timeout=_ms(trace.clamp(guard.f.cfg.timeout, 2)))
    except Exception as e:
        if len(guard.robots) > robots0:
            return False, f"stopped: robots.txt does not allow {guard.robots[-1]}"
        return False, "failed (" + _why(e).removeprefix("browser failed: ") + ")"
    if failed:
        return failed
    after = _settle(page, guard, 8, patient=page.url != url0) if verb != "wait" else _text_length(page)
    if len(guard.robots) > robots0:
        return False, f"stopped: robots.txt does not allow {guard.robots[-1]}"
    if guard.stopped["form"] > forms0:
        return False, ("stopped: that form would send the typed message to the site, and browse never sends "
                       "messages" if guard.wrote else "stopped: that form would post data to the site, and browse "
                       "only reads")
    if page.url != url0:
        return True, f"done, now at {page.url}"
    if after != before:
        return True, f"done, page text {before:,} -> {after:,} characters"
    return True, "done, the page text did not change"


def visit(f, url: str, actions: list = (), *, styles: bool = False, controls: bool = False) -> Visit:
    """Open `url` in a fresh private browser, answer the cookie banner, run `actions`, and return the
    page's HTML (shadow DOM included). Never raises: problems come back in .error."""
    v = Visit(url=url)
    if not available():
        v.error = NOT_INSTALLED
        return v
    from playwright.sync_api import sync_playwright  # type: ignore
    slot = _slot(f.cfg.render_concurrency)
    if not slot.acquire(timeout=max(trace.remaining(30) - 8, 0.1)):
        v.error = ("skipped: the browser was busy with another page until time ran short (one page at a time "
                   "on this server); ask for this page on its own")
        return v
    guard, t0 = _Guard(f, styles), time.monotonic()
    try:
        with sync_playwright() as p:
            browser = _launch(p)
            try:
                _run(f, browser, guard, v, url, actions, controls)
            finally:
                browser.close()
    except Exception as e:
        v.error = v.error or _why(e)
    finally:
        slot.release()
    if guard.tainted:                      # whatever came from a private address must not be returned
        v.html, v.controls, v.error = "", [], f"blocked: the page reached a private-network address ({guard.tainted})"
    trace.event("browser", url=url, ms=int((time.monotonic() - t0) * 1000), actions=len(actions),
                consent=v.consent, **({"note": v.error} if v.not_html else {"error": v.error}),
                **({"postbacks": guard.postbacks} if guard.postbacks else {}),
                **{f"stopped_{k}": n for k, n in guard.stopped.items()})
    return v


def _run(f, browser, guard: _Guard, v: Visit, url: str, actions: list, want_controls: bool):
    ua = f.cfg.browser_user_agent or plain_user_agent(browser.version)
    ctx = browser.new_context(
        user_agent=ua, locale="en-US", timezone_id="UTC", viewport={"width": 1280, "height": 800},
        screen={"width": 1920, "height": 1080}, device_scale_factor=1, color_scheme="light",
        accept_downloads=False, service_workers="block", extra_http_headers={"Sec-GPC": "1"})
    ctx.add_init_script(_PRIVACY_JS)
    ctx.route("**/*", trace.bind(guard.route))
    if hasattr(ctx, "route_web_socket"):
        ctx.route_web_socket(re.compile(r".*"), trace.bind(guard.websocket))
    page = guard.page = ctx.new_page()
    ctx.on("page", guard.popup)
    page.on("request", guard.started)
    page.on("requestfinished", guard.ended)
    page.on("requestfailed", guard.ended)
    page.on("response", guard.response)
    if not f.cfg.browser_user_agent:       # Playwright would still announce "HeadlessChrome" in client hints
        try:
            ctx.new_cdp_session(page).send("Emulation.setUserAgentOverride", {
                "userAgent": ua, "acceptLanguage": "en-US", "userAgentMetadata": client_hints(browser.version)})
        except Exception:
            pass
    try:
        resp = page.goto(url, wait_until="domcontentloaded", timeout=_ms(trace.clamp(f.cfg.timeout, 2)))
    except Exception as e:
        if guard.robots:
            v.error = "disallowed by the site's robots.txt"
        elif guard.stopped["private"] and "BLOCKED_BY_CLIENT" in str(e):
            v.error = "redirect to a private-network address blocked"
        elif "Download is starting" in str(e) or "ERR_ABORTED" in str(e):
            v.error, v.not_html = "not a web page (the address is a file download)", True
        else:
            v.error = _why(e)
        return
    if resp is not None:
        v.status = resp.status
        v.content_type = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
        if v.content_type and "html" not in v.content_type:
            v.error, v.not_html = f"not a web page ({v.content_type})", True
            return
    _settle(page, guard, 14)
    v.consent = _reject_cookies(page, guard)
    kept = None                            # the page before a step whose new page was stopped
    for i, step in enumerate(actions, 1):
        if trace.remaining(99) < 6:
            v.steps.append(f"{i}. {describe(step)}: skipped, the call's time limit was near")
            v.complete = False
            break
        before = _capture(page, want_controls) if ("click" in step or "type" in step) else None
        ok, what = _act(page, guard, step)
        v.steps.append(f"{i}. {describe(step)}: {what}")
        if not ok:
            v.complete = False
            kept = before if what.startswith("stopped") else None
            break
    if kept is None:
        try:
            title, length, sample = page.evaluate(_SUMMARY)
        except Exception:
            title, length, sample = "", 0, ""
        if length < 1500 and (_CHALLENGE.search(f"{title} {sample}") or _walled(page)):
            v.error = BOT_CHECK
            return
    guard.close_popups()
    v.url, v.html, v.controls = kept or _capture(page, want_controls)
    try:                                   # let pending request handlers finish quietly
        ctx.unroute_all(behavior="ignoreErrors")
    except Exception:
        pass


def _capture(page, want_controls: bool) -> tuple:
    """(url, html, controls) of the page as it is now."""
    try:
        html = page.evaluate(_FLATTEN_SHADOW)
    except Exception:
        html = page.content()
    controls = []
    if want_controls:
        try:
            controls = [(kind, name, "" if isinstance(extra, dict) else extra)
                        for kind, name, extra in page.evaluate(_CONTROLS_JS)
                        if not (isinstance(extra, dict) and refuse_field(extra))]
        except Exception:
            controls = []
    return page.url, html, controls


def render(f, url: str) -> tuple:
    """(HTML of the page after its scripts have run, '') or (None, why not); the reason is logged too."""
    v = visit(f, url)
    if v.error or not v.html:
        why = v.error or "the browser returned no page"
        trace.event("render", url=url, error=why)
        return None, why
    return v.html, ""
