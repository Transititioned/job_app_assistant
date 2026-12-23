#!/usr/bin/env sh
# First run sets up; later runs just start. Extra words are passed on, for example: ./run.sh demo
set -e
cd "$(dirname "$0")"
PY=$(command -v python3.13 || command -v python3.12 || command -v python3.11 || command -v python3)
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "JobFriend needs Python 3.11 or newer: https://www.python.org/downloads/"; exit 1; }
if [ ! -f .venv/ready ] || [ pyproject.toml -nt .venv/ready ]; then
  echo "Setting up. This takes a few minutes the first time."
  "$PY" -m venv .venv
  .venv/bin/python -m pip install --quiet -e .
  touch .venv/ready
fi
exec .venv/bin/python -m jobfriend "$@"
