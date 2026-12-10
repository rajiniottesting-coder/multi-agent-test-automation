"""Thin Playwright layer for the inventory tools (backlog 3.1).

Deliberately minimal: it drives the browser and returns plain data structures to
the pure logic in `introspect.py`. Nothing here is tied to any one application.
It captures native controls, custom widgets (ARIA role / tabindex /
contenteditable), elements inside iframes (tagged with a `frame` field and a
frame-chain selector), and open shadow DOM. Requires a Playwright browser:

    pip install playwright
    playwright install chromium
"""

from __future__ import annotations

import logging
import os

from contextlib import contextmanager
from typing import Iterator, Optional

from inventory_tools.introspect import COVER_ATTR, SHARED_ATTR, TEST_ID_ATTRS, FRAME_DELIM, INVALID

logger = logging.getLogger(__name__)

# Generic, app-agnostic login-field defaults (by input type/role, not by name).
# NOTE on `input[type='text']`: a CSS attribute selector matches the ATTRIBUTE,
# not the effective type. An input rendered as <input name="username"> with no
# `type` at all defaults to text in the browser but does NOT match
# input[type='text']. Several frameworks emit inputs that way, so relying on
# the type attribute alone makes auto-detection time out on a form that is
# perfectly ordinary.
DEFAULT_USERNAME_SELECTOR = (
    "input[type='email'], input[type='text'], "
    "input:not([type]):not([type='password'])"
)
DEFAULT_PASSWORD_SELECTOR = "input[type='password']"
DEFAULT_SUBMIT_SELECTOR = "button[type='submit'], input[type='submit']"

# Tried IN ORDER when the caller does not pass an explicit selector. A single
# comma-joined selector is not enough: `.first` then picks by DOM order rather
# than by how trustworthy the match is, so a stray search box above the form
# would win over the real username field.
_USERNAME_CANDIDATES = (
    "input[name='username']",
    "input[name*='user' i]",
    "input[name*='email' i]",
    "input[id*='user' i]",
    "input[placeholder*='user' i]",
    "input[type='email']",
    "input[type='text']",
    "input:not([type]):not([type='password'])",
)
_PASSWORD_CANDIDATES = (
    "input[type='password']",
    "input[name='password']",
    "input[name*='pass' i]",
)
_SUBMIT_CANDIDATES = (
    "button[type='submit']",
    "input[type='submit']",
    "button:has-text('Login')",
    "button:has-text('Sign in')",
)


def _first_matching(page, explicit: Optional[str], candidates: tuple,
                    what: str) -> Optional[str]:
    """First selector that matches something on the page, or None.

    An explicit selector from the caller is used as-is - if it does not match,
    that is worth failing on rather than silently guessing past it.
    """
    if explicit:
        return explicit
    for sel in candidates:
        try:
            if page.locator(sel).count() > 0:
                logger.info(f"  detected {what} field: {sel}")
                return sel
        except Exception:
            continue
    logger.warning(f"  could not find a {what} field. Tried: {', '.join(candidates)}")
    return None


def _match_selector(test_attrs: tuple) -> str:
    """CSS matcher for interactive/tagged elements, incl. custom widgets.

    Includes `[id]` so id-bearing custom widgets and drag-drop targets are
    fetched; the pure-logic `_is_capturable` then keeps only those with a
    non-generated id (framework-generated ids are filtered out there).
    """
    attr_sel = ",".join(f"[{a}]" for a in test_attrs)
    return ("input,button,select,textarea,a,[role],[tabindex],[contenteditable],[id],"
            + attr_sel)


