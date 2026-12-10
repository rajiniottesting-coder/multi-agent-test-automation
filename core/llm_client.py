"""
LLM client — wraps any OpenAI-compatible LLM API with retries and structured output.

Uses langchain-openai's ChatOpenAI, which works with ANY endpoint that
implements the OpenAI /v1/chat/completions spec (OpenAI, Azure, Anthropic
proxies, self-hosted models, custom API gateways, etc.).

Configuration is via three environment variables:
    OPENAI_API_KEY   — API key / bearer token
    OPENAI_API_BASE  — base URL (e.g., https://api.openai.com/v1)
    LLM_MODEL        — model identifier (e.g., gpt-4o, claude-opus-4-6)

Retry Strategy:
- The underlying transport retries transient errors (5xx, timeouts, dropped
  connections) with exponential backoff: `model_resilience.max_retries`
  times, each request bounded by `model_resilience.request_timeout_s`.
  We do NOT add another retry layer on top — that would multiply API
  calls and burn through quota.
- When those retries are used up on a transient error, the call is sent ONCE
  to the fallback model (`LLM_MODEL_FALLBACK`, else `LLM_MODEL`, whichever
  differs from the client's own model) and the run says so in what it posts
  (`fallback_note()`). Quota, credit, truncation and input-cap errors never
  fall back: another model does not fix them.
- For rate-limit (429) we fail FAST with a clear message instead of
  retrying, because quota retries don't help.

Token Cap:
- We cap max_tokens to a sane default. Some models can otherwise
  generate very large outputs, and when reviewing a low-content PR they
  may enter repetition loops, fill the budget with duplicated content,
  then get truncated mid-field — which fails Pydantic validation
  downstream.
"""
import json
import os
import logging
import re
from typing import Type, TypeVar
from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage
from pydantic import BaseModel

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

# Default cap on the LLM's output length. 4096 tokens ≈ 16,000 characters,
# which is plenty for a structured review report (~20 issues max). Prevents
# runaway generation when the model enters a repetition loop on low-content PRs.
DEFAULT_MAX_OUTPUT_TOKENS = 4096

# Larger cap for raw-text code generation. Step definition files for complex
# stories (15+ scenarios with @when/@then decorators each) can legitimately be
# 600+ lines. Splitting these would break the existing file-per-feature
# convention.
#
# This cap is intentionally generous — most modern LLMs support 16K+ output
# tokens. If your model has a lower limit, reduce this value accordingly.
def _code_gen_max_output_tokens(model_name: str) -> int:
    """Return a sensible max-tokens cap for code generation.

    Override via LLM_CODE_GEN_MAX_TOKENS env var if your model needs
    a different budget.
    """
    override = os.getenv("LLM_CODE_GEN_MAX_TOKENS")
    if override:
        return int(override)
    return 16384  # generous default; works for most modern LLMs

# Kept for backwards compat with older imports; prefer the helper above.
CODE_GENERATION_MAX_OUTPUT_TOKENS = 16384

# The input cap (X10, 7 Dec 2026): a client built with `input_cap_setting`
# measures every prompt before it is sent and refuses one over the cap - the
# same estimate Agent 3's review cap uses (characters / 4). Agent 3 splits a
# large review into parts; a story's draft or code cannot be split, so here
# the call stops before anything is sent or spent, with a message saying why
# and what to change. Nothing is ever cut out of a prompt: a shortened prompt
# would lose context silently. This value applies when the setting is named
# but missing from config.yaml.
DEFAULT_MAX_INPUT_TOKENS = 100_000


def estimate_prompt_tokens(messages) -> int:
    """Characters / 4 over every message's text - Agent 3's estimate."""
    chars = 0
    for m in messages or []:
        content = getattr(m, "content", m)
        if isinstance(content, str):
            chars += len(content)
        elif isinstance(content, list):
            chars += sum(len(part.get("text", "")) if isinstance(part, dict) else len(str(part))
                         for part in content)
    return chars // 4


def _setting_value(dotted: str):
    """The value at `agents.agent1_analyst.max_input_tokens`-style path in
    config.yaml, or None when any part is missing or unreadable."""
    try:
        from config.paths import CONFIG_YAML
        from core import yaml_io
        node = yaml_io.load_file(CONFIG_YAML)
        for part in dotted.split("."):
            node = node[part]
        return node
    except Exception:                                              # noqa: BLE001
        return None


def _resilience() -> dict:
    """The `model_resilience` block of config.yaml over its defaults."""
    from core.ops_settings import section
    return section("model_resilience")


class ModelUnavailableError(RuntimeError):
    """The model and its fallback both failed on transient provider errors
    (5xx, timeout, dropped connection) after the transport's retries."""


def _error_chain(exc: BaseException):
    """exc, then its causes: a wrapper (langchain-openai re-raises a 503 as
    its own subclass) still shows the provider's error."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or exc.__context__


def is_transient_provider_error(exc: BaseException) -> bool:
    """A provider outage, not a fault of the request: HTTP 5xx (529 overloaded
    included), a timeout or a dropped connection. 4xx is never transient here:
    the same request would be refused by any model."""
    try:
        import openai
    except ImportError:                                            # pragma: no cover
        return False
    for e in _error_chain(exc):
        if isinstance(e, openai.APIConnectionError):                # timeouts included
            return True
        status = getattr(e, "status_code", None)
        if isinstance(e, openai.APIStatusError) and isinstance(status, int) and status >= 500:
            return True
    return False


# Calls that ran on the fallback model since the last reset_usage(): a person
# reading what the run posted is told which model wrote it.
_FALLBACKS: list[dict] = []


def fallbacks_used() -> list[dict]:
    """[{"from", "to", "reason"}] for this story's calls that fell back."""
    return list(_FALLBACKS)


# Checks a run skipped because their model call failed (the coverage and the
# step-fidelity audits fail open): the pull request says so, so a reviewer
# does not read "no findings" where nothing was checked.
_SKIPPED_CHECKS: list[tuple[str, str]] = []


def note_skipped_check(check: str, reason: str) -> None:
    """Record that `check` was not run for this story, and why."""
    from core.redaction import redact
    _SKIPPED_CHECKS.append((check, " ".join(redact(str(reason)).split())[:200]))


def skipped_checks_note() -> str:
    """A pull-request section listing this story's skipped checks; ""."""
    if not _SKIPPED_CHECKS:
        return ""
    lines = "\n".join(f"- **{c}** - {r}" for c, r in dict.fromkeys(_SKIPPED_CHECKS))
    return ("\n\n---\n## Checks not run\n\nThese checks could not run, so no finding "
            "from them is not a clean result - review what they cover yourself:\n\n"
            f"{lines}\n")


def fallback_note() -> str:
    """One Markdown line for a comment or pull request when a call of this
    story ran on the fallback model; "" when none did."""
    if not _FALLBACKS:
        return ""
    pairs = sorted({(f["from"], f["to"]) for f in _FALLBACKS})
    models = "; ".join(f"`{a}` → `{b}`" for a, b in pairs)
    reason = _FALLBACKS[-1]["reason"]
    return (f"> ⚠️ **Model fallback:** {len(_FALLBACKS)} model call(s) ran on the fallback "
            f"model because the main one was unavailable ({models}; last error: {reason}). "
            "Review the result as usual; re-run on the main model if it falls short.")


