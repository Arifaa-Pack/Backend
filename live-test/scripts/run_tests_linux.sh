#!/bin/sh
# Runs the repo's full pytest suite on Linux (same OS/Chromium/WeasyPrint as production) with the locked dev deps.
# 16 Dec: .claude (Claude Code's settings and agent worktrees) and data/ (the local, uncommitted data folder) are
# not copied: neither holds tests, and the worktrees are whole repo copies.
set -eu
mkdir -p /work && cd /src && tar --exclude=./.venv --exclude=./resource-usage-bench --exclude=./live-test --exclude='*/__pycache__' --exclude=./.git --exclude=./frontend --exclude='*/node_modules' --exclude=./.claude --exclude=./data -cf - . | tar -C /work -xf -
cd /work
export UV_PROJECT_ENVIRONMENT=/venv UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0 UV_HTTP_TIMEOUT=120 UV_CONCURRENT_DOWNLOADS=3
# 16 Dec: through Docker Desktop many parallel downloads stalled for hours (one at a time is fast)
uv sync --frozen --all-packages --all-extras -q
export KX_APP_CHROMIUM_PATH=/usr/bin/chromium
/venv/bin/python -m pytest -p no:cacheprovider -q -ra --durations=10 --junitxml=/out/pytest_linux_junit.xml "$@"
