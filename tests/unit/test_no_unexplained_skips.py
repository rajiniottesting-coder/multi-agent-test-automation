"""A unit test that skips in CI tests nothing: Agent 4's unit gate fails on
a skip unless it is a fresh project's ("no page objects committed yet") or a
browser test in a job that installed no browser on purpose
(tests/unit/conftest.py). And the gate installs what the tests need.
"""
from __future__ import annotations

from pathlib import Path

import yaml

from tests.unit.conftest import unexplained_skips

ROOT = Path(__file__).resolve().parents[2]


def test_a_missing_package_or_tool_is_refused():
    skips = [("t::pdf", "Skipped: could not import 'reportlab'"),
             ("t::lint", "Skipped: actionlint not installed")]
    assert unexplained_skips(skips, browser_installed=True) == skips


def test_a_fresh_projects_skip_is_accepted():
    skips = [("t::a", "Skipped: no page objects committed yet - Agent 2 has not run"),
             ("t::b", "Skipped: no app_context modules in this checkout"),
             ("t::c", "Skipped: this inventory declares no multi_match family")]
    assert unexplained_skips(skips, browser_installed=True) == []


def test_a_browser_skip_is_accepted_only_where_no_browser_was_installed():
    skips = [("t::b", "Skipped: no browser to launch here: Error")]
    assert unexplained_skips(skips, browser_installed=False) == []
    assert unexplained_skips(skips, browser_installed=True) == skips


def test_the_gate_installs_what_the_tests_need_and_refuses_skips():
    from core import job_runner as jr
    from scripts import qa_job
    from scripts.qa_job import JOBS
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "agent4_runner.yml")
                        .read_text(encoding="utf-8"))
    steps = {s.get("name"): s for s in wf["jobs"]["test"]["steps"]}
    assert 'pip install --require-hashes -r "$QA_FRAMEWORK_ROOT/requirements.lock"' in \
        steps["Install Python dependencies"]["run"]
    unit = next(s for s in JOBS["agent4-test"].steps if s.id == "unit")
    for outcome, seen in (("success", "true"), ("failure", "false"), ("skipped", "false")):
        env = unit.env(jr.Ctx("push", {"workspace": "/w"}, steps={"browser": {"outcome": outcome}},
                              files={}))
        assert env["UNIT_TESTS_NO_SKIPS"] == "1" and env["UNIT_TESTS_BROWSER"] == seen
    assert any(s.id == "browser" for s in JOBS["agent4-test"].steps)
    # In the framework's image (no dev-only tool there): this repository's
    # gate installs them first and puts them on the tests' PATH (Agent 4
    # 49316898276 skipped the workflow lint there).
    devtools = next(s for s in JOBS["agent4-test"].steps if s.id == "devtools")
    ids = [s.id for s in JOBS["agent4-test"].steps]
    assert ids.index("devtools") < ids.index("unit") and devtools.untrusted and not devtools.creds
    for image, self_ in (("true", "true"), ("", "true"), ("true", "false")):
        c = jr.Ctx("push", {"workspace": "/w"}, env={"QA_IN_IMAGE": image, "QA_FRAMEWORK_SELF": self_,
                                                    "QA_FRAMEWORK_ROOT": "/w"}, files={})
        assert devtools.when(c) is (image == "true" and self_ == "true")
    assert jr.argv_of(devtools, c)[1:] == ["/w/scripts/runtime_lock.py", "--install-dev",
                                           "requirements.txt", "requirements.lock", qa_job._DEVTOOLS]
    c = jr.Ctx("push", {"workspace": "/w"}, steps={"devtools": {"outcome": "success"}},
               env={"PATH": "/usr/bin"}, files={})
    assert unit.env(c)["PATH"] == f"{qa_job._DEVTOOLS}/bin:/usr/bin"
    assert "PATH" not in unit.env(jr.Ctx("push", {"workspace": "/w"}, files={}))
    needs = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert all(p in needs for p in ("actionlint-py", "shellcheck-py", "reportlab", "matplotlib"))
    assert not list(ROOT.glob("requirements*.txt"))[1:], "one requirements file"


def test_every_job_installs_the_locked_dependencies():
    """P0-7: a job installs exactly what requirements.lock pins, every package
    checked against its hash - no range resolved afresh on each run, and no
    package swapped on the index unnoticed. requirements.txt stays the one
    file people edit (`pip-compile --generate-hashes`, see SECURITY.md)."""
    import re
    lock = (ROOT / "requirements.lock").read_text(encoding="utf-8")
    pinned = {m.group(1).lower().replace("_", "-")
              for m in re.finditer(r"^([A-Za-z0-9_.\-]+)==\S+ \\$", lock, re.M)}
    wanted = {re.split(r"[<>=!~\[ ]", line.strip(), maxsplit=1)[0].lower().replace("_", "-")
              for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
              if line.strip() and not line.lstrip().startswith("#")}
    assert wanted <= pinned, f"not in requirements.lock: {sorted(wanted - pinned)}"
    exact = dict(re.findall(r"^([A-Za-z0-9_.\-]+)==(\S+)\s*$",
                            (ROOT / "requirements.txt").read_text(encoding="utf-8"), re.M))
    for name, version in exact.items():
        assert re.search(rf"^{re.escape(name)}=={re.escape(version)} \\$", lock, re.M | re.I), \
            f"{name}=={version} in requirements.txt, another version in requirements.lock: " \
            "compile the lock again (SECURITY.md)"
    blocks = re.split(r"\n(?=[A-Za-z0-9])", lock.split("\n\n", 1)[-1])
    unhashed = [b.split("==")[0] for b in blocks if "==" in b and "--hash=sha256:" not in b]
    assert not unhashed, f"pinned without a hash: {unhashed}"
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        text = wf.read_text(encoding="utf-8")
        for line in re.findall(r"^.*pip install -r \S*requirements\.txt\s*$", text, re.M):
            # only as the fallback for a checkout older than the lock
            assert "requirements.lock" in text.split(line)[0].splitlines()[-2], (wf.name, line)
    for wf in sorted((ROOT / ".github").rglob("*.yml")):
        for use in re.findall(r"uses:\s*([\w./-]+@\S+)", wf.read_text(encoding="utf-8")):
            if not use.startswith("./"):
                assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", use), \
                    f"{wf.name}: {use} - pin an action to a commit, its tag in a comment"


def test_every_locked_package_has_its_notice():
    """P0-3 (docs/LEGAL.md): THIRD_PARTY_NOTICES.md lists every package the
    lock installs, at its version - regenerate it with the lock."""
    from scripts import third_party_notices
    assert third_party_notices.missing() == [], \
        "run: python -m scripts.third_party_notices (in an environment from the lock)"