def _is_quota_error(exc: Exception) -> bool:
    """Detect rate-limit / quota errors (HTTP 429 or provider-specific)."""
    msg = str(exc).lower()
    return "429" in msg or "rate" in msg or "quota" in msg or "resource_exhausted" in msg


# A provider refusing a call for money, not for rate: its key's credit or
# budget is used up. Waiting does not help; a person raises it.
_CREDIT_REFUSAL = ("payment required", "insufficient_quota", "insufficient credit",
                   "insufficient balance", "budget has been exceeded", "exceededbudget",
                   "budget exceeded", "credit balance is too low")


def _is_credit_refusal(exc: Exception) -> bool:
    """HTTP 402, or a provider's credit / budget message (4 Nov 2026: the
    gateway answered 402 Payment Required to every call; the scan failed story
    after story with a traceback each)."""
    if getattr(exc, "status_code", None) == 402:
        return True
    msg = str(exc).lower()
    return "error code: 402" in msg or any(m in msg for m in _CREDIT_REFUSAL)


def _strip_markdown_fences(text: str) -> str:
    """Remove markdown code fences (```json ... ```) if the model wrapped its output.

    Models frequently wrap JSON output in markdown fences even when told
    not to. This strips them so json.loads / Pydantic can parse the content.
    """
    stripped = text.strip()
    match = re.match(r"^```(?:json|JSON)?\s*\n?(.*?)\n?\s*```$", stripped, re.DOTALL)
    if match:
        return match.group(1).strip()
    return stripped


def _schema_keys(schema) -> set:
    """The top-level keys an answer for `schema` (a pydantic model) carries."""
    fields = getattr(schema, "model_fields", None) or {}
    return {name for name in fields} | {f.alias for f in fields.values() if f.alias}


def _extract_json_object(text: str, schema=None) -> str:
    """Extract a JSON object from text that may contain preamble/postamble.

    The model might return:
        'Here is the JSON:\\n{"key": "val"}\\nLet me know if ...'
    We find the outermost { ... } and return just that.
    Falls back to the cleaned text if no braces found.

    With `schema`, the answer is the object carrying the most of the schema's
    keys (then the longest). An object carrying none of them is something the
    answer QUOTED, never the answer: 9 Dec 2026, Agent 3 on #630 quoted a test's
    `{"APP_PASSWORD": ..., "QA_ENV": ...}`, valid JSON, while its own answer
    did not parse - the quote was validated, and the repair was shown the quote
    as "your previous response". Then the first { to the last } is returned,
    so the error and the repair see the model's real answer.
    """
    cleaned = _strip_markdown_fences(text)

    # The first "{" that starts a whole JSON object. A preamble can quote code
    # with braces of its own ("{block}", an f-string the review discusses):
    # 8 Dec 2026, Agent 3 on #610 failed twice because the slice from the
    # FIRST "{" to the last "}" began inside such a quote.
    # The longest such object wins, so a small one quoted in the preamble
    # never stands in for the answer.
    decoder = json.JSONDecoder()
    keys = _schema_keys(schema) if schema is not None else None
    best = None                                   # (score, length, start, end)
    i = cleaned.find("{")
    while i != -1:
        try:
            obj, end = decoder.raw_decode(cleaned, i)
        except ValueError:
            end = None
        if end is not None and isinstance(obj, dict):
            score = len(keys & set(obj)) if keys is not None else 0
            if keys is None or score:
                rank = (score, end - i, i, end)
                if best is None or rank[:2] > best[:2]:
                    best = rank
            # a schema answer can sit inside an object it does not match
            # (a wrapper): look inside; without a schema nothing inside can be longer
            i = cleaned.find("{", i + 1 if keys is not None and not score else end)
        else:
            i = cleaned.find("{", i + 1)
    if best:
        return cleaned[best[2]:best[3]]

    # Nothing parses: the first { to the last }, and let Pydantic report it
    start = cleaned.find("{")
    if start != -1:
        end = cleaned.rfind("}")
        if end != -1 and end > start:
            return cleaned[start:end + 1]
    return cleaned


def _literal_choices(annotation):
    """The values a Literal annotation allows (also inside Optional/Union), or None."""
    import types
    import typing
    origin = typing.get_origin(annotation)
    if origin is typing.Literal:
        return typing.get_args(annotation)
    if origin in (typing.Union, types.UnionType):
        for arg in typing.get_args(annotation):
            found = _literal_choices(arg)
            if found:
                return found
    return None


def _nested_model(annotation):
    """(model, is_list) for a field holding a pydantic model or a list of
    them (also inside Optional), else (None, False)."""
    import types
    import typing
    origin = typing.get_origin(annotation)
    if isinstance(annotation, type) and hasattr(annotation, "model_fields"):
        return annotation, False
    if origin in (list, tuple, set):
        args = typing.get_args(annotation)
        if args and isinstance(args[0], type) and hasattr(args[0], "model_fields"):
            return args[0], True
    if origin in (typing.Union, types.UnionType):
        for arg in typing.get_args(annotation):
            model, many = _nested_model(arg)
            if model is not None:
                return model, many
    return None, False


def _fold_literals(schema, data):
    """A value that names a Literal choice but for case, spaces, hyphens or
    underscores becomes that choice: 9 Dec 2026, the repair on #630 answered
    overall_verdict "REQUEST_CHANGES" for "request_changes" and the review was
    lost. Only an unambiguous match is changed; anything else is left for
    validation to report. Recurses into nested models and lists of them."""
    if not isinstance(data, dict):
        return data

    def norm(v):
        return re.sub(r"[\s_-]+", "_", str(v).strip().lower())
    for name, field in (getattr(schema, "model_fields", None) or {}).items():
        key = field.alias if field.alias in data else name
        if key not in data:
            continue
        value = data[key]
        choices = _literal_choices(field.annotation)
        if choices:
            if isinstance(value, str) and value not in choices:
                hits = [c for c in choices if isinstance(c, str) and norm(c) == norm(value)]
                if len(hits) == 1:
                    data[key] = hits[0]
            continue
        model, many = _nested_model(field.annotation)
        if model is not None:
            if many and isinstance(value, list):
                data[key] = [_fold_literals(model, v) for v in value]
            elif not many:
                data[key] = _fold_literals(model, value)
    return data


def _validate_answer(schema, json_str: str):
    """`schema` from the extracted JSON, with Literal values folded (above).
    JSON that does not parse is validated as text, so pydantic reports it."""
    try:
        data = json.loads(json_str)
    except ValueError:
        return schema.model_validate_json(json_str)
    return schema.model_validate(_fold_literals(schema, data))


