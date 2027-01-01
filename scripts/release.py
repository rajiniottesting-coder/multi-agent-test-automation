"""Cut a framework release: check the tag, write the notes, build the archive (P0-2).

A release is a git tag `v<version>` on main. The release workflow
(.github/workflows/release.yml) runs this script and publishes what it builds:

    python -m scripts.release --check v1.0.0      # exit 1 with the reasons
    python -m scripts.release --notes 1.0.0       # the CHANGELOG section, for the release body
    python -m scripts.release --archive 1.0.0 --out dist/
    python -m scripts.release --smoke dist/qa-agents-framework-1.0.0.tar.gz

The tag must be `v` + core/version.py's __version__, a semantic version, and
CHANGELOG.md must have a section for it - so a release can never carry a
version the code does not report, or ship without its upgrade notes. The
archive is `git archive` of the tagged commit: .gitattributes export-ignore
leaves out this repository's own application project, so it holds only the
framework (docs/UPGRADING.md says how a client takes it). --smoke uses the
archive as a client would: a project made from its templates/client/, with
the framework on PYTHONPATH and nothing from this repository.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from core import ci_env

ROOT = Path(__file__).resolve().parent.parent
CHANGELOG = ROOT / "CHANGELOG.md"
NAME = "qa-agents-framework"

# semver.org 2.0.0, without build metadata
SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
                    r"(?:-((?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
                    r"(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*))?$")
_HEADING = re.compile(r"^## \[([^\]]+)\]")


def is_prerelease(version: str) -> bool:
    return "-" in version


def notes(version: str, changelog: str) -> str | None:
    """The CHANGELOG.md section for `version` (heading `## [version] - date`),
    without its heading; None when there is none."""
    out, inside = [], False
    for line in changelog.splitlines():
        heading = _HEADING.match(line)
        if heading:
            if inside:
                break
            inside = heading.group(1) == version
            continue
        if inside:
            out.append(line)
    return "\n".join(out).strip() if inside else None


def tag_problems(tag: str, version: str, changelog: str) -> list[str]:
    """Why `tag` cannot be released from code reporting `version`."""
    problems = []
    if not tag.startswith("v"):
        problems.append(f"tag {tag!r} does not start with 'v'")
    named = tag[1:] if tag.startswith("v") else tag
    if not SEMVER.match(named):
        problems.append(f"{named!r} is not a semantic version (MAJOR.MINOR.PATCH[-pre])")
    if named != version:
        problems.append(f"tag {tag!r} does not match core/version.py ({version!r}): "
                        f"bump __version__ in the same pull request as the CHANGELOG")
    if not notes(named, changelog):
        problems.append(f"CHANGELOG.md has no section '## [{named}] - <date>' with content")
    return problems


def archive(version: str, out_dir: Path, ref: str = "HEAD") -> tuple[Path, str]:
    """`git archive` of `ref` as <NAME>-<version>.tar.gz in out_dir, and its
    sha256. Paths marked export-ignore in .gitattributes are left out."""
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{NAME}-{version}.tar.gz"
    subprocess.run(["git", "archive", "--format=tar.gz", f"--prefix={NAME}-{version}/",
                    "-o", str(target), ref], cwd=ROOT, check=True)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    (out_dir / f"{target.name}.sha256").write_text(f"{digest}  {target.name}\n",
                                                   encoding="utf-8")
    return target, digest


# What a release must hold, and what it must not: this repository's own
# application project stays out (.gitattributes export-ignore).
REQUIRED = ("core/version.py", "config/paths.py", "config/config.schema.yaml",
            "requirements.lock", "LICENSE", "THIRD_PARTY_NOTICES.md", "CHANGELOG.md",
            "docs/UPGRADING.md", "docs/GUIDE.md", "docs/REUSE_FOR_NEW_PROJECT.md",
            "docs/INVENTORY.md", "templates/client/config/config.yaml",
            "pages/__init__.py", "pages/base_page.py", "tests/__init__.py",
            "tests/conftest.py", "tests/step_defs/__init__.py", "tests/step_defs/conftest.py")
LEFT_OUT = ("config/config.yaml", "app_inventory", "features", "prompts/app_context",
            "reports", "examples", "tests/unit", "tests/integration", "tests/sandbox",
            "pytest.ini", ".secrets.baseline", ".env.example",
            # the framework's own release, image, security and prompt-replay
            # workflows and repository files - not the client pipeline
            ".github/CODEOWNERS", ".github/ISSUE_TEMPLATE", ".github/dependabot.yml",
            ".github/workflows/container.yml", ".github/workflows/prompt_regression.yml",
            ".github/workflows/release.yml", ".github/workflows/security.yml")
KEPT_IN = {"pages": {"__init__.py", "base_page.py"},
           "tests/step_defs": {"__init__.py", "conftest.py"}}


def contents_problems(framework: Path) -> list[str]:
    """An extracted release that misses a framework file or holds a project one."""
    problems = [f"missing {rel}" for rel in REQUIRED if not (framework / rel).is_file()]
    # the pipeline a client repository copies (scripts/client_sync.py)
    from core.ops_settings import section
    problems += [f"missing the client pipeline's {rel}"
                 for rel in section("pipelines").get("client_files") or ()
                 if not (framework / rel).is_file()]
    problems += [f"holds the repository's own project file {rel}"
                 for rel in LEFT_OUT if (framework / rel).exists()]
    for folder, kept in KEPT_IN.items():
        extra = sorted(p.name for p in (framework / folder).glob("*")
                       if p.name not in kept and p.name != "__pycache__")
        problems += [f"holds the repository's own project file {folder}/{name}"
                     for name in extra]
    return problems


# ── the shipped framework names no application ─────────────────────────────
# The container image is reused by other projects: nothing in it may name this
# repository's own applications - their names, hosts, tracker keys, login
# roles. The identifiers are read from those projects themselves (config.yaml,
# features, step definitions), so a new example project is covered with no
# edit. (The release archive still carries the manual, which describes them.)

_MARKER_KEY = re.compile(r"#\s*[A-Z]+:\s*([A-Z][A-Z0-9_]*)-\d+")
_ROLE = re.compile(r'\blog in as an? "([A-Za-z][\w -]*)" user', re.I)
# A login variable named anywhere in a project's own files, however its
# features word the sign-in; a worker's or an environment's suffix is the role's.
_ROLE_VAR = re.compile(r"\bAPP_USER_([A-Z][A-Z0-9_]*?)(?:_W\d+)?\b")


def own_project_roots(root: Path = ROOT) -> list[Path]:
    """This repository's own application projects: the root one and each
    folder under examples/ with a config/config.yaml."""
    roots = [root] if (root / "config" / "config.yaml").is_file() else []
    roots += sorted(p for p in (root / "examples").glob("*")
                    if (p / "config" / "config.yaml").is_file())
    return roots


def app_identifiers(root: Path = ROOT) -> dict:
    """{identifier: what it is} for this repository's own projects: each
    application's name and host, the tracker key prefixes its scenario
    markers use, and the login-role variables its features sign in with."""
    from urllib.parse import urlsplit
    from core import yaml_io
    found: dict = {}
    for project in own_project_roots(root):
        cfg = yaml_io.load_file(project / "config" / "config.yaml") or {}
        app = cfg.get("app_under_test") or {}
        where = project.relative_to(root).as_posix() if project != root else "the root project"
        if str(app.get("name") or "").strip():
            found[str(app["name"]).strip()] = f"application name ({where})"
        host = urlsplit(str(app.get("base_url") or "")).hostname or ""
        if host and host not in ("localhost", "127.0.0.1"):
            found[host.removeprefix("www.")] = f"application host ({where})"
        own = [project / "config" / "config.yaml", project / ".env.example",
               *sorted((project / "tests" / "step_defs").glob("*.py"))]
        for path in own:
            text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
            for role in _ROLE_VAR.findall(text):
                if role not in ("ROLE", "NAME") and not role.startswith("<"):
                    found.setdefault(f"APP_USER_{role}", f"login role ({where})")
        for feature in (project / "features").rglob("*.feature"):
            text = feature.read_text(encoding="utf-8", errors="replace")
            for key in _MARKER_KEY.findall(text):
                found.setdefault(f"{key}-", f"tracker key prefix ({where})")
            for role in _ROLE.findall(text):
                env = "APP_USER_" + re.sub(r"[\s-]+", "_", role.strip()).upper()
                found.setdefault(env, f"login role ({where})")
    return found


def neutrality_problems(framework: Path, identifiers: dict, files=None) -> list[str]:
    """Each shipped file (under `framework`, or the relative paths `files`)
    that names one of `identifiers` - with the line."""
    pats = {ident: re.compile(re.escape(ident), re.I) for ident in identifiers}
    paths = ([framework / f for f in files] if files is not None
             else [p for p in framework.rglob("*") if p.is_file()])
    problems = []
    for path in sorted(paths):
        if path.suffix in (".pyc", ".png", ".jpg", ".zip", ".gz") or "__pycache__" in path.parts:
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        rel = path.relative_to(framework).as_posix()
        for n, line in enumerate(lines, 1):
            for ident, pat in pats.items():
                if pat.search(line):
                    problems.append(f"{rel}:{n} names {ident!r} ({identifiers[ident]})")
    return problems


def _dockerignore_regex(pattern: str):
    """A .dockerignore pattern as a regex over a path relative to the
    context, as Docker reads it (Go filepath.Match plus `**`): `*` and `?`
    never cross a slash, `**` crosses any number of folders, and a pattern
    that names a folder also matches everything under it."""
    out, i = "", 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**", i):
            out += ".*"
            i += 2
            if i < len(pattern) and pattern[i] == "/":
                out, i = out[:-2] + "(?:.*/)?", i + 1
            continue
        out += "[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c)
        i += 1
    return re.compile(f"^{out}(?:/.*)?$")


def image_files(root: Path = ROOT) -> list[str]:
    """The tracked files the container image ships: .dockerignore applied the
    way Docker applies it (the last matching pattern wins, `!` keeps). The
    check on the built image (container.yml) stays the authoritative one."""
    rules = []
    for line in (root / ".dockerignore").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            keep = line.startswith("!")
            rules.append((keep, _dockerignore_regex(line.lstrip("!").strip("/"))))
    tracked = [f for f in subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True,
                                         text=True, check=True).stdout.split("\0") if f]

    def shipped(rel: str) -> bool:
        ship = True
        for keep, pattern in rules:
            if pattern.match(rel):
                ship = keep
        return ship
    return [f for f in tracked if shipped(f)]


def smoke(tarball: Path, work: Path | None = None) -> list[str]:
    """Use a release archive as a client would; the problems found.

    Extracts it, checks its contents, makes a project from its
    templates/client/ and, with only the archive on PYTHONPATH and
    QA_PROJECT_ROOT at the project: syncs the runtime files, checks them,
    checks the config against the schema, runs the onboarding check (the one
    FAIL allowed is the inventory a new project has not built yet) and
    collects the project's suite."""
    work = Path(tempfile.mkdtemp(prefix="qa-release-smoke-")) if work is None else work
    with tarfile.open(tarball) as t:
        t.extractall(work, filter="data")
    tops = [p for p in work.iterdir() if p.is_dir()]
    if len(tops) != 1:
        return [f"the archive holds {len(tops)} top-level folders, not one"]
    framework = tops[0]
    problems = contents_problems(framework)
    project = work / "client-project"
    shutil.copytree(framework / "templates" / "client", project)
    (project / ".git").mkdir()          # a repository's root: the pipeline is synced too
    env = {k: v for k, v in os.environ.items() if k not in ("QA_PROJECT_PATH", "PYTHONPATH")}
    env.update(PYTHONPATH=str(framework), QA_PROJECT_ROOT=str(project))

    def run(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, *args], cwd=project, env=env,
                              capture_output=True, text=True, timeout=300)

    steps = [
        ("sync the runtime files", ("-m", "scripts.client_sync", "--root", "."), {0}),
        ("check the runtime and pipeline files",
         ("-m", "scripts.client_sync", "--root", ".", "--check"), {0}),
        ("find the pipeline in the project",
         ("-c", "import sys; from pathlib import Path; from core.ops_settings import section; "
                "m = [f for f in section('pipelines')['client_files'] if not Path(f).is_file()]; "
                "print('missing:', m) if m else None; sys.exit(1 if m else 0)"), {0}),
        ("check the config against the schema",
         ("-c", "from core.config_schema import enforce; enforce()"), {0}),
        ("collect the project's suite",
         ("-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"), {0, 5}),
    ]
    for name, args, ok in steps:
        r = run(*args)
        if r.returncode not in ok:
            problems.append(f"{name}: exit {r.returncode}\n{(r.stdout + r.stderr)[-2000:]}")
    r = run("-m", "scripts.onboarding_check", "--root", ".")
    fails = [line.strip() for line in r.stdout.splitlines() if "[FAIL]" in line]
    if [f for f in fails if not f.startswith("[FAIL] inventory:")] or \
            "[OK  ] config: schema" not in r.stdout:
        problems.append(f"onboarding check on the template project:\n{r.stdout[-2000:]}{r.stderr[-1000:]}")
    return problems


