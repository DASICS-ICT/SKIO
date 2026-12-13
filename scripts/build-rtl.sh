#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
out="$PWD/build/rtl"
mkdir -p "$out"
cd hardware/mpsoc/dbchecker
mill -i playground.runMain Elaborate --target-dir "$out"
cp playground/src/dbchecker_wrapper.v "$out/"
