# Building the components

Run the commands below from the SKIO repository root. Build products remain
local and are excluded from version control.

## RTL generation

The source configuration pins Mill 0.12.7, Scala 2.13.15 and Chisel 6.6.0.
Install Java, Mill, GNU Make and GNU sed. Initial generation also needs access
to the Scala dependencies and the Chisel firtool distribution.

```sh
./scripts/build-rtl.sh
```

The outputs are `rtl/build/DBChecker.v` and `rtl/build/dbchecker_wrapper.v`.
The wrapper exposes the ports described in [interface.md](interface.md).

## Standalone RTL simulation

The supplied testbench uses Vivado AXI VIP. The project creation script targets
Vivado 2020.2 and the VCU128 device/board definition; install the corresponding
device and board support. This is a standalone component testbench.

After RTL generation:

```sh
make -C rtl gen_sim_prj
```

Open `rtl/sim_env/dbchecker_test/dbchecker_test.xpr`, launch behavioral simulation
and run to completion. Check the final `Passed: ..., Failed: ...` summary; a
completed simulation with a nonzero failed count is a failed test. The testbench
covers permission checks, metadata operations, performance counters and refill
handling. Project creation alone does not run these tests.

## DPDK

Install a Linux C toolchain, Meson (at least 0.57.2), Ninja, pkg-config, Python 3
with pyelftools, and the development headers required by your target (including
libnuma where applicable). The source tree includes DPDK's detailed
[Linux build guide](../software/dpdk/doc/guides/linux_gsg/build_dpdk.rst).

```sh
./scripts/build-dpdk.sh
```

This selects static linking, enables DBChecker and CDMA, and builds ixgbe/e1000,
testpmd, `cdma_demo` and `dbte_latency`. Outputs are under `build/dpdk/`.
`SKIO_BUILD_JOBS` controls build parallelism (default 4).

The flags that enable the hardware support are:

```text
-Denable_dbchecker=true -Denable_cdma=true
```

For AArch64 cross-compilation, install the cross toolchain and target development
libraries, then provide a Meson cross file. The bundled generic Armv8 file expects
`aarch64-linux-gnu-*`, ccache and a target pkg-config wrapper:

```sh
SKIO_DPDK_BUILD_DIR="$PWD/build/dpdk-arm64" ./scripts/build-dpdk.sh \
  --cross-file "$PWD/software/dpdk/config/arm/arm64_armv8_linux_gcc"
```

Use a separate build directory for each target. Additional arguments to the
script are passed to `meson setup`; use `--reconfigure` when changing an existing
configuration. After editing sources, `ninja -C build/dpdk -j 4` rebuilds them.

## Hardware execution

Hardware examples require a matching register interface, DMA path, Linux
VFIO-platform support, device binding, and DPDK memory configuration. Device
names and memory mappings must match the integration; see
[interface.md](interface.md). `dbte_latency` includes optional ZynqMP performance
monitor access and a configurable clock frequency. Its default 250 MHz value
must match the actual checker clock; use `--no-ps-apm` on integrations without
those monitors.

This repository supplies the components and their tests; board deployment and
full-system paper experiments depend on the separately maintained SoC projects.
