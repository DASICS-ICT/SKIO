#!/bin/sh
set -eu
case "${1:-}" in
  all) script=suite.py; shift ;;
  kernel) script=kernel.py; shift ;;
  storage) script=storage_build.py; shift ;;
  *) script=build.py ;;
esac
exec python3 "$(dirname "$0")/scripts/$script" "$@"
