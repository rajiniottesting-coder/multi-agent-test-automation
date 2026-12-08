"""When a model answer runs out of room, and when Agent 1 gives a story back:
a truncated answer is shown with its evidence and names the config key that
raises the cap; a failure the next run would only repeat (or a story that
needs a person) is handed back - trigger label removed, one comment saying
why - instead of being drafted again every scan.
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from core.schemas import TestCase, TestCaseList, TestStep


ROOT = Path(__file__).resolve().parents[2]


def _tc(title, *expected):
    return TestCase(title=title, description="d", steps=[
        TestStep(step_number=i, action=f"do {i}", expected_result=e)
        for i, e in enumerate(expected, 1)], expected_outcome="done")


def test_a_loop_is_named_and_large_content_is_not():
    from core.llm_client import truncation_evidence
    loop = "\n".join(['  "expected_result": "The item is shown in the list again and again",'] * 60)
    lines = truncation_evidence(loop)
    assert any("LIKELY A LOOP" in x for x in lines) and any("most repeated  : x60" in x for x in lines)
    varied = "\n".join(f'  "action": "step number {i} does a different thing entirely here",'
                       for i in range(60))
    lines = truncation_evidence(varied)
    assert any("no loop seen" in x for x in lines)
    assert lines[-1].startswith("  last characters:") and "step number 59" in lines[-1]


@pytest.mark.parametrize("content", [None, "", [{"type": "text", "text": "abc"}], 42])
def test_the_evidence_never_raises(content):
    from core.llm_client import truncation_evidence
    assert truncation_evidence(content)


def test_the_truncation_report_logs_the_evidence(caplog):
    from core.llm_client import OutputTruncatedError, _check_output_not_truncated
    response = NS(response_metadata={"finish_reason": "length"},
                  usage_metadata={"output_tokens": 10}, content="x " * 500)
    with caplog.at_level(logging.ERROR), pytest.raises(OutputTruncatedError):
        _check_output_not_truncated(response, label="structured:Thing", cap=10, knob="k")
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "repetition     :" in text and "last characters:" in text


def test_a_truncation_names_the_config_key_that_raises_the_cap(monkeypatch):
    """An agent whose cap is a config.yaml value names that key, so raising
    it is a config change, not a code change."""
    from pydantic import BaseModel
    from core import llm_client
    from core.llm_client import LLMClient, OutputTruncatedError
    monkeypatch.setenv("OPENAI_API_KEY", "test")

    class Thing(BaseModel):
        x: int

    truncated = NS(response_metadata={"finish_reason": "length"},
                   usage_metadata={"output_tokens": 10}, content="{")
    for setting, named in (("agents.agent1_analyst.max_output_tokens",
                            "raise agents.agent1_analyst.max_output_tokens in config/config.yaml"),
                           (None, "raise max_output_tokens in the LLMClient(...) call")):
        client = LLMClient(max_output_tokens=10, cap_setting=setting)
        monkeypatch.setattr(client, "_call_with_quota_check", lambda fn, msgs: truncated)
        monkeypatch.setattr(llm_client, "_record_usage", lambda *a, **k: None)
        with pytest.raises(OutputTruncatedError, match=named.replace("(", r"\(").replace(
                ")", r"\)").replace(".", r"\.")):
            client.invoke_structured("s", "u", Thing)


def test_the_stop_comment_names_a_setting_never_a_code_change():
    from agents.agent1_analyst import hand_back
    from core.llm_client import OutputTruncatedError

    class T:
        def __init__(self):
            self.comments = []

        def remove_label(self, key, label):
            pass

        def add_comment(self, key, body):
            self.comments.append(body)

    t = T()
    hand_back(t, "AB-1", OutputTruncatedError(
        "x: output truncated at the 9-token cap. To re-run with more room: raise a.b in "
        "config/config.yaml (currently 9)", setting="a.b"), {"selection": {"required_labels": ["go"]}})
    assert "raise a.b in config.yaml" in t.comments[0] and "To re-run" not in t.comments[0]


def test_agent1_reads_its_output_room_from_config():
    import yaml
    shipped = yaml.safe_load(Path("config/config.yaml").read_text())
    # The value is a project's to tune (lowered for a validation, say): the
    # test checks it is usable, never what it is (E95).
    cap = shipped["agents"]["agent1_analyst"]["max_output_tokens"]
    assert isinstance(cap, int) and cap > 0
    source = Path("agents/agent1_analyst.py").read_text()
    assert 'cap_setting="agents.agent1_analyst.max_output_tokens"' in source
    assert "max_output_tokens=12288)" not in source, "the cap is read from config, not fixed"


def test_which_failures_stop_retrying():
    from agents.agent1_analyst import stops_retrying
    from core.llm_client import OutputTruncatedError
    from core.spend_budget import BudgetExceeded
    from core.test_case_rules import DraftRejected
    assert stops_retrying(OutputTruncatedError("x")) and stops_retrying(DraftRejected("x"))
    from core.llm_client import PromptTooLargeError
    assert stops_retrying(PromptTooLargeError("x", setting="a.b")), "the same prompt again"
    assert not stops_retrying(ValueError("x")) and not stops_retrying(ConnectionError("x"))
    assert not stops_retrying(BudgetExceeded("day", "x"))
    assert issubclass(DraftRejected, ValueError), "callers catching ValueError still do"


class _Tracker:
    def __init__(self):
        self.removed, self.comments = [], []

    def remove_label(self, key, label):
        self.removed.append((key, label))

    def add_comment(self, key, body):
        self.comments.append((key, body))


def test_hand_back_removes_the_trigger_and_says_why():
    from agents.agent1_analyst import STOPPED, hand_back
    from core.llm_client import OutputTruncatedError
    t = _Tracker()
    err = OutputTruncatedError("structured:Draft: output truncated at the 9-token cap. "
                               "To re-run with more room: raise it")
    removed = hand_back(t, "AB-1", err, {"selection": {"required_labels": ["go"]}})
    assert removed == ["go"] and t.removed == [("AB-1", "go")]
    (key, body), = t.comments
    assert key == "AB-1" and body.startswith(STOPPED)
    assert "output truncated at the 9-token cap" in body and "To re-run" not in body
    assert "Add `go` again to retry" in body


def test_the_scan_hands_back_only_such_failures_and_never_in_a_dry_run():
    src = (ROOT / "agents" / "agent1_analyst.py").read_text(encoding="utf-8")
    assert "if stops_retrying(e) and not args.dry_run:" in src


def test_the_scans_count_repeated_failures_and_skip_held_stories():
    """G8: Agents 0, 1 and 2 skip a held story and count a story's failed scans
    (core/scan_attempts.py; behaviour in test_agent0_end_to_end)."""
    for name, selections in (("agent0_impact.py", 1), ("agent1_analyst.py", 1),
                             ("agent2_coder.py", 3)):
        src = (ROOT / "agents" / name).read_text(encoding="utf-8")
        assert src.count("scan_attempts.selection_without_held(") == selections, name
        assert "scan_attempts.record_failure(" in src and "scan_attempts.record_success(" in src


def test_an_outage_is_never_counted_as_the_story_failing():
    import httpx
    import openai
    from core import scan_attempts as sa
    from core.llm_client import ModelUnavailableError
    resp = httpx.Response(503, request=httpx.Request("GET", "http://tracker"))
    assert sa.is_outage(ModelUnavailableError("down"))
    assert sa.is_outage(openai.InternalServerError("503", response=resp, body=None))
    assert sa.is_outage(ConnectionError("reset")) and sa.is_outage(TimeoutError())

    class TrackerError(Exception):
        status_code = 502
    assert sa.is_outage(TrackerError())
    assert not sa.is_outage(KeyError("field")) and not sa.is_outage(ValueError("bad"))
    sel = sa.selection_without_held({"excluded_labels": ["ai-skip"]})
    assert sel["excluded_labels"] == ["ai-skip", "ai-retry-hold"]


def test_a_draft_broken_twice_raises_draft_rejected(monkeypatch):
    from agents import agent1_analyst
    from core.test_case_rules import DraftRejected
    monkeypatch.setattr("core.test_case_rules.load_persistent_pages", lambda: {})
    bad = TestCaseList(story_summary="s", test_cases=[_tc("A", "continues the same session")])

    class LLM:
        def invoke_structured(self, **kw):
            return bad
    with pytest.raises(DraftRejected):
        agent1_analyst._draft_test_cases(LLM(), "PROMPT")


# ── a partial set is handed back; the impact-aware draft has room to answer ───

def test_a_partial_set_is_handed_back_with_what_to_do():
    from agents.agent1_analyst import NEEDS_A_PERSON_WHY, STOPPED, hand_back

    class T:
        def __init__(self):
            self.removed, self.comments = [], []

        def remove_label(self, k, label):
            self.removed.append(label)

        def add_comment(self, k, body):
            self.comments.append(body)
    t = T()
    why = NEEDS_A_PERSON_WHY["partial_test_cases"].format(n=1)
    assert hand_back(t, "AB-1", why, {"selection": {"required_labels": ["go"]}}) == ["go"]
    (body,) = t.comments
    assert body.startswith(STOPPED) and "take a place another story waits for" in body
    assert "1 test case(s) are linked" in body and "Add `go` again to retry" in body
    src = (ROOT / "agents" / "agent1_analyst.py").read_text(encoding="utf-8")
    # R1 (14 Nov 2026): a story not ready is handed back the same way.
    assert 'if result.get("status") in (_NEEDS_A_PERSON | _NOT_READY) and not args.dry_run:' in src


def test_the_budget_grows_with_the_approved_cases():
    from agents.agent1_impact import BASE_OUTPUT_TOKENS, MAX_OUTPUT_TOKENS, output_budget
    assert output_budget(0) == BASE_OUTPUT_TOKENS
    assert output_budget(7) > 2 * BASE_OUTPUT_TOKENS > output_budget(1)
    assert output_budget(100) == MAX_OUTPUT_TOKENS
    src = (ROOT / "agents" / "agent1_analyst.py").read_text(encoding="utf-8")
    assert "max_output_tokens=output_budget(len(impacted))" in src


def test_an_empty_truncated_answer_is_named_as_reasoning():
    from core.llm_client import truncation_evidence
    lines = truncation_evidence("", {"output_token_details": {"reasoning": 12288}})
    assert "the answer never began" in lines[0] and "12,288 tokens" in lines[1]
    assert "not a loop" in truncation_evidence(None)[1]


# ── X10: the input cap of Agents 1 and 2 ────────────────────────────────────

def test_a_prompt_over_the_input_cap_is_refused_before_anything_is_spent(monkeypatch):
    """Over the cap: nothing sent, the budget not even asked, and the message
    names the key and what makes a prompt this large. At the cap: sent."""
    from core import llm_client, spend_budget
    from core.llm_client import LLMClient, PromptTooLargeError
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(llm_client, "_setting_value", lambda key: 100)
    asked, sent = [], []
    monkeypatch.setattr(spend_budget, "check_before_call", lambda: asked.append(1))
    client = LLMClient(input_cap_setting="agents.x.max_input_tokens")
    assert client.max_input_tokens == 100
    msgs = [NS(content="s" * 100), NS(content=[{"type": "text", "text": "u" * 304}])]
    with pytest.raises(PromptTooLargeError) as err:
        client._call_with_quota_check(lambda m: sent.append(m), msgs)
    assert (err.value.estimated, err.value.cap) == (101, 100) and not asked and not sent
    assert err.value.setting == "agents.x.max_input_tokens"
    assert "agents.x.max_input_tokens in config/config.yaml" in str(err.value)
    assert "Nothing was sent" in str(err.value) and "add a Component" in str(err.value)
    client._call_with_quota_check(lambda m: sent.append(m), msgs[:1] + [NS(content="u" * 300)])
    assert asked and sent, "100 tokens is within a cap of 100"


def test_a_client_without_an_input_cap_never_measures(monkeypatch):
    from core import spend_budget
    from core.llm_client import LLMClient
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(spend_budget, "check_before_call", lambda: None)
    client = LLMClient()
    assert client.max_input_tokens is None
    assert client._call_with_quota_check(lambda m: "ok", [NS(content="x" * 10_000_000)]) == "ok"


def test_a_named_cap_missing_from_config_falls_back_to_the_default(monkeypatch):
    from core import llm_client
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(llm_client, "_setting_value", lambda key: None)
    assert llm_client.LLMClient(input_cap_setting="a.b").max_input_tokens == \
        llm_client.DEFAULT_MAX_INPUT_TOKENS


def test_every_agent1_and_agent2_client_has_its_input_cap():
    """Every model client Agents 1 and 2 build names its cap, and the cap is
    set in config.yaml - a new client without one would bypass it."""
    import re
    import yaml
    shipped = yaml.safe_load(Path("config/config.yaml").read_text())["agents"]
    for agent, files in (("agent1_analyst", ["agent1_analyst.py", "agent1_coverage.py",
                                             "agent1_impact.py"]),
                         ("agent2_coder", ["agent2_coder.py", "agent2_review_fix.py",
                                           "agent2_impact.py", "agent2_coverage.py",
                                           "agent2_reserved_methods.py"])):
        cap = shipped[agent]["max_input_tokens"]
        assert isinstance(cap, int) and cap > 0
        for name in files:
            source = Path("agents", name).read_text()
            for call in re.finditer(r"LLMClient\(", source):
                args = source[call.end():call.end() + 400]
                assert f'input_cap_setting="agents.{agent}.max_input_tokens"' in args, \
                    f"agents/{name}: an LLMClient without its input cap"


def test_a_long_reason_never_cuts_the_setting_off():
    """7 Dec 2026, live (scan run 47886844825): the input-cap reason ran past
    the 600-character cut and the stop comment ended "raise ... in con"."""
    from agents.agent1_analyst import hand_back
    from core.llm_client import PromptTooLargeError

    t = _Tracker()
    hand_back(t, "AB-1", PromptTooLargeError("x " * 400, setting="agents.a.max_input_tokens"),
              {"selection": {"required_labels": ["go"]}})
    body = t.comments[0][1]
    assert "raise agents.a.max_input_tokens in config.yaml." in body
    assert "build the same prompt and be refused again" in body
