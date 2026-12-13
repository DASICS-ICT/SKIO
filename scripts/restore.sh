#!/usr/bin/env bash
set -euo pipefail
if [[ $# -ne 1 || -e $1 || -L $1 ]]; then
    echo "usage: bash restore.sh NEW_DIRECTORY" >&2
    exit 2
fi
root=$(cd "$(dirname "$0")" && pwd)
export GIT_ALLOW_PROTOCOL=file
git -c "url.$root/github.com/.insteadOf=https://github.com/" clone \
    --branch develop --recurse-submodules --jobs 6 \
    https://github.com/DASICS-ICT/SKIO "$1"
python3 "$1/scripts/sources.py"
