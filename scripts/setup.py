#!/usr/bin/env python3
"""Set up a project for the agents, or check that it is set up (P2-16).

    python -m scripts.setup              check everything, change nothing
    python -m scripts.setup --apply      also create what is safe to create:
                                         the repository labels people add
    python -m scripts.setup --crawl      and, when the project has no inventory
                                         yet, draft one from the live application
    python -m scripts.setup --from-environment
                                         in CI (.github/workflows/setup.yml): a
                                         setting is set when the workflow says
                                         SET_<NAME>=true - a token rarely may
                                         list a repository's secrets

One list of what the agents need, each line OK, WARN or FAIL with what to do:

  1. project      the onboarding check (core/onboarding.py): config against
                  the schema, the adapters, the layout, the inventory, markers
  2. settings     every secret and variable the workflows read is set, on the
                  right tab - names only: GitHub never returns a value, and
                  this script never prints one
  3. identity     which identity the agents act as - the repository host
                  adapter's own check (GitHub: the agents' App, else GH_PAT)
  4. labels       the repository labels a person adds to a pull request
                  (defects.raise_label, the Agent 4 full_label)
  5. tracker      the credentials work; every issue type and link type the
                  config names exists in the project
  6. inventory    the application's inventory exists (--crawl drafts one)

Read-only unless --apply or --crawl. It never creates a tracker issue type or
link type (a tracker admin's change), never sets a secret, and never writes
the project's inventory: --crawl writes a DRAFT next to it for review.
Exit 1 on any FAIL (--strict: on WARN too).
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.modules.setdefault("scripts.setup", sys.modules[__name__])

from config.paths import FRAMEWORK_ROOT, PROJECT_ROOT
from core.onboarding import FAIL, OK, WARN, Check, run_checks, summarise

_MARK = {OK: "OK  ", WARN: "WARN", FAIL: "FAIL"}

# Repository labels a person adds (config path, what it does). The agents add
# their own labels to tracker issues, where a label needs no creating.
HOST_LABELS = (
    (("defects", "raise_label"), "Raise a defect for this pull request's new test failure (D6)"),
    (("agents", "agent4_runner", "pr_selection", "full_label"),
     "Run every browser test on this pull request, not a selection (X1)"),
)



def _tab(kind: str) -> str:
    """The settings tab a kind of reference reads: Secrets or Variables."""
    return "Secrets" if kind == "secrets" else "Variables"


# ─────────────────────────────────────────────────────────────
# What the workflows read
# ─────────────────────────────────────────────────────────────

def pipeline_system() -> str:
    """The CI system whose pipeline files are read: the one running this,
    else the configured repository host's own."""
    from core import ci_env
    if ci_env.in_ci():
        return ci_env.system()
    from integrations.repo_host import configured_type
    return configured_type()


def workflow_files(root: Path = PROJECT_ROOT, system_: str | None = None) -> list:
    """The pipeline files of the repository the project lives in: its own,
    else the framework's (a project folder inside it) - core.ci_env knows
    where each CI system keeps them."""
    from core import ci_env
    system_ = system_ or pipeline_system()
    return ci_env.pipeline_files(root, system_) or ci_env.pipeline_files(FRAMEWORK_ROOT, system_)


def workflow_references(files, system_: str | None = None) -> tuple[dict, dict]:
    """({(kind, name): [pipeline files]}, {ENV_NAME: (kind, name)}) for every
    setting the pipeline files read (core.ci_env.setting_references). The CI
    system's own token is left out. `files` may be a folder (its *.yml)."""
    from core import ci_env
    system_ = system_ or pipeline_system()
    if isinstance(files, (str, Path)) and Path(files).is_dir():
        files = sorted(Path(files).glob("*.y*ml"))
    refs: dict = {}
    env: dict = {}
    for path in files:
        found, envs = ci_env.setting_references(Path(path).read_text(encoding="utf-8"), system_)
        for kind, name in found:
            refs.setdefault((kind, name), set()).add(Path(path).name)
        for env_name, kind, name in envs:
            env.setdefault(env_name, (kind, name))
    return {k: sorted(v) for k, v in refs.items()}, env


def required_settings(env: dict) -> set:
    """The settings the agents cannot start without: the variables the
    configured tracker and repository-host adapters declare
    (config.tracker_env_vars / host_env_vars) and the model's, as the
    workflows fill them (GITHUB_REPO from vars.GH_REPO, say). GITHUB_TOKEN is
    the identity's."""
    from config import model_env_vars, host_env_vars, tracker_env_vars
    names = tracker_env_vars() + model_env_vars() + host_env_vars()
    return {env[n] for n in names if n in env}


# A client repository's pipeline reads the framework release from these
# (.github/actions/qa-framework), or runs in the framework's container image
# (QA_IMAGE) and needs no access to the framework's repository; the framework's
# own repository needs none of them.
_CLIENT_ONLY = ("QA_FRAMEWORK_REPO", "QA_FRAMEWORK_TOKEN", "QA_IMAGE")


def settings_checks(refs: dict, env: dict, present: dict | None,
                    why_not: str = "", client: bool = False) -> list[Check]:
    """One check per secret or variable the workflows read. `present` is
    {"secrets": [names], "variables": [names]}, or None when it could not be
    listed."""
    if present is None:
        return [Check("settings", WARN,
                      f"the repository's secrets and variables could not be listed ({why_not})",
                      "Run with a token that may read the repository's Actions settings "
                      "(admin, or a fine-grained token with 'Secrets: read' and "
                      "'Variables: read'), or compare them with GUIDE.md 'CI secrets' by hand.")]
    have = {"secrets": set(present.get("secrets", [])), "vars": set(present.get("variables", []))}
    required = required_settings(env)
    identity = identity_settings()
    out = []
    for (kind, name), files in sorted(refs.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        if name in _CLIENT_ONLY and not client:
            continue                       # the framework's repository is its own release
        other = "vars" if kind == "secrets" else "secrets"
        label = f"settings: {kind}.{name}"
        used = f"{len(files)} workflow(s), e.g. {files[0]}"
        if name in have[kind]:
            out.append(Check(label, OK, f"set ({used})"))
        elif name in have[other]:
            out.append(Check(label, FAIL,
                             f"set on the {_tab(other)} tab, but the workflows read it from "
                             f"{_tab(kind)} - they get nothing",
                             f"Move {name} to the {_tab(kind)} tab (GUIDE.md 'CI secrets': "
                             "credentials are secrets, identifiers are variables)."))
        elif (kind, name) in required or (client and name == "QA_FRAMEWORK_REPO"
                                          and "QA_IMAGE" not in have["vars"]):
            out.append(Check(label, FAIL, f"not set - the agents stop without it ({used})",
                             f"Add {name} on the {_tab(kind)} tab (GUIDE.md 'CI secrets')."))
        elif name in identity:
            continue                                   # the identity check says what is needed
        else:
            out.append(Check(label, WARN, f"not set - optional, read by {used}",
                             f"Add {name} on the {_tab(kind)} tab if you use what it sets "
                             "(GUIDE.md 'Environment variables')."))
    return out


def present_in_environment(refs: dict, environ=os.environ) -> dict:
    """The settings the setup workflow says are set (SET_<NAME> is "true":
    `${{ <kind>.<NAME> != '' }}`, so no value reaches the step), by kind. A
    value set on the wrong tab reaches the workflow empty: it reads as not set."""
    out: dict = {"secrets": [], "variables": []}
    for kind, name in refs:
        if (environ.get(f"SET_{name}") or "").strip().lower() == "true":
            out["secrets" if kind == "secrets" else "variables"].append(name)
    return out


def login_check(present: dict | None, environ=os.environ, from_environment: bool = False) -> Check:
    """The application's login secrets (APP_USER_<ROLE>, APP_PASSWORD...).
    No workflow names them - the roles are the application's
    (scripts/app_secrets.py) - so they are found by their names: the setup
    workflow hands on APP_SECRET_NAMES; elsewhere the host lists the secrets."""
    from scripts.app_secrets import APP_CREDENTIAL
    if from_environment:
        names = [n for n in (environ.get("APP_SECRET_NAMES") or "").split(",") if n.strip()]
    elif present is None:
        return Check("settings: application login", WARN,
                     "the repository's secrets could not be listed",
                     "Check by hand that APP_USER_<ROLE> and APP_PASSWORD are set for every "
                     "login role the features name (GUIDE.md 'CI secrets').")
    else:
        names = [n for n in present.get("secrets", []) if APP_CREDENTIAL.match(n)]
    users = sorted(n for n in names if n.startswith("APP_USER_"))
    if not users:
        return Check("settings: application login", WARN,
                     "no APP_USER_<ROLE> secret is set - a test that signs in cannot",
                     "Add APP_USER_<ROLE> and APP_PASSWORD (or APP_PASSWORD_<ROLE>) secrets "
                     "for each login role the features name (a project in its own repository "
                     "also lists the role in test_run.login_roles and syncs); an application "
                     "without a login needs none (GUIDE.md 'CI secrets').")
    if not any(n.startswith("APP_PASSWORD") for n in names):
        return Check("settings: application login", FAIL,
                     f"{', '.join(users)} set, but no APP_PASSWORD secret",
                     "Add APP_PASSWORD (or APP_PASSWORD_<ROLE>) on the secrets tab.")
    return Check("settings: application login", OK, f"set: {', '.join(sorted(names))}")


def handed_by_name(refs: dict) -> dict:
    """`refs` without the secrets a project's copy of the pipeline names for a
    settings action (scripts/client_sync.py): an adapter takes its value from
    either tab, so "the workflow reads it from the secrets" would be a false
    alarm. The tracker's, the model provider's and the login checks say
    whether each is set."""
    from integrations import model_provider, tracker
    from scripts.app_secrets import APP_CREDENTIAL
    declared = {n for a in (tracker, model_provider) for n in a.required_env() + a.optional_env()}
    return {(kind, name): files for (kind, name), files in refs.items()
            if kind != "secrets" or not (name in declared or APP_CREDENTIAL.match(name))}


def login_roles_check(config: dict, present: dict | None, environ=os.environ,
                      from_environment: bool = False) -> Check:
    """A client project's pipeline is handed the logins of the roles in
    test_run.login_roles, by name: a declared role needs its secret, and a
    login secret of a role not declared never reaches a run."""
    from core.test_run import declared_roles, login_roles
    label, declared = "settings: login roles", declared_roles(config)
    if declared is None:
        return Check(label, WARN, "test_run.login_roles is not in config.yaml - the workflows that "
                     "sign in are handed every secret of the repository, and the repository host "
                     "may hold them until each is approved",
                     "List the login roles the features use ([] for none) and run `sync`.")
    names = ((environ.get("APP_SECRET_NAMES") or "").split(",") if from_environment
             else None if present is None else present.get("secrets", []))
    if names is None:
        return Check(label, WARN, "the repository's secrets could not be listed",
                     f"Check by hand that APP_USER_<ROLE> is set for: {', '.join(declared) or 'none'}.")
    have = set(login_roles({n.strip(): "set" for n in names}, config))
    want = {r.lower().replace("-", "_").replace(" ", "_") for r in declared}
    if want - have:
        return Check(label, FAIL, f"no APP_USER_<ROLE> secret for: {', '.join(sorted(want - have))}",
                     "Add the secret, or take the role out of test_run.login_roles and run `sync`.")
    if have - want:
        return Check(label, FAIL, f"not in test_run.login_roles: {', '.join(sorted(have - want))} - "
                     "no run is handed its login",
                     "Add the role to test_run.login_roles in config.yaml and run `sync`.")
    return Check(label, OK, f"{', '.join(sorted(want)) or 'none'} (test_run.login_roles)")


def tracker_settings_check(present: dict | None, environ=os.environ,
                           from_environment: bool = False) -> list[Check]:
    """The variables the configured tracker adapter declares
    (integrations.tracker required_env / optional_env). No workflow names
    them - .github/actions/tracker-settings hands on whichever the adapter
    declares, from the secrets or the variables - so either tab will do."""
    from integrations import tracker
    from scripts.tracker_settings import NAMES_VAR
    return adapter_settings_check(tracker, present, environ, from_environment,
                                  names_var=NAMES_VAR)


def model_settings_check(present: dict | None, environ=os.environ,
                         from_environment: bool = False) -> list[Check]:
    """The variables the configured model provider declares
    (integrations.model_provider required_env / optional_env), handed on by
    .github/actions/model-settings the same way as the tracker's."""
    from integrations import model_provider
    from scripts.model_settings import NAMES_VAR
    return adapter_settings_check(model_provider, present, environ, from_environment,
                                  what="model provider", names_var=NAMES_VAR)


def adapter_settings_check(adapter, present: dict | None, environ=os.environ,
                           from_environment: bool = False, what: str = "",
                           names_var: str = "") -> list[Check]:
    """One check per variable an adapter module declares (required_env,
    optional_env): set on either tab, or - in CI - handed on to the job. In
    CI a setting is set when its value reached this step or its name is in
    `names_var` (the settings action's list of what it handed on, no value)
    or in the job runner's list of credentials it held back from this step
    (job_runner.WITHHELD - on any CI system): the job runner gives a
    credential only to the steps of its role, and the check is not one of
    them, so it never needs the value to see it is set."""
    from core.job_runner import WITHHELD
    listed = {n.strip() for var in (names_var, WITHHELD) if var
              for n in (environ.get(var) or "").split(",") if n.strip()}
    kind = adapter.configured_type()
    label = f"{kind} {what}".strip()
    if not from_environment and present is None:
        return [Check(f"settings: {label}", WARN, "the repository's secrets could not be listed",
                      f"Check by hand that {', '.join(adapter.required_env())} are set.")]
    def is_set(name):
        if from_environment:
            return bool((environ.get(name) or "").strip()) or name in listed
        return name in present.get("secrets", []) or name in present.get("variables", [])
    out = []
    for name in adapter.required_env():
        out.append(Check(f"settings: {name}", OK if is_set(name) else FAIL,
                         f"the {label} adapter needs it" + ("" if is_set(name) else " - not set"),
                         "" if is_set(name) else
                         f"Add {name} on the secrets tab (a token) or the variables tab."))
    for name in adapter.optional_env():
        out.append(Check(f"settings: {name}", OK if is_set(name) else WARN,
                         f"optional for the {label} adapter" + ("" if is_set(name) else " - not set"),
                         "" if is_set(name) else f"Set {name} when a feature needs it (GUIDE.md)."))
    return out


_LEVELS = {"ok": OK, "warn": WARN, "fail": FAIL}


def _host_light():
    try:
        from integrations.repo_host import light
        return light()
    except Exception:                                              # noqa: BLE001
        return None


def identity_settings() -> tuple:
    """The settings the host adapter's identity check reads (its
    IDENTITY_SETTINGS): the settings check leaves them to it."""
    return tuple(getattr(_host_light(), "IDENTITY_SETTINGS", ()) or ())


def identity_check(present: dict | None) -> Check:
    """Which identity the agents act as - the repository host's own check
    (its light module's identity_status), from the settings' names."""
    from integrations.repo_host import configured_type
    host = configured_type()
    status = getattr(_host_light(), "identity_status", None)
    if not callable(status):
        return Check("identity", WARN,
                     f"not checked - the {host!r} adapter has no identity check",
                     "See REUSE_FOR_NEW_PROJECT.md 'Another repository host'.")
    if present is None:
        return Check("identity", WARN, "not checked - the settings could not be listed")
    level, detail, fix = status(present.get("secrets", []), present.get("variables", []))
    return Check("identity", _LEVELS.get(level, WARN), detail, fix)


# ─────────────────────────────────────────────────────────────
# Labels and tracker
# ─────────────────────────────────────────────────────────────

def _get(config: dict, path: tuple):
    for key in path:
        config = (config or {}).get(key) if isinstance(config, dict) else None
    return config


def wanted_labels(config: dict) -> list[tuple[str, str]]:
    out = []
    for path, what in HOST_LABELS:
        name = _get(config, path)
        if isinstance(name, str) and name.strip():
            out.append((name.strip(), what))
    return out


def label_checks(wanted: list, existing: list | None, create=None, why_not: str = "") -> list[Check]:
    """Missing labels are created when `create` is given (--apply)."""
    if existing is None:
        return [Check("labels", WARN, f"the repository's labels could not be read ({why_not})")]
    have = {n.lower() for n in existing}
    out = []
    for name, what in wanted:
        if name.lower() in have:
            out.append(Check(f"label: {name}", OK, "exists"))
        elif create is None:
            out.append(Check(f"label: {name}", WARN, f"missing - people cannot pick it ({what})",
                             "Run with --apply to create it."))
        else:
            try:
                create(name, what)
                out.append(Check(f"label: {name}", OK, "created"))
            except Exception as exc:                              # noqa: BLE001
                out.append(Check(f"label: {name}", FAIL, f"could not be created ({exc})",
                                 "Create it in the repository's Labels page."))
    return out


# Keys that name a tracker issue type, besides `issue_type` and `*_issue_type`
# (watch.story_type, watch.test_case_type, bug_flow.bug_type).
ISSUE_TYPE_KEYS = frozenset({"issue_type", "story_type", "test_case_type", "bug_type"})


def configured_issue_types(config) -> list[str]:
    """Every issue type the config names (ISSUE_TYPE_KEYS, `*_issue_type`)."""
    found: set = set()

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if (key in ISSUE_TYPE_KEYS or key.endswith("_issue_type")) and isinstance(value, str):
                    found.add(value)
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)
    walk(config)
    return sorted(found)


def configured_link_types(config: dict) -> list[str]:
    links = _get(config, ("tracker", "link_types")) or {}
    return sorted({(v or {}).get("name") for v in links.values()
                   if isinstance(v, dict) and (v or {}).get("name")})


def tracker_checks(config: dict, facts: dict | None, why_not: str = "") -> list[Check]:
    if facts is None:
        return [Check("tracker: issue and link types", WARN,
                      f"not checked ({why_not})")]
    out = []
    have_types = {t.lower() for t in facts.get("issue_types", [])}
    have_links = {t.lower() for t in facts.get("link_types", [])}
    for kind, names, have, admin in (
            ("issue type", configured_issue_types(config), have_types,
             "Add the issue type to the project's scheme, or change the config to one it has."),
            ("link type", configured_link_types(config), have_links,
             "A tracker admin adds the link type, or tracker.link_types names one that exists.")):
        for name in names:
            if name.lower() in have:
                out.append(Check(f"tracker: {kind} {name}", OK, "exists"))
            else:
                out.append(Check(f"tracker: {kind} {name}", FAIL,
                                 "named in config.yaml but not in the tracker project", admin))
    return out


def inventory_check(config: dict, root: Path, crawl: bool, run=subprocess.run) -> Check:
    rel = _get(config, ("app_under_test", "inventory_file"))
    if not rel:
        return Check("inventory file", WARN, "app_under_test.inventory_file is not set",
                     "Name the inventory in config.yaml, then run with --crawl.")
    path = Path(root) / rel
    if path.is_file() and path.stat().st_size > 2:
        return Check("inventory file", OK, f"{rel}")
    draft = str(Path(rel).with_suffix("")) + ".draft.json"
    command = [sys.executable, "-m", "scripts.generate_inventory", "--crawl", "--output", draft]
    if not crawl:
        return Check("inventory file", WARN, f"{rel} does not exist yet",
                     "Run with --crawl (or the Inventory draft workflow, which crawls "
                     f"from CI), review the draft, then save it as {rel}.")
    done = run(command, cwd=str(root))
    if getattr(done, "returncode", 1) == 0:
        return Check("inventory file", WARN, f"drafted {draft} from the live application",
                     f"Review the draft (human-only fields are stubs), then save it as {rel}.")
    return Check("inventory file", FAIL, f"the crawl failed (exit {done.returncode})",
                 "Check BASE_URL and the login variables, then run --crawl again.")


