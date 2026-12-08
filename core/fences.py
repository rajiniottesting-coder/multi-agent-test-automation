"""A Markdown code fence that the text inside it cannot close.

A prompt or a comment that shows a file in a fence of three backticks breaks
when the file itself holds three backticks (a docstring's example, a guide,
a test of a fence parser): the fence ends there, the rest of the file reads
as instructions, and a fence left open swallows everything after it - the
instructions included. 8 Dec 2026, Agent 3 on #610: the changed files with an
odd number of fence lines (agents/agent3_reviewer.py, a test) left the review
prompt's closing instructions inside a code block, and the model answered by
continuing the code, four times.

CommonMark: a fence closes only on a run of backticks at least as long as
the one that opened it, so a fence one longer than the longest run inside the
text holds any text.
"""
from __future__ import annotations

import re

_RUN = re.compile(r"`+")


def fenced(text: str, info: str = "") -> str:
    """`text` in a backtick fence longer than any backtick run it holds."""
    text = "" if text is None else str(text)
    longest = max((len(m.group(0)) for m in _RUN.finditer(text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{info}\n{text}\n{fence}"