def _collect_js(test_attrs: tuple) -> str:
    """DOM-snapshot JS that also pierces OPEN shadow roots (recursive walk)."""
    # Raw string: the JavaScript regex `\s` must reach the page as written
    # (a plain string made it an invalid Python escape - a SyntaxWarning now,
    # an error in later Python versions).
    return r"""
() => {
  const out = [];
  const SEL = '__SEL__';
  // `inheritedThirdParty` carries the flag DOWN through shadow boundaries.
  // el.closest() stops at a shadow root, so an element inside an ad frame's
  // shadow DOM cannot see the ad container that hosts it - which is how eight
  // selectors rooted at an ad iframe host reached a draft as normal elements.
  function walk(root, inheritedThirdParty) {
    const nodes = root.querySelectorAll('*');
    for (const el of nodes) {
      if (el.matches && el.matches(SEL)) {
        // A hidden form token is never something a test interacts with, and
        // its `value` is regenerated every request. Capturing one produced an
        // element literally named `uoeuu_hosiv72w_tpod_v2f_input` - a locator
        // keyed to a CSRF nonce, guaranteed stale on the next page load.
        if (el.tagName === 'INPUT' && el.type === 'hidden') continue;

        // THIRD-PARTY EMBEDS. Ad and widget networks inject links whose text
        // is rotated per impression, so every one is stale by the next page
        // load and none is part of the application under test.
        //
        // FLAGGED, NOT DROPPED. The container list below is a heuristic about
        // the web in general, not a fact about any one app, so it can be wrong
        // in both directions - it may miss a network, or catch a real element
        // that happens to sit in a similarly-named div. Silently deleting on a
        // guess would hide both mistakes. The draft surfaces these for a human
        // to delete, which is the same contract as _unstable_selectors and
        // _ambiguous_selectors already use.
        const thirdParty = inheritedThirdParty || !!el.closest(
          '.adsbygoogle, ins.adsbygoogle, [id^="google_ads"], [id^="aswift"], ' +
          '[id^="div-gpt-ad"], [class*="adsbygoogle"], [data-ad-client], ' +
          '[data-ad-slot], [id^="carbonads"], [class*="taboola"], [class*="outbrain"]'
        );
        const attrs = {};
        for (const a of el.attributes) attrs[a.name] = a.value;
        out.push({
          tag: el.tagName.toLowerCase(),
          attrs,
          // `value` is deliberately NOT a fallback for text. For an <input> it
          // is RUNTIME DATA - a token, a typed search term, a session id - so
          // naming or matching on it bakes one request's state into the
          // inventory. Only a real label/placeholder/name should name a field.
          //
          // textContent, NOT innerText. innerText returns the RENDERED text,
          // with CSS text-transform applied: a link styled
          // `text-transform: uppercase` renders as ALL CAPS while the DOM
          // still holds the original casing. Playwright computes the
          // accessible name from the RAW text, so a role locator built from
          // innerText resolves to ZERO. Proven 4 Aug 2026 in a browser: the
          // same node matched 0 via the rendered casing and 2 via the raw.
          text: (el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 60),
          // Kept separately: what a HUMAN sees on screen. Useful for naming
          // and for notes, never for building an accessible-name locator.
          renderedText: (el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 60),
        // Associated <label> text. Playwright's getByLabel is the recommended
        // locator for form controls, but a label is a SEPARATE DOM element
        // (<label for="x">Email</label><input id="x">), so it can never be
        // read from the element's own attributes. Captured here instead.
        label: (() => {
          try {
            if (el.labels && el.labels.length) {
              return (el.labels[0].innerText || '').trim().slice(0, 60);
            }
            const wrapping = el.closest && el.closest('label');
            if (wrapping) return (wrapping.innerText || '').trim().slice(0, 60);
          } catch (e) {}
          return '';
        })(),
          visible: !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length),
          thirdParty,
          // Does this element contain an ICON whose glyph comes from CSS
          // ::before/::after content? If so its ACCESSIBLE NAME is
          // unpredictable from the DOM: the pseudo-element character is
          // folded into the name, but neither textContent nor innerText can
          // see it. Proven 4 Aug 2026 - a button whose DOM text matched exactly
          // a plain verb matched ZERO via a role+name locator built from it
          // because an icon child contributed a private-use glyph to the name.
          // Elements flagged here must not be located by accessible name.
          hasIconChild: !!el.querySelector(
            'i, svg, [class*="icon"], [class*="fa-"], [class*="glyphicon"], ' +
            '[class*="material-icons"]'
          ),
        // Structurally UNIQUE css path, used only as the last-resort fallback.
        // Built here because it needs the live DOM tree (parent chain +
        // sibling index), which the pure ranking logic never sees. Anchored to
        // the nearest ancestor carrying a stable id so the path stays as short
        // — and therefore as resilient — as possible. Guarantees every element
        // gets a locator that resolves to exactly ONE node, instead of an
        // ambiguous tag selector that fails Playwright's strict mode.
        cssPath: (() => {
          try {
            const parts = [];
            let node = el;
            while (node && node.nodeType === 1 && node !== document.documentElement) {
              if (node.id && !/^[0-9]/.test(node.id) && !/:r[0-9a-z]+:|^radix-|^headlessui-|[0-9]{5,}/i.test(node.id)) {
                parts.unshift('#' + CSS.escape(node.id));
                break;                       // stable anchor found - stop here
              }
              const tag = node.tagName.toLowerCase();
              const parent = node.parentElement;
              if (!parent) { parts.unshift(tag); break; }
              const sibs = Array.from(parent.children).filter(
                c => c.tagName === node.tagName);
              parts.unshift(sibs.length > 1
                ? tag + ':nth-of-type(' + (sibs.indexOf(node) + 1) + ')'
                : tag);
              node = parent;
            }
            return parts.join(' > ');
          } catch (e) { return ''; }
        })()
        });
      }
      if (el.shadowRoot) {
        // Once inside a third-party host, everything below it is third-party.
        const hostIsThirdParty = inheritedThirdParty || !!el.closest(
          '.adsbygoogle, ins.adsbygoogle, [id^="google_ads"], [id^="aswift"], ' +
          '[id^="div-gpt-ad"], [class*="adsbygoogle"], [data-ad-client], ' +
          '[data-ad-slot], [id^="carbonads"], [class*="taboola"], [class*="outbrain"]'
        ) || /^(aswift|google_ads|div-gpt-ad)/.test(el.id || '');
        walk(el.shadowRoot, hostIsThirdParty);   // pierce OPEN shadow DOM
      }
    }
  }
  walk(document, false);
  return out;
}
""".replace("__SEL__", _match_selector(test_attrs).replace("'", "\\'"))


