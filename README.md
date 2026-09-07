# SKIO

SKIO contains the DBChecker hardware implementation and its DPDK software
support. DBChecker checks DMA requests against memory-access metadata supplied
by software. The hardware and software in this repository are a matched source
snapshot.

## Contents

| Directory | Contents |
| --- | --- |
| [`rtl/`](rtl/) | Chisel implementation, Verilog wrapper and standalone AXI VIP testbench |
| [`software/dpdk/`](software/dpdk/) | DPDK 25.07-based source tree with DBChecker, VFIO-platform and CDMA support, and Intel ixgbe/igb integration |
| [`scripts/`](scripts/) | Component build commands |
| [`docs/`](docs/) | Build instructions, hardware/software interface and source provenance |

The ARM MPSoC and RISC-V NEXST SoC integration projects, board images and boot
software are outside this release. Running the DPDK hardware examples requires
a compatible DBChecker hardware integration. Component build instructions are
provided in [docs/build.md](docs/build.md).

## Get the sources

```sh
git clone https://github.com/DASICS-ICT/SKIO.git
cd SKIO
```

Both components are included directly; no submodule initialization is required.

```sh
./scripts/build-rtl.sh
./scripts/build-dpdk.sh
```

Install the tools listed in [the build guide](docs/build.md) before running these
commands. The DPDK command builds for the host by default; cross-compilation
options can be passed through to Meson. See [validation results](docs/validation.md)
for the component checks performed on this snapshot.

## Integration and versions

See [the interface guide](docs/interface.md) for the AXI ports, metadata encoding,
register map and software entry points. The snapshot includes the four 32-bit
refill histogram counters and the matching DPDK register definitions.

[SOURCE_VERSIONS.json](SOURCE_VERSIONS.json) records the component source commits
and files with additional worktree changes. [Provenance](docs/provenance.md)
describes how the release was assembled. Refer to a published SKIO commit or
release tag when identifying the code used in a paper.

## Licensing and attribution

SKIO-authored code and documentation use [BSD-3-Clause](LICENSE). Third-party
code retains its original terms; see [THIRD_PARTY.md](THIRD_PARTY.md) for component
notices and attribution.
