# Snapshot validation

The following checks were performed on 2026-09-07 using the SKIO source snapshot.

| Check | Result |
| --- | --- |
| RTL generation | Passed with Java 21, Mill 0.12.7 and Chisel 6.6.0 |
| Standalone AXI VIP simulation | Passed with Vivado/XSim 2020.2: `Passed: 45, Failed: 0` |
| DPDK native Linux x86-64 build | Passed with Meson 1.3.2, using the options in `scripts/build-dpdk.sh` |
| Selected DPDK outputs | DBChecker/CDMA libraries, ixgbe/e1000 drivers, testpmd, `cdma_demo`, `dbte_latency` |

The simulation exercises malformed refill responses in dedicated cases, which
produce AXI VIP protocol warnings before the final test summary. Those cases
completed successfully. The DPDK build reports an existing warning about an
unchecked `write()` return value in the latency example's signal handler.

This validation did not perform AArch64 cross-compilation, FPGA board deployment
or hardware execution of the DPDK examples. The software build result is a
compilation/link check, not a full-system performance result.
