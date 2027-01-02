"""Copy the framework's runtime files into a client project, or check them (P0-1).

A client project (templates/client/) holds only the application's files -
config, inventory, notes, features, page objects, step definitions - and runs
the agents from a framework release. A few framework files must sit inside the
project's own tree, because Python and pytest find them there:

    pages/base_page.py            every page object's base class
    pages/__init__.py
    tests/__init__.py
    tests/conftest.py             the browser, config and base-URL fixtures
    tests/step_defs/__init__.py
    tests/step_defs/conftest.py   login roles and the page-object fixtures

A client project in a repository of its own also runs the framework's
pipeline - Agents 0 to 5, the hand-off, the sweeper, the health checks, the
reports - as the SAME workflow files the framework runs, not a reduced copy: the
agent workflows and the composite actions they use.
Which files: the `pipelines.client_files` setting (core/ops_settings.py).
Their jobs find the framework's code through .github/actions/qa-framework
(this repository, or the release `.framework-version` names - or its
`framework_ref`, a commit or tag to try before a release - checked out into
.qa-framework/). They are copied when the project is a repository's root
(a `.git` there) or `--pipeline` is given; a project folder inside the
framework's repository (examples/<app>) runs the framework's own workflows
and gets none. The release-only workflows (release, container image,
security scans, prompt regression) stay the framework's.

One thing differs in a project's copy of a workflow: where the framework's own
hands a settings action every secret of the repository, the project's names
the secrets its adapters declare and its login roles use (`secret_names`, from
its config.yaml; written by the repository-host adapter's `name_the_secrets`).
Changing the tracker, the model provider or `test_run.login_roles` therefore
needs a sync, and `--check` says so.

This copies them from the framework (FRAMEWORK_ROOT) into the project
(--root, else QA_PROJECT_ROOT) and records the framework version and each
file's hash in `.framework-version`. `--check` fails when a copy differs from
the framework's - an edited copy, or a framework upgrade not synced yet - so a
client never runs page objects against an older BasePage than its agents
expect. Run in this repository (the framework's own project) it changes
nothing: the files are the framework's.

    python -m scripts.client_sync --root /path/to/client           # copy
    python -m scripts.client_sync --root /path/to/client --check   # exit 1 on a difference
    python -m scripts.client_sync --root /path/to/new --new        # start a project: the template, then the copy

From the container image, with no framework repository at hand:
    docker run --rm -v "<folder>:/project" <image> sync --new
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

RUNTIME_FILES = (
    "pages/__init__.py",
    "pages/base_page.py",
    "tests/__init__.py",
    "tests/conftest.py",
    "tests/step_defs/__init__.py",
    "tests/step_defs/conftest.py",
)
def pipeline_files() -> tuple:
    """The pipeline a client repository runs: the framework's own files,
    copied (core.ops_settings `pipelines.client_files` - this repository's
    are GitHub Actions; another CI's pipeline lists its own)."""
    from core.ops_settings import section
    return tuple(section("pipelines").get("client_files") or ())


RECORD = ".framework-version"
_ANSWER_WITHIN_S = 120        # another project's adapters, asked in a process of their own


def _recorded(project: Path) -> dict:
    try:
        data = json.loads((project / RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def with_pipeline(project: Path, wanted: bool | None = None) -> bool:
    """Does `project` carry the pipeline files? `wanted` when given; else
    what its record says; else whether it is a repository's root."""
    if wanted is not None:
        return wanted
    record = _recorded(project)
    if "pipeline" in record:
        return bool(record["pipeline"])
    return (project / ".git").exists()


def synced_files(project: Path, wanted: bool | None = None) -> tuple:
    return RUNTIME_FILES + (pipeline_files() if with_pipeline(project, wanted) else ())


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def _names_here() -> dict:
    """{"repo_host": type, "tracker": [...], "model_provider": [...],
    "application": [...]} of THIS process's project (QA_PROJECT_ROOT); a group
    nothing declares is None: its secrets stay as the framework hands them.
    Raises ValueError when they cannot be told (the config cannot be read, an
    adapter module does not load, a role makes no variable name): workflows
    written from a guess would leave a job without its settings."""
    try:
        from core import yaml_io
    except ImportError:
        raise ValueError("no YAML parser: install the framework's locked dependencies "
                         "(requirements.lock) before the sync") from None
    from config.paths import CONFIG_YAML
    from core.test_run import credential_names
    from integrations import model_provider, project_adapters, repo_host, tracker
    if Path(CONFIG_YAML).is_file():
        try:
            yaml_io.load_file(CONFIG_YAML)
        except Exception as exc:                                   # noqa: BLE001
            raise ValueError(f"config/config.yaml cannot be read: {str(exc).splitlines()[0]}") from None
    problems = [p for p in map(project_adapters.ensure, project_adapters.SECTIONS) if p]
    bad = [n for n in credential_names() or [] if not n.isidentifier() or not n.isascii()]
    if bad:
        problems.append(f"test_run.login_roles or an environment's credentials_suffix makes no "
                        f"variable name: {bad[0]}")
    if problems:
        raise ValueError("; ".join(problems))
    def declared(adapter):
        return list(dict.fromkeys(adapter.required_env() + adapter.optional_env())) or None
    return {"repo_host": repo_host.configured_type(), "tracker": declared(tracker),
            "model_provider": declared(model_provider), "application": credential_names()}


def secret_names(project: Path) -> dict:
    """_names_here() for `project`. Another project than this process's is
    asked in a process of its own: its config and its adapter modules are
    found from QA_PROJECT_ROOT, once per process."""
    from config.paths import FRAMEWORK_ROOT, PROJECT_ROOT
    if project.resolve() == Path(PROJECT_ROOT).resolve():
        return _names_here()
    env = {**os.environ, "QA_PROJECT_ROOT": str(project.resolve()),
           "PYTHONPATH": os.pathsep.join(
               p for p in (str(FRAMEWORK_ROOT), os.environ.get("PYTHONPATH", "")) if p)}
    try:
        done = subprocess.run([sys.executable, "-m", "scripts.client_sync", "--secret-names"],
                              cwd=FRAMEWORK_ROOT, env=env, capture_output=True, text=True,
                              timeout=_ANSWER_WITHIN_S)
    except subprocess.TimeoutExpired:
        raise ValueError("the project's adapters did not load within "
                         f"{_ANSWER_WITHIN_S} s") from None
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        why = (done.stderr or done.stdout).strip().splitlines() or ["no answer"]
        raise ValueError(why[-1][:400]) from None


def _roles_declared(project: Path) -> bool:
    """Does the project's config.yaml say which login roles its features use?"""
    from core import yaml_io
    from core.test_run import declared_roles
    try:
        config = yaml_io.load_file(project / "config" / "config.yaml")
    except Exception:                                              # noqa: BLE001
        return False
    return isinstance(config, dict) and declared_roles(config) is not None


def _contents(framework: Path, files: tuple, names: dict) -> dict:
    """{file: the bytes a project's copy holds}: the framework's, with the
    secrets named in a pipeline file when the host's adapter can."""
    from integrations.repo_host import light
    render = getattr(light(names.get("repo_host")), "name_the_secrets", None) if names else None
    out = {}
    for rel in files:
        data = (framework / rel).read_bytes() if (framework / rel).is_file() else b""
        if callable(render) and rel not in RUNTIME_FILES:
            data = render(data.decode("utf-8"), names).encode("utf-8")
        out[rel] = data
    return out


def project_contents(project: Path, framework: Path, pipeline: bool | None = None) -> dict:
    """{synced file: the bytes `project`'s copy should hold}."""
    carries = with_pipeline(project, pipeline)
    return _contents(framework, synced_files(project, pipeline),
                     secret_names(project) if carries else {})


def missing_in_framework(project: Path, framework: Path, pipeline: bool | None = None) -> list[str]:
    """Files to sync that the framework itself does not have - a release
    archive or image built without them. Never skipped quietly: a project
    synced from it would lack them (its pipeline, say) and nothing would say so."""
    return [rel for rel in synced_files(project, pipeline) if not (framework / rel).is_file()]


def _differing(project: Path, contents: dict) -> list[str]:
    return [rel for rel, data in contents.items()
            if not (project / rel).is_file() or (project / rel).read_bytes() != data]


def differences(project: Path, framework: Path, pipeline: bool | None = None) -> list[str]:
    """The synced files whose copy in `project` is not what a sync writes."""
    if project.resolve() == framework.resolve():
        return []
    return _differing(project, project_contents(project, framework, pipeline))


def sync(project: Path, framework: Path, version: str,
         pipeline: bool | None = None) -> list[str]:
    """Copy every runtime file that differs; write the record. Returns the
    files copied."""
    if project.resolve() == framework.resolve():
        return []
    pipeline = with_pipeline(project, pipeline)
    missing = missing_in_framework(project, framework, pipeline)
    if missing:
        raise FileNotFoundError("the framework at " f"{framework} has no {', '.join(missing)}")
    contents = project_contents(project, framework, pipeline)
    copied = _differing(project, contents)
    for rel in copied:
        target = project / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(contents[rel])
    record = {"framework_version": version}
    ref = _recorded(project).get("framework_ref")
    if ref:                                 # a commit or tag tried before a release: kept
        record["framework_ref"] = ref
    if pipeline:
        record["pipeline"] = True
    record["files"] = {rel: _digest(project / rel) for rel in contents}
    (project / RECORD).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return copied


def start_project(project: Path, framework: Path) -> list[str]:
    """templates/client/ into `project`: every template file not there yet (a
    file the project has is never overwritten). Returns the files written."""
    template = framework / "templates" / "client"
    written = []
    for path in sorted(template.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(template)
        target = project / rel
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())
        written.append(rel.as_posix())
    return written


def main(argv=None) -> int:
    from config.paths import FRAMEWORK_ROOT, PROJECT_ROOT
    from core.version import __version__
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", type=Path, default=PROJECT_ROOT,
                    help="the client project's root (default: QA_PROJECT_ROOT)")
    ap.add_argument("--check", action="store_true",
                    help="exit 1 when a copy differs from the framework's")
    ap.add_argument("--pipeline", dest="pipeline", action="store_true", default=None,
                    help="also the pipeline (workflows and actions) - the default for a "
                         "repository's root")
    ap.add_argument("--no-pipeline", dest="pipeline", action="store_false",
                    help="the runtime files only")
    ap.add_argument("--new", action="store_true",
                    help="start a project: copy the client template first (files the folder "
                         "has are kept), then the runtime files and the pipeline")
    ap.add_argument("--secret-names", action="store_true",
                    help="print the names of the secrets the project's pipeline is handed "
                         "(QA_PROJECT_ROOT), no value, and stop")
    args = ap.parse_args(argv)
    if args.secret_names:
        try:
            print(json.dumps(_names_here()))
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        return 0
    if args.new:
        if args.root.resolve() == FRAMEWORK_ROOT.resolve():
            print("--new starts a project in a folder of its own, not in the framework", file=sys.stderr)
            return 1
        args.root.mkdir(parents=True, exist_ok=True)
        written = start_project(args.root, FRAMEWORK_ROOT)
        print(f"client template: {len(written)} file(s) written")
        if args.pipeline is None:
            args.pipeline = True
    missing = missing_in_framework(args.root, FRAMEWORK_ROOT, args.pipeline)
    if missing and args.root.resolve() != FRAMEWORK_ROOT.resolve():
        print(f"the framework at {FRAMEWORK_ROOT} has no {', '.join(missing)} - "
              "take its release archive, image or tag checkout whole", file=sys.stderr)
        return 1
    try:
        if not args.check:
            copied = sync(args.root, FRAMEWORK_ROOT, __version__, args.pipeline)
        else:
            stale = differences(args.root, FRAMEWORK_ROOT, args.pipeline)
    except ValueError as exc:
        print(f"the project's workflows cannot be written: {exc}", file=sys.stderr)
        return 1
    if args.check:
        for rel in stale:
            print(f"differs from framework {__version__}: {rel}")
        if stale:
            print("Run: python -m scripts.client_sync --root <project>  (an edit to a "
                  "framework file belongs in the framework, not in the copy; a workflow also "
                  "changes with the project's tracker, model provider or test_run.login_roles)")
            return 1
        print(f"framework {'runtime and pipeline' if with_pipeline(args.root, args.pipeline) else 'runtime'}"
              f" files match framework {__version__}")
        return 0
    print(f"framework {__version__}: {len(copied)} file(s) copied"
          + (": " + ", ".join(copied) if copied else ""))
    if with_pipeline(args.root, args.pipeline) and args.root.resolve() != FRAMEWORK_ROOT.resolve() \
            and not _roles_declared(args.root):
        print("note: config.yaml has no test_run.login_roles - the workflows that sign in are "
              "handed every secret of the repository, and the repository host may hold them until "
              "each is approved. List the login roles ([] for none) and sync again.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
