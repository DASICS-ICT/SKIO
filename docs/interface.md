# DBChecker hardware/software interface

## Hardware ports

The top-level adapter is
[`dbchecker_wrapper.v`](../rtl/playground/src/dbchecker_wrapper.v).

| Port | Role |
| --- | --- |
| `s_axil_ctrl` | AXI4-Lite control, 32-bit address and data |
| `s_axi_io_rx` | Incoming DMA AXI requests, 64-bit address, 128-bit data and 5-bit ID |
| `m_axi_io_rx` | Forwarded DMA requests |
| `m_axi_dbte` | Metadata refill reads from memory |
| `clock`, `reset` | Component clock and reset |

The integration routes the protected DMA traffic through the checker and makes
the metadata table accessible to its refill port. The memory address observed
by the checker must use the same address space as the metadata bounds.

## Software and metadata

Initialize DPDK EAL before using `lib/dbchecker`. The library allocates a metadata
table with `rte_zmalloc`, obtains its IOVA with `rte_mem_virt2iova`, maps the control
registers through `lib/platform_vfio_helper`, and programs the hardware table base.

`dbchecker_init_with_params()` accepts the platform device name, sysfs bus path
and VFIO region index. The defaults are `81000000.dbchecker`,
`/sys/bus/platform/devices` and region 0. These are integration defaults, not an
automatic hardware discovery mechanism. The platform device must already be
available through VFIO with the required DMA mappings.

`dbchecker_alloc_mtdt()` records the buffer bounds, DMA direction, device ID and
`no_cache` policy, then returns an address containing the metadata index in bits
63:48 and the buffer address in bits 47:0. `dbchecker_free_mtdt()` revokes the entry
and returns the untagged address. Each metadata entry is 16 bytes; see
[`rte_dbchecker.h`](../software/dpdk/lib/dbchecker/rte_dbchecker.h) and
[`DBCheckerBundle.scala`](../rtl/playground/src/DBCheckerBundle.scala) for the
complete encoding.

The CDMA library and modified Intel drivers connect these operations to DMA
submission and completion. They are enabled using the Meson options in
[build.md](build.md). The default checker enable mask is `0x3`; the integration
must align device IDs and enable selection with its DMA masters.

## Register offsets

Offsets below are relative to the mapped control region and use 32-bit accesses.

| Offset | Register |
| --- | --- |
| `0x00` | Enable selection; a nonzero write also resets performance counters |
| `0x04` | Metadata command |
| `0x08`, `0x0C` | Metadata table base, low/high halves |
| `0x10`–`0x1C` | Error address, information and counters |
| `0x20` | Metadata cache hits |
| `0x24` | Metadata refill misses |
| `0x28` | Accumulated refill penalty cycles |
| `0x2C` | Refill mode: bit 0 selects 64-byte line refill |
| `0x40`, `0x44`, `0x48`, `0x4C` | Four independent 32-bit refill counters for 1, 2, 3, or at least 4 served requests |
| `0x50` | Different-line wait cycles |
| `0x54` | Reorder-buffer-full cycles |
| `0x58` | Refill bytes |

Change refill mode only while the checker is disabled and idle; the DPDK setter
checks the enable state and readback. The older packed 8-bit histogram layout
is incompatible with this snapshot's statistics interface. Keep RTL and DPDK
at the same SKIO revision when building an integration.