def _test_ids_js(test_attrs: tuple) -> str:
    """List live test-id values (also across open shadow DOM)."""
    attr_sel = ",".join(f"[{a}]" for a in test_attrs)
    getters = " || ".join(f"el.getAttribute('{a}')" for a in test_attrs)
    return ("""
() => {
  const out = [];
  const SEL = '__SEL__';
  function walk(root) {
    for (const el of root.querySelectorAll('*')) {
      if (el.matches && el.matches(SEL)) { const v = __GET__; if (v) out.push(v); }
      if (el.shadowRoot) walk(el.shadowRoot);
    }
  }
  walk(document);
  return out;
}
""".replace("__SEL__", attr_sel.replace("'", "\\'")).replace("__GET__", getters))


# JS (run against an iframe element) that builds a stable selector for it.
_IFRAME_SELECTOR_JS = """
el => {
  if (el.id) return "iframe#" + el.id;
  const dt = el.getAttribute('data-test') || el.getAttribute('data-testid');
  if (dt) return "iframe[data-test='" + dt + "']";
  if (el.name) return "iframe[name='" + el.name + "']";
  if (el.title) return "iframe[title='" + el.title + "']";
  const all = Array.from(el.ownerDocument.querySelectorAll('iframe'));
  const i = all.indexOf(el);
  return i >= 0 ? ("iframe >> nth=" + i) : "iframe";
}
"""


def crawl_credentials() -> tuple:
    """(username, password) for the ONE login the browser tools need.

    They do not care about roles - any valid user gets them past the login
    wall. So rather than hardcoding a role name (APP_USER_STANDARD broke the
    moment the app under test renamed its roles), this takes whatever is in
    the environment:

        username: INVENTORY_USER, else the account of the single login role
                  the APP_USER_* variables name (core.test_run.login_roles:
                  a worker's `_W<n>` account and an environment profile's
                  account are that role too, not more roles)
        password: INVENTORY_PASS, else that role's password (APP_PASSWORD_<ROLE>,
                  else APP_PASSWORD)

    With several roles set, INVENTORY_USER decides - picking one arbitrarily
    would crawl as the wrong user and produce an inventory for the wrong
    permissions level.
    """
    user = os.getenv("INVENTORY_USER")
    password = None
    if not user:
        from core import test_run
        try:
            roles = test_run.login_roles()
        except Exception:                                      # noqa: BLE001
            roles = []
        if len(roles) == 1:
            try:
                user, password = test_run.any_credentials(roles[0])
            except Exception:                                  # noqa: BLE001
                user = None
    return user, (os.getenv("INVENTORY_PASS") or password or os.getenv("APP_PASSWORD"))


@contextmanager
def browser_page(headless: bool = True, timeout_ms: int = 30000) -> Iterator:
    """Yield a Playwright Page, cleaning up the browser afterwards."""
    from playwright.sync_api import sync_playwright  # imported lazily

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context()
        context.set_default_timeout(timeout_ms)
        page = context.new_page()
        try:
            yield page
        finally:
            context.close()
            browser.close()


def _wait_for_login_form(page, timeout_ms: int = 15000) -> bool:
    """Block until a password field appears, or the timeout expires.

    A password input is the reliable signal that a login form has rendered:
    every login form has exactly one, and almost nothing else does. Waiting on
    the USERNAME field would be weaker, since apps differ wildly in how they
    mark it up - which is the whole reason _USERNAME_CANDIDATES exists.

    Returns False on timeout rather than raising: the caller already reports a
    missing form clearly, and a hard failure here would be less informative.
    """
    try:
        page.wait_for_selector("input[type='password']", state="visible",
                               timeout=timeout_ms)
        return True
    except Exception:
        logger.warning(
            f"  no password field appeared within {timeout_ms}ms at {page.url}. "
            f"The page may still be rendering, may not be a login page, or may "
            f"have redirected elsewhere."
        )
        return False


