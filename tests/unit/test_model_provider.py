"""The model provider is an adapter, like the tracker and the repository host.

Which model API the agents call is config.yaml's `model_provider` section,
never code: the built-in openai_compatible provider, or a project's own module
(`model_provider.adapter_module`) that registers one. The provider declares
the variables it reads, so nothing else names them - the agents' start check,
the pipelines (.github/actions/model-settings), the job runner's `llm` role,
redaction, the setup check and the support bundle all ask it.
"""
from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest


@pytest.fixture
def providers(monkeypatch, tmp_path):
    """A project root with its own config.yaml; registrations end with the test."""
    import config.paths as paths
    from integrations import model_provider as mp
    from integrations import project_adapters as pa
    for name in ("_FACTORIES", "_REQUIRED_ENV", "_OPTIONAL_ENV", "_CREDENTIALS"):
        monkeypatch.setattr(mp, name, dict(getattr(mp, name)))
    (tmp_path / "config").mkdir()

    def use(section: str):
        (tmp_path / "config" / "config.yaml").write_text(section, encoding="utf-8")
        monkeypatch.setattr(paths, "CONFIG_YAML", tmp_path / "config" / "config.yaml")
        monkeypatch.setattr(paths, "PROJECT_ROOT", tmp_path)
        pa.reset()
        return tmp_path
    yield use
    pa.reset()


class _Chat:
    """A LangChain-shaped chat model: invoke(), model_copy(update=...)."""
    model_fields = {"model_name": None}

    def __init__(self, model_name, answer="ok"):
        self.model_name, self.answer = model_name, answer

    def model_copy(self, update):
        return _Chat(update.get("model_name", self.model_name), self.answer)

    def invoke(self, messages):
        return SimpleNamespace(content=self.answer, usage_metadata={}, response_metadata={})


class _Acme:
    built: list = []

    def chat_model(self, *, model, temperature, max_tokens, max_retries, timeout):
        _Acme.built.append(model)
        return _Chat(model)

    def is_transient(self, exc):
        return isinstance(exc, LookupError)


def test_the_default_is_the_openai_compatible_provider(providers):
    from integrations import model_provider as mp
    providers("app: x\n")
    assert mp.configured_type() == "openai_compatible"
    assert mp.required_env() == ["OPENAI_API_KEY", "OPENAI_API_BASE"]
    assert mp.credentials() == ("OPENAI_API_KEY",)
    assert mp.default_model() == "claude-opus-4-6"
    providers("model_provider:\n  type: openai_compatible\n  default_model: other-model\n")
    assert mp.default_model() == "other-model"


def test_an_unknown_provider_names_the_ones_there_are(providers):
    from integrations import model_provider as mp
    providers("model_provider:\n  type: nowhere\n")
    with pytest.raises(ValueError, match="Unknown model provider 'nowhere'.*openai_compatible"):
        mp.get_provider()
    assert mp.required_env() == [] and mp.credentials() == ()


def test_a_projects_own_provider_loads_from_its_config(providers, monkeypatch):
    from config import model_env_vars
    from core import job_runner, redaction
    from integrations import model_provider as mp
    root = providers("model_provider:\n  type: acme\n  adapter_module: adapters/acme_model.py\n")
    (root / "adapters").mkdir()
    (root / "adapters" / "acme_model.py").write_text(
        "from integrations.model_provider import register_provider\n"
        "register_provider('acme', lambda: 'acme-provider', required_env=['ACME_URL', 'ACME_AUTH'],\n"
        "                  optional_env=['ACME_REGION'], credentials=('ACME_AUTH',))\n",
        encoding="utf-8")
    assert mp.get_provider() == "acme-provider" and "acme" in mp.registered_types()
    assert mp.required_env() == ["ACME_URL", "ACME_AUTH"] and mp.optional_env() == ["ACME_REGION"]
    assert model_env_vars() == ["ACME_URL", "ACME_AUTH"], "the agents check the provider's names"
    # Its credential is the `llm` role's and a secret everywhere, though its
    # name ends like no token: the provider declared it (fail-closed either way).
    assert job_runner._llm_keys() == ("ACME_AUTH",)
    assert redaction.is_credential_name("ACME_AUTH")
    monkeypatch.setenv("ACME_AUTH", "acme-secret-value-123")
    assert "acme-secret-value-123" not in redaction.redact("token acme-secret-value-123 used")


