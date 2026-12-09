"""The JSON an agent stores in a tracker, written and read back in one place.

Agents keep machine data in issue descriptions and comments as a fenced code
block, written in Markdown (json_block) and turned into the tracker's own
markup by its adapter (integrations.tracker.tracker_text). Read back, the
block comes in the tracker's form:

    ```json            a tracker that stores Markdown
    {...}
    ```

    {code:json}        Jira (wiki markup), and every block stored before the
    {...}              framework wrote Markdown
    {code}

A person who edits the issue in Jira's editor makes Jira store the block
again, and it comes back WITHOUT the line breaks round the JSON:

    {code:json}{...}{code}

Every reader used to require the line breaks, so after a person decided an
Impact Review (an edit by design) Agent 0's report could no longer be read
from it - the outcome measurement, the repeat check and the delta all saw
"no report" without a word. This is the one reader for such blocks; it
accepts every form above and any `{code...}` or ``` opener.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable

# Openers and the closer each pairs with: Jira's {code} macro, a Markdown fence.
_FORMS = ((re.compile(r"\{code(?::[^}]*)?\}"), "{code}"),
          (re.compile(r"```[a-zA-Z]*[ \t]*"), "```"))


def json_block(value: Any, indent: int = 1) -> str:
    """`value` as a Markdown ```json block - the only form the framework
    writes; the adapter renders it in the tracker's markup."""
    return "```json\n" + json.dumps(value, indent=indent) + "\n```"


def read_json_block(text: str, accept: Callable[[Any], bool] | None = None) -> Any | None:
    """The JSON value of the first code block that holds valid JSON (and that
    `accept` accepts, when given), else None.

    The stored JSON may itself contain a closing tag (a test case quoting
    Jira markup, a failure quoting a fence), so each closing tag after an
    opener is tried in turn, and the first span that parses wins. `accept`
    skips other blocks that happen to parse: a defect's quoted failure can be
    a bare `404` or `[]` above its triage data.
    """
    text = text or ""
    openers = sorted(((m.start(), m.end(), close) for rx, close in _FORMS
                      for m in rx.finditer(text)))
    for _begin, start, close in openers:
        end = text.find(close, start)
        while end != -1:
            try:
                value = json.loads(text[start:end].strip())
            except ValueError:
                end = text.find(close, end + 1)
                continue
            if accept is None or accept(value):
                return value
            break
    return None
