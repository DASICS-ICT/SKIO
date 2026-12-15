# SKIO

当前 `offloading` 分支的 ixgbe 硬件授权实现、ARM64 驱动回放和时序结果见 [offloading 说明](docs/offloading.md)。

`develop` 是工程入口。顶层 Git 只保存组件指针、配置、设备树输入和脚本。
`main` 保留原始源码快照。两条分支有各自独立的初始提交。

## 恢复和检查

验收环境为本开发机的新目录、原流量机和 MPSoC 板卡。复用开发机已有的 Xilinx 工具、交叉工具链与 Mill 依赖缓存。新增提交只保存在本地。

将工程和私有归档分开保存。离线恢复只需要归档中的 Git 镜像，目标目录必须尚不存在。

```sh
(cd SKIO-archive/sources/release && sha256sum --quiet -c SHA256SUMS)
bash SKIO-archive/sources/release/restore.sh SKIO-new
cd SKIO-new
python3 scripts/sources.py
```

检查会核对子模块版本，确认实验所需提交均可读取，并核对 MPSoC 内的 RTL 指针。
构建只读锁定提交。若需保存后续开发版本，先提交组件和主仓库并更新锁定表，再在干净的 develop 分支下执行 `python3 scripts/snapshot.py ../new-snapshot`。保留 gitlink 指向的默认组件版本以及配置锁定的 profiling 分支。归档可用同一个 restore.sh 恢复。

- [hardware/mpsoc](hardware/mpsoc) 包含 Vivado 集成工程，嵌套 DBChecker、设备树生成器、Linux、ATF 和 U-Boot。
- [software](software) 包含 DPDK、dperf、SPDK 和 fio。SPDK 自带的 DPDK 独立锁定。
- [configs/sources.json](configs/sources.json) 把各组件的分支名固定到提交。新提交需要更新清单，分支向前移动不会改变旧实验。
- [configs/experiments.json](configs/experiments.json) 为每组实验选择硬件、板端和流量机版本。两台机器的程序分开准备。
- [configs/reference.sha256](configs/reference.sha256) 记录实测程序和设备树的参考指纹。文件名按板端、流量机和硬件配置分组。

## 取出某次实验的源码

```sh
python3 scripts/sources.py simpleperf-rx-stream --out build/rx
python3 scripts/sources.py dperf-breakdown --out build/breakdown
```

导出直接读取 Git 中的提交，新建独立目录，保留 `revisions.json`。不切换开发分支，不包含工作区改动。
`board/` 和 `peer/` 分别供板端和流量机构建。硬件目录导出 MPSoC 工程和所选 RTL，
其余启动依赖仍在原工程子模块中。不要复用上次的输出目录。

| 配置 | 用途 |
| --- | --- |
| offloading | ixgbe 单队列硬件建权、Index 直接查表和 DD 撤权 |
| simpleperf-complete | 完整收发实现，含最终 TX 测量 |
| simpleperf-rx-stream | 最终 RX 测量 |
| simpleperf-one-entry | 同一程序切换全表和单条记录 |
| dperf-breakdown | 元数据维护开销与屏障对照 |
| dperf-cache-core | 工作集、缓存与核心数实验 |
| udp-native、udp-skio-c、udp-skio-nc、udp-idmauth | 图 4 的 UDP 吞吐基线与对照 |
| queue-native、queue-skio-nc | 图 5 工作集对照，支持每向 8192 描述符 |

实验用的具体优化保留在对应的 `profiling/*` 完整源码分支。默认 `skio` 是通用开发实现，
复现最终 TX 和 RX 时按表选择。simpleperf 对端用 `peer/dpdk` 构建库，应用取自
`peer/application/examples/simpleperf`。两个 dperf 诊断版单独编译应用目录中的
`rte_dbchecker.c`，链接时替换 DPDK 的同名静态库。
屏障对照由 dperf-breakdown 构建过程自动生成，保留原文件和去屏障文件。

## 统一构建

