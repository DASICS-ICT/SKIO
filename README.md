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

## 当前构建入口

```sh
scripts/build-rtl.sh
scripts/build-dpdk.sh
scripts/build-dtb.sh skio
scripts/build-dtb.sh archive/refill-64b
scripts/build-dtb.sh baseline/idmauth
```

前两项分别用 Mill 生成默认 RTL、用 Meson 和 Ninja 构建本机 DPDK 示例。
设备树使用 cpp 和 dtc，写入 `build/<配置>/zynqmp.dtb`。
`skio` 对应历史 BC12 硬件，`archive/refill-64b` 对应 9 月 UDP 对照硬件。
构建结果不会自动部署。完整交叉编译、Vivado 生成 bit、固件打包和双机运行尚未串联。

dperf 流量机 DPDK 保留 9 月 11 日冻结源码。351 个非生成头文件匹配安装清单，
静态库仍需从源码重建核对。iDMAAUTH 的 RTL 是候选版本，历史启动固件还有差异。
原始数据、已测镜像和软件二进制另行保存。参见 [第三方许可](THIRD_PARTY.md)。
