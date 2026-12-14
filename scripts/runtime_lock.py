#!/usr/bin/env python3
"""The runtime lock: requirements.lock without the development-only tools.

    python scripts/runtime_lock.py requirements.txt requirements.lock > runtime.lock
    python scripts/runtime_lock.py --install-dev requirements.txt requirements.lock <dir>

requirements.txt marks a section `@dev-only`: tools the framework's own unit
tests use (the workflow lint, actionlint and ShellCheck) and nothing a project,
an agent or a report runs. The container image installs this runtime lock, so
it ships none of them - ShellCheck's binary is GPL-3.0 (docs/LEGAL.md).

Every other entry of the lock is kept as it is, hashes included, so
`pip install --require-hashes` checks it the same way. A dev-only package that
another kept package needs (`# via <it>` in the lock) is refused, never left
out silently. Standard library only: it runs before anything is installed.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

MARKER = "@dev-only"
_REQ = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
_ENTRY = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==")


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def dev_only(requirements: str) -> set[str]:
    """The packages listed after the `@dev-only` marker of requirements.txt."""
    out: set[str] = set()
    seen = False
    for line in requirements.splitlines():
        if MARKER in line:
            seen = True
            continue
        if seen and line.strip() and not line.lstrip().startswith("#"):
            m = _REQ.match(line)
            if m:
                out.add(_norm(m.group(1)))
    return out


def entries(lock: str) -> list[tuple[str | None, list[str]]]:
    """[(package or None, lines)] - each pinned entry with its hash and
    `# via` lines; header lines come as (None, lines)."""
    out: list[tuple[str | None, list[str]]] = []
    for line in lock.splitlines():
        m = _ENTRY.match(line)
        if m:
            out.append((_norm(m.group(1)), [line]))
        elif out and out[-1][0] is not None and (line.startswith(" ") or not line.strip()):
            out[-1][1].append(line)
        else:
            out.append((None, [line]))
    return out


def runtime_lock(requirements: str, lock: str) -> str:
    drop = dev_only(requirements)
    if not drop:
        raise SystemExit(f"requirements.txt has no {MARKER} section")
    parts = entries(lock)
    found = {name for name, _ in parts if name in drop}
    if found != drop:
        raise SystemExit(f"{MARKER} packages not in the lock: {sorted(drop - found)}")
    for name, lines in parts:
        if name is None or name in drop:
            continue
        needs = {_norm(v) for line in lines
                 for v in re.findall(r"#\s+(?:via\s+)?([A-Za-z0-9][A-Za-z0-9._-]*)\s*$", line)}
        if needs & drop:
            raise SystemExit(f"{name} needs the dev-only {sorted(needs & drop)}: keep it in the image")
    kept = [line for name, lines in parts if name not in drop for line in lines]
    return "\n".join(kept) + "\n"


def dev_lock(requirements: str, lock: str) -> str:
    """The other half: only the `@dev-only` entries, hashes kept."""
    keep = dev_only(requirements)
    kept = [line for name, lines in entries(lock) if name in keep for line in lines]
    found = {name for name, _ in entries(lock) if name in keep}
    if not keep or found != keep:
        raise SystemExit(f"{MARKER} packages not in the lock: {sorted(keep - found)}")
    return "\n".join(kept) + "\n"


def install_dev(requirements: Path, lock: Path, target: Path) -> int:
    """The framework's own unit tests run in its image (QA_IMAGE), which has
    no dev-only tool: install them - hashes checked, nothing else - into
    `target` (its bin/ goes on the tests' PATH). The image's user cannot
    write the image's own site-packages."""
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        dev = Path(tmp) / "dev.lock"
        dev.write_text(dev_lock(requirements.read_text(encoding="utf-8"),
                                lock.read_text(encoding="utf-8")), encoding="utf-8")
        return subprocess.call([sys.executable, "-m", "pip", "install", "--require-hashes",
                                "--no-deps", "--quiet", "--target", str(target), "-r", str(dev)])


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 4 and args[0] == "--install-dev":
        return install_dev(Path(args[1]), Path(args[2]), Path(args[3]))
    if len(args) != 2:
        print(__doc__.strip().splitlines()[2].strip(), file=sys.stderr)
        return 2
    sys.stdout.write(runtime_lock(Path(args[0]).read_text(encoding="utf-8"),
                                  Path(args[1]).read_text(encoding="utf-8")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
