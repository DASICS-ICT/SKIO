# SKIO

`develop` 是工程入口。顶层 Git 只保存组件指针、配置、设备树输入和脚本。
`main` 保留原始源码快照。两条分支有各自独立的初始提交。

## 恢复和检查

当前新增提交只在本地。将源码归档整个目录带到新机器，执行以下命令。
目标目录必须尚不存在。恢复本身不需要联网，构建工具和依赖缓存要另行准备。

```sh
bash SKIO-archive/sources/develop/restore.sh SKIO-new
cd SKIO-new
python3 scripts/sources.py
```

检查会核对子模块版本，确认实验所需提交均可读取，并核对 MPSoC 内的 RTL 指针。
这个检查不验证工作区未提交的内容。开发前可用 `git status` 单独查看。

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
| simpleperf-complete | 完整收发实现，含最终 TX 测量 |
| simpleperf-rx-stream | 最终 RX 测量 |
| simpleperf-one-entry | 同一程序切换全表和单条记录 |
| dperf-breakdown | 元数据维护开销与屏障对照 |
| dperf-cache-core | 工作集、缓存与核心数实验 |
| udp-native、udp-skio-c、udp-skio-nc、udp-idmauth | UDP 吞吐基线与对照 |

实验用的具体优化保留在对应的 `profiling/*` 完整源码分支。默认 `skio` 是通用开发实现，
复现最终 TX 和 RX 时按表选择。simpleperf 对端用 `peer/dpdk` 构建库，应用取自
`peer/application/examples/simpleperf`。两个 dperf 诊断版单独编译应用目录中的
`rte_dbchecker.c`，链接时替换 DPDK 的同名静态库。
屏障对照需要在生成 `DIR/bin/dperf-breakdown.debug` 后执行
`python3 scripts/barrier-off.py DIR`，输出在同一 bin 目录。

## 统一构建

在工程根目录运行。每次构建在 `build/` 下创建独立目录，也可用 `--out 新目录` 指定位置。
输入来自固定提交，开发目录里尚未提交的组件改动不会进入构建。

```sh
# 默认构建板端程序、RTL 和设备树。不会启动 Vivado
./build.sh simpleperf-rx-stream --verify

# 一次构建板端程序和启动包。重新编译设备树，复用已保存的 bit 及四份固件
./build.sh simpleperf-rx-stream board image --reuse ../SKIO-archive/measured/20261213 --verify

# 在开发机交叉编译，生成保留屏障和去屏障两个版本
./build.sh dperf-breakdown board -j 12 --verify

# 在流量机上单独运行
./build.sh dperf-breakdown peer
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
本入口不生成 Linux 内核，不写 SD 卡，不操作板卡或启动双机流量。

### 复现环境与核对方法

- 板端使用 Vitis 2020.2 的 AArch64 Linux GCC 9.2.0、Meson 1.9.1、Ninja、pkg-config 和 Make。
  交叉工具须在 PATH 可用。板端依次查找 PATH 和当前用户 Miniconda 的 dpdk 环境，优先使用 Meson 1.9.1，
  找不到时沿用 PATH 的版本。可用 `SKIO_BOARD_MESON` 指定可执行文件。Native 和 iDMAAUTH 的历史前缀用 `~` 展开，
  换用户可能导致 ELF 不同。安装文件均暂存到本次构建目录，不写入历史前缀。
- RTL 需要 Mill 及项目指定的 Scala、Chisel 和 firtool 依赖。完整镜像使用 Vivado、Vitis 2020.2 和 Bootgen。
  工具根目录默认是 `/opt/Xilinx_2020.2`，可以设置 `SKIO_XILINX`。首次构建需另备依赖缓存或联网下载。
- 对端应在真实流量机上编译。DPDK 和 GCC 的本机优化会受 CPU 影响。
  simpleperf 可用 `SKIO_DPDK_GCC` 指定 GCC 14 的 cc1、cc1plus 所在目录，
  用 `SKIO_PEER_SOURCE` 指定调试信息中的历史 DPDK 路径。对端是否与历史版本一致需要另行核对。

每次生成 `manifest.json`，包含配置、源码提交、外部输入及产物指纹。
`MATCH` 表示文件匹配参考值，`DIFF` 表示不同，`BUILT` 和 `IMPORTED` 表示没有参考值的生成或导入文件。
`--verify` 在参考指纹不匹配时返回非零，失败现场留在输出目录。单独的 bit 无稳定参考值，不接受该选项。
对照已有归档可执行以下命令。

```sh
(cd ../SKIO-archive/measured/20261213 && sha256sum -c SHA256SUMS)
```

### 已知边界

BC12 对应 `skio`，9 月 UDP 对照项目对应 `archive/refill-64b`。
两者复用已有 bit 和启动固件时，重打包结果与实测文件一致。
iDMAAUTH 的 RTL 仍是候选版本，缺原始独立启动固件，使用共享固件重打包会校验失败。
历史 HDF 在 Vitis 生成启动固件时报告中断引脚未连接，入口会停止并保留 bootstrap.log。
完整的 Vivado 综合及布局布线尚未复验。请保留已测 BOOT.bin。

原始实验数据另行存放。参见 [第三方许可](THIRD_PARTY.md)。