class QuotaExhaustedError(RuntimeError):
    """Raised when the LLM API rate limit or quota is hit. Surfaced fast
    instead of retrying, because retrying within the same minute won't help
    with quota-based limits."""
    pass


class OutputTruncatedError(RuntimeError):
    """Raised when the model stopped because it hit the output token cap.

    Surfaced fast for the same reason as QuotaExhaustedError: this is a budget
    breach, not a model mistake, so retrying under the same cap truncates at
    the same place. Two downstream symptoms it replaces:

      - a structured call would raise a Pydantic ValidationError about a field
        that was simply cut in half, naming the wrong cause
      - a text call would emit invalid Python, fail the validators, and burn
        every repair attempt against the identical cap

    The message names the exact knob to raise, so a re-run is a deliberate
    decision rather than guesswork. `setting` is that knob when it is a
    config.yaml key (a person may be told it); None when it is code.
    """

    def __init__(self, message: str, setting: str | None = None):
        super().__init__(message)
        self.setting = setting


class PromptTooLargeError(RuntimeError):
    """Raised BEFORE a call whose prompt is over the client's input cap.

    Nothing was sent and nothing was spent. The same prompt would be refused
    again on the next run, so - like OutputTruncatedError - it is not retried
    blindly: `setting` is the config.yaml key a person may raise, and the
    message says what usually makes a prompt this large."""

    def __init__(self, message: str, setting: str | None = None,
                 estimated: int = 0, cap: int = 0):
        super().__init__(message)
        self.setting = setting
        self.estimated = estimated
        self.cap = cap


# ─────────────────────────────────────────────────────────────
# Token usage & cost tracking
#
# Every LLM call records its token usage here. Totals accumulate for
# the lifetime of the process (= one agent run in CI), giving real
# per-story cost numbers in the Actions logs instead of estimates.
#
# Pricing (USD per 1M tokens), per model (P1-14):
#   pricing.models in config.yaml - {<model>: {input_per_1m, output_per_1m}},
#       matched exactly, else by the longest name the answering model starts
#       with (a gateway may answer "claude-opus-4-8-20260101");
#   else the run's pair, LLM_PRICE_INPUT_PER_1M / LLM_PRICE_OUTPUT_PER_1M.
# Each call is priced at the model that ANSWERED it, so a call the fallback
# model answered is no longer priced as the main model's (L60). With neither,
# token counts are still logged; cost shows as "n/a".
# ─────────────────────────────────────────────────────────────

def model_prices(model: "str | None") -> tuple:
    """(input, output) USD per 1M tokens for `model`, or (None, None)."""
    if model:
        try:
            from core import yaml_io
            from config.paths import CONFIG_YAML
            table = (((yaml_io.load_file(CONFIG_YAML) or {}).get("pricing") or {})
                     .get("models") or {})
        except Exception:                                          # noqa: BLE001
            table = {}
        name = str(model)
        match = table.get(name)
        if match is None:
            prefixes = [k for k in table if name.startswith(str(k))]
            match = table[max(prefixes, key=len)] if prefixes else None
        if isinstance(match, dict):
            try:
                return float(match["input_per_1m"]), float(match["output_per_1m"])
            except (KeyError, TypeError, ValueError):
                logger.warning("pricing.models.%s needs numeric input_per_1m and "
                               "output_per_1m - priced at the run's pair instead", name)
    try:
        p_in = os.getenv("LLM_PRICE_INPUT_PER_1M")
        p_out = os.getenv("LLM_PRICE_OUTPUT_PER_1M")
        if p_in and p_out:
            return float(p_in), float(p_out)
    except ValueError:
        logger.warning(
            "LLM_PRICE_INPUT_PER_1M / LLM_PRICE_OUTPUT_PER_1M are set but "
            "not numeric — cost will show as n/a."
        )
    return None, None


class _UsageTracker:
    """Accumulates token usage across all LLM calls in this process.

    `lifetime`, when given, receives every call too and is never reset: the
    spend budget (core/spend_budget.py, F-24) needs the whole process's cost,
    while this counter is reset between stories."""

    def __init__(self, lifetime: "_UsageTracker | None" = None):
        self.lifetime = lifetime
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.cache_read_tokens = 0    # part of input_tokens, billed cheaper
        self.cache_write_tokens = 0   # part of input_tokens, billed dearer
        self.cache_writes = []        # sizes, to spot a prefix written twice
        self.calls_without_usage = 0  # endpoint didn't report usage
        # Tokens by the model that answered: [input, output, cache_read,
        # cache_write]. Each model is priced at its own rate (model_prices).
        self.by_model: dict = {}

    # A cached prefix is re-SENT on every call, so the input token COUNT never
    # falls - only the price does. Providers bill a cache read at roughly a
    # tenth of the normal input rate, so charging every token at full rate
    # overstates a cached run by around a quarter, and the ledger posted to the
    # story reads as though caching had never been switched on.
    CACHE_READ_RATE = 0.10

    # A write costs MORE than an ordinary input token - the provider stores the
    # prefix. One write that serves many reads is a large saving; a prefix
    # written repeatedly is pure loss, and it was invisible here because the
    # ledger priced a write like any other input token. A run wrote the same
    # 13,889-token prefix three times before the gateway served a single read.
    CACHE_WRITE_RATE = 1.25

    def add(self, input_tokens: int, output_tokens: int,
            cache_read_tokens: int = 0, cache_write_tokens: int = 0,
            model: "str | None" = None) -> None:
        if self.lifetime is not None:
            self.lifetime.add(input_tokens, output_tokens, cache_read_tokens,
                              cache_write_tokens, model=model)
        bucket = self.by_model.setdefault(model, [0, 0, 0, 0])
        for i, n in enumerate((input_tokens, output_tokens, cache_read_tokens, cache_write_tokens)):
            bucket[i] += n
        self.calls += 1
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.cache_read_tokens += cache_read_tokens
        self.cache_write_tokens += cache_write_tokens
        if cache_write_tokens:
            self.cache_writes.append(cache_write_tokens)

    def repeated_write(self) -> int:
        """How many times a prefix of a size already written was written again.

        A prefix is written once and read many times, so a second write of the
        same size means the cache is not being served - the entry expired, or
        the gateway is not honouring the breakpoint. Either way the run is
        paying the write premium repeatedly for nothing, and nothing said so.
        """
        seen: set = set()
        repeats = 0
        for size in self.cache_writes:
            if size in seen:
                repeats += 1
            seen.add(size)
        return repeats

    def add_unreported(self) -> None:
        if self.lifetime is not None:
            self.lifetime.add_unreported()
        self.calls += 1
        self.calls_without_usage += 1

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def reset(self) -> None:
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        # Was omitted. In scan mode reset_usage() runs between stories, so the
        # cached count carried over into the next story while input_tokens
        # started from zero. input_cost_usd() clamps with min(), which kept the
        # COST right by accident, but every reported cached figure after the
        # first story was somebody else's.
        self.cache_read_tokens = 0
        self.cache_write_tokens = 0
        self.cache_writes = []
        self.calls_without_usage = 0
        self.by_model = {}

    @staticmethod
    def _prices(model: "str | None" = None) -> tuple:
        """(price_in, price_out) in USD per 1M tokens for `model`, or (None, None)."""
        return model_prices(model)

    def _buckets(self) -> list:
        """(model, [input, output, read, write]) per answering model; one
        unnamed bucket holding the totals when nothing was recorded by model."""
        if self.by_model:
            return list(self.by_model.items())
        return [(None, [self.input_tokens, self.output_tokens,
                        self.cache_read_tokens, self.cache_write_tokens])]

    def input_cost_usd(self):
        """Input-side cost in USD, or None if any answering model has no price."""
        total = 0.0
        for model, (inp, _out, read_n, write_n) in self._buckets():
            p_in, _ = self._prices(model)
            if p_in is None:
                return None
            # Cache reads AND writes are already counted inside the input
            # tokens, so re-price them in place rather than adding a second
            # term. Reads are cheaper, writes dearer; an ordinary token is neither.
            read = min(read_n, inp)
            write = min(write_n, inp - read)
            plain = inp - read - write
            billable = (plain
                        + read * self.CACHE_READ_RATE
                        + write * self.CACHE_WRITE_RATE)
            total += (billable / 1_000_000) * p_in
        return total

    def output_cost_usd(self):
        """Output-side cost in USD, or None if any answering model has no price."""
        total = 0.0
        for model, (_inp, out, _r, _w) in self._buckets():
            _, p_out = self._prices(model)
            if p_out is None:
                return None
            total += (out / 1_000_000) * p_out
        return total

    def cost_usd(self):
        """Total estimated cost in USD, or None if pricing env vars are unset."""
        i, o = self.input_cost_usd(), self.output_cost_usd()
        if i is None or o is None:
            return None
        return i + o

    def cost_str(self) -> str:
        cost = self.cost_usd()
        if cost is None:
            return "n/a (set LLM_PRICE_INPUT_PER_1M / LLM_PRICE_OUTPUT_PER_1M)"
        return f"${cost:.4f}"

    def summary(self) -> dict:
        """Machine-readable snapshot (used by tests and agent result dicts)."""
        return {
            "llm_calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "input_cost_usd": self.input_cost_usd(),
            "output_cost_usd": self.output_cost_usd(),
            "estimated_cost_usd": self.cost_usd(),
            "calls_without_usage": self.calls_without_usage,
        }


