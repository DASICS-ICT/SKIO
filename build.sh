#!/bin/sh
set -eu
if [ "${1:-}" = kernel ]; then shift; exec python3 "$(dirname "$0")/scripts/kernel.py" "$@"; fi
exec python3 "$(dirname "$0")/scripts/build.py" "$@"
