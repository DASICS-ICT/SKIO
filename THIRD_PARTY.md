# Third-party sources and notices

SKIO-authored code and documentation use the root [BSD-3-Clause license](LICENSE).
Existing third-party files and portions retain their original licenses and
copyright notices. The root license does not replace those terms.

## DPDK

`software/dpdk/` is based on DPDK v25.07. It retains the upstream copyright
notices, SPDX identifiers and license texts in
[`software/dpdk/license/`](software/dpdk/license/). Consult its
[`license/README`](software/dpdk/license/README) for component-specific licensing;
the tree contains components under different licenses.

The pinned component commits are recorded in
[`configs/sources.json`](configs/sources.json).

## DBChecker and AXI support

The RTL comes from [DASICS-ICT/dbchecker](https://github.com/DASICS-ICT/dbchecker).
Its original README credits Gwins7 and references
[nhynes/chisel3-axi](https://github.com/nhynes/chisel3-axi). Existing source author
notices are retained, including the wrapper attribution.

The referenced chisel3-axi project uses the MIT license, copyright 2018 Nick
Hynes. Its original notice is included in
[`LICENSES/chisel3-axi-MIT.txt`](LICENSES/chisel3-axi-MIT.txt) for the AXI support
code under `hardware/mpsoc/dbchecker/playground/src/AXI/`. That notice remains applicable to portions
derived from the upstream implementation.

## Build dependencies

Mill, Scala, Chisel, firtool and Vivado are external build tools or dependencies.
Vivado AXI VIP is supplied by the Vivado installation. Their source or tool
distributions are not bundled in this repository.

The MPSoC, firmware, kernel, dperf, SPDK, fio and their dependencies are
separate Git repositories. See the notices in each checkout.