def do_login(page, login_url: Optional[str], username_selector: Optional[str],
             password_selector: Optional[str], submit_selector: Optional[str],
             username: Optional[str], password: Optional[str]) -> bool:
    """Best-effort form login from explicit selectors. App-agnostic.

    Returns True only if the login APPEARS to have succeeded. Previously this
    returned True unconditionally, so bad credentials or a mis-detected submit
    control failed silently and the crawl captured the login form on every
    page — a draft full of username/password fields and no error anywhere.

    Success heuristic (app-agnostic, no knowledge of the landing page): the
    URL changed away from the login page, OR the password field is gone. Both
    are true of essentially every real login and neither needs app specifics.
    A False return is advisory — the caller decides whether to warn or abort.
    """
    # Only the URL and the credentials are required. The three SELECTORS are
    # optional by design - when they are None, _first_matching() detects them
    # against the live page. Requiring them here made auto-detection dead code:
    # do_login returned False before ever opening the page, the crawl ran
    # unauthenticated, and every URL captured the login screen instead.
    if not all([login_url, username, password]):
        logger.info("  (no login - missing url or credentials)")
        return False
    _goto_spa_tolerant(page, login_url)

    # WAIT for the form to actually render before looking for its fields.
    #
    # Two things make this necessary and they compound:
    #   1. _goto_spa_tolerant waits for `domcontentloaded`, which on a
    #      single-page app fires against an EMPTY SHELL - the form does not
    #      exist yet.
    #   2. Apps commonly redirect the root path to a real login URL, so there
    #      is a second navigation after the first one settles.
    # Detecting fields immediately therefore searches a page that has no form
    # on it, finds nothing, and the crawl proceeds unauthenticated - capturing
    # the login screen once per URL instead of the pages you asked for.
    _wait_for_login_form(page)
    url_before = page.url
    # Resolve each field against the page rather than trusting one static
    # selector. Different apps render login forms differently, and a timeout
    # here used to read as "wrong credentials" when it was really "wrong
    # selector" - a confusing failure for something the tool can detect.
    user_sel = _first_matching(page, username_selector, _USERNAME_CANDIDATES, "username")
    pass_sel = _first_matching(page, password_selector, _PASSWORD_CANDIDATES, "password")
    submit_sel = _first_matching(page, submit_selector, _SUBMIT_CANDIDATES, "submit")
    if not (user_sel and pass_sel and submit_sel):
        logger.warning(
            "  login form not recognised on this page. Pass --username-selector "
            "/ --password-selector / --submit-selector explicitly, or use "
            "--no-login if the app is public."
        )
        return False

    page.locator(user_sel).first.fill(username)
    page.locator(pass_sel).first.fill(password)
    page.locator(submit_sel).first.click()
    # 'load', not 'networkidle': an app that polls or streams never reaches
    # a quiet window. The helper below still tries networkidle, but with a
    # timeout and a fallback - that is the safe way to use it.
    page.wait_for_load_state("load")

    if page.url.rstrip("/") != url_before.rstrip("/"):
        return True                      # navigated away from the login page
    try:
        # Same URL: a still-present password field means we never got in
        # (SPAs that authenticate without navigating will have removed it).
        # Check the field we FILLED - pass_sel. The caller's password_selector
        # is None whenever auto-detection was used, and checking that instead
        # raised, which read as success and let a failed login through.
        return page.locator(pass_sel).count() == 0
    except Exception as exc:
        logger.warning(f"  could not confirm login result ({exc}); assuming it worked")
        return True                      # can't tell — don't block the run


def _frame_chain_selector(page, frame) -> str:
    """Build the full outer>>>inner frame-selector chain for a sub-frame."""
    parts: list[str] = []
    f = frame
    try:
        main = page.main_frame
    except Exception:
        main = None
    while f is not None and f is not main:
        try:
            el = f.frame_element()
            parts.append(el.evaluate(_IFRAME_SELECTOR_JS))
        except Exception:
            parts.append("iframe")
        f = f.parent_frame
    return f" {FRAME_DELIM} ".join(reversed(parts)) if parts else ""


