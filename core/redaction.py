"""Nothing secret leaves the pipeline in text it writes for people.

Agent 3's failure note on a pull request, the pipeline health alerts and the
agents' notices on a story (integrations.tracker.add_markdown_comment - a
refused story's reasons, say) carry an error's message, and an error can quote
what it was given. Before any of them is posted, `redact()` removes:

  - the value of every credential the workflows pass (SECRET_ENV, the adapters'
    declared credentials and the naming rule - a unit test
    fails when a workflow passes a secret this list does not name);
  - anything shaped like a token, whatever the value: model keys (`sk-`),
    every GitHub token kind (`ghp_` personal, `gho_` OAuth, `ghu_` user,
    `ghs_` App installation, `ghr_` refresh, `github_pat_` fine-grained) at
    any length and with dots - GitHub's App installation tokens are moving to
    a longer, stateless `ghs_` format (about 520 characters);
  - a private key block (`-----BEGIN ... PRIVATE KEY-----`), whole or cut off;
  - a gateway's key alias (`Key=<owner>_<id>`) and any email address;
  - the value of a credential-carrying HTTP header an error quotes
    (`Authorization`, `Cookie`, `Set-Cookie`, a `...-Token` header): an HTTP
    client's error can print the response's headers, session cookie included;
  - the signature or token of a signed URL (`sig=`, `signature=`,
    `X-Amz-Signature=`, `X-Goog-Signature=`, `token=`, `access_token=`): a
    failed download prints the URL it was redirected to, and a storage
    host's signed link lets anyone holding it read the file until it expires.

`error_text()` is the readable form of such an error for a person: its status
and the server's own message, without the request/response header dump.

One function for every caller, so the places that post text never disagree
about what is secret. Generic: no application or provider names a value.
"""
from __future__ import annotations

import os
import re
import sys
import threading

# Credentials named by the framework itself: the roles a pipeline file hands
# `qa job` (core/job_runner.py). A tool's own credentials are its adapter's -
# the model provider's, the repository host's token (adapter_credentials()) -
# or follow the naming rule below; no tool's name is listed here.
SECRET_ENV = (
    "QA_AGENT_TOKEN",
    "QA_RUN_TOKEN",
)
# The application's logins, whatever its roles: APP_USER_<ROLE>... and
# APP_PASSWORD... (core/test_run.py names them; scripts/app_secrets.py).
_APP_LOGIN = re.compile(r"^APP_(USER_[A-Z0-9_]+|PASSWORD(_[A-Z0-9_]+)?)$")
# And any variable NAMED like a credential - so another tracker's or host's
# token (GITLAB_TOKEN, AZURE_DEVOPS_PAT, SYSTEM_ACCESSTOKEN) is removed with no
# change here when its adapter arrives.
# An account's e-mail (a tracker's sign-in: JIRA_EMAIL on Jira) is treated
# the same way.
_SECRET_NAME = re.compile(r"(TOKEN|SECRET|PASSWORD|PRIVATE_KEY|API_KEY|(^|_)PAT|_EMAIL)$")


# adapter_credentials() runs for every log record (redact_log_records): the
# names are read once per configuration and registration, not per line. And
# loading a project's adapter module logs, which comes back here: a call
# made while one is already running answers with no names (the naming rule
# still holds) instead of loading the module again.
_ADAPTER_CREDENTIALS: dict = {}
_LOOKING = threading.local()


def _adapter_signature() -> tuple:
    """What the declared names depend on: the config file (path, size,
    modification time) and the adapters registered so far."""
    try:
        from config.paths import CONFIG_YAML
        st = os.stat(CONFIG_YAML)
        config = (str(CONFIG_YAML), st.st_size, st.st_mtime_ns)
    except Exception:                                              # noqa: BLE001
        config = None
    generations = []
    for name in ("integrations.model_provider", "integrations.repo_host"):
        module = sys.modules.get(name)
        if module is None:
            generations.append(None)
            continue
        table = getattr(module, "_CREDENTIALS", None)
        # The registry object too: a test that swaps it back (monkeypatch)
        # registers nothing, but the names change.
        generations.append((getattr(module, "GENERATION", None), id(table), len(table or ()),
                            id(getattr(module, "credentials", None))))
    return (config, *generations)


def adapter_credentials() -> set:
    """The secret variables the configured adapters declare - the model
    provider's credentials, the repository host's token - whatever they are
    named. Empty when an adapter cannot be read (the naming rule still holds)."""
    if getattr(_LOOKING, "busy", False):
        return set()
    key = _adapter_signature()
    if key in _ADAPTER_CREDENTIALS:
        return set(_ADAPTER_CREDENTIALS[key])
    _LOOKING.busy = True
    try:
        names = _read_adapter_credentials()
    finally:
        _LOOKING.busy = False
    _ADAPTER_CREDENTIALS.clear()
    _ADAPTER_CREDENTIALS[_adapter_signature()] = frozenset(names)
    return names


def _read_adapter_credentials() -> set:
    names: set = set()
    try:
        from integrations import model_provider
        names |= set(model_provider.credentials())
    except Exception:                                              # noqa: BLE001
        pass
    try:
        from integrations import repo_host
        token = repo_host.credentials()[0]
        if token:
            names.add(token)
    except Exception:                                              # noqa: BLE001
        pass
    return names


def is_credential_name(name: str) -> bool:
    """A variable named like a credential - a role the pipeline hands qa job
    (SECRET_ENV), an adapter's declared credential, an application login, or
    any name ending like a token, secret, password, key, PAT or account
    e-mail - whatever tool it is for."""
    return (name in SECRET_ENV or bool(_SECRET_NAME.search(name) or _APP_LOGIN.match(name))
            or name in adapter_credentials())


def _secret_values(env) -> list:
    names = (set(SECRET_ENV) | adapter_credentials()
             | {n for n in env if _SECRET_NAME.search(n) or _APP_LOGIN.match(n)})
    return sorted({(env.get(name) or "").strip() for name in names}, key=len, reverse=True)

_TOKEN = re.compile(r"\b(?:sk|gh[pousr]|github_pat)[-_][A-Za-z0-9_.\-]{8,}")
# A private key block, whole or cut off: BEGIN, then only what a key holds -
# base64, line breaks (also written \\n), the headers' `:`, `,` and `-` - up to
# its END line. A cut-off key ends at the first character no key holds (a
# quote, a bracket, a full stop). 9 Dec 2026, Agent 3 on #630: a test's
# cut-off key in the diff matched "to the end of the text" (`.*?...|\Z`), so
# the prompt lost everything after it - the review rules and the answer format
# - and the model continued the code instead of reviewing, three times.
_PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
                  r"(?:(?!-----END )[A-Za-z0-9+/=\s:,\\-])*"
                  r"(?:-----END [A-Z ]*PRIVATE KEY-----)?")
# The alias runs to the next space or closing punctuation; a sentence's
# comma, bracket or full stop after it stays.
_KEY_ALIAS = re.compile(r"\bKey=[^\s,;)\]'\"]*[^\s,;)\]'\".]")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")

# A credential-carrying header's value, quoted or not, as an error prints it
# (`'Set-Cookie': 'session=...'`, `Authorization: Bearer ...`).
_HEADER = re.compile(r"(?i)(\b(?:proxy-)?authorization|\bset-cookie|\bcookie|\b[\w-]*-token)"
                     r"(['\"]?\s*[:=]\s*)(['\"]?)([^'\"\n]*)")
# The secret part of a signed URL's query string.
_SIGNED_QUERY = re.compile(r"(?i)([?&](?:sig|signature|x-amz-signature|x-amz-security-token|"
                           r"x-goog-signature|token|access_token)=)[^&\s'\"]+")
# An HTTP client's dump of the headers it sent or received.
_HEADER_DUMP = re.compile(r"(?is)\s*(?:request|response)\s+headers\s*=\s*\{.*?(?:\}|\Z)")
MARK = "[redacted]"


def redact(text: str, env=None) -> str:
    """`text` with every secret value and secret-shaped string replaced."""
    env = os.environ if env is None else env
    text = str(text or "")
    values = _secret_values(env)
    for value in values:
        if len(value) >= 8:
            text = text.replace(value, MARK)
    text = _PEM.sub(MARK, text)
    text = _TOKEN.sub(MARK, text)
    text = _KEY_ALIAS.sub(f"Key={MARK}", text)
    text = _HEADER.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{MARK}", text)
    text = _SIGNED_QUERY.sub(lambda m: m.group(1) + MARK, text)
    return _EMAIL.sub(MARK, text)


