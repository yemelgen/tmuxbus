#!/usr/bin/env bash
set -euo pipefail

tmuxbus_source=${BASH_SOURCE[0]}
while [ -h "$tmuxbus_source" ]; do
  tmuxbus_directory=$(cd -P -- "$(dirname -- "$tmuxbus_source")" && pwd)
  tmuxbus_source=$(readlink "$tmuxbus_source")
  [[ "$tmuxbus_source" = /* ]] || tmuxbus_source="$tmuxbus_directory/$tmuxbus_source"
done
tmuxbus_root=$(cd -P -- "$(dirname -- "$tmuxbus_source")" && pwd)

exec "$tmuxbus_root/manage.sh" serve "$@"