def _goto_spa_tolerant(page, url: str, settle_ms: int = 3000):
    """Navigate, tolerating single-page apps that never fire `load`.

    Playwright's default `goto` waits for the `load` event. An Angular/React app
    holding an open websocket or a long poll may never fire it, so a page that
    renders perfectly still raises "Timeout 15000ms exceeded" - and the crawler
    reports 0 pages for a site that works.

    So: wait only for `domcontentloaded` (which always fires), then give the
    framework a short window to render, preferring `networkidle` but accepting
    a plain timeout. Anything actually unreachable still raises from the goto.

    A navigation that fails leaves the browser on its way to its own error
    page, and that late navigation interrupted the NEXT page read in the same
    tab: on 1 Dec 2026 (Inventory Health 46608728360) a page refused on its port
    was followed by a page that loads fine reading "navigation ... is
    interrupted by another navigation to chrome-error" - two pages not read for
    one fault. So the tab is reset to a blank page before the error is raised;
    and since that reset can itself still be landing when the next read starts
    (the same run's live check read "interrupted by another navigation to
    about:blank"), a navigation interrupted by another one is tried once more
    after the tab settles - an interruption says nothing about the page asked for.
    """
    try:
        try:
            resp = page.goto(url, wait_until="domcontentloaded")
        except Exception as exc:                               # noqa: BLE001
            if INTERRUPTED not in str(exc):
                raise
            _settle(page)
            resp = page.goto(url, wait_until="domcontentloaded")
    except Exception:
        _reset_tab(page)
        raise
    try:
        page.wait_for_load_state("networkidle", timeout=settle_ms)
    except Exception:
        # LAST-RESORT CAP, deliberately a fixed wait. This runs only when the
        # page never reaches network idle (a websocket or poll keeps it busy).
        # No application-agnostic readiness signal exists to wait on instead:
        # the only candidates are app-specific selectors, which this layer must
        # not hardcode. The wait is bounded by settle_ms and is the fallback,
        # not the path a normal page takes.
        page.wait_for_timeout(settle_ms)
    return resp


# Playwright's words for a navigation another navigation cut short.
INTERRUPTED = "interrupted by another navigation"


def _settle(page) -> None:
    """Wait (briefly) for whatever navigation the tab is in to finish. Never raises."""
    try:
        page.wait_for_load_state("load", timeout=5000)
    except Exception:                                          # noqa: BLE001
        pass


def _reset_tab(page) -> None:
    """Best effort: leave the tab on a blank page, so a failed navigation's
    error page cannot interrupt the next one. Never raises."""
    try:
        page.goto("about:blank", wait_until="load")
    except Exception:                                          # noqa: BLE001
        pass
    _settle(page)


def _snapshot_descriptors(page, test_attrs: tuple = TEST_ID_ATTRS) -> list[dict]:
    """Capture every element on the CURRENT page state (no navigation).

    Collects the main frame plus every child frame (each element tagged with its
    frame-chain selector) and pierces open shadow DOM within each frame.
    """
    js = _collect_js(test_attrs)
    descriptors = list(page.evaluate(js))
    try:
        main = page.main_frame
    except Exception:
        main = None
    for frame in page.frames:
        if frame is main:
            continue
        frame_sel = _frame_chain_selector(page, frame)
        try:
            fd = frame.evaluate(js)
        except Exception:
            continue
        for d in fd:
            if frame_sel:
                d["frame"] = frame_sel
        descriptors.extend(fd)
    return descriptors


def collect_descriptors(page, url: str, test_attrs: tuple = TEST_ID_ATTRS
                        ) -> tuple[str, list[dict]]:
    """Navigate to `url`; return (page_title, element_descriptors)."""
    _goto_spa_tolerant(page, url)
    return page.title(), _snapshot_descriptors(page, test_attrs)


def _mark_selector(page, selector: str, attr: str = "", value: str = "") -> None:
    """Tag every node `selector` resolves to with COVER_ATTR (design E1), or with
    `attr`="value" when given (another page's key: SHARED_ATTR, G14). A node
    already carrying `attr` keeps its first value.

    Mirrors _count_selector: a frame-prefixed selector enters its iframe chain
    through frame_locator first, so a node inside an iframe is marked in the
    frame it lives in. Only the attribute is written - the node is not clicked,
    focused or changed in any way a user could see.
    """
    if FRAME_DELIM in selector:
        parts = [p.strip() for p in selector.split(FRAME_DELIM)]
        *frame_parts, elem = parts
        loc = page
        for fp in frame_parts:
            loc = loc.frame_locator(fp)
        matches = _resolve_one(loc, elem)
    else:
        matches = _resolve_one(page, selector)
    if not attr:
        matches.evaluate_all(
            f"els => els.forEach(e => e.setAttribute('{COVER_ATTR}', ''))")
        return
    matches.evaluate_all(
        "(els, [a, v]) => els.forEach(e => { if (!e.hasAttribute(a)) e.setAttribute(a, v); })",
        [attr, value])


