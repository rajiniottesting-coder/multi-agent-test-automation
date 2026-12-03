"""
core/yaml_io.py is the framework's only YAML reader.

Before it, config.yaml was parsed with PyYAML's pure-Python loader at every
use - the validator gate alone re-parsed it for every file it checked, which
made the unit suite spend about two thirds of its time parsing the same text.
These tests hold the two things that fix depends on: the reader is correct
(fresh text is re-read, callers cannot share a dict, errors are not cached),
and no framework file goes back to calling `yaml.safe_load` itself.
"""
import os
import re
from pathlib import Path

import pytest
import yaml

from core import yaml_io

ROOT = Path(__file__).resolve().parents[2]
_FRAMEWORK_DIRS = ("agents", "core", "validators", "integrations", "pages",
                   "scripts", "config", "inventory_tools")
_DIRECT = re.compile(r"\byaml\s*\.\s*(safe_load|load|full_load|unsafe_load)\s*\(")


def _direct_calls(text: str) -> list[int]:
    return [n for n, line in enumerate(text.splitlines(), 1)
            if _DIRECT.search(line) and not line.lstrip().startswith("#")]


@pytest.fixture(autouse=True)
def _fresh_cache():
    yaml_io.clear_cache()
    yield
    yaml_io.clear_cache()


# ── the guard ─────────────────────────────────────────────────────────────

def test_no_framework_file_parses_yaml_itself():
    offences = []
    for d in _FRAMEWORK_DIRS:
        for path in sorted((ROOT / d).rglob("*.py")):
            if path == ROOT / "core" / "yaml_io.py":
                continue
            for n in _direct_calls(path.read_text(encoding="utf-8")):
                offences.append(f"{path.relative_to(ROOT)}:{n}")
    assert not offences, (
        "Read YAML through core.yaml_io (load_file / load_text), not yaml.safe_load "
        "- a direct call re-parses the same text every time it runs:\n  "
        + "\n  ".join(offences))


def test_the_guard_would_notice_a_direct_call():
    assert _direct_calls("cfg = yaml.safe_load(path.read_text())") == [1]
    assert _direct_calls("x = 1\ndata = yaml.load(f, Loader=yaml.SafeLoader)") == [2]
    assert _direct_calls("cfg = yaml_io.load_file(path)") == []
    assert _direct_calls("# yaml.safe_load(x) is what we used to do") == []


# ── the reader ────────────────────────────────────────────────────────────

def test_same_text_is_parsed_once(monkeypatch):
    calls = {"n": 0}
    real = yaml.safe_load

    def counting(text):
        calls["n"] += 1
        return real(text)

    monkeypatch.setattr(yaml, "safe_load", counting)
    for _ in range(5):
        assert yaml_io.load_text("a: 1\nb: [2, 3]\n") == {"a": 1, "b": [2, 3]}
    assert calls["n"] == 1


def test_a_rewritten_file_is_read_afresh_even_in_the_same_second(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("value: 1\n", encoding="utf-8")
    stamp = path.stat().st_mtime
    assert yaml_io.load_file(path) == {"value": 1}
    path.write_text("value: 2\n", encoding="utf-8")
    os.utime(path, (stamp, stamp))              # same timestamp as before
    assert yaml_io.load_file(path) == {"value": 2}


def test_each_caller_gets_its_own_copy():
    first = yaml_io.load_text("agents:\n  a: {enabled: true}\n")
    first["agents"]["a"]["enabled"] = False
    first["agents"]["added"] = 1
    assert yaml_io.load_text("agents:\n  a: {enabled: true}\n") == {"agents": {"a": {"enabled": True}}}


def test_a_parse_error_is_raised_every_time():
    for _ in range(2):
        with pytest.raises(yaml.YAMLError):
            yaml_io.load_text("a: [unclosed\n")


def test_same_answers_as_safe_load():
    for text in ("", "   \n", "- 1\n- two\n", "k: null\n", "x: 2026-12-03\n", "on: yes\n"):
        assert yaml_io.load_text(text) == yaml.safe_load(text)
    assert yaml_io.load_text(b"k: v\n") == {"k": "v"}


def test_a_missing_file_raises_like_reading_it_would(tmp_path):
    with pytest.raises(FileNotFoundError):
        yaml_io.load_file(tmp_path / "absent.yaml")


def test_the_validator_gate_no_longer_reparses_config(monkeypatch):
    """The call that made the suite slow: read the configured inventory many
    times in one process - config.yaml is parsed once."""
    from validators.method_resolution_validator import _load_configured_inventory
    calls = {"n": 0}
    real = yaml.safe_load

    def counting(text):
        calls["n"] += 1
        return real(text)

    monkeypatch.setattr(yaml, "safe_load", counting)
    for _ in range(50):
        _load_configured_inventory(ROOT)
    assert calls["n"] == 1