在工程根目录运行。每次构建在 `build/` 下创建独立目录，也可用 `--out 新目录` 指定位置。
输入来自固定提交，开发目录里尚未提交的组件改动不会进入构建。

```sh
# 从源码生成该配置的板端程序、启动固件、bit、BOOT.bin 和 DTB
./build.sh simpleperf-rx-stream board image --out build/complete

# 只构建板端程序、RTL 和设备树，不启动 Vivado
./build.sh simpleperf-rx-stream --verify

# 一次构建板端程序和启动包。重新编译设备树，复用已保存的 bit 及四份固件
./build.sh simpleperf-rx-stream board image --reuse ../SKIO-archive/measured/20261213 --verify

# 在开发机交叉编译，生成保留屏障和去屏障两个版本
./build.sh dperf-breakdown board -j 12 --verify

# 批量构建，自动合并重复的硬件或对端组合。先用 --plan 列出命令
./build.sh all board --verify --out build/arm -j 12
./build.sh all image --out build/images --plan

# 独立重建板端 Linux 和存储实验程序
./build.sh kernel --verify --out build/linux -j 16
./build.sh storage --verify --out build/storage

# 在原流量机上用离线工具包运行
./build.sh all peer --verify --out build/clients
```

多个目标可以组合。硬件目标 `hw`、`bit`、`image` 三选一。各自的输入和产物如下。

| 目标 | 工作内容 | 输出位置 |
| --- | --- | --- |
| board | 从选定 DPDK、应用源码交叉编译 ARM64 程序 | board/bin/ |
| peer | 本机编译流量机 DPDK 和 x86 应用 | peer/bin/ |
| hw | Mill 生成 RTL，cpp 和 dtc 编译设备树 | src/hardware/mpsoc/dbchecker/build/ 和 hw/bin/ |
| bit | 生成 RTL 并调用 Vivado，依次生成 PCIe 检查点、工程、综合和布局布线结果 | bit/bin/system.bit 和 system.hdf |
| image | 默认从 RTL 开始生成 bit，编译设备树和固件，调用 Bootgen 打包 | image/bin/BOOT.bin 和 zynqmp.dtb |