def collect_uncovered(page, url: str, selectors: list[str],
                      test_attrs: tuple = TEST_ID_ATTRS,
                      shared: dict | None = None
                      ) -> tuple[str, list[dict]]:
    """Navigate to `url`; mark what the inventory's selectors resolve to; then
    return (page_title, element_descriptors) with the marks in each attrs dict.

    `shared` ({selector: "<page>.<key>"}, other pages' selectors) marks what a
    key on ANOTHER page already covers - a footer or header repeated on every
    page - with SHARED_ATTR, so it is reported, not added again here (G14).

    Pass the result to introspect.uncovered_elements() - the marks are what tell
    a covered element from an uncovered one. A selector that fails to resolve is
    skipped rather than aborting the page: it is already reported as stale by
    the normal drift check.
    """
    from playwright.sync_api import Error as PlaywrightError  # imported lazily

    _goto_spa_tolerant(page, url)
    for sel in selectors:
        try:
            _mark_selector(page, sel)
        except PlaywrightError as exc:
            logger.debug(f"  compare: could not mark {sel!r}: {exc}")
    for sel, owner in (shared or {}).items():
        try:
            _mark_selector(page, sel, SHARED_ATTR, owner)
        except PlaywrightError as exc:
            logger.debug(f"  compare: could not mark shared {sel!r}: {exc}")
    return page.title(), _snapshot_descriptors(page, test_attrs)


def find_login_path(inventory: dict) -> str | None:
    """The login page's path, taken from the inventory itself.

    The browser tools used to default to base_url + "/" - correct only for an
    app whose root redirects to a login screen. On an app whose root is a
    public home page there is no password field there, so login failed and
    every page was then reported stale. The workaround was making the operator
    pass --login-url on every invocation, which is asking a human to supply a
    fact the inventory already records.

    Recognised by page KEY or by declared COMPONENT - `login`, `signin`,
    `sign_in`, `auth`, `logon` - so it works for whichever app is configured
    without naming any of them. Returns None when nothing matches, and the
    caller falls back to the old behaviour rather than guessing.
    """
    wanted = {"login", "signin", "sign_in", "auth", "logon", "log_in"}

    def _norm(value: str) -> str:
        return (value or "").strip().lower().replace(" ", "_").replace("-", "_")

    pages = (inventory or {}).get("pages") or {}
    # A page KEY match is the strongest signal.
    for key, entry in pages.items():
        if _norm(key) in wanted and (entry or {}).get("url"):
            return entry["url"]
    # Then a declared component.
    for entry in pages.values():
        components = (entry or {}).get("components") or []
        if any(_norm(c) in wanted for c in components) and (entry or {}).get("url"):
            return entry["url"]
    return None


def resolve_page_url(entry: dict) -> tuple[str, str | None]:
    """(path, skip_reason) for one inventory page entry.

    Some pages are a TEMPLATE, not an address - `/records/{record_id}`
    stands for one page per record. Navigating to that string literally gives a
    404 and every selector on it is then reported STALE, which is a false
    report of exactly the kind these tools exist to avoid.

    A templated entry may name a concrete page to check instead::

        "url": "/records/{record_id}",
        "url_sample": "/records/1"

    With a sample, that page is checked and the result applies to the template
    - the elements are identical for every record. Without one, the page is
    SKIPPED with a reason, never silently reported as broken.

    Returns (path, None) to proceed, or ("", reason) to skip.
    """
    url = (entry or {}).get("url") or "/"
    if "{" not in url:
        return url, None
    sample = (entry or {}).get("url_sample")
    if sample and "{" not in sample:
        return sample, None
    import re
    needed = re.findall(r"\{(\w+)\}", url)
    return "", (
        f"templated url {url!r} needs {needed} and the entry has no "
        f"`url_sample`. Add one - e.g. \"url_sample\": \"{url.split('{')[0]}1\" "
        f"- so this page can be checked against a real record."
    )


def _resolve_one(scope, selector: str):
    """Turn one inventory selector string into a Playwright Locator.

    Playwright's `locator()` selector-engine syntax understands css, `text=`
    and `role=`, but there is NO `label=`, `placeholder=`, `alt=` or `title=`
    engine — those are only reachable through the get_by_* API. The inventory emits the
    get_by_* forms because they are the locators Playwright recommends, so
    they are translated here. Without this the staleness checker would report
    every label/alt/title selector as stale even though it resolves perfectly
    at runtime.
    """
    # ' >> nth=N' disambiguates a selector that matched several elements. For
    # css/text/role it is native locator() syntax, but a get_by_* selector must
    # have it split off and applied as .nth(N) - otherwise the index would be
    # passed into get_by_label("Email >> nth=0") as part of the text.
    if " >> nth=" in selector:
        base, _, idx = selector.rpartition(" >> nth=")
        try:
            return _resolve_one(scope, base).nth(int(idx))
        except ValueError:
            pass
    if selector.startswith("placeholder="):
        # getByPlaceholder. There is no `placeholder` SELECTOR ENGINE - passing
        # "placeholder=..." to locator() raises `Unknown engine "placeholder"`,
        # which surfaced as an ERROR rather than a miss and cost a verification
        # round (1 Aug 2026). The css form `[placeholder='...']` also works and
        # is what rank_selector emits; this accepts the get_by_* spelling too,
        # so an inventory written either way resolves.
        return scope.get_by_placeholder(selector[len("placeholder="):])
    if selector.startswith("label="):
        return scope.get_by_label(selector[len("label="):])
    if selector.startswith("alt="):
        return scope.get_by_alt_text(selector[len("alt="):])
    if selector.startswith("title="):
        return scope.get_by_title(selector[len("title="):])
    # css, text= and role= are native to the selector engine.
    return scope.locator(selector)


