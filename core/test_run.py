"""How a project's browser tests run: test data, parallel workers, browsers and
environments (P1-11, P1-12). One reader for the tests' conftest files, Agent 4's
workflow, the application check, the inventory tools and the agents.

config.yaml:

    test_run:
      test_data: shared       # shared     - every test signs in as the same accounts:
                              #              one test at a time, and pull requests
                              #              take turns (the default, as before)
                              # test_owned - each test creates all it needs (a fresh
                              #              browser context is enough): tests run in
                              #              parallel, no waiting for other runs
                              # per_worker - each parallel worker signs in as its own
                              #              account: APP_USER_<ROLE>_W<n> (n = 1..workers);
                              #              parallel inside a run, but runs still take
                              #              turns: worker n of every run is the same account
      workers: 1              # parallel workers (pytest-xdist); more than 1 only
                              # with test_owned or per_worker data
      browsers: [chromium]    # chromium, firefox, webkit: each test runs once per
                              # browser (the test id then names it: [firefox])

    environments:             # optional profiles, one per environment
      staging:
        base_url: "https://staging.example.test"
        credentials_suffix: "STAGING"   # APP_USER_<ROLE>_STAGING, APP_PASSWORD_STAGING ...

QA_ENV selects a profile (a CI variable, or the shell); unset, the project's
app_under_test.base_url and plain credentials are used, as before. BASE_URL in
the environment overrides any base URL, as it always did.
"""
from __future__ import annotations

import logging
import os
import re
import sys
from core import ci_env

# Started with `python -m core.test_run` (Agent 4's workflow), a module that
# imports core.test_run by name must get this module, not a second copy (see
# tests/unit/test_entry_module_single_copy.py).
if __name__ == "__main__":
    sys.modules.setdefault("core.test_run", sys.modules[__name__])

logger = logging.getLogger(__name__)

BROWSERS = ("chromium", "firefox", "webkit")
TEST_DATA = ("shared", "test_owned", "per_worker")
DEFAULTS = {"test_data": "shared", "workers": 1, "browsers": ["chromium"]}
_warned: set = set()


def _warn_once(key: str, message: str, *args) -> None:
    if key not in _warned:
        _warned.add(key)
        logger.warning(message, *args)


def _config(config=None) -> dict:
    if config is not None:
        return config or {}
    try:
        from core import yaml_io
        from config.paths import CONFIG_YAML
        data = yaml_io.load_file(CONFIG_YAML)
        return data if isinstance(data, dict) else {}
    except Exception:                                              # noqa: BLE001
        return {}


def settings(config=None) -> dict:
    """test_run merged over the defaults, made safe: an unknown data mode is
    `shared`, unknown browsers are dropped (chromium if none is left), and more
    than one worker on shared data is one - two tests signed in as one account
    would change each other's results."""
    raw = (_config(config).get("test_run") or {})
    data = str(raw.get("test_data") or DEFAULTS["test_data"])
    if data not in TEST_DATA:
        _warn_once(f"data:{data}", "test_run.test_data %r is not one of %s - using 'shared'",
                   data, ", ".join(TEST_DATA))
        data = "shared"
    try:
        workers = max(1, int(raw.get("workers") or 1))
    except (TypeError, ValueError):
        workers = 1
    if workers > 1 and data == "shared":
        _warn_once("workers", "test_run.workers is %s but test_data is 'shared': tests that "
                   "share accounts run one at a time (set test_owned or per_worker)", workers)
        workers = 1
    browsers = [str(b).strip().lower() for b in (raw.get("browsers") or DEFAULTS["browsers"])]
    unknown = [b for b in browsers if b not in BROWSERS]
    if unknown:
        _warn_once("browsers", "test_run.browsers: %s not one of %s - left out",
                   ", ".join(unknown), ", ".join(BROWSERS))
    browsers = list(dict.fromkeys(b for b in browsers if b in BROWSERS)) or ["chromium"]
    return {"test_data": data, "workers": workers, "browsers": browsers,
            # per_worker accounts belong to a worker NUMBER, not to a run: worker 1
            # of two runs at once would be one account used twice. Only tests that
            # own their data never wait for another run.
            "takes_turns": data != "test_owned"}