# ─────────────────────────────────────────────────────────────
# Run
# ─────────────────────────────────────────────────────────────

def _connect(kind: str):
    """The configured adapter, or (None, why) - without credentials the
    checks that need it say so instead of failing."""
    try:
        if kind == "tracker":
            from integrations.tracker import get_tracker
            return get_tracker(fresh=True), ""
        from integrations.repo_host import get_repo_host
        return get_repo_host(fresh=True), ""
    except Exception as exc:                                     # noqa: BLE001
        return None, f"{type(exc).__name__}: {str(exc)[:160]}"


def _tracker_names() -> list:
    """The variables the configured tracker adapter needs."""
    try:
        from config import tracker_env_vars
        return tracker_env_vars()
    except Exception:                                              # noqa: BLE001
        return ["the tracker adapter's settings"]


def _call(obj, name: str, *args):
    fn = getattr(obj, name, None) if obj is not None else None
    if not callable(fn):
        return None, f"the adapter has no {name}()"
    try:
        return fn(*args), ""
    except Exception as exc:                                     # noqa: BLE001
        return None, f"{type(exc).__name__}: {str(exc)[:160]}"


def run(root: Path, *, apply: bool = False, crawl: bool = False,
        from_environment: bool = False) -> list[tuple[str, list[Check]]]:
    from core import yaml_io
    try:
        config = yaml_io.load_file(Path(root) / "config" / "config.yaml") or {}
    except OSError:
        config = {}                       # the project check says what is missing
    sections = [("1. Project", run_checks(root))]

    refs, env = workflow_references(workflow_files(root))
    host, host_why = _connect("repo host")
    if from_environment:
        present, why = present_in_environment(refs), ""
    else:
        present, why = (None, host_why) if host is None else _call(host, "actions_setting_names")
    client = (Path(root) / ".framework-version").is_file() and (Path(root) / ".github").is_dir()
    sections.append(("2. Secrets and variables",
                     settings_checks(handed_by_name(refs), env, present, why, client)
                     + tracker_settings_check(present, from_environment=from_environment)
                     + model_settings_check(present, from_environment=from_environment)
                     + [login_check(present, from_environment=from_environment)]
                     + ([login_roles_check(config, present, from_environment=from_environment)]
                        if client else [])))
    sections.append(("3. Agent identity", [identity_check(present)]))

    existing, lwhy = (None, host_why) if host is None else _call(host, "label_names")
    create = getattr(host, "create_label", None) if apply else None
    sections.append(("4. Repository labels",
                     label_checks(wanted_labels(config), existing, create, lwhy)))

    tracker, twhy = _connect("tracker")
    access, awhy = (None, twhy) if tracker is None else _call(tracker, "check_access")
    tracker_part = [Check("tracker: credentials", OK, f"accepted ({access.get('who')})")
                    if access else
                    Check("tracker: credentials", FAIL, f"refused or missing ({awhy})",
                          f"Set {', '.join(_tracker_names())} "
                          "(GUIDE.md 'Environment variables').")]
    facts, fwhy = (None, awhy) if not access else _call(tracker, "setup_facts")
    sections.append(("5. Tracker", tracker_part + tracker_checks(config, facts, fwhy)))
    sections.append(("6. Inventory", [inventory_check(config, Path(root), crawl)]))
    return sections


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Set up a project for the agents, or check it is.")
    ap.add_argument("--root", default=str(PROJECT_ROOT), help="the project root")
    ap.add_argument("--apply", action="store_true",
                    help="create the missing repository labels (nothing else is created)")
    ap.add_argument("--crawl", action="store_true",
                    help="no inventory yet: draft one from the live application")
    ap.add_argument("--from-environment", action="store_true",
                    help="a setting is set when SET_<NAME> is true in the environment "
                         "(the setup workflow passes whether each is set, never its value)")
    ap.add_argument("--strict", action="store_true", help="exit 1 on WARN as well as FAIL")
    args = ap.parse_args(argv)
    from core.version import __version__
    sections = run(Path(args.root), apply=args.apply, crawl=args.crawl,
                   from_environment=args.from_environment)
    print(f"qa-agents-framework {__version__} setup for {Path(args.root).resolve()}"
          f"{' (--apply)' if args.apply else ' (check only)'}")
    every = []
    for title, checks in sections:
        print(f"\n{title}")
        for c in checks:
            print(f"  [{_MARK[c.status]}] {c.name}: {c.detail}")
            if c.action and c.status != OK:
                print(f"         -> {c.action}")
        every += checks
    counts = summarise(every)
    print(f"\n  {counts[OK]} ok, {counts[WARN]} warn, {counts[FAIL]} fail")
    return 1 if counts[FAIL] or (args.strict and counts[WARN]) else 0


if __name__ == "__main__":
    sys.exit(main())