def test_the_client_builds_its_model_from_the_provider(providers, monkeypatch):
    from core import llm_client
    from integrations import model_provider as mp
    providers("model_provider:\n  type: acme\n  default_model: acme-large\n")
    mp.register_provider("acme", _Acme, required_env=[], credentials=())
    monkeypatch.delenv("LLM_MODEL", raising=False)
    _Acme.built = []
    client = llm_client.LLMClient()
    assert client.llm.model_name == "acme-large" and _Acme.built == ["acme-large"]
    # Whether an error is the provider's outage is the provider's rule; a
    # provider without one is judged by the error's shape (5xx, timeout).
    assert llm_client.is_transient_provider_error(LookupError("down"))
    assert not llm_client.is_transient_provider_error(ValueError("bad request"))
    mp.register_provider("plain", lambda: SimpleNamespace(), required_env=[])
    providers("model_provider:\n  type: plain\n")
    assert llm_client.is_transient_provider_error(TimeoutError())
    assert llm_client.is_transient_provider_error(type("E", (Exception,), {"status_code": 503})())
    assert not llm_client.is_transient_provider_error(LookupError("down"))


def test_a_chat_model_is_copied_for_another_model():
    from integrations.model_provider import copy_with_model
    assert copy_with_model(_Chat("a"), "b").model_name == "b"
    with pytest.raises(TypeError):
        copy_with_model(object(), "b")


def test_a_pipeline_hands_on_the_providers_names_only(providers, monkeypatch, capsys):
    """.github/actions/model-settings: whatever the provider declares, from the
    secrets first, else the variables - and nothing else."""
    from core import ci_env
    from integrations import model_provider as mp
    from scripts import model_settings
    providers("model_provider:\n  type: acme\n")
    mp.register_provider("acme", _Acme, required_env=["ACME_URL", "ACME_AUTH"],
                         optional_env=["ACME_REGION"], credentials=("ACME_AUTH",))
    handed = []
    monkeypatch.setattr(ci_env, "export_env",
                        lambda values, secret=False: handed.append((dict(values), secret)) or True)
    monkeypatch.setenv("MODEL_SECRETS_JSON", json.dumps({"ACME_AUTH": "s", "OTHER_KEY": "x"}))
    monkeypatch.setenv("MODEL_VARS_JSON", json.dumps({"ACME_URL": "https://m", "ACME_AUTH": "v"}))
    assert model_settings.main() == 0
    assert handed == [({"ACME_URL": "https://m", "MODEL_ENV_NAMES": "ACME_AUTH,ACME_URL"}, False),
                      ({"ACME_AUTH": "s"}, True)]
    assert "s" not in capsys.readouterr().out.split()


