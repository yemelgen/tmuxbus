#!/usr/bin/env bash
set -euo pipefail

tmuxbus_source=${BASH_SOURCE[0]}
while [ -h "$tmuxbus_source" ]; do
  tmuxbus_directory=$(cd -P -- "$(dirname -- "$tmuxbus_source")" && pwd)
  tmuxbus_source=$(readlink "$tmuxbus_source")
  [[ "$tmuxbus_source" = /* ]] || tmuxbus_source="$tmuxbus_directory/$tmuxbus_source"
done
tmuxbus_root=$(cd -P -- "$(dirname -- "$tmuxbus_source")" && pwd)

if [ -n "${TMUXBUS_PYTHON:-}" ]; then
  tmuxbus_python=$TMUXBUS_PYTHON
elif [ -x "$tmuxbus_root/.venv/bin/python" ]; then
  tmuxbus_python=$tmuxbus_root/.venv/bin/python
else
  tmuxbus_python=$(command -v python3)
fi

exec "$tmuxbus_python" "$tmuxbus_root/fastmcp-app/cli.py" "$@"
