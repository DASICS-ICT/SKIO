# offloading · ixgbe 单队列 DMA 授权

**硬件管理授权，软件管理 mbuf。** 端口正常运行时，硬件按槽建权和撤权。PMD 沿用网卡的描述符和门铃协议，向内存写原生 IOVA。仅在启停端口时通过 VFIO 配置检查器。

```text
取描述符    槽号 → 校验并发布整批授权 → 只给返回网卡的地址副本加 Index
数据 DMA    高 16 位 Index → 查一个槽 → 检查来源、状态、方向和范围 → 原生 IOVA 送往 SMMU
写回 DD     关闭对应槽 → 等该槽已批准的数据访问完成 → 转发 DD → 写响应成功后释放槽
```

[RTL](../hardware/mpsoc/dbchecker/playground/src/offloading/Offloading.scala) 沿用 DBChecker 的 AXI 接口和按 Index 查表的方式。原版缓存和 DDR 重填保持独立。RX 槽号加 1，TX 槽号加 513。两张 [片上表](../hardware/mpsoc/dbchecker/playground/src/offloading/GrantTable.scala) 各有 512 行，每行保存 64 位原生地址、16 位授权长度和 32 位轮次。授权状态失效后，旧内容不能用于准入。

**DD 只影响对应槽。** 运行中不需要软件逐包通知或停队。CPU 观察到 DD 后由原有收发逻辑处理 mbuf。端口整体关闭或启动失败时，[PMD](../software/dpdk/drivers/net/intel/ixgbe/ixgbe_offloading.h) 停用适配器，再让检查器排空已接收的事务、清理未收到 DD 的授权并返回 IDLE。检查器无法观察仍在上游桥中的请求。停机超时时示例保留映射，输出诊断并暂停清理。

## 本地复现

在 SKIO 根目录执行。首次需要 Mill、Verilator、ARM64 交叉工具链、Meson、Ninja、dtc 和用户态 qemu-aarch64。构建目录必须是新路径。

```sh
python3 scripts/sources.py
./build.sh offloading board hw --verify --out build/offloading-demo -j 8
python3 hardware/mpsoc/dbchecker/sim_env/offloading/run.py --platform --arm-board build/offloading-demo/board
python3 hardware/mpsoc/dbchecker/sim_env/offloading/run.py
python3 hardware/mpsoc/dbchecker/sim_env/run_buffered_check.py --output build/offloading-demo/skio --jobs 8
```

[版本清单](../configs/sources.json) 锁定配套的 MPSoC、DBChecker 和 DPDK。四个新参考指纹来自本机独立构建，包括 `board/bin/simpleperf-offloading.debug`、`hw/bin/zynqmp.dtb` 和 `src/hardware/mpsoc/dbchecker/build/` 下的两个 Verilog 文件。构建会将 FIRRTL 注释中的源码路径改成相对路径。构建清单在输出目录的 `manifest.json`。

[回放脚本](../hardware/mpsoc/dbchecker/sim_env/offloading/run.py) 有三种用法。

- 无参数运行带测试来源编号 0x2a 和 0x2b 的仿真。加 `--platform` 使用平台映射 0 和 1。
- `--platform --pmd software/dpdk/drivers/net/intel/ixgbe` 将 [PMD 控制接口](../software/dpdk/drivers/net/intel/ixgbe/ixgbe_offloading_ctrl.h) 接到模拟 AXI4-Lite 总线，测试配置、读回、停机和故障恢复。此方式无需准备 ARM 程序。
- `--platform --arm-board build/offloading-demo/board` 还会链接本次板端构建的 ixgbe 库。QEMU 在内存环上执行标量 TX 和 RX 补环，Verilator 读取驱动生成的 16 B 描述符。测试使用模拟 DD 和内存中的尾寄存器，未访问真实网卡。

两种来源映射均对照独立模型回放 12,288 笔事务，其中 6,144 笔预期拒绝。定向测试另覆盖 1024 条同时有效的授权、四档环深、单槽重复使用、同拍完成优先、跨拍与乱序到达的 AW/W、延迟响应、批量原子性、错误恢复和端口关闭。ARM 回放的三档长度为 64、512、1500 B，长度按 mbuf 数据计算，不含网卡追加的 FCS。

## 时序与板级边界

在上面的平台仿真生成 RTL 后，可单独对检查器做综合和布局布线。

```sh
cd hardware/mpsoc/dbchecker/out/offloading
vivado -mode batch -source ../../sim_env/offloading/ooc.tcl
```

本地用 Vivado 2020.2 对 `xczu19eg-ffvc1760-2-e` 运行，时钟周期 4 ns。检查 `route.rpt`、`timing.rpt` 和 `routed_utilization.rpt`。本次 22,047 条可布线网络全部完成，布线错误为零。最差建立余量 +0.371 ns，保持余量 +0.026 ns。使用 16,915 个 CLB LUT、12,917 个 CLB 寄存器和 7 个 BRAM Tile。独立实现未约束外部输入输出延迟，整机时序仍需由集成工程验证。

仿真在无背压、单拍条件下测得以下周期数，测量止于输出首次有效。

| 操作 | 测量区间 | 周期 |
|---|---|---:|
| 空表首次建权 | 下游描述符 R 握手到上游 R 有效 | 5 |
| 已有一条授权时新增另一槽 | 同上，包含重叠检查 | 520 |
| TX 读 | 网卡侧 AR 握手到下游 AR 有效 | 7 |
| RX 写 | 网卡侧 AW 和 W 均接收后到下游 AW、W 有效 | 9 |

新增授权的主要开销是逐行检查重叠，RX 和 TX 两张表每拍各读一行。普通数据 DMA 始终直接索引。上述延迟不代表网卡吞吐率。

[板端示例](../software/dpdk/examples/simpleperf/simpleperf.c) 选择 `--rx`、`--tx` 或 `--duplex`，`--ring-depth` 支持 64、128、256、512，默认 512。限 82599 单物理功能、队列 0、MTU 1500、RX 2048 B 单缓冲区、TX 单段且每槽 RS。使用 `81000000.dbchecker`，平台版按 AXI ID 位 4 区分 S00 和 S01，假定网卡独占 S00。

真实设备启用前，按 [平台接线](../hardware/mpsoc/fpga/shell/nf-pcie/fpga/scripts/mpsoc.tcl) 对照 ILA 的 SLOT_0 和 SLOT_2。确认高 16 位能往返、来源位稳定、原生地址不超过 48 位、环读写为完整槽、突发不超过 512 B，并核对数据先于 DD 可见及重启时旧请求不会进入新授权。按 RX、TX、双向依次低速回放。当前未发布整机 bitstream 或启动包，尚无 offloading 的 BOOT.bin 参考指纹，`image` 验收须等首次平台构建和板级验证。