def test_no_pipeline_names_the_providers_variables():
    """The workflows hand the provider's settings on by the adapter's names
    (model-settings); none reads OPENAI_* itself, and none hard-codes a model."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    for path in sorted((root / ".github" / "workflows").glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        assert "secrets.OPENAI_" not in text and "vars.OPENAI_" not in text, path.name
        assert not re.search(r"\b(claude|gpt|gemini|llama|mistral)-[\w.-]*\d", text), \
            f"{path.name}: names a model - the default model is config.yaml's"
    action = (root / ".github" / "actions" / "model-settings" / "action.yml").read_text()
    assert "scripts/model_settings.py" in action


def test_after_a_settings_action_only_trusted_steps_run():
    """tracker-settings and model-settings hand their values to the job's
    LATER steps (GITHUB_ENV, as a secret where it is one). A step after them
    may only be the framework's own (a qa job step, a local action) or
    GitHub's own pinned actions (actions/*) - no other third-party action
    ever runs beside a tracker token or a model key. Inside `qa job` the job
    runner gives each credential only to the steps of its role."""
    import yaml
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    seen = 0
    for path in sorted((root / ".github" / "workflows").glob("*.yml")):
        for name, job in (yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"] or {}).items():
            steps = job.get("steps") or []
            first = next((i for i, st in enumerate(steps)
                          if re.search(r"/actions/(tracker|model)-settings$", str(st.get("uses", "")))),
                         None)
            if first is None:
                continue
            seen += 1
            for st in steps[first + 1:]:
                use = str(st.get("uses", ""))
                assert not use or use.startswith(("./", "actions/")), \
                    f"{path.name} {name}: {use} runs after an adapter's settings were handed on"
    assert seen >= 10


def test_the_declared_names_are_read_once_per_configuration(providers, monkeypatch):
    """Redaction asks the adapters for their credentials on every log record:
    they are read once per configuration and registration, and a project
    module that logs while it loads does not load again."""
    from core import redaction
    from integrations import model_provider as mp
    root = providers("model_provider:\n  type: acme\n  adapter_module: adapters/acme_log.py\n")
    (root / "adapters").mkdir()
    (root / "adapters" / "acme_log.py").write_text(
        "import logging\n"
        "from integrations.model_provider import register_provider\n"
        "import builtins\n"
        "builtins.ACME_LOADS = getattr(builtins, 'ACME_LOADS', 0) + 1\n"
        "logging.getLogger('acme').warning('loading the acme provider')\n"
        "register_provider('acme', object, required_env=['ACME_AUTH'], credentials=('ACME_AUTH',))\n",
        encoding="utf-8")
    reads = []
    real = redaction._read_adapter_credentials
    monkeypatch.setattr(redaction, "_read_adapter_credentials",
                        lambda: reads.append(1) or real())
    import builtins
    monkeypatch.setattr(builtins, "ACME_LOADS", 0, raising=False)
    redaction.redact_log_records()           # its log line comes back to redaction
    assert "ACME_AUTH" in redaction.adapter_credentials()
    assert builtins.ACME_LOADS == 1, "the module loaded once"
    loaded = reads[:]
    for _ in range(50):
        assert "ACME_AUTH" in redaction.adapter_credentials()
    assert reads == loaded, "read again with nothing changed"
    mp.register_provider("other", object, credentials=("OTHER_AUTH",))
    redaction.adapter_credentials()
    assert len(reads) == len(loaded) + 1, "a registration is seen"


def test_run_events_are_the_frameworks_words():
    """A host adapter lists runs with the framework's word for what started
    them, so no caller compares a CI system's own (workflow_dispatch)."""
    from core import ci_env
    assert ci_env.neutral_event("workflow_dispatch", "github") == "manual"
    assert ci_env.neutral_event("web", "gitlab") == "manual"
    assert ci_env.neutral_event("Schedule", "azure") == "schedule"
    assert ci_env.neutral_event("schedule", "github") == "schedule"
    assert ci_env.neutral_event(None, "github") == ""
    from scripts.e2e_turn import TURN_EVENTS
    from scripts.record_results import FULL_RUN_EVENTS
    assert "workflow_dispatch" not in TURN_EVENTS | set(FULL_RUN_EVENTS)


def test_the_setup_check_asks_the_adapters(providers, monkeypatch):
    """The model provider's settings are its adapter's; the agents' identity
    is the repository host's own check (its light module)."""
    from core import onboarding
    from integrations import model_provider as mp
    from integrations import repo_host
    from scripts import setup as setup_script
    providers("model_provider:\n  type: acme\n")
    mp.register_provider("acme", _Acme, required_env=["ACME_AUTH"], optional_env=["ACME_REGION"])
    got = {c.name: c.status for c in setup_script.model_settings_check(
        {"secrets": ["ACME_AUTH"], "variables": []})}
    assert got == {"settings: ACME_AUTH": onboarding.OK, "settings: ACME_REGION": onboarding.WARN}
    present = {"secrets": ["GH_APP_PRIVATE_KEY"], "variables": ["GH_APP_CLIENT_ID"]}
    assert setup_script.identity_check(present).status == onboarding.OK
    assert setup_script.identity_check({"secrets": [], "variables": []}).status == onboarding.FAIL
    monkeypatch.setattr(repo_host, "light", lambda host_type=None: SimpleNamespace())
    check = setup_script.identity_check(present)
    assert check.status == onboarding.WARN and "no identity check" in check.detail


