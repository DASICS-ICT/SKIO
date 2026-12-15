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

[版本清单](../configs/sources.json) 锁定配套的 MPSoC、DBChecker 和 DPDK。[参考指纹](../configs/reference.sha256) 包括板端程序、设备树、两个 Verilog 文件和首次试验的 BOOT.bin。构建会将 FIRRTL 注释中的源码路径改成相对路径。构建清单在输出目录的 `manifest.json`。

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

## 板级测试结果

**2026-12-15 的 ZU19EG 试验镜像未通过完整联调。** 整机 383,017 条网络全部布通，250 MHz 下最差建立余量 −0.459 ns，总负余量 −242.808 ns。复用同一份 system.bit 和四份固件执行 `image --verify`，生成的 BOOT.bin 和设备树与试验镜像逐字节一致。指纹用于复现这次试验。

两端使用直连 82599，板端运行 offloading PMD，对端运行原生 PMD。独立的逐包测试程序在每个方向按每秒最多 5,000 包发送，检查长度、顺序、内容、两端统计、检查器状态和端口清理。包长不含 FCS。512 槽环每个方向以 51,200 包为目标，相当于 100 圈。

| 包长 | RX | TX | 双向 |
| --- | --- | --- | --- |
| 64 B | 通过 | 通过 | 通过 |
| 512 B | 通过 | 通过 | 通过 |
| 1500 B | 通过 | 失败 | 未运行 |

7 组通过的测试均无误拒、错包或丢包。1500 B TX 中软件提交 511 个描述符，网卡实际发送 0 包，对端接收 0 包。停队时检查器记录 3 次普通拒绝、故障码 0。随后板端失联。剩余测试停止，64、128 和 256 槽未测。

另用项目的 `simpleperf` 验证了 64 B RX。流量机通过 `BC_START_FILE` 等待板端进入接收循环后再发包，两端统计均为 1,024 包。独立启动时发送端可能先于板端计数清零发出第一批包。端口关闭时 ixgbe 将中断回调注销成功的数量转换成 0，保留负错误码，板端仍要求停队和关闭均成功。

### 1500 B TX 单包复测

重启后使用相同镜像和驱动，只提交一个 1500 B 包。按[平台接线](../hardware/mpsoc/fpga/shell/nf-pcie/fpga/scripts/mpsoc.tcl) 对照 ILA 的 SLOT_0（网卡侧）和 SLOT_2（内存侧）。描述符原生地址为 `0x107339a80`，长度为 1500 B。检查器给网卡返回的副本带 Index 513。四笔数据读均携带该 Index，AXI ID 为 0，每拍 16 B。

| 起始偏移 | 拍数 | 读取字节数 | 内存侧观察 | 网卡侧响应 |
| ---: | ---: | ---: | --- | --- |
| 0 | 32 | 512 | 原生地址 | OKAY |
| 512 | 32 | 512 | 原生地址加 512 | OKAY |
| 1024 | 24 | 384 | 原生地址加 1024 | OKAY |
| 1408 | 6 | 96 | 未发出请求 | 6 拍全零 SLVERR |

末笔从下一页开始，授权范围内仅剩 92 B。检查器看到的读范围多出 4 B，因此拒绝整笔。使用波形中的描述符和突发序列做 RTL 回放，拒绝计数为 1。将末笔改为 80 B 加 12 B 两笔精确读，其余输入不变，拒绝计数为 0。后续需保留有效读范围或调整检查位置，不能直接放宽授权。

单包试验中网卡实际发送 0 包。板端停队和关闭均返回 0，检查器清空，两端进程退出后管理网再次失联。波形可以解释数据读被拒，尚无法确认板卡失联的原因。
