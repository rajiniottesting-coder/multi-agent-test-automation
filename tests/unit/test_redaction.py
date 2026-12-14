"""Nothing secret reaches a PR comment or a health alert (core/redaction.py).

Found while the agents' GitHub App (F-30) was set up: GitHub announced that App
installation tokens move to a longer, stateless `ghs_` format (about 520
characters). The token pattern of Agent 3's failure note and of the health
alerts knew `ghp_`, `gho_` and `github_pat_` only - not `ghs_` (App), `ghu_`
or `ghr_` - and stopped at a dot. The two copies also named different secrets
(the health alerts missed APP_PASSWORD; neither named JIRA_EMAIL or
APP_USER_REGISTERED), and a private key quoted in an error was caught only by
its exact value. Now one function serves both, and a test ties its list of
secrets to the workflows. Generic names only.
"""
import re
from pathlib import Path

import pytest
import yaml

from core import redaction

ROOT = Path(__file__).resolve().parents[2]
M = redaction.MARK


@pytest.mark.parametrize("token", [
    "ghp_" + "a" * 36,                          # personal (classic)
    "gho_" + "b" * 36,                          # OAuth
    "ghu_" + "c" * 36,                          # user-to-server
    "ghs_" + "d" * 36,                          # App installation, today
    "ghr_" + "e" * 76,                          # refresh
    "github_pat_" + "f" * 82,                   # fine-grained personal
    "ghs_" + "x" * 200 + "." + "y" * 150 + "." + "z" * 160,   # stateless, ~520, with dots
    "sk-" + "g" * 48,                           # a model key
])
def test_every_token_shape_is_redacted_whole(token):
    out = redaction.redact(f"HTTP 401 for token {token} at /repos", env={})
    assert token not in out and out == f"HTTP 401 for token {M} at /repos"


def test_a_longer_app_token_is_not_cut_at_a_fixed_length():
    token = "ghs_" + "A1b2_-" * 86                 # 520 characters
    assert len(token) == 520
    assert redaction.redact(token, env={}) == M


def test_ordinary_words_are_left_alone():
    text = "task_runner failed: ask-for-help, gh is a CLI, sketch_12 ok"
    assert redaction.redact(text, env={}) == text


def test_a_private_key_whole_or_cut_off():
    pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIEow" + "Q" * 300 + "\n-----END RSA PRIVATE KEY-----"
    assert redaction.redact(f"bad key: {pem} (decode)", env={}) == f"bad key: {M} (decode)"
    cut = "-----BEGIN PRIVATE KEY-----\nMIIEvQ" + "Z" * 100
    assert redaction.redact(f"error near {cut}", env={}) == f"error near {M}"
    # an encrypted key's headers are inside the block
    enc = ("-----BEGIN RSA PRIVATE KEY-----\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,"
           "AB12\n\nMIIE" + "k" * 64 + "\n-----END RSA PRIVATE KEY-----")
    assert redaction.redact(f"[{enc}]", env={}) == f"[{M}]"


def test_a_cut_off_key_in_a_prompt_takes_only_itself():
    """9 Dec 2026, Agent 3 on #630: a test file's cut-off key in the diff was
    removed with everything after it - the review rules and the answer format
    - and the model continued the code instead of reviewing (three runs)."""
    source = ('    cut = "-----BEGIN PRIVATE KEY-----\\nMIIEvQ" + "Z" * 100\n'
              '    assert redaction.redact(cut) == M\n```\n\n'
              'REVIEW RULES: answer with the JSON object only.')
    for clean in (redaction.secrets_removed(source, env={}), redaction.redact(source, env={})):
        assert "REVIEW RULES: answer with the JSON object only." in clean
        assert "MIIEvQ" not in clean and '+ "Z" * 100' in clean
    # two keys: the first one's end is not looked for in the second
    two = f'a = "{"-----BEGIN PRIVATE KEY-----"}\\nAAAA"\nkeep me\nb = "{"-----END PRIVATE KEY-----"}"'
    assert "keep me" in redaction.secrets_removed(two, env={})


