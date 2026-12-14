# Legal: licence, third-party components, generated output

This page records the framework's licence and what was reviewed around it.
It is a record, not legal advice.

## The framework's licence - MIT (decided 9 Dec 2026)

`LICENSE` is the MIT License, copyright (c) 2026 Rajkumar T. Anyone may use,
copy, modify, merge, publish, distribute, sublicense and sell copies of the
framework, provided the copyright and permission notice are kept; it comes
without warranty. The container image carries the same licence
(`org.opencontainers.image.licenses="MIT"`) and the release archive ships
`LICENSE`.

What that decision means, and what stays open:

- [x] **The licence** - MIT.
- [x] **The holder named on the notice** - Rajkumar T.
- [ ] **That the holder owns the copyright** - the framework was built while
      employed: under India's Copyright Act, section 17(c), a work made in the
      course of employment belongs to the employer unless agreed otherwise.
      Confirm in writing with the employer before relying on the notice.
- [ ] **Selling it** - MIT lets every recipient use and resell the code for
      free, so a paid product cannot rest on a licence for this code. A paid
      offer would be support, hosting or features released under other terms.
- [ ] **Contributions** - whether outside contributions are accepted; under
      MIT they normally come in under the same licence ("inbound = outbound").
- [x] **The third-party review below** - every runtime dependency's licence
      allows use in an MIT-licensed framework; the development-only tools
      (actionlint, ShellCheck - GPL-3.0) are left out of the container image.
- [ ] **Generated output** - state in any customer terms who owns the test
      cases, code and comments the agents write for that customer (below).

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
| shellcheck-py | MIT (wraps the ShellCheck binary, GPL-3.0) | Lints the workflows' shell in the unit suite | A development tool: runs in CI, not part of what the pipeline produces, and not installed in the container image (`scripts/runtime_lock.py`) |
| tiktoken | not declared in its metadata | Required by langchain-openai | The project states MIT on its home page - confirm |

## The model provider's terms

The prompts listed in `docs/DATA_HANDLING.md` go to the gateway and model
provider configured (config.yaml `model_provider`; the default provider's
endpoint is `OPENAI_API_BASE`). Their terms decide retention,
training use and processing region; an adopting organisation accepts them for
its own data.

## Generated output

The agents write test cases, test code, pull request comments and reports
from a customer's stories and application. Before shipping, decide and state
in the customer terms who owns that output, and that a person reviews and
merges it (the framework never merges its own code).
