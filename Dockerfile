# The framework as a container image (P1-9): every agent and tool, the locked
# dependencies and the test browser, for any CI system - GitHub Actions,
# GitLab CI, Azure Pipelines, Jenkins - or a terminal.
#
#   docker run --rm -v "$PWD:/project" -e JIRA_URL=... -e OPENAI_API_KEY=... \
#       ghcr.io/<owner>/qa-agents-framework:<version> agent1 --scan
#
# The project (config, inventory, notes, features, page objects, step
# definitions) is mounted at /project and is the working directory; the
# framework is at /opt/qa-framework on PYTHONPATH (docs/UPGRADING.md), with
# the manual a project reads at /opt/qa-framework/docs/. The image holds none
# of this repository's own project (.dockerignore, the same list as the
# release archive's export-ignore).
#
# Built and checked by .github/workflows/container.yml; published to GHCR for
# each release tag. The image is linux/amd64 (CI runners; the GitHub CLI below
# is that build) - an arm64 host runs it with --platform linux/amd64. The base image is pinned by tag and kept current by
# Dependabot (docker ecosystem).
FROM python:3.13-slim-bookworm

ARG VERSION=dev
# The browsers a project's test_run.browsers may list: a project consuming the
# image runs its tests in each it names (a narrower image: --build-arg
# BROWSERS=chromium).
ARG BROWSERS="chromium firefox webkit"
# The synced GitHub Actions pipeline's own command-line tool, for a client's
# jobs run in this image (image mode): the GitHub CLI (pinned, checked against
# its SHA-256 - like the Python packages and the Allure CLI). The jobs' steps
# themselves are the framework's Python (scripts/qa_job.py).
ARG GH_VERSION=2.89.0
ARG GH_SHA256=b2cc730479ed4895eea4a42530157df75b7bc4bf310e54441c20c24a417c6929
LABEL org.opencontainers.image.title="qa-agents-framework" \
      org.opencontainers.image.description="Multi-agent test automation framework: agents, validators, the test browser" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    PYTHONPATH=/opt/qa-framework \
    QA_PROJECT_ROOT=/project \
    QA_FRAMEWORK_IMAGE=/opt/qa-framework \
    QA_ALLURE_HOME=/opt/allure

# git: the agents read a project's history; the browser and its OS packages:
# the project's tests and the inventory tools. The runtime lock is
# requirements.lock without its @dev-only section (the framework's own lint
# tools - ShellCheck's binary is GPL-3.0): scripts/runtime_lock.py, hashes kept.
COPY requirements.txt requirements.lock scripts/runtime_lock.py /tmp/deps/
RUN apt-get update \
 && mkdir -p /usr/share/man/man1 \
 && apt-get install -y --no-install-recommends git openjdk-17-jre-headless \
 && python -c "import hashlib, sys, urllib.request; url = 'https://github.com/cli/cli/releases/download/v${GH_VERSION}/gh_${GH_VERSION}_linux_amd64.deb'; data = urllib.request.urlopen(url).read(); digest = hashlib.sha256(data).hexdigest(); sys.exit(f'gh {url}: SHA-256 {digest}, not the pinned ${GH_SHA256}') if digest != '${GH_SHA256}' else open('/tmp/deps/gh.deb', 'wb').write(data)" \
 && dpkg -i /tmp/deps/gh.deb \
 && python /tmp/deps/runtime_lock.py /tmp/deps/requirements.txt /tmp/deps/requirements.lock > /tmp/deps/runtime.lock \
 && pip install --require-hashes -r /tmp/deps/runtime.lock \
 && playwright install --with-deps ${BROWSERS} \
 && rm -rf /var/lib/apt/lists/* /tmp/deps

COPY . /opt/qa-framework
# Agent 4's report step renders the Allure report: the pinned Allure command
# line (checked against its SHA-256, scripts/agent4_steps.py) is installed
# here with the Java runtime above, so a run needs neither a download nor Java
# of its own.
RUN python -c "import sys; sys.path.insert(0, '/opt/qa-framework'); from core.version import __version__; print('framework', __version__)" \
 && python -c "import sys; sys.path.insert(0, '/opt/qa-framework'); from scripts.agent4_steps import _allure_cli; print('allure', _allure_cli())" \
 && useradd --create-home --uid 1001 qa \
 && mkdir -p /project && chown qa /project
USER qa
WORKDIR /project

ENTRYPOINT ["python", "-m", "scripts.qa"]
CMD ["--help"]