`image` 还接受 `--platform 目录` 导入 system.bit 和 system.hdf，以及 `--firmware 目录` 导入
bl2.elf、pmufw.elf、bl31.elf 和 u-boot.elf。两项同时指定时不需要 HDF。
`--reuse 归档目录` 自动选择该配置的硬件目录和共享 firmware 目录，不能再指定前两项。
`image` 负责启动包和设备树，Linux Image 使用独立的 `kernel` 目标。所有构建命令均不操作板卡。
批量构建的板端或对端程序统一收在输出目录的 bin/，每项构建记录保留在 build/配置名/manifest.json。
批量模式为每套硬件选择首个匹配的配置。offloading 已记录板端程序、RTL、设备树和首次试验镜像的指纹。该镜像在 1500 B TX 测试中出现拒绝，使用前请看[板级测试结果](docs/offloading.md#板级测试结果)。若需要某一套的完整目录，参照 index.json 中记录的 profile。

### 复现环境与核对方法

- 板端使用 Vitis 2020.2 的 AArch64 Linux GCC 9.2.0、Meson 1.9.1、Ninja、pkg-config 和 Make。
  交叉工具须在 PATH 可用。板端依次查找 PATH 和当前用户 Miniconda 的 dpdk 环境，优先使用 Meson 1.9.1，
  找不到时沿用 PATH 的版本。可用 `SKIO_BOARD_MESON` 指定可执行文件。Native 和 iDMAAUTH 的历史前缀用 `~` 展开，
  换用户可能导致 ELF 不同。安装文件均暂存到本次构建目录，不写入历史前缀。
- RTL 需要 Mill 及项目指定的 Scala、Chisel 和 firtool 依赖。完整镜像使用 Vivado、Vitis 2020.2 和 Bootgen。
  工具根目录默认是 `/opt/Xilinx_2020.2`，可以设置 `SKIO_XILINX`。首次构建需另备依赖缓存或联网下载。
- 流量机使用实测主机的 CPU 分组和 GCC 14，开发机负责制作离线包，见[流量机步骤](docs/peer.md)。
- `kernel` 从锁定的 Linux 提交构建，配置来自实机 /proc/config.gz，先验证展开后的配置，再比对整个 Image。保留原机用户名、主机名和交叉工具链。调试路径由脚本映射。配套私有归档 environment/mpsoc 含基础 rootfs、实机软件清单和运行库。验收沿用同一块板的现有根分区。
- `storage` 需要独立的 ARM GCC 10.2 工具和依赖归档，历史程序的验证范围为代码段，见[存储实验](docs/storage.md)。

每次生成 `manifest.json`，包含配置、源码提交、外部输入及产物指纹。
`MATCH` 表示文件匹配参考值，`DIFF` 表示不同，`BUILT` 和 `IMPORTED` 表示没有参考值的生成或导入文件。
`--verify` 在参考指纹不匹配时返回非零，失败现场留在输出目录。单独的 bit 无稳定参考值，不接受该选项。
对照已有归档可执行以下命令。

```sh
(cd ../SKIO-archive/measured/20261213 && sha256sum -c SHA256SUMS)
```

## 执行实验

| 目标 | 入口 | 说明 |
|---|---|---|
| 五组软件开销和工作集诊断 | `./experiment.sh overhead plan` | [配置、采集、双机运行、均值和对比](docs/overhead.md) |
| 图 4、图 5 | `./experiment.sh udp plan --platform skio` | [两套镜像、采样方法与计数器](docs/udp.md) |
| 图 6 | `./experiment.sh storage --help` | [NVMe 只读测试](docs/storage.md) |
| 镜像切换 | `./experiment.sh switch --help` | [启动分区备份与恢复](docs/udp.md) |

只有切换命令带 `--reboot` 才会更新启动文件并重启板卡。网卡与 NVMe 测试盘共用 PCIe 接口，需分别准备。每批采集单独使用新目录，按实验说明恢复环境。保留原始日志、部署清单及校验文件。

## 离线复核

可在本机恢复的新工程中运行，不需要板卡、原论文目录或原工作区。输出包含两批软件开销数据的逐轮分析、论文图 4 至 6、MMIO 数据和 VCU128 资源对比。

```sh
./experiment.sh history --archive ../SKIO-archive/measurements/baseline --out build/history
```

图 4 有六个历史 iDMAAUTH 数据点只保留了论文绘图值。它们在表中标为 plot_only。独立新测量另存。VCU128 报告来自单独工程，不能作为本工程 MPSoC 布线验收。软件开销诊断版和最终版分组对照。

## 硬件验收

BC12 使用 skio，9 月 UDP 使用 archive/refill-64b，iDMAAUTH 使用 baseline/idmauth。历史 iDMAAUTH 缺原始 HDF 和配套独立固件，回退时直接使用已测 BOOT.bin。新生成的 BOOT.bin 可能带有新的固件时间、路径和 bit 头。比较历史原件时使用严格 `--verify`。新硬件验收须另查布局布线、实际启动、检查器状态和性能。

- 原集成设计在 HSI 生成 FSBL、PMUFW 时打印中断未连接诊断。仅该阶段的这条诊断保留为告警。工具失败、产物缺失和其他 ERROR 仍阻止打包。
- 完整布线后读取 `implementation.json`，列出布线和建立时间检查。也可以对 Vivado 的 impl_rpt 运行 `python3 scripts/implementation.py 目录`。路由不完整会失败，建立时间未通过时独立检查命令返回 2。实验通过不代表时序收敛。
- `--reuse` 只适合重打包，不能据此认定已从源码重建硬件。分开执行 bit 和 image 时，向 `--platform` 传入本轮生成的 bit/bin，保留两次的 manifest.json。

参见 [第三方许可](THIRD_PARTY.md)。