def main(argv=None) -> int:
    from core.version import __version__
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", metavar="TAG", help="exit 1 if this tag cannot be released")
    ap.add_argument("--notes", metavar="VERSION", help="print the CHANGELOG section")
    ap.add_argument("--archive", metavar="VERSION", help="build the release archive")
    ap.add_argument("--smoke", metavar="TARBALL", type=Path,
                    help="use a release archive as a client project would")
    ap.add_argument("--out", type=Path, default=ROOT / "dist")
    ap.add_argument("--ref", default="HEAD")
    args = ap.parse_args(argv)
    changelog = CHANGELOG.read_text(encoding="utf-8") if CHANGELOG.is_file() else ""
    if args.check:
        problems = tag_problems(args.check, __version__, changelog)
        for p in problems:
            ci_env.annotate("error", f"{p}")
        if not problems:
            print(f"{args.check}: releasable "
                  f"({'pre-release' if is_prerelease(__version__) else 'release'})")
        return 1 if problems else 0
    if args.notes:
        text = notes(args.notes, changelog)
        if not text:
            print(f"no CHANGELOG section for {args.notes}", file=sys.stderr)
            return 1
        print(text)
        return 0
    if args.archive:
        target, digest = archive(args.archive, args.out, args.ref)
        print(f"{target}\nsha256 {digest}")
        return 0
    if args.smoke:
        problems = smoke(args.smoke)
        for p in problems:
            ci_env.annotate("error", f"{p}")
        if not problems:
            print(f"{args.smoke.name}: a client project made from its template runs on it")
        return 1 if problems else 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