# Every call this process made, never reset (F-24). `_tracker` is reset per story.
_lifetime = _UsageTracker()
_tracker = _UsageTracker(lifetime=_lifetime)


def lifetime_cost_usd():
    """This process's whole model cost so far in USD, or None without pricing."""
    return _lifetime.cost_usd()


def lifetime_calls() -> int:
    return _lifetime.calls


# finish_reason values meaning "stopped because the output budget ran out".
# OpenAI-compatible endpoints report "length"; some gateways pass through
# Anthropic's "max_tokens". Compared lower-cased.
_TRUNCATION_FINISH_REASONS = {"length", "max_tokens"}


def _finish_reason(response) -> "str | None":
    """Best-effort finish_reason from a LangChain response. Never raises.

    Returns None when the endpoint does not report one — a missing reason must
    never fail a run that actually succeeded.
    """
    try:
        meta = getattr(response, "response_metadata", None) or {}
        for key in ("finish_reason", "stop_reason"):
            value = meta.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip().lower()
    except Exception:
        pass
    return None


_EVIDENCE_TAIL = 800
_REPEAT_MIN = 40


def truncation_evidence(content, usage=None) -> list:
    """Lines that say why an output ran out of room: how much of it repeats,
    the most repeated passage, and its last characters. Never raises.

    The text is cut into pieces at line breaks, or every 200 characters when
    it has few (a JSON answer is often one line); a piece seen several times
    is what a repetition loop leaves behind."""
    try:
        text = content if isinstance(content, str) else (
            "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content or []))
    except Exception:                                              # noqa: BLE001
        return ["  output text    : not available"]
    if not text:
        # Every token went somewhere the answer does not show: a model that
        # reasons before answering spends the same budget on it (4 Nov 2026:
        # 12,288 tokens produced, an empty answer, twice).
        reasoning = None
        try:
            details = (usage or {}).get("output_token_details") or {}
            reasoning = details.get("reasoning")
        except Exception:                                          # noqa: BLE001
            pass
        return ["  output text    : empty - the answer never began",
                "  reasoning      : "
                + (f"{reasoning:,} tokens" if isinstance(reasoning, int) else
                   "not reported; the budget went to the model's reasoning before any answer")
                + " - not a loop: the reasoning and the answer share the cap, so the cap "
                  "must leave room for both"]
    pieces = [p.strip() for p in text.splitlines() if p.strip()]
    if len(pieces) < 20:
        pieces = [text[i:i + 200] for i in range(0, len(text), 200)]
    counted: dict = {}
    for p in pieces:
        if len(p) >= _REPEAT_MIN:
            counted[p] = counted.get(p, 0) + 1
    repeated = sum(n for n in counted.values() if n > 1)
    top = max(counted.items(), key=lambda kv: kv[1], default=("", 0))
    lines = [f"  output text    : {len(text):,} characters, {len(pieces):,} pieces",
             f"  repetition     : {repeated:,} of {len(pieces):,} pieces repeat"
             + (" - LIKELY A LOOP" if pieces and repeated * 4 >= len(pieces) else
                " - no loop seen; the content is probably genuinely large")]
    if top[1] > 1:
        lines.append(f"  most repeated  : x{top[1]} {top[0][:160]!r}")
    lines.append(f"  last characters: {text[-_EVIDENCE_TAIL:]!r}")
    return lines


def _check_output_not_truncated(response, *, label: str, cap: int, knob: str,
                                setting: str | None = None) -> None:
    """Raise OutputTruncatedError if the model stopped at the output cap.

    Called AFTER _record_usage (so a truncated call still appears in the cost
    ledger — it was paid for) and BEFORE any parsing, so the operator sees the
    budget breach rather than a downstream symptom.

    Silent when finish_reason is absent or is any other value.
    """
    reason = _finish_reason(response)
    if reason not in _TRUNCATION_FINISH_REASONS:
        return

    produced = None
    try:
        produced = (getattr(response, "usage_metadata", None) or {}).get("output_tokens")
    except Exception:
        pass
    produced_str = f"{produced:,}" if isinstance(produced, int) else "not reported"

    logger.error("=" * 66)
    logger.error("OUTPUT TRUNCATED [%s]", label)
    logger.error("=" * 66)
    logger.error("The model stopped because the output token budget ran out.")
    logger.error("  finish_reason   : %r", reason)
    logger.error("  output cap      : %s tokens", f"{cap:,}")
    logger.error("  tokens produced : %s", produced_str)
    logger.error("Nothing was parsed and nothing was written.")
    logger.error("")
    # The output itself is the only evidence of WHY it ran out: a repetition
    # loop, or genuinely large content. A structured answer is never logged
    # elsewhere, so without this the advice below could not be followed
    # (4 Nov 2026: a truncated draft left no way to tell which it was).
    for line in truncation_evidence(getattr(response, "content", None),
                                    getattr(response, "usage_metadata", None)):
        logger.error("%s", line)
    logger.error("")
    logger.error("TO RE-RUN WITH MORE ROOM: %s", knob)
    logger.error("")
    logger.error(
        "BEFORE RAISING THE CAP: read the repetition line and the tail above. "
        "A repetition loop fills any budget you give it, so a larger cap would "
        "only cost more and truncate later. Raise the cap only if the output "
        "was genuinely large and non-repetitive."
    )
    logger.error("=" * 66)

    raise OutputTruncatedError(
        f"{label}: output truncated at the {cap:,}-token cap "
        f"(finish_reason={reason!r}, produced={produced_str}). "
        f"Nothing was parsed or written. To re-run with more room: {knob}",
        setting=setting,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Prompt caching
# ─────────────────────────────────────────────────────────────────────────────
#
# Providers that support it will cache a prompt PREFIX and bill later reads at
# a fraction of the input rate. The saving only exists when the cached span is
# byte-identical across calls, so a caller must pass genuinely static text as
# `system_prompt` and everything variable as `user_prompt`.
#
# Set LLM_PROMPT_CACHE=0 to disable — useful for A/B measurement, or if a
# gateway rejects the content-block form.
#
# Wire format below is the one verified against this project's gateway by
# scripts/gateway_probe.py: a breakpoint on a system content block.

_CACHE_DISABLED_VALUES = {"0", "false", "no", "off"}


def _prompt_cache_enabled() -> bool:
    """True unless LLM_PROMPT_CACHE is explicitly switched off."""
    return os.getenv("LLM_PROMPT_CACHE", "1").strip().lower() \
        not in _CACHE_DISABLED_VALUES


def _without_secrets(messages):
    """The messages with every credential value removed from their text
    (core.redaction.secrets_removed); a message nothing was removed from is
    passed on as the same object."""
    from core.redaction import secrets_removed
    out = []
    for m in messages:
        content = getattr(m, "content", None)
        if isinstance(content, str):
            clean = secrets_removed(content)
        elif isinstance(content, list):
            clean = [({**b, "text": secrets_removed(b["text"])}
                      if isinstance(b, dict) and isinstance(b.get("text"), str) else b)
                     for b in content]
            clean = content if clean == content else clean
        else:
            out.append(m)
            continue
        out.append(m if clean is content else m.model_copy(update={"content": clean}))
    removed = sum(a is not b for a, b in zip(out, messages))
    if removed:
        logger.warning("A credential or token-shaped string was removed from %d message(s) "
                       "before the model call (core.redaction.secrets_removed).", removed)
    return out


def _system_message(system_prompt: str, cache_prefix: bool):
    """Build the SystemMessage, with a cache breakpoint when asked for.

    Falls back to a plain string whenever caching is off, the caller did not
    request it, or the prompt is empty — so a provider that has never heard of
    cache_control sees exactly what it saw before this feature existed.
    """
    if not (cache_prefix and _prompt_cache_enabled() and system_prompt.strip()):
        return SystemMessage(content=system_prompt)
    return SystemMessage(content=[{
        "type": "text",
        "text": system_prompt,
        "cache_control": {"type": "ephemeral"},
    }])


def _cache_fields(response) -> tuple:
    """(created, read) cached-token counts. Returns (None, None) if absent.

    Providers disagree on naming, so both known spellings are checked. Never
    raises: cache reporting must not break a run.
    """
    try:
        usage = getattr(response, "usage_metadata", None) or {}
        details = usage.get("input_token_details") or {}
        created = details.get("cache_creation") or usage.get("cache_creation_input_tokens")
        read = details.get("cache_read") or usage.get("cache_read_input_tokens")
        return created, read
    except Exception:
        return None, None


def _answering_model(response) -> "str | None":
    """The model that answered, as the provider reports it; None if unsaid."""
    try:
        meta = getattr(response, "response_metadata", None) or {}
        name = meta.get("model_name") or meta.get("model")
        return str(name) if name else None
    except Exception:                                              # noqa: BLE001
        return None


def _record_usage(response, label: str, cache_requested: bool = False) -> None:
    """Extract usage from a LangChain response and log call + running totals.

    Never raises — usage tracking must not break a run.
    """
    try:
        usage = getattr(response, "usage_metadata", None) or {}
        inp = usage.get("input_tokens")
        out = usage.get("output_tokens")
        if inp is None or out is None:
            _tracker.add_unreported()
            logger.info(
                "LLM usage [%s]: endpoint did not report token usage "
                "(run totals so far: %d calls, %d tokens)",
                label, _tracker.calls, _tracker.total_tokens,
            )
            return
        _created, _read = _cache_fields(response)
        _before = _tracker.repeated_write()
        _tracker.add(int(inp), int(out), int(_read or 0), int(_created or 0),
                     model=_answering_model(response))
        if _tracker.repeated_write() > _before:
            logger.warning(
                "LLM cache [%s]: this %s-token prefix has been WRITTEN before "
                "in this run. A prefix is meant to be written once and read "
                "many times; writing it again pays the storage premium for "
                "nothing. Either the entry expired between calls, or the "
                "gateway is not serving reads from it.",
                label, f"{int(_created or 0):,}",
            )
        # Spell out the split. `in=` counts every input token INCLUDING the
        # cached ones - they are re-sent on every call, so the number does not
        # fall when caching works. Printing `in=32,199` on one line and
        # `read=13,846` on the next made the two look like rival measurements
        # of the same thing, and reasonably led to "is caching even on?".
        cached_now = int(_read or 0)
        split = (f" ({cached_now:,} cached, {int(inp) - cached_now:,} fresh)"
                 if cached_now else "")
        logger.info(
            "LLM usage [%s]: in=%d%s out=%d | run totals: calls=%d in=%d "
            "out=%d cost=%s",
            label, inp, split, out,
            _tracker.calls, _tracker.input_tokens, _tracker.output_tokens,
            _tracker.cost_str(),
        )
        created, read = _cache_fields(response)
        if created or read:
            # Reads bill at a fraction of the input rate; writes at a small
            # premium. Logged separately because the cost ledger prices every
            # input token the same and would otherwise overstate a cached run.
            logger.info(
                "LLM cache [%s]: written=%s read=%s",
                label,
                f"{created:,}" if created else "0",
                f"{read:,}" if read else "0",
            )
        elif cache_requested:
            # A cache breakpoint WAS sent and the reply reports nothing back.
            # Silence used to be the only outcome here, which made "caching is
            # off" and "the endpoint ignored the breakpoint" look identical -
            # and a whole run's logs showed no cache line at all while every
            # call billed the full prefix. Say so, once per call, with the
            # thing to check.
            logger.info(
                "LLM cache [%s]: requested but NOT reported by the endpoint "
                "(written=0 read=0). Either the model priced this call without "
                "caching, or the gateway dropped the cache_control block - "
                "OpenAI-compatible proxies commonly strip it. Do NOT judge this "
                "by watching in=: a cached prefix is RE-SENT on every call, so "
                "the input token count never falls. Only the price does. The "
                "written=/read= numbers on this line are the only evidence "
                "either way.",
                label,
            )
    except Exception as e:
        logger.debug(f"Usage tracking failed (non-fatal): {e}")


def get_usage_summary() -> dict:
    """Current accumulated usage for this process. See _UsageTracker.summary()."""
    return _tracker.summary()


def reset_usage() -> None:
    """Reset accumulated usage. Call between stories in scan mode so each
    story's summary reflects only its own calls."""
    _tracker.reset()
    _FALLBACKS.clear()
    _SKIPPED_CHECKS.clear()


def log_usage_summary(context: str) -> dict:
    """Log token-usage and cost as two separate lines; return the summary dict.

    Example log output:
        LLM TOKEN USAGE [story PRJ-20]: 5 calls, 48,213 input + 9,877 output = 58,090 total tokens
        LLM COST [story PRJ-20]: $0.2928 total (input $0.1446 + output $0.1482)
    """
    s = _tracker.summary()
    # Token usage and cost are logged as SEPARATE lines: tokens are exact
    # (reported by the API); cost is derived from configured pricing.
    logger.info(
        "LLM TOKEN USAGE [%s]: %d calls, %s input + %s output = %s total tokens",
        context, s["llm_calls"],
        f"{s['input_tokens']:,}", f"{s['output_tokens']:,}", f"{s['total_tokens']:,}",
    )
    # The input figure above INCLUDES every cached token: a cached prefix is
    # re-sent on every call, so the count never falls when caching works. Only
    # the price does. Saying so here is the difference between "caching is on"
    # and a reasonable suspicion that it is not.
    if _tracker.cache_read_tokens or _tracker.cache_write_tokens:
        logger.info(
            "  of that input: %s served from cache, %s written to cache"
            "%s. The input count does NOT fall when caching works - the "
            "prefix is re-sent every call and only the price changes.",
            f"{_tracker.cache_read_tokens:,}",
            f"{_tracker.cache_write_tokens:,}",
            (f" ({_tracker.repeated_write()} repeat write(s) - see warnings)"
             if _tracker.repeated_write() else ""),
        )
    if s["estimated_cost_usd"] is not None:
        logger.info(
            "LLM COST [%s]: $%.4f total (input $%.4f + output $%.4f)",
            context, s["estimated_cost_usd"],
            s["input_cost_usd"], s["output_cost_usd"],
        )
    else:
        logger.info(
            "LLM COST [%s]: n/a — set LLM_PRICE_INPUT_PER_1M / "
            "LLM_PRICE_OUTPUT_PER_1M repo variables for cost numbers",
            context,
        )
    if s["calls_without_usage"]:
        logger.info(
            "  (%d call(s) did not report usage — totals are a lower bound)",
            s["calls_without_usage"],
        )
    return s


# VALIDATION WINDOW ONLY (never merged): see invoke_structured.
_INJECTED_FAILURES = {"ImpactAssessment": {2}, "WordingChanges": {1}, "CoverageAudit": {1}}
_INJECTED_SEEN: dict = {}


class LLMClient:
    """Provider-agnostic LLM wrapper with quota-aware error handling.

    Works with any OpenAI-compatible API endpoint. Configure via env vars:
        OPENAI_API_KEY   — API key / bearer token
        OPENAI_API_BASE  — base URL of the API
        LLM_MODEL        — model identifier
    """

    # Where a person raises max_output_tokens; a class default, so a client
    # built without __init__ (tests, subclasses) still has it.
    cap_setting: str | None = None
    # The input cap (X10): no cap unless the client is built with one.
    input_cap_setting: str | None = None
    max_input_tokens: int | None = None

    def __init__(self, temperature: float = 0.2, max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
                 cap_setting: str | None = None, model: str | None = None,
                 input_cap_setting: str | None = None, fallback: bool = True):
        """cap_setting: where a person raises max_output_tokens (a config.yaml
        key), named by the truncation message - else the code call is named.
        model: a model for this client only (a light call inside a run whose
        LLM_MODEL is the main one); None or empty means LLM_MODEL.
        input_cap_setting: the config.yaml key holding this client's input
        cap (X10); every prompt over it is refused before it is sent. None:
        no input cap (every client but Agents 1 and 2; Agent 3 caps and
        splits its review itself).
        fallback: False for a call that must reach this very model (the
        pipeline health probe); otherwise a transient provider failure is
        sent once to the fallback model."""
        model_name = (model or "").strip() or os.getenv("LLM_MODEL", "claude-opus-4-8")
        self.model_name = model_name
        # Retained so a truncation message can quote the cap it breached.
        self.max_output_tokens = max_output_tokens
        self.cap_setting = cap_setting
        self.input_cap_setting = input_cap_setting
        if input_cap_setting:
            value = _setting_value(input_cap_setting)
            try:
                self.max_input_tokens = int(value) if value is not None else DEFAULT_MAX_INPUT_TOKENS
            except (TypeError, ValueError):
                self.max_input_tokens = DEFAULT_MAX_INPUT_TOKENS
        self.allow_fallback = fallback
        api_key = os.getenv("OPENAI_API_KEY")
        api_base = os.getenv("OPENAI_API_BASE")
        # temperature=0 → deterministic; small temp adds slight creativity
        self.llm = ChatOpenAI(
            model=model_name,
            temperature=temperature,
            max_tokens=max_output_tokens,
            api_key=api_key,
            base_url=api_base,
            **self._transport_options(),
        )
        logger.info(
            f"LLM initialized: {model_name} (temp={temperature}, max_tokens={max_output_tokens})"
        )

    def _call_with_quota_check(self, callable_fn, *args, **kwargs):
        """Wrap any LLM call to convert quota errors into a clear, fast failure.

        Every model call passes here, so the spend budget is checked here
        first (F-24): over a limit, core.spend_budget.BudgetExceeded is raised
        BEFORE the call is made, and nothing is spent. So is the input cap
        (X10), for a client that has one."""
        from core import spend_budget
        if args and isinstance(args[0], (list, tuple)):
            # No credential value reaches the model gateway, whatever a story,
            # a test case, an error or a page quoted (SECURITY.md).
            args = (_without_secrets(args[0]),) + tuple(args[1:])
        if self.max_input_tokens and args and isinstance(args[0], (list, tuple)):
            self._check_input_size(args[0])
        spend_budget.check_before_call()
        try:
            return callable_fn(*args, **kwargs)
        except Exception as e:
            self._raise_known(e, self.model_name)
            if not is_transient_provider_error(e):
                raise  # Not a provider outage: propagate as-is
            alt = self.fallback_model_name()
            if not alt:
                raise
            return self._call_fallback(callable_fn, alt, e, *args, **kwargs)

    @staticmethod
    def _transport_options() -> dict:
        """Retries with backoff and a bound on each request, from config."""
        s = _resilience()
        return {"max_retries": max(0, int(s["max_retries"])),
                "timeout": float(s["request_timeout_s"])}

    def fallback_model_name(self) -> str | None:
        """The model a transient failure falls back to: LLM_MODEL_FALLBACK,
        else LLM_MODEL - the first that differs from this client's model.
        None when switched off or no other model is configured."""
        if not getattr(self, "allow_fallback", True) or not _resilience()["fallback"]:
            return None
        for candidate in (os.getenv("LLM_MODEL_FALLBACK"), os.getenv("LLM_MODEL")):
            name = (candidate or "").strip()
            if name and name != getattr(self, "model_name", None):
                return name
        return None

    def _raise_known(self, e: Exception, model: str) -> None:
        """Credit and quota refusals become their own errors; else returns."""
        from core import spend_budget
        if _is_credit_refusal(e):
            raise spend_budget.BudgetExceeded(spend_budget.PROVIDER, (
                f"The model provider refuses calls for model '{model}': the "
                "key's own credit or budget is used up. No model call can run until a "
                "person raises it with the provider (budget.per_day_usd is a different "
                f"limit and does not help). Original error: {e}")) from e
        if _is_quota_error(e) and not is_transient_provider_error(e):
            raise QuotaExhaustedError(
                f"LLM API rate limit / quota exhausted for model '{model}'. "
                f"Options: (1) wait for rate limit reset, "
                f"(2) switch LLM_MODEL in .env to a different model, "
                f"(3) check your API plan limits with your provider. "
                f"Original error: {e}"
            ) from e

    def _call_fallback(self, callable_fn, alt: str, primary_error: Exception, *args, **kwargs):
        """The same call once more on `alt`, with the same settings."""
        # The call is repeated as the same method on a copy of the model it is
        # bound to (every caller passes `self.llm.invoke`-style bound methods);
        # anything else is not repeated and its error stands.
        primary = getattr(callable_fn, "__self__", None)
        name = getattr(callable_fn, "__name__", "")
        if primary is None or not hasattr(primary, "model_copy") \
                or not callable(getattr(primary, name, None)):
            raise primary_error
        from core.redaction import redact
        reason = redact(f"{type(primary_error).__name__}: {str(primary_error)[:160]}")
        logger.warning("=" * 66)
        logger.warning("MODEL FALLBACK: %s unavailable after %s retries (%s) - the call is "
                       "sent once to %s.", self.model_name, _resilience()["max_retries"],
                       reason, alt)
        logger.warning("=" * 66)
        # model_copy keeps every other setting of the call: max_tokens, the
        # temperature, the transport's retries and timeout, the client. The
        # input cap and the spend check ran once before the first attempt.
        alt_llm = primary.model_copy(update={"model_name": alt})
        try:
            response = getattr(alt_llm, name)(*args, **kwargs)
        except Exception as e2:
            self._raise_known(e2, alt)
            if is_transient_provider_error(e2):
                raise ModelUnavailableError(
                    f"The model provider is unavailable: '{self.model_name}' and its fallback "
                    f"'{alt}' both failed after {_resilience()['max_retries']} retries each "
                    f"({reason}; fallback: {type(e2).__name__}: {str(e2)[:160]}). Nothing is "
                    "wrong with the story: the next run tries again.") from e2
            raise
        _FALLBACKS.append({"from": self.model_name, "to": alt, "reason": reason})
        return response

    def _check_input_size(self, messages) -> None:
        """Raise PromptTooLargeError for a prompt over this client's cap."""
        estimated = estimate_prompt_tokens(messages)
        cap = int(self.max_input_tokens or 0)
        if not cap or estimated <= cap:
            return
        setting = self.input_cap_setting
        message = (
            f"The prompt is about {estimated:,} tokens (characters / 4), over the input cap "
            f"of {cap:,} ({setting} in config/config.yaml). Nothing was sent and nothing was "
            "spent. A prompt this large usually means the story has no Component and none "
            "could be read from its text, so every notes module and inventory page went in - "
            "add a Component to the story - or a notes module in prompts/app_context/ has "
            "grown too large - split it by area. Raise the cap only if the prompt genuinely "
            "needs the room.")
        logger.error("=" * 66)
        logger.error("PROMPT OVER THE INPUT CAP [%s]", setting)
        logger.error("=" * 66)
        logger.error("%s", message)
        raise PromptTooLargeError(message, setting=setting, estimated=estimated, cap=cap)

    def invoke_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        output_schema: Type[T],
        cache_prefix: bool = False,
    ) -> T:
        """
        Call the LLM and parse output into the given Pydantic schema.

        Injects the full JSON schema into the prompt so the model sees the
        exact field names, types, and nesting it must produce. Parses the
        raw JSON response with Pydantic directly — no reliance on provider-
        specific tool-calling or response_format features.

        This approach is provider-agnostic and works with any OpenAI-
        compatible endpoint regardless of structured output support.

        Raises:
            QuotaExhaustedError: if API rate limit / quota is hit
            OutputTruncatedError: if the model hit the output token cap
            ValueError: if LLM returns empty or unparseable output
        """
        # VALIDATION WINDOW ONLY (never merged): one provider failure, injected
        # for the call named here, so the code that handles it runs live
        # (E304: the 2nd assessment part; E305: the context update's first
        # call; E308 G10: Agent 2's coverage audit).
        _name = getattr(output_schema, "__name__", "")
        _n = _INJECTED_SEEN[_name] = _INJECTED_SEEN.get(_name, 0) + 1
        if _n in _INJECTED_FAILURES.get(_name, ()):
            logger.error("VALIDATION WINDOW: injected provider failure for %s call %d", _name, _n)
            raise RuntimeError(f"injected provider failure (validation window): {_name} call {_n}")
        # Generate the JSON schema from the Pydantic model so the LLM sees
        # the exact field names, types, nesting, and descriptions.
        schema_dict = output_schema.model_json_schema()
        schema_json = json.dumps(schema_dict, indent=2)

        # Append an explicit instruction + schema to the user prompt.
        augmented_prompt = (
            f"{user_prompt}\n\n"
            f"─── OUTPUT FORMAT (MANDATORY) ───\n"
            f"You MUST respond with ONLY a single valid JSON object (not a JSON array, "
            f"not markdown, not explanation text) that conforms to this JSON schema:\n\n"
            f"{schema_json}\n\n"
            f"Return ONLY the raw JSON object. No markdown fencing, no commentary."
        )

        messages = [
            _system_message(system_prompt, cache_prefix),
            HumanMessage(content=augmented_prompt),
        ]

        logger.info(f"Calling LLM (model={self.model_name}, schema={output_schema.__name__})...")
        response = self._call_with_quota_check(self.llm.invoke, messages)
        _record_usage(response, f"structured:{output_schema.__name__}")
        _check_output_not_truncated(
            response,
            label=f"structured:{output_schema.__name__}",
            cap=self.max_output_tokens,
            knob=(
                f"raise {self.cap_setting} in config/config.yaml "
                f"(currently {self.max_output_tokens:,})" if self.cap_setting else
                f"raise max_output_tokens in the LLMClient(...) call for this "
                f"agent (currently {self.max_output_tokens:,})"
            ),
            setting=self.cap_setting,
        )

        raw_content = response.content or ""
        if not raw_content.strip():
            raise ValueError(
                f"LLM returned empty content — could not produce {output_schema.__name__}. "
                f"This typically means a safety filter blocked the response."
            )

        # Extract JSON from response (handles markdown fences, preamble, etc.)
        json_str = _extract_json_object(raw_content, output_schema)

        try:
            result = _validate_answer(output_schema, json_str)
        except Exception as e:
            # ONE repair attempt before giving up (31 Jul 2026).
            #
            # Agent 2 has had a repair loop for validator errors for months;
            # structured output had none. A review came back with five
            # perfectly good issues and one required enum missing from each,
            # and the entire agent died on it - the run failed, the PR got no
            # review, and the tokens were already spent. Handing the model its
            # own validation error is the cheapest possible fix and mirrors
            # what the coder already does.
            #
            # Deliberately ONE retry, not a loop: if the model cannot satisfy
            # its own schema twice, more attempts buy nothing but cost.
            logger.warning(
                "%s failed validation (%s). Asking the model to repair it once.",
                output_schema.__name__, e,
            )
            repair_prompt = (
                f"Your previous response did not satisfy the required schema.\n\n"
                f"VALIDATION ERRORS:\n{e}\n\n"
                f"YOUR PREVIOUS RESPONSE:\n{json_str}\n\n"
                f"Return the SAME content corrected to satisfy the schema. Keep "
                f"every field you already produced - fix only what the errors "
                f"name, and supply any field reported as missing. Respond with "
                f"ONLY the raw JSON object: no markdown fencing, no commentary."
            )
            try:
                repair_response = self._call_with_quota_check(
                    self.llm.invoke,
                    [
                        _system_message(system_prompt, cache_prefix=False),
                        HumanMessage(content=repair_prompt),
                    ],
                )
                _record_usage(
                    repair_response, f"structured-repair:{output_schema.__name__}"
                )
                repaired = _extract_json_object(repair_response.content or "", output_schema)
                result = _validate_answer(output_schema, repaired)
                logger.info(
                    "%s repaired successfully on the retry.", output_schema.__name__
                )
            except Exception as repair_error:             # noqa: BLE001
                # Log the ORIGINAL raw content: it is the one a human needs to
                # read, and the repair attempt is only ever a derivative of it.
                logger.error(
                    "Failed to parse LLM output as %s, and the repair attempt "
                    "also failed (%s). Raw content (first 1000 chars): %s",
                    output_schema.__name__,
                    repair_error,
                    raw_content[:1000],
                )
                raise ValueError(
                    f"LLM returned invalid JSON for {output_schema.__name__}: {e}"
                ) from e

        logger.info(f"LLM returned {type(result).__name__} successfully")
        return result

    def invoke_text(self, system_prompt: str, user_prompt: str,
                    cache_prefix: bool = False) -> str:
        """
        Call the LLM and return raw text. Used for content generation
        where structured output is fragile (e.g., entire source files
        with triple-quoted docstrings).

        Uses a larger output token limit than structured calls because
        code files are long and truncated output produces invalid Python
        that fails downstream validation.

        Raises:
            QuotaExhaustedError: if API quota is hit
            OutputTruncatedError: if the model hit the output token cap
        """
        # Use a dedicated LLM instance with a higher token budget for code.
        # Cached on first call so we don't reconstruct on every invocation.
        cap = _code_gen_max_output_tokens(self.model_name)
        if not hasattr(self, "_text_llm"):
            self._text_llm = ChatOpenAI(
                model=self.model_name,
                temperature=0.2,
                max_tokens=cap,
                api_key=os.getenv("OPENAI_API_KEY"),
                base_url=os.getenv("OPENAI_API_BASE"),
                **self._transport_options(),
            )
            logger.info(
                f"Code generation LLM ready: {self.model_name} "
                f"(max_tokens={cap})"
            )

        messages = [
            _system_message(system_prompt, cache_prefix),
            HumanMessage(content=user_prompt),
        ]
        logger.info(
            f"Calling LLM (text mode, model={self.model_name}, "
            f"max_tokens={cap})..."
        )
        response = self._call_with_quota_check(self._text_llm.invoke, messages)

        # ─────────────────────────────────────────────────────────────
        # DIAGNOSTIC LOGGING: when content is suspiciously short, dump
        # everything we can about WHY the model returned empty output.
        # This is read-only — does NOT change return value or raise. The
        # downstream empty-content guard in agent2_coder still fires.
        # ─────────────────────────────────────────────────────────────
        content = response.content or ""

        # Record token usage in the run-level tracker (logs per-call + totals)
        _record_usage(response, "text:code-gen", cache_requested=cache_prefix)
        _check_output_not_truncated(
            response,
            label="text:code-gen",
            cap=cap,
            knob=(
                f"set LLM_CODE_GEN_MAX_TOKENS above {cap:,} "
                f"(env var — no code change, no redeploy)"
            ),
        )

        # Suspicious-output diagnostic dump
        if len(content.strip()) < 30:
            logger.error(
                "─── DIAGNOSTIC: LLM returned suspiciously short content ───"
            )
            logger.error("Content length: %d chars", len(content))
            logger.error("Content (repr, first 200 chars): %r", content[:200])

            # response_metadata holds finish_reason and provider-specific fields
            try:
                meta = getattr(response, "response_metadata", None) or {}
                # Log everything — we don't know in advance which key matters
                for key, value in meta.items():
                    val_str = str(value)
                    # Truncate huge values to keep log readable
                    if len(val_str) > 500:
                        val_str = val_str[:500] + f"... ({len(val_str)} total chars)"
                    logger.error("response_metadata[%r] = %s", key, val_str)
                if not meta:
                    logger.error("response_metadata is empty or missing")
            except Exception as e:
                logger.error("Could not extract response_metadata: %s", e)

            # additional_kwargs sometimes carries the real payload when
            # content is empty (LangChain quirk with some providers)
            try:
                extras = getattr(response, "additional_kwargs", None) or {}
                if extras:
                    for key, value in extras.items():
                        val_str = str(value)
                        if len(val_str) > 500:
                            val_str = val_str[:500] + f"... ({len(val_str)} total chars)"
                        logger.error("additional_kwargs[%r] = %s", key, val_str)
                else:
                    logger.error("additional_kwargs is empty or missing")
            except Exception as e:
                logger.error("Could not extract additional_kwargs: %s", e)

            # Full response repr as last-resort fallback
            try:
                full_repr = repr(response)
                if len(full_repr) > 2000:
                    full_repr = full_repr[:2000] + f"... ({len(full_repr)} total chars)"
                logger.error("Full response repr: %s", full_repr)
            except Exception as e:
                logger.error("Could not repr response: %s", e)

            logger.error("─── END DIAGNOSTIC ───")

        return content