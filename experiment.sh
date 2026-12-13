#!/bin/sh
set -eu
base=$(dirname "$0")
case "${1:-}" in
  overhead|udp) file="experiments/$1/main.py" ;;
  history) file=experiments/history.py ;;
  switch) file=experiments/platform/switch.py ;;
  storage) file=scripts/storage.py ;;
  *) printf '%s\n' 'Usage: ./experiment.sh {overhead|udp|storage|switch|history} --help' >&2; exit 2 ;;
esac
shift
exec python3 -u "$base/$file" "$@"
