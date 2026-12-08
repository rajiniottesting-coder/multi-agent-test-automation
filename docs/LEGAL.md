# Legal: licence, third-party components, generated output

This page tracks what has to be decided before the framework is shipped to
anyone outside its owner. It is a list for a legal review, not legal advice.

## The framework's licence - OPEN

`LICENSE` says that **no licence has been granted yet**: all rights reserved,
no permission beyond what the law allows without a licence. The owner has not
chosen between a proprietary licence and an open-source one.

The decision must cover:

- [ ] **Who holds the copyright** (a person, an employer, both) and the name
      that goes on the notice.
- [ ] **The licence** - proprietary (terms of use for customers), or open
      source (Apache-2.0 adds a patent grant; MIT is the shortest). Replace
      `LICENSE` with its full text and add the name to `pyproject.toml` once
      the framework is packaged.
- [ ] **Contributions** - whether outside contributions are accepted, and
      under which agreement.
- [ ] **The third-party review below**, signed off.
- [ ] **Generated output** - who owns the test cases, code and comments the
      agents write for a customer (below).

## Third-party components

`THIRD_PARTY_NOTICES.md` lists every package `requirements.lock` installs,
with its version and the licence it declares (`python -m
scripts.third_party_notices`; the unit suite fails when one is missing).
The framework uses them as installed libraries, unmodified, and ships none of
their code in this repository. To review:

| Package | Declared licence | Why it is installed | Note for the review |
|---|---|---|---|
| pygithub | LGPL | The GitHub adapter | Used as an unmodified, separately installed library |
| certifi, orjson, pytest-html, pytest-metadata, pytest-base-url, pytest-rerunfailures | MPL-2.0 (orjson: with Apache-2.0 or MIT) | TLS roots; JSON; test reports and re-runs | File-level copyleft applies to changes of their own files; none is changed |
| text-unidecode | Artistic License (or GPL) | Required by python-slugify, required by pytest-playwright | Dual licence: the Artistic License is the one declared |
| shellcheck-py | MIT (wraps the ShellCheck binary, GPL-3.0) | Lints the workflows' shell in the unit suite | A development tool: runs in CI, not part of what the pipeline produces |
| tiktoken | not declared in its metadata | Required by langchain-openai | The project states MIT on its home page - confirm |

## The model provider's terms

The prompts listed in `docs/DATA_HANDLING.md` go to the gateway and model
provider configured in `OPENAI_API_BASE`. Their terms decide retention,
training use and processing region; an adopting organisation accepts them for
its own data.

## Generated output

The agents write test cases, test code, pull request comments and reports
from a customer's stories and application. Before shipping, decide and state
in the customer terms who owns that output, and that a person reviews and
merges it (the framework never merges its own code).