def locate(page, selector: str):
    """A locator for one inventory selector, entering iframe(s) when it is
    frame-prefixed (`iframe#x >>> [..]`). Raises on an invalid selector."""
    if FRAME_DELIM in selector:
        parts = [p.strip() for p in selector.split(FRAME_DELIM)]
        *frame_parts, elem = parts
        loc = page
        for fp in frame_parts:
            loc = loc.frame_locator(fp)
        return _resolve_one(loc, elem)
    return _resolve_one(page, selector)


def _count_selector(page, selector: str) -> int:
    """Count matches for a selector, entering iframe(s) if it is frame-prefixed."""
    return locate(page, selector).count()


def count_on_page(page, selectors: list[str], test_attrs: tuple = TEST_ID_ATTRS
                  ) -> tuple[dict[str, int], set[str]]:
    """Read the page as it is now: (counts_per_selector, live_test_ids).
    A selector the browser rejects counts INVALID (-1), never 0."""
    counts: dict[str, int] = {}
    for sel in selectors:
        try:
            counts[sel] = _count_selector(page, sel)
        except Exception:
            counts[sel] = INVALID
    # live test-ids across main + child frames (for drift's "new element" list)
    ids_js = _test_ids_js(test_attrs)
    data_tests: set[str] = set()
    try:
        data_tests.update(page.evaluate(ids_js))
    except Exception:
        pass
    try:
        main = page.main_frame
    except Exception:
        main = None
    for frame in page.frames:
        if frame is main:
            continue
        try:
            data_tests.update(frame.evaluate(ids_js))
        except Exception:
            continue
    return counts, data_tests


def _headings_js() -> str:
    return ("els => els.filter(e => e.offsetParent !== null"
            f" && !e.hasAttribute('{COVER_ATTR}') && !e.hasAttribute('{SHARED_ATTR}')"
            " && !e.closest('header, footer, nav, [role=banner], [role=contentinfo], "
            "[role=navigation]'))"
            ".map(e => (e.textContent || '').replace(/\\s+/g, ' ').trim())")


def page_headings(page) -> list[str]:
    """The visible h1 and h2 texts of the page as it is now (their text
    content, not the letter case CSS shows), in page order; [] on any error.
    Left out: a heading an inventory selector already covers (collect_uncovered
    marks it), and one inside the page's chrome - a header, footer or menu -
    which is on every page, not this page's identity (17 Nov 2026: a footer's
    "Subscription" heading was proposed for a new page)."""
    try:
        return [t for t in page.eval_on_selector_all("h1, h2", _headings_js()) if t]
    except Exception:                                              # noqa: BLE001
        return []


def resolve_selectors(page, url: str, selectors: list[str],
                      test_attrs: tuple = TEST_ID_ATTRS, detail: dict | None = None
                      ) -> tuple[dict[str, int], set[str], bool]:
    """Navigate to `url`; return (counts_per_selector, live_test_ids, reachable).

    Handles frame-prefixed selectors (`iframe#x >>> [..]`), role=/text= locators,
    and open shadow DOM. `reachable` is False on navigation error / HTTP >= 400.
    An invalid selector counts INVALID (-1).

    `detail`, when given, receives WHY a page was not reachable: `status` (the
    HTTP status, None when navigation itself failed) and a short `reason`. A
    page that answered "not found" is gone; a timeout, a refusal or a server
    error says the page could not be read that moment, not that it changed.
    """
    try:
        resp = _goto_spa_tolerant(page, url)
    except Exception as exc:                                   # noqa: BLE001
        if detail is not None:
            first = (str(exc).strip().splitlines() or [""])[0][:120]
            detail.update(status=None, reason=f"navigation failed: {type(exc).__name__}"
                          + (f" ({first})" if first else ""))
        return {}, set(), False
    reachable = True
    if resp is not None and resp.status >= 400:
        reachable = False
        if detail is not None:
            detail.update(status=resp.status, reason=f"HTTP {resp.status}")
    counts, data_tests = count_on_page(page, selectors, test_attrs)
    return counts, data_tests, reachable


# How many of an unexpected selector's matches are described in a report.
MAX_DESCRIBED = 5