def environment(config=None) -> tuple:
    """(name, profile) of the environment QA_ENV names; ("", {}) when unset.
    A name with no profile is refused - running against the wrong environment
    silently is worse than not running."""
    name = (os.getenv("QA_ENV") or "").strip()
    if not name:
        return "", {}
    profiles = _config(config).get("environments") or {}
    if name not in profiles:
        raise ValueError(f"QA_ENV={name!r} names no profile in config.yaml environments "
                         f"({', '.join(sorted(profiles)) or 'none'})")
    return name, dict(profiles[name] or {})


def base_url(config=None) -> str:
    """BASE_URL, else the QA_ENV profile's base_url, else
    app_under_test.base_url, else an older top-level base_url."""
    cfg = _config(config)
    _, profile = environment(cfg)
    return (os.getenv("BASE_URL") or profile.get("base_url")
            or ((cfg.get("app_under_test") or {}).get("base_url"))
            or cfg.get("base_url") or "")


def worker_number() -> int:
    """1-based number of this pytest-xdist worker; 0 when not parallel."""
    m = re.fullmatch(r"gw(\d+)", os.getenv("PYTEST_XDIST_WORKER") or "")
    return int(m.group(1)) + 1 if m else 0


def credential_variables(role: str, config=None) -> list:
    """[(user variable, [password variables])], most specific first, for a
    login role in this environment and worker:

        APP_USER_<ROLE>_<SUFFIX>_W<n>, APP_USER_<ROLE>_W<n>   (per_worker data)
        APP_USER_<ROLE>_<SUFFIX>                               (an environment's own)
        APP_USER_<ROLE>                                        (as before)

    each with APP_PASSWORD_<ROLE><same suffix>, APP_PASSWORD<same suffix>,
    APP_PASSWORD_<ROLE>, APP_PASSWORD. With per_worker data and a worker, a
    worker never falls back to the shared account."""
    key = role.strip().upper().replace("-", "_").replace(" ", "_")
    cfg = _config(config)
    _, profile = environment(cfg)
    env_sfx = (f"_{str(profile.get('credentials_suffix')).strip().upper()}"
               if profile.get("credentials_suffix") else "")
    worker = worker_number() if settings(cfg)["test_data"] == "per_worker" else 0
    suffixes = []
    if worker:
        suffixes += ([f"{env_sfx}_W{worker}"] if env_sfx else []) + [f"_W{worker}"]
    else:
        suffixes += ([env_sfx] if env_sfx else []) + [""]
    out = []
    for sfx in suffixes:
        passwords = [f"APP_PASSWORD_{key}{sfx}", f"APP_PASSWORD{sfx}"] if sfx else []
        out.append((f"APP_USER_{key}{sfx}",
                    passwords + [f"APP_PASSWORD_{key}", "APP_PASSWORD"]))
    return out


def declared_roles(config=None):
    """`test_run.login_roles` from config.yaml: the login roles this project's
    pipeline is handed the secrets of. None when the project does not say."""
    roles = (_config(config).get("test_run") or {}).get("login_roles")
    if not isinstance(roles, list):
        return None
    return list(dict.fromkeys(str(r).strip() for r in roles if str(r or "").strip()))


def credential_names(config=None):
    """Every secret a login of a declared role may read, in any environment
    and by any worker (credential_variables): what a project's pipeline names
    when it names its secrets. None when the roles are not declared."""
    roles = declared_roles(config)
    if roles is None:
        return None
    cfg, run = _config(config), settings(config)
    envs = [""] + [f"_{str(p.get('credentials_suffix')).strip().upper()}"
                   for p in (cfg.get("environments") or {}).values()
                   if isinstance(p, dict) and p.get("credentials_suffix")]
    workers = [""] + ([f"_W{n}" for n in range(1, run["workers"] + 1)]
                      if run["test_data"] == "per_worker" else [])
    suffixes = list(dict.fromkeys(e + w for e in envs for w in workers))
    keys = [r.upper().replace("-", "_").replace(" ", "_") for r in roles]
    names = [f"APP_USER_{k}{s}" for k in keys for s in suffixes]
    names += [f"APP_PASSWORD_{k}{s}" for k in keys for s in suffixes]
    names += [f"APP_PASSWORD{s}" for s in suffixes] if keys else []
    return list(dict.fromkeys(names))