def secrets_removed(text: str, env=None) -> str:
    """`text` with credential VALUES removed - for what is sent to the model
    gateway, not posted for people: every SECRET_ENV value, a private key
    block, a token-shaped string. Emails and other test data stay: a prompt
    carries the application's test data on purpose (core.md), and a changed
    prompt would change what is generated. Unchanged text is returned as is,
    so a cached prompt prefix keeps its bytes."""
    env = os.environ if env is None else env
    text = str(text or "")
    out = text
    values = _secret_values(env)
    for value in values:
        if len(value) >= 8:
            out = out.replace(value, MARK)
    out = _TOKEN.sub(MARK, _PEM.sub(MARK, out))
    return text if out == text else out


def _forms(value: str) -> list:
    """The ways a value is written into a browser trace: as typed, JSON-escaped
    (the trace's action log), and URL-encoded (a form body or query string)."""
    import json
    from urllib.parse import quote, quote_plus
    return list(dict.fromkeys(f.encode("utf-8") for f in (
        value, json.dumps(value)[1:-1], quote(value, safe=""), quote_plus(value)) if f))


# Lower than the 8 of redact(): a trace holds a short password too, and
# nothing in it is prose a short value could be mistaken in. Do not align them.
def scrub_file(path, env=None, min_len: int = 4) -> int:
    """Remove every credential value (`_secret_values`: the application's logins
    and every variable named like a credential) from a failure-evidence file in
    place - each entry of a zip (a Playwright trace), or the bytes of any other
    file - in each form the browser writes it. Returns how many were replaced.

    Why: a failed test's Playwright trace records what was typed (the login
    form's password among it) and the request bodies, and it is uploaded as a
    run artifact - which anyone signed in can download from a public repository.
    Screenshots and videos show a password field masked; they are not read."""
    import io
    import zipfile
    from pathlib import Path
    env = os.environ if env is None else env
    forms = sorted({f for v in _secret_values(env) if len(v) >= min_len for f in _forms(v)},
                   key=len, reverse=True)
    path = Path(path)
    if not forms or not path.is_file():
        return 0
    mark = MARK.encode("utf-8")

    def clean(data: bytes) -> tuple:
        n = 0
        for f in forms:
            if f in data:
                n += data.count(f)
                data = data.replace(f, mark)
        return data, n
    if zipfile.is_zipfile(path):
        out, total = io.BytesIO(), 0
        with zipfile.ZipFile(path) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zo:
            for item in zin.infolist():
                data, n = clean(zin.read(item.filename))
                total += n
                zo.writestr(item, data)
        if total:
            path.write_bytes(out.getvalue())
        return total
    data, n = clean(path.read_bytes())
    if n:
        path.write_bytes(data)
    return n


def error_text(error, limit: int = 300) -> str:
    """`<Type>: <message>` for a person, redacted: an HTTP error's status and
    the server's own text when the error carries them (`status_code`, `text`),
    never the header dump some clients append; whitespace collapsed; at most
    `limit` characters."""
    status = getattr(error, "status_code", None)
    server = getattr(error, "text", None)
    if status and isinstance(server, str) and server.strip():
        message = f"HTTP {status}: {server.strip()}"
    else:
        message = _HEADER_DUMP.sub("", str(error))
    message = " ".join(redact(message).split())
    text = f"{type(error).__name__}: {message}"
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


_LOG_REDACTION = False


def redact_log_records() -> None:
    """Every log record from here on is redacted before any handler sees it:
    its message, its arguments and its traceback (installed once, for the
    whole process - every agent and script imports `core`).

    A run's log is as public as the repository: GitHub masks the secret
    values it was given, nothing else. An error quoting a key, a token or an
    e-mail address went to the log as it was (10 Dec 2026, live: Agent 3's
    'Agent 3 failed: RuntimeError: ... Incorrect API key provided: sk-...
    (account ...@...)' and its traceback), while the same error was redacted
    on the pull request. Never raises: a record that cannot be redacted is
    logged as it is rather than lost."""
    global _LOG_REDACTION
    if _LOG_REDACTION:
        return
    import logging
    base = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        record = base(*args, **kwargs)
        try:
            message = record.getMessage()
            clean = redact(message)
            if clean != message:
                record.msg, record.args = clean, ()
            if record.exc_info and not record.exc_text:
                record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
        except Exception:                                      # noqa: BLE001
            pass
        return record

    logging.setLogRecordFactory(factory)
    _LOG_REDACTION = True

