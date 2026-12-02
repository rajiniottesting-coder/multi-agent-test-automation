"""A call to a classmethod or a staticmethod is judged by what a caller passes.

2 Dec 2026 (a live Agent 2 refusal): the call-signature check
dropped only a parameter named `self`, so the classmethod `sel(cls, key)` read
as two arguments and `page.sel("key")` was refused with "Python raises
TypeError" - five false errors in one refusal, steering the repair to pass a
second argument. Now the implicit first parameter (`self`, or a classmethod's
`cls`) is dropped, and a staticmethod keeps all of its own.

Every test builds its own project in a temporary folder; generic names only.
"""
from pathlib import Path
from types import SimpleNamespace

from validators.method_resolution_validator import (
    _bindable_signatures,
    _call_binds,
    _caller_positional,
    validate_method_resolution,
)
import ast

_PAGE = '''from pages.base_page import BasePage


class WidgetPage(BasePage):
    @classmethod
    def key_for(cls, name: str) -> str:
        return name

    @staticmethod
    def label_of(text: str) -> str:
        return text

    def read_status(self, which: str) -> str:
        return which
'''


def _project(tmp_path: Path) -> Path:
    (tmp_path / "pages").mkdir()
    (tmp_path / "pages" / "base_page.py").write_text("class BasePage:\n    pass\n",
                                                     encoding="utf-8")
    (tmp_path / "pages" / "widget_page.py").write_text(_PAGE, encoding="utf-8")
    (tmp_path / "tests" / "step_defs").mkdir(parents=True)
    return tmp_path


def _step(calls: str) -> SimpleNamespace:
    return SimpleNamespace(file_path="tests/step_defs/test_widgets.py", content=(
        "from pytest_bdd import then\n"
        "from pages.widget_page import WidgetPage\n\n\n"
        "@then(\"the status shows\")\n"
        "def status_shows(widget_page):\n"
        f"{calls}\n"))


def _signature_errors(tmp_path, calls):
    errors = validate_method_resolution([_step(calls)], _project(tmp_path))
    return [e for e in errors if e.startswith("Call signature error")]


def test_a_classmethod_and_a_staticmethod_take_their_own_arguments(tmp_path):
    assert _signature_errors(tmp_path, '    widget_page.key_for("a")\n'
                                       '    widget_page.label_of("b")\n'
                                       '    widget_page.read_status("c")') == []


def test_a_wrong_count_is_still_refused_for_each_kind(tmp_path):
    errors = _signature_errors(tmp_path, '    widget_page.key_for()\n'
                                         '    widget_page.label_of("b", "extra")\n'
                                         '    widget_page.read_status()')
    assert len(errors) == 3, errors
    assert any("key_for" in e for e in errors) and any("label_of" in e for e in errors)


def test_the_binding_facts_drop_only_the_implicit_parameter():
    sigs = _bindable_signatures(_PAGE)["WidgetPage"]
    assert sigs["key_for"]["positional"] == ["name"]
    assert sigs["label_of"]["positional"] == ["text"]
    assert sigs["read_status"]["positional"] == ["which"]
    assert _call_binds(sigs["key_for"], 1, set()) and not _call_binds(sigs["key_for"], 2, set())


def test_the_implicit_parameter_is_read_from_the_decorator_or_its_name():
    def fn(src):
        return ast.parse(src).body[0]
    assert _caller_positional(fn("@classmethod\ndef f(klass, a): pass")) == ["a"]
    assert _caller_positional(fn("@staticmethod\ndef f(a, b): pass")) == ["a", "b"]
    assert _caller_positional(fn("def f(self, a): pass")) == ["a"]
    assert _caller_positional(fn("def f(cls, a): pass")) == ["a"]
    assert _caller_positional(fn("def f(): pass")) == []