def test_every_configured_secret_value_and_emails():
    env = {"JIRA_API_TOKEN": "plain-value-123", "APP_PASSWORD": "Sup3rSecret!",
           "JIRA_EMAIL": "bot@example.org", "GH_APP_PRIVATE_KEY": "keymaterial42"}
    text = ("401 plain-value-123 / Sup3rSecret! / bot@example.org / keymaterial42 / "
            "Key=someone@x.y_123 / other@domain.io")
    out = redaction.redact(text, env=env)
    assert out == f"401 {M} / {M} / {M} / {M} / Key={M} / {M}"


def test_a_gateway_key_alias_without_an_email():
    """A gateway names the key it refused (`Key=<owner>_<id>`); the alias is
    not an email, so only its own rule removes it."""
    out = redaction.redact("Budget exceeded for Key=team_alpha_42, retry later", env={})
    assert out == f"Budget exceeded for Key={M}, retry later"
    for text, want in (("(Key=team.x_9)", f"(Key={M})"), ("Key=team_alpha_42.", f"Key={M}."),
                       ("refused: Key=a; next", f"refused: Key={M}; next")):
        assert redaction.redact(text, env={}) == want, text


def test_a_secret_holding_another_is_removed_whole():
    """Values are replaced longest first: replacing a shorter secret inside a
    longer one first would leave the rest of the longer one in the text."""
    env = {"JIRA_API_TOKEN": "abcdefgh", "APP_PASSWORD": "abcdefgh-and-a-tail"}
    out = redaction.redact("refused abcdefgh-and-a-tail", env=env)
    assert out == f"refused {M}", out


def test_a_short_value_is_not_redacted_everywhere():
    """A one- or two-character secret would blank that character all over the
    message - the reason identifiers are variables (test_workflow_secrets)."""
    assert redaction.redact("build 1 of 12", env={"APP_PASSWORD": "1"}) == "build 1 of 12"


def test_every_secret_a_workflow_passes_is_on_the_list():
    """A new secret in a workflow must be a credential to redaction (a role,
    an adapter's declared credential, or named like one), or its value could
    reach a PR comment or an alert unredacted."""
    missing = set()
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        data = yaml.safe_load(wf.read_text(encoding="utf-8"))
        for job in (data.get("jobs") or {}).values():
            envs = [job.get("env") or {}] + [s.get("env") or {} for s in job.get("steps") or []]
            for env in envs:
                for name, value in env.items():
                    if re.fullmatch(r"\$\{\{ (secrets|vars)\.\w+ != '' \}\}", str(value)):
                        continue        # whether it is set (the setup check): no value
                    if re.search(r"secrets\.|steps\.identity\.outputs\.token", str(value)):
                        if not redaction.is_credential_name(name):
                            missing.add(f"{wf.name}: {name}")
    assert not missing, f"credentials passed but not redacted: {sorted(missing)}"


def test_agent3_and_the_health_alerts_use_the_same_rule(monkeypatch):
    from agents.agent3_reviewer import failure_note
    from core.health_checks import _redact
    token = "ghs_" + "q" * 60
    monkeypatch.setenv("APP_PASSWORD", "app-pass-9876")
    note = failure_note(RuntimeError(f"refused {token} with app-pass-9876"))
    assert token not in note and "app-pass-9876" not in note and M in note
    assert _redact(f"refused {token} with app-pass-9876") == f"refused {M} with {M}"


def test_a_signed_urls_signature_is_redacted_and_the_rest_kept():
    """A failed artifact download printed the storage host's signed URL
    (13 Nov 2026): its signature let anyone read the file until it expired."""
    from core.redaction import redact
    sig = "LCSCqoPht8uVaGFv5v108Mj2zWEk%2B%2B7qRJY1sjDwtSY%3D"
    text = f"url: /artifacts/x.zip?rscd=attachment&se=2026-11-13&sig={sig}&ske=1 (Caused by"
    out = redact(text)
    assert sig not in out
    assert "sig=[redacted]&ske=1 (Caused by" in out and "?rscd=attachment&se=2026-11-13" in out
    assert "abc123" not in redact("https://s3.example/k?X-Amz-Signature=abc123&X-Amz-Date=1")
    assert "tok99" not in redact("https://h.example/f?access_token=tok99")
    assert redact("https://h.example/page?id=7&sort=asc") == "https://h.example/page?id=7&sort=asc"


