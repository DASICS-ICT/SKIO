#!/bin/sh
set -eu
repo_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
build_dir=${SKIO_DPDK_BUILD_DIR:-"$repo_dir/build/skio/dpdk"}
meson setup "$build_dir" "$repo_dir/software/dpdk" \
    -Dbuildtype=release -Ddefault_library=static \
    -Denable_dbchecker=true -Denable_cdma=true \
    -Denable_drivers=net/intel/ixgbe,net/intel/e1000 \
    -Denable_apps=test-pmd -Dexamples=cdma_demo,simpleperf \
    -Dtests=false "$@"
ninja -C "$build_dir" -j "${SKIO_BUILD_JOBS:-4}"