# One line per match: tag, id, classes, whether it is shown, and its text. A
# report then says WHICH elements an ambiguous selector caught, so the nightly
# run is enough to fix it - "AMBIG(2)" alone needed a local reproduction.
DESCRIBE_JS = r"""
(els, limit) => els.slice(0, limit).map(el => {
  const id = el.id ? '#' + el.id : '';
  const cls = (typeof el.className === 'string' && el.className.trim())
    ? '.' + el.className.trim().split(/\s+/).slice(0, 4).join('.') : '';
  const r = el.getBoundingClientRect();
  const st = window.getComputedStyle(el);
  const shown = r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none';
  const text = (el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 60);
  // Where it is: its nearest ancestors, its XPath and its place on the page -
  // enough for a person to find this match in the browser's inspector.
  const name = n => n.tagName.toLowerCase() + (n.id ? '#' + n.id : '')
    + ((typeof n.className === 'string' && n.className.trim())
       ? '.' + n.className.trim().split(/\s+/).slice(0, 2).join('.') : '');
  const up = [];
  for (let n = el.parentElement; n && n.tagName !== 'BODY' && up.length < 4; n = n.parentElement) up.unshift(name(n));
  const xp = [];
  for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
    let i = 1;
    for (let s = n.previousElementSibling; s; s = s.previousElementSibling) if (s.tagName === n.tagName) i++;
    xp.unshift(n.tagName.toLowerCase() + '[' + i + ']');
  }
  const where = `in ${up.join(' > ') || 'body'}; xpath /${xp.join('/')}; at x=${Math.round(r.x + window.scrollX)},y=${Math.round(r.y + window.scrollY)}`;
  // A third-party ad (Google's ad units, its related-search chips) puts its
  // own words on the page - not the application's text: say so, the
  // selector needs scoping to the page's own content (10 Dec 2026: an ad's
  // chip repeated a page heading's words beside the real heading).
  const ad = el.closest('ins.adsbygoogle, [id^="aswift_"], [id^="google_ads"], [data-google-query-id]')
    ? ' (inside a third-party ad - not the application\'s own text: scope the selector to the page\'s content)' : '';
  return `<${el.tagName.toLowerCase()}${id}${cls}> ${shown ? 'shown' : 'hidden'} "${text}" - ${where}${ad}`;
})
"""


def describe_locator(locator, limit: int = MAX_DESCRIBED) -> list[str]:
    """One line per match, at most `limit` - [] when they cannot be read."""
    try:
        return [str(d) for d in (locator.evaluate_all(DESCRIBE_JS, limit) or [])]
    except Exception:                                          # noqa: BLE001
        return []


def exact_text_form(selector: str) -> str | None:
    """The exact-match form of a contains-match text selector, or None.

    `text=All Items` (unquoted) is a case-INSENSITIVE SUBSTRING match in
    Playwright: it also matches "All Items Catalog", "all items" in a menu, or
    a hidden copy - one site change away from matching two. `text="All Items"`
    (quoted) matches only an element whose whole text is exactly that. Only a
    whole `text=` selector is converted; a chained or already-quoted one is not.
    """
    import re
    m = re.fullmatch(r"text=(?![\"'])(.+)", (selector or "").strip())
    if not m or ">>" in m.group(1):
        return None
    words = m.group(1).strip()
    return 'text="' + words.replace("\\", "\\\\").replace('"', '\\"') + '"'


def exact_fix(page, selector: str) -> str | None:
    """The exact text form of a contains-match `text=` selector when it matches
    exactly one element on the page as it is now, else None. Never raises."""
    exact = exact_text_form(selector)
    if not exact:
        return None
    try:
        return exact if locate(page, exact).count() == 1 else None
    except Exception:                                          # noqa: BLE001
        return None


def ambiguity_advice(page, selector: str) -> dict:
    """For a selector matching several elements on the page as it is now:
    {"described": [lines], "exact_fix": the exact text form when it matches
    exactly one, else None}. Never raises."""
    try:
        described = describe_locator(locate(page, selector))
    except Exception:                                          # noqa: BLE001
        described = []
    return {"described": described, "exact_fix": exact_fix(page, selector)}


def signed_out_pages(inventory: dict, login_path: str | None, only_page: str | None = None) -> dict:
    """The inventory pages served at the login path: a signed-in browser is sent
    away from them, so they are checked BEFORE signing in. Checked after it,
    the login page never rendered and its selectors were never read."""
    if not login_path:
        return {}

    def _norm(url) -> str:
        return (str(url or "").split("?")[0].split("#")[0].rstrip("/")) or "/"

    return {name: entry for name, entry in ((inventory or {}).get("pages") or {}).items()
            if isinstance(entry, dict) and _norm(entry.get("url")) == _norm(login_path)
            and only_page in (None, name)}