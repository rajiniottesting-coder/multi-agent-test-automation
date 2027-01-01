"""An element seen on one load of a page and gone on the next is never proposed (L59).

Found live: the nightly inventory update proposed the same rotating ad button
on a different page each night (one page one night, another the next) - it was
on the page when the crawl read it and gone soon after. The crawl now reads a
page again before reporting its new elements: only those still there are
proposed; the rest are listed as gone on a second load. Generic: no ad network
or container is named - presence on two loads is the test.

The browser is faked: no network, no Chromium. Generic inventory, no
application names.
"""
import json
import sys
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import scripts.check_inventory_staleness as chk
from core import inventory_update as iu
from inventory_tools import introspect
from inventory_tools.browser import INVALID

BASE = "https://app.example"
SAVE = "[data-qa='save-btn']"
INVENTORY = {"app_name": "Sample",
             "pages": {"home": {"url": "/", "elements": {"save": SAVE}}}}


def _desc(tag, attrs, text):
    return {"tag": tag, "attrs": attrs, "text": text, "renderedText": text, "label": "",
            "visible": True, "thirdParty": False, "hasIconChild": False, "cssPath": ""}


DESCRIPTORS = [_desc("button", {"id": "cancel"}, "Cancel"),
               _desc("button", {"type": "button"}, "Learn more")]


@pytest.fixture
def crawl(tmp_path, monkeypatch):
    """Run --compare where the second load shows only what `second` allows.

    `second(selector, polls)` -> count on the second load; `polls` is how many
    times the page was read again while waiting."""
    inv_path = tmp_path / "inventory.json"
    inv_path.write_text(json.dumps(INVENTORY), encoding="utf-8")
    ctx = SimpleNamespace(name="Sample", base_url=BASE, inventory_path=lambda: inv_path)
    monkeypatch.setattr(chk.AppContext, "load", staticmethod(lambda: ctx))
    monkeypatch.setattr(chk, "RENDER_WAIT_MS", 2000)
    monkeypatch.setattr(chk, "RENDER_POLL_MS", 500)
    state = {"loads": 0, "polls": 0, "landed": BASE + "/", "reachable": True}

    @contextmanager
    def fake_browser(headless=True):
        page = MagicMock()
        page.url = BASE + "/"
        state["page"] = page
        yield page

    def _resolve(page, url, sels, attrs, detail=None):
        state["loads"] += 1
        if state["loads"] == 1:                       # the drift reading
            return {s: 1 for s in sels}, set(), True
        page.url = state["landed"]                    # the second load
        return ({s: state["second"](s, 0) for s in sels}, set(), state["reachable"])

    def _count(page, sels, attrs):
        state["polls"] += 1
        return {s: state["second"](s, state["polls"]) for s in sels}, set()

    monkeypatch.setattr(chk, "browser_page", fake_browser)
    monkeypatch.setattr(chk, "resolve_selectors", _resolve)
    monkeypatch.setattr(chk, "count_on_page", _count)
    monkeypatch.setattr(chk, "collect_uncovered",
                        lambda page, url, sels, attrs, **k: ("Home", DESCRIPTORS))

    def _run(second):
        state.update(second=second, loads=0, polls=0)
        out = tmp_path / "report.json"
        monkeypatch.setattr(sys, "argv", ["check", "--no-login", "--compare",
                                          "--json", str(out)])
        assert chk.main() == 0
        return json.loads(out.read_text(encoding="utf-8")), state
    return _run


def _learn_more(sel):
    return "Learn more" in sel


def test_an_element_gone_on_the_second_load_is_listed_not_proposed(crawl, capsys):
    report, _ = crawl(lambda s, polls: 0 if _learn_more(s) else 1)
    new = report["new_elements"]["home"]
    transient = report["new_element_declarations"]["home"]["transient"]
    assert "cancel_button" in new
    assert not any(_learn_more(s) for s in new.values())
    assert list(transient) and all(_learn_more(s) for s in transient.values())
    assert "TRANSIENT" in capsys.readouterr().out


def test_an_element_on_both_loads_is_proposed_as_before(crawl):
    report, state = crawl(lambda s, polls: 1)
    assert any(_learn_more(s) for s in report["new_elements"]["home"].values())
    assert "transient" not in (report.get("new_element_declarations") or {}).get("home", {}) \
        or not report["new_element_declarations"]["home"]["transient"]
    assert state["polls"] == 0, "nothing missing: no waiting"


def test_a_slow_element_is_waited_for_not_taken_for_gone(crawl):
    report, state = crawl(lambda s, polls: 1 if (not _learn_more(s) or polls >= 2) else 0)
    assert any(_learn_more(s) for s in report["new_elements"]["home"].values())
    assert state["polls"] >= 2


@pytest.mark.parametrize("change", [{"reachable": False}, {"landed": BASE + "/login"}])
def test_a_second_load_that_fails_or_lands_elsewhere_judges_nothing(crawl, change):
    def second(s, polls):
        return 0
    _, state = crawl(lambda s, p: 1)          # set up state, then change the second load
    state.update(change)
    report, _ = crawl(second)
    assert any(_learn_more(s) for s in report["new_elements"]["home"].values())
    assert len(report["new_elements"]["home"]) == 2


def test_gone_on_reread_counts_only_a_zero_as_gone():
    elements = {"a": "#a", "b": "#b", "c": "#c", "d": "#d"}
    counts = {"#a": 0, "#b": 2, "#c": INVALID}
    assert introspect.gone_on_reread(elements, counts) == {"a": "#a"}


def test_a_new_element_whose_selector_matches_several_nodes_is_listed_not_added(crawl):
    """1 Jan 2027: a key pinned `>> nth=0` covers one node; a second node with
    the same selector was proposed under the bare selector, which matched
    both. Counted on the second load: more than one is no handle of its own."""
    report, _ = crawl(lambda s, polls: 2 if _learn_more(s) else 1)
    unstable = report["new_element_declarations"]["home"]["unstable"]
    new = report["new_elements"]["home"]
    assert [n for n in unstable if _learn_more(new[n])] and "cancel_button" not in unstable
    inv = {"pages": {"home": {"url": "/", "elements": {"save": SAVE}}}}
    upd = iu.build_update(report, inv, set())
    assert not any(_learn_more(s) for s in
                   upd.inventory["pages"]["home"]["elements"].values())
    assert not any(_learn_more(r["selector"]) for r in upd.added)
    assert any(_learn_more(f["selector"]) for f in upd.fragile)


def test_matches_several_spares_a_declared_family_and_an_uncounted_selector():
    elements = {"a": "#a", "b": "#b", "c": "#c", "d": "#d", "e": "#e"}
    counts = {"#a": 2, "#b": 1, "#c": 3, "#d": INVALID}
    assert introspect.matches_several(elements, counts, ["c"]) == ["a"]
    assert introspect.matches_several(elements, {}, []) == []


def test_the_update_never_adds_a_transient_element_and_lists_it():
    inv = {"pages": {"home": {"url": "/", "elements": {"save": SAVE}}}}
    drift = {"pages_checked": 1, "unreachable_pages": [], "checked_at": "2026-12-01T00:00:00+00:00",
             "pages": {"home": {"missing": [], "new_data_tests": [], "ambiguous": []}},
             # an older report that still carries it in new_elements
             "new_elements": {"home": {"cancel_button": "#cancel",
                                       "learn_more_button": "role=button[name='Learn more']"}},
             "new_element_declarations": {"home": {"transient": {
                 "learn_more_button": "role=button[name='Learn more']"}}}}
    upd = iu.build_update(drift, inv, set())
    assert [r["element"] for r in upd.added] == ["cancel_button"]
    assert [r["element"] for r in upd.transient] == ["learn_more_button"]
    assert "learn_more_button" not in upd.inventory["pages"]["home"]["elements"]
    body = iu.render_body(upd, "app_inventory/app.json", "abcdef123456")
    assert "Not added - gone when the page was read again (1)" in body


def test_only_transient_elements_open_no_pull_request():
    inv = {"pages": {"home": {"url": "/", "elements": {"save": SAVE}}}}
    drift = {"pages_checked": 1, "unreachable_pages": [], "checked_at": "2026-12-01T00:00:00+00:00",
             "pages": {"home": {"missing": [], "new_data_tests": [], "ambiguous": []}},
             "new_elements": {"home": {}},
             "new_element_declarations": {"home": {"transient": {"x_button": "#x"}}}}
    assert not iu.build_update(drift, inv, set()).changed
