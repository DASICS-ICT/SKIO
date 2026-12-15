# offloading · ixgbe 单队列 DMA 授权

**硬件管理授权，软件管理 mbuf。** 端口正常运行时，硬件按槽建权和撤权。PMD 沿用网卡的描述符和门铃协议，向内存写原生 IOVA。仅在启停端口时通过 VFIO 配置检查器。

```text
取描述符    槽号 → 校验并发布整批授权 → 只给返回网卡的地址副本加 Index
数据 DMA    高 16 位 Index → 查一个槽 → 检查来源、状态、方向和范围 → 原生 IOVA 送往 SMMU
写回 DD     关闭对应槽 → 等该槽已批准的数据访问完成 → 转发 DD → 写响应成功后释放槽
```

[RTL](../hardware/mpsoc/dbchecker/playground/src/offloading/Offloading.scala) 沿用 DBChecker 的 AXI 接口和按 Index 查表的方式。原版缓存和 DDR 重填保持独立。RX 槽号加 1，TX 槽号加 513。两张 [片上表](../hardware/mpsoc/dbchecker/playground/src/offloading/GrantTable.scala) 各有 512 行，每行保存 64 位原生地址、16 位授权长度和 32 位轮次。授权状态失效后，旧内容不能用于准入。针对 PCIe 根端口桥（`M_AXI_B`）无读字节选通、按整拍扩读的行为，表内授权仍保持精确字节区间，`ReadPath` 仅放行每一拍均含有效授权字节的读突发，并在返回上游前将授权区间外的字节硬清零。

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

[版本清单](../configs/sources.json) 锁定配套的 MPSoC、DBChecker 和 DPDK。[参考指纹](../configs/reference.sha256) 包括板端程序、设备树、两个 Verilog 文件和板级验证通过的 BOOT.bin。构建会将 FIRRTL 注释中的源码路径改成相对路径。构建清单在输出目录的 `manifest.json`。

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

本地用 Vivado 2020.2 对 `xczu19eg-ffvc1760-2-e` 运行，时钟周期 4 ns。检查 `route.rpt`、`timing.rpt` 和 `routed_utilization.rpt`。本次 23,225 条可布线网络全部完成，布线错误为零。最差建立余量 +0.130 ns，保持余量 +0.018 ns。使用 17,423 个 CLB LUT、13,210 个 CLB 寄存器和 7 个 BRAM Tile。独立实现未约束外部输入输出延迟，整机时序仍需由集成工程验证。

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

**2026-12-15 拍扩读超界清零镜像通过 ZU19EG 全矩阵联调。** 初版试验中，1500 B TX 末笔跨页读在 `SLOT_0` 请求 6 拍共 96 B，超出剩余 92 B 授权 4 B 被拒（`SLVERR`）。改由 `ReadPath` 对含有效授权字节的扩读拍做超界字节硬清零后，重新生成整机 bitstream：382,513 条可布线网络全部布通，布线错误为零，250 MHz 下最差建立余量 −0.292 ns，总负余量 −186.192 ns。复用同一份 `system.bit` 和四份固件执行 `image --verify`，生成的 `BOOT.bin` 与设备树同参考指纹逐字节一致。

两端使用直连 82599，板端运行 offloading PMD，对端运行原生 PMD。逐包测试程序在 `64`、`128`、`256`、`512` 四档环深与 `64`、`512`、`1500 B`（不含 FCS）三档包长下覆盖 RX、TX、双向共 36 组，每方向按每秒最多 5,000 包发送 100 圈（单组 `6,400` 至 `51,200` 包）。

| 环深 | 64 / 512 / 1500 B × RX / TX / 双向 | 每方向包数/组 | 检查器拒绝与故障 | 端口停用与大页归还 |
| ---: | --- | ---: | --- | --- |
| 512 | 9 组全部通过 | 51,200 | `denied=0, error=0` | 全部正常 |
| 256 | 9 组全部通过 | 25,600 | `denied=0, error=0` | 全部正常 |
| 128 | 9 组全部通过 | 12,800 | `denied=0, error=0` | 全部正常 |
| 64 | 9 组全部通过 | 6,400 | `denied=0, error=0` | 全部正常 |

