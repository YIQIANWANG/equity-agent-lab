#!/bin/sh
# One-time setup for a trusted macOS checkout with Desktop already initialized.
set -eu
umask 077
cd "$(dirname "$0")/.."
if [ -L tmp ] || [ -L .venv ]; then
  echo '请使用项目内的普通 tmp、.venv 目录。' >&2
  exit 1
fi
mkdir -p tmp
export TMPDIR="$PWD/tmp"
export PYTHONDONTWRITEBYTECODE=1
python_bin=${PYTHON:-}
if [ -x .venv/bin/python ]; then
  python_bin=.venv/bin/python
elif [ -e .venv ]; then
  echo '现有 .venv 不完整，请先备份后重试。' >&2
  exit 1
elif [ -z "$python_bin" ]; then
  for candidate in python3.12 python3.13 python3.11 python3; do
    if command -v "$candidate" >/dev/null; then python_bin=$candidate; break; fi
  done
fi
if ! "$python_bin" -c 'import sys; sys.exit(sys.version_info < (3,11))'; then
  echo '需要 Python 3.11+，可用 PYTHON 指定解释器。已有旧版 .venv 请先移出仓库备份。' >&2
  exit 1
fi
if ! command -v npm >/dev/null || ! node -e 'const [a,b]=process.versions.node.split(".").map(Number); process.exit(a>22 || a===22 && b>=12 ? 0 : 1)'; then
  echo '需要 Node.js 22.12+ 和 npm。' >&2
  exit 1
fi
"$python_bin" -B scripts/setup_desktop.py --dry-run
if [ ! -x .venv/bin/python ]; then "$python_bin" -m venv .venv; fi
.venv/bin/python -m pip install 'pip>=23'
.venv/bin/python -m pip install -e '.[workbench,test]'
(cd frontend && npm ci --no-audit --no-fund && npm run build)
.venv/bin/python -B scripts/verify_desktop.py
.venv/bin/python -B scripts/setup_desktop.py
.venv/bin/python -B scripts/setup_desktop.py --check
echo '请在 Desktop 打开项目根目录，启动工作台请执行 .venv/bin/python -B -m equity_agent_lab.workbench'
