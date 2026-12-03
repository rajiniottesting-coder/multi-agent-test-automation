"""
One way to read YAML: parsed once per distinct text, handed out as a copy.

Why this exists
---------------
The framework reads `config/config.yaml` from dozens of places, and several of
them sit inside loops: the validator gate re-read it for every file it checked,
so one gate pass parsed the same text hundreds of times. PyYAML's safe loader
is pure Python and slow - in the unit suite that repetition cost about two
thirds of the whole run (412 s with it, 125 s without).

How it stays correct
--------------------
- The cache key is the TEXT, not the path or its timestamp. A file that is
  rewritten (a test's temporary config, a step that edits config mid-run) has
  different text and is parsed afresh, even within the same second.
- Every caller gets its own deep copy, so one caller changing the dict it got
  can never change what the next caller reads.
- A parse error is never cached: the next call raises it again.
- The cache is bounded (least recently used out first), so a long process that
  reads many different texts does not grow without limit.

Framework code must read YAML through here, never through `yaml.safe_load`
directly - tests/unit/test_one_yaml_reader.py fails if it does.
"""
from __future__ import annotations

import copy
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

_CACHE_SIZE = 64


@lru_cache(maxsize=_CACHE_SIZE)
def _parse(text: str) -> Any:
    return yaml.safe_load(text)


def load_text(text: str | bytes) -> Any:
    """`yaml.safe_load(text)`, parsed once per distinct text; a private copy."""
    if isinstance(text, bytes):
        text = text.decode("utf-8")
    return copy.deepcopy(_parse(text))


def load_file(path: str | Path) -> Any:
    """Read `path` as UTF-8 and parse it like `load_text`.

    Raises what reading or parsing raises (missing file, bad YAML), exactly as
    `yaml.safe_load(Path(path).read_text())` would.
    """
    return load_text(Path(path).read_text(encoding="utf-8"))


def clear_cache() -> None:
    """Forget every parsed text (for a test that swaps the parser itself)."""
    _parse.cache_clear()