36 组合计板端收发各 576,000 包（各 398,592,000 B），无误拒、错包、丢包、发送重试或管理网失联。另通过 `one1500` 单包 TX 复测，并用 `simpleperf` 验证了 64 B RX（`BC_START_FILE` 同步）和 1500 B TX 各 1,024 包。

### 稳态吞吐与架构瓶颈分析

**当前原型已验证零逐包软件维护的功能与隔离闭环，但尚未达到端到端吞吐优化目标。** 在同一镜像（单核 A53 1.325 GHz、PL 250 MHz、512 槽、burst 32、4,096 mbuf、6 秒无速率限制窗口）下，用 `simpleperf` 测得三档包长稳态吞吐如下：

| 包长 | RX Mpps | RX 线速 (Gbps) | TX Mpps | TX 线速 (Gbps) |
| ---: | ---: | ---: | ---: | ---: |
| 64 B | 0.4725 | 0.3326 | 0.4345 | 0.3059 |
| 512 B | 0.4717 | 2.0228 | 0.3633 | 1.5580 |
| 1500 B | 0.3620 | 4.4132 | 0.2648 | 3.2286 |

与同平台 64 B 基线对照：Native 原生路径为 RX `5.7608 Mpps`、TX `8.0873 Mpps`，原版 `BC12`（软件维护 + 流水检查器）为 RX `4.6774 Mpps`、TX `6.1803 Mpps`，静态预授权上界（零软件维护 + `BC12` 流水检查器）可达 RX `5.5638 Mpps`（较 `BC12` +18.95%）、TX `7.8365 Mpps`（较 `BC12` +26.80%）。当前 `offloading` 原型已将 CPU 侧逐包元数据维护开销降为零，但端到端包率反受限于检查器硬件微架构的两处串行瓶颈：

1. **建权瓶颈（正向寻址与反向查重的结构错配）**：架构中 `Index` 与描述符槽号 1:1 静态绑定，索引分配本身是 O(1) 零搜索开销；520 拍全部花在跨槽内存地址防重叠检查上。由于片上授权表是按槽号正向寻址的普通 RAM，无法按内存地址区间反向并行搜索，原型每建一个新槽都把 512 行表项串行遍历一遍（模拟区间 CAM），在 250 MHz 下直接把建权速率上限锁死在 `0.481 Mpps`（`250 MHz / 520`），与 64 B、512 B RX 实测值（`0.4725`、`0.4717 Mpps`）吻合。
2. **数据通路瓶颈（单在途先存后转与描述符共用读通道）**：不同于 `BC12` 的多在途流式直通结构，当前原型读写各仅单事务上下文，且整笔读突发须先收进片上缓冲再向上游回放。TX 方向描述符建权（520 拍）与数据 DMA 读串行共用同一条读通道，每包周期随数据突发拍数线性累加，导致 TX 包率随包长增加进一步下降（64 B `0.4345 Mpps` → 512 B `0.3633 Mpps` → 1500 B `0.2648 Mpps`）。

**后续微架构优化路径**（PMD 软件无需改动）：

- **消除 520 拍建权扫描**：外设只能读描述符、不能篡改主存中的描述符地址，跨槽地址重叠只可能来自主机驱动自身重复挂槽。若与原版 `BC12` 威胁模型对齐（只防不可信外设、信任主机驱动），可直接移除硬件跨槽防重叠扫描；若要求硬件同时拦截主机驱动重复挂槽，可利用缓冲池按固定块（如 2 KB）对齐的特征，改用块占用位图按地址块号直接寻址判重。两种方式均可将建权开销压回个位数拍。
- **数据面恢复流式直通**：仅对描述符环读取保留整突发缓冲与原子发布；对携带 `Index` 的普通数据 DMA 恢复多在途流水直通，在读数据返回当拍按首尾掩码清零超界字节并直接转发。