def test_an_artifact_download_failure_logs_no_signed_url(caplog, monkeypatch):
    import logging
    from types import SimpleNamespace
    from integrations.github_client import GitHubClient
    c = GitHubClient.__new__(GitHubClient)
    art = SimpleNamespace(name="pytest-report-1", expired=False,
                          archive_download_url="https://api.example/zip")
    run = SimpleNamespace(get_artifacts=lambda: [art])
    c._repo = SimpleNamespace(get_workflow_run=lambda i: run)
    c.__dict__["token"] = "t"

    def refused(*a, **k):
        raise ConnectionError("Max retries exceeded with url: /a.zip?sv=1&sig=SECRETSIG123 (proxy)")
    monkeypatch.setattr("requests.get", refused)
    with caplog.at_level(logging.WARNING):
        assert c.get_run_artifact_file(1, "pytest-report-", "junit.xml") is None
    assert "SECRETSIG123" not in caplog.text and "sig=[redacted]" in caplog.text


def test_no_credential_value_reaches_the_model(monkeypatch, caplog):
    """P0-7 (SECURITY.md): a story, a test case, an error or a page can quote
    a credential; it is removed from every prompt before the call. Test data
    the prompt carries on purpose (an email in core.md) stays, and a message
    with nothing to remove is sent as the same object (its cached prefix
    keeps its bytes)."""
    from langchain_core.messages import HumanMessage, SystemMessage
    from core import llm_client, spend_budget
    from core.redaction import secrets_removed
    monkeypatch.setenv("APP_PASSWORD", "Very$ecret-pass")
    text = "log in as qa.user@example.com with Very$ecret-pass; key sk-abcdefgh12345678"
    assert secrets_removed(text) == "log in as qa.user@example.com with [redacted]; key [redacted]"
    assert secrets_removed("nothing here") == "nothing here"

    sent = []
    monkeypatch.setattr(spend_budget, "check_before_call", lambda: None)
    client = llm_client.LLMClient.__new__(llm_client.LLMClient)
    client.max_input_tokens = None
    clean = SystemMessage(content=[{"type": "text", "text": "rules", "cache_control": {"type": "ephemeral"}}])
    leaky = HumanMessage(content=f"story says: {text}")
    import logging
    with caplog.at_level(logging.WARNING, logger="core.llm_client"):
        client._call_with_quota_check(lambda m: sent.append(m) or "ok", [clean, leaky])
    assert "removed from 1 message(s)" in caplog.text
    (msgs,) = sent
    assert msgs[0] is clean, "nothing removed: the same message, the cache prefix intact"
    assert "Very$ecret-pass" not in msgs[1].content and "sk-abcdefgh" not in msgs[1].content
    assert "qa.user@example.com" in msgs[1].content


def test_a_moved_finding_is_not_a_new_secret():
    """The Security workflow compares by file and secret hash: a line added
    above a known, audited finding does not turn it red; a new one does."""
    from scripts.check_secrets import new_findings
    baseline = {"results": {"docs/a.md": [{"hashed_secret": "h1", "line_number": 10}]}}
    moved = {"results": {"docs/a.md": [{"hashed_secret": "h1", "line_number": 25,
                                        "type": "Private Key"}]}}
    assert new_findings(moved, baseline) == []
    planted = {"results": {"docs/a.md": [{"hashed_secret": "h2", "line_number": 3,
                                          "type": "Secret Keyword"}]}}
    assert new_findings(planted, baseline) == ["docs/a.md:3 Secret Keyword"]