def credentials(role: str, config=None) -> tuple:
    """(user, password) for a login role, by credential_variables(); raises
    RuntimeError naming the variables it looked for."""
    tried = credential_variables(role, config)
    for user_var, password_vars in tried:
        user = os.getenv(user_var)
        if user:
            password = next((os.getenv(v) for v in password_vars if os.getenv(v)), None)
            if not password:
                raise RuntimeError(f"Missing password for role '{role}': set one of "
                                   f"{', '.join(password_vars)}.")
            return user, password
    declared = declared_roles(config)
    hint = ("" if declared is None or role.strip().lower() in {r.lower() for r in declared} else
            " The role is not in config.yaml test_run.login_roles, so the pipeline is not "
            "handed its secrets: add it there and run `sync` again.")
    raise RuntimeError(f"No credential for login role '{role}': looked for "
                       f"{', '.join(u for u, _ in tried)}.{hint}")


_WORKER_SUFFIX = re.compile(r"_W\d+$")


def login_roles(environ=None, config=None) -> list:
    """The login roles the APP_USER_* variables set name, lower-cased, each
    once: a worker's own account (`_W<n>`) and an environment profile's
    account (`_<credentials_suffix>` of any profile in `environments`) are the
    same role, not another one. With per_worker data a role has three or more
    variables (APP_USER_<ROLE>, _W1, _W2, ...); counting them as roles left a
    tool that needs "the one login" with none (10 Dec 2026: the nightly
    inventory crawl ran signed out and read the signed-in menu as drift)."""
    environ = os.environ if environ is None else environ
    suffixes = sorted({f"_{str(p.get('credentials_suffix')).strip().upper()}"
                       for p in (_config(config).get("environments") or {}).values()
                       if isinstance(p, dict) and p.get("credentials_suffix")},
                      key=len, reverse=True)
    roles = []
    for name, value in environ.items():
        if not name.startswith("APP_USER_") or not str(value or "").strip():
            continue
        role = _WORKER_SUFFIX.sub("", name[len("APP_USER_"):])
        for sfx in suffixes:
            if role.endswith(sfx) and len(role) > len(sfx):
                role = role[:-len(sfx)]
                break
        if role and role.lower() not in roles:
            roles.append(role.lower())
    return sorted(roles)


def any_credentials(role: str, config=None) -> tuple:
    """(user, password) of an account of `role` for a tool that needs one
    sign-in, not a test worker's: the role's account for this environment
    (credentials()), else its first worker account. Raises RuntimeError when
    the role has none."""
    try:
        return credentials(role, config)
    except RuntimeError:
        key = role.strip().upper().replace("-", "_").replace(" ", "_")
        for n in range(1, int(settings(config)["workers"] or 1) + 1):
            user = os.getenv(f"APP_USER_{key}_W{n}")
            if user:
                password = next((os.getenv(v) for v in (f"APP_PASSWORD_{key}_W{n}",
                                 f"APP_PASSWORD_W{n}", f"APP_PASSWORD_{key}", "APP_PASSWORD")
                                 if os.getenv(v)), None)
                if password:
                    return user, password
        raise


def main(argv=None) -> int:
    """Print the settings as KEY=VALUE lines (the pipeline makes them step
    outputs - GITHUB_OUTPUT on GitHub Actions): workers, browsers (space
    separated), takes_turns, test_data, qa_env."""
    s = settings()
    try:
        name, _ = environment()
    except ValueError as exc:
        ci_env.annotate("error", f"{exc}")
        return 2
    print(f"workers={s['workers']}")
    print(f"browsers={' '.join(s['browsers'])}")
    print(f"takes_turns={'true' if s['takes_turns'] else 'false'}")
    print(f"test_data={s['test_data']}")
    print(f"qa_env={name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