def test_the_support_bundle_names_no_tool():
    """Its settings are the adapters' declared names; its packages are
    requirements.txt's runtime ones."""
    from scripts import support_bundle
    assert not [p for p in support_bundle.SETTING_PREFIXES
                if p.startswith(("JIRA", "OPENAI", "GH_", "GITHUB"))]
    prefixes = support_bundle.setting_prefixes()
    assert {"OPENAI_API_KEY", "JIRA_API_TOKEN", "GITHUB_TOKEN"} <= set(prefixes)
    packages = support_bundle.packages()
    assert "playwright" in packages and "langchain-openai" in packages
    assert "actionlint-py" not in packages, "a dev-only tool is not a runtime package"


def test_the_onboarding_check_asks_for_the_model_provider(providers):
    """A project's own provider is checked like its tracker and host: by name,
    constructed, and against the ModelProvider Protocol (the image check
    builds one the same way - .github/workflows/container.yml)."""
    from core import onboarding
    from integrations import model_provider as mp
    root = providers("model_provider:\n  type: acme\n")
    mp.register_provider("acme", _Acme, required_env=[])
    mp.register_provider("half", lambda: SimpleNamespace(chat_model=None), required_env=[])

    def model_check():
        return next(c for c in onboarding.run_checks(root, inventory_file="none.json")
                    if c.name == "model provider adapter")
    assert onboarding.configured_model_provider(root) == "acme"
    assert model_check().status == onboarding.OK
    providers("model_provider:\n  type: half\n")
    check = model_check()
    assert check.status == onboarding.FAIL and "is_transient" in check.detail
    providers("model_provider:\n  type: nowhere\n")
    assert model_check().status == onboarding.FAIL


def test_the_setup_check_sees_the_models_key_it_does_not_hold(providers):
    """In CI the Setup check's step holds no model key: the job runner gives a
    credential only to the steps of its role (`llm`), and the check is not
    one. model-settings lists what it handed on (MODEL_ENV_NAMES, no value),
    and the check reads that list - it never needs the key to see it is set.
    Setup run 49263089420 (attempt 2) reported 'OPENAI_API_KEY - not set'
    though the key was handed on: this is that run's environment."""
    from core import job_runner, onboarding
    from scripts import setup as setup_script
    from scripts.qa_job import JOBS
    providers("app: x\n")
    value = "-".join(("handed", "on", "value"))      # not secret-like text in the repository
    job_env = {"OPENAI_API_KEY": value, "OPENAI_API_BASE": "https://gw/v1",
               "MODEL_ENV_NAMES": "OPENAI_API_BASE,OPENAI_API_KEY"}
    check_step = next(s for s in JOBS["setup"].steps if s.id == "check")
    ctx = job_runner.Ctx("workflow_dispatch", {}, "main", base_env=job_env)
    env = job_runner.step_env(check_step, ctx, host_vars=("GITHUB_TOKEN", "GITHUB_REPO"))
    assert "OPENAI_API_KEY" not in env, "the check's step holds no model key"
    got = {c.name: c.status for c in setup_script.model_settings_check(
        None, environ=env, from_environment=True)}
    assert got == {"settings: OPENAI_API_KEY": onboarding.OK,
                   "settings: OPENAI_API_BASE": onboarding.OK}
    assert env["QA_WITHHELD_SETTINGS"] == "OPENAI_API_KEY", "names only, never the value"
    assert value not in str(env)
    # Another CI system has no model-settings action: the job runner's own
    # list of what it held back is enough.
    alone = {k: v for k, v in env.items() if k != "MODEL_ENV_NAMES"}
    assert {c.name: c.status for c in setup_script.model_settings_check(
        None, environ=alone, from_environment=True)}["settings: OPENAI_API_KEY"] == onboarding.OK
    # A step whose role names the key gets it, and no list.
    agent_step = next(s for s in JOBS["agent1"].steps if s.id == "agent1")
    full = job_runner.step_env(agent_step, ctx, host_vars=("GITHUB_TOKEN", "GITHUB_REPO"))
    assert full["OPENAI_API_KEY"] == value and "QA_WITHHELD_SETTINGS" not in full
    # Not handed on (set nowhere): still a FAIL.
    env.pop("QA_WITHHELD_SETTINGS")
    env.pop("MODEL_ENV_NAMES")
    env.pop("OPENAI_API_BASE")
    got = {c.name: c.status for c in setup_script.model_settings_check(
        None, environ=env, from_environment=True)}
    assert got["settings: OPENAI_API_KEY"] == onboarding.FAIL
    assert got["settings: OPENAI_API_BASE"] == onboarding.FAIL