def test_another_tools_credentials_are_removed_by_their_names():
    """A new adapter's token needs no change here: a variable NAMED like a
    credential is removed too (9 Dec 2026, tool neutrality)."""
    from core.redaction import redact, secrets_removed
    part = "q7Zr" * 4
    env = {"GITLAB_TOKEN": "glx-" + part, "AZURE_DEVOPS_PAT": "az" + part,
           "SYSTEM_ACCESSTOKEN": "sys" + part, "CLASSPATH": "/opt/lib/classes" + part,
           "SHORT_TOKEN": "abc"}
    text = " ".join(env.values())
    for out in (redact(text, env), secrets_removed(text, env)):
        assert "glx-" + part not in out and "az" + part not in out and "sys" + part not in out
        assert "/opt/lib/classes" + part in out and " abc" in out


# ── failure evidence (10 Dec 2026: the repository became public) ──────────

def test_a_failed_tests_trace_keeps_no_login_secret(tmp_path):
    """A failed test's Playwright trace records what was typed and the form
    it posted; it is uploaded as a run artifact, which anyone signed in can
    download from a public repository. A real trace, scrubbed."""
    import os
    import zipfile
    sync = pytest.importorskip("playwright.sync_api")
    password, user = 'S3cr et&"pass/1', "tester+1@example.org"
    env = {"APP_PASSWORD": password, "APP_USER_MEMBER": user, "PATH": "x"}
    pw = sync.sync_playwright().start()
    try:
        try:
            exe = os.environ.get("CHROMIUM_EXECUTABLE")
            browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        except Exception as exc:                                   # noqa: BLE001
            pytest.skip(f"no browser to launch here: {type(exc).__name__}")
        context = browser.new_context()
        context.tracing.start(screenshots=True, snapshots=True, sources=True)
        page = context.new_page()
        page.set_content('<form><input id="u"><input id="p" type="password"></form>')
        page.fill("#u", user)
        page.fill("#p", password)
        trace = tmp_path / "t.trace.zip"
        context.tracing.stop(path=str(trace))
        browser.close()
    finally:
        pw.stop()
    forms = [f for v in (password, user) for f in redaction._forms(v)]

    def found():
        with zipfile.ZipFile(trace) as z:
            return [f for n in z.namelist() for f in forms if f in z.read(n)]
    assert found(), "the trace holds what was typed - the reason for the scrub"
    assert redaction.scrub_file(trace, env) > 0
    assert found() == [] and zipfile.ZipFile(trace).testzip() is None
    assert redaction.scrub_file(trace, env) == 0                  # nothing left
    body = tmp_path / "body.txt"                # a form body: URL-encoded; short values stay
    body.write_bytes(b"email=a%40b.org&password=p%40ss+word 123")
    assert redaction.scrub_file(body, {"APP_USER_X": "a@b.org", "APP_PASSWORD": "p@ss word",  # pragma: allowlist secret
                                       "APP_PASSWORD_X": "123"}) == 2
    assert body.read_bytes() == b"email=[redacted]&password=[redacted] 123"
    for conftest in ("tests/conftest.py", "examples/todomvc/tests/conftest.py"):
        assert "scrub_file(trace)" in Path(conftest).read_text(encoding="utf-8"), conftest



def test_a_log_record_is_redacted_before_any_handler_sees_it():
    """A run's log is public with the repository (10 Dec 2026: Agent 3 logged
    'Incorrect API key provided: sk-... (account ...@...)' and its traceback
    as they were, while its pull-request note was redacted)."""
    import io
    import logging

    import core  # noqa: F401  - importing core installs the redaction
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(message)s"))
    log = logging.getLogger("test.redaction.records")
    log.addHandler(handler)
    log.propagate = False
    log.setLevel(logging.INFO)
    token = "sk" + "-proj-" + "abcdef0123456789abcd"  # pragma: allowlist secret
    email = "someone" + "@example.org"
    try:
        try:
            raise RuntimeError(f"Incorrect API key provided: {token} ({email})")
        except RuntimeError as e:
            log.error("Agent failed: %s", e, exc_info=True)
        log.info("plain line %d", 3)
    finally:
        log.removeHandler(handler)
        log.propagate = True
    out = stream.getvalue()
    assert token not in out and email not in out
    assert out.count("[redacted]") >= 4               # message and traceback, both values
    assert "plain line 3" in out                      # an ordinary record is unchanged
