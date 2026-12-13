# 流量机离线构建

开发机负责取出固定源码和历史编译工具。运行时无需 SSH、板卡或大页。程序需要在原流量机编译，CPU 的本机优化参数会影响 ELF 指纹。

## 1. 开发机制作构建包

在已提交的 SKIO 根目录执行，输出目录必须不存在。

```sh
python3 scripts/pack-peer.py ../peer-kit --tools ../SKIO-archive/verification/peer-20261213/tools
tar -C ../peer-kit -cf ../peer-kit.tar SKIO peer-tools
sha256sum ../peer-kit.tar
```

构建包包含顶层工程及流量机所需的 DPDK 和 dperf Git 对象，可通过已有渠道传给流量机。包中省略板端和硬件子模块，完整源码恢复请使用原始归档。若使用完整工程，也可以在流量机设置 `SKIO_PEER_TOOLS` 指向工具目录。

## 2. 流量机编译和核对

用 `sha256sum peer-kit.tar` 比对两端文件。流量机需有 Ubuntu x86-64 上的 GCC/G++ 14、binutils、Meson 1.3.2、Ninja、Git、Python 3、pkg-config、Make、taskset、dpkg-deb 和原 DPDK 构建依赖。

```sh
work=$(mktemp -d)
tar -xf peer-kit.tar -C "$work"
cd "$work/SKIO"
./build.sh simpleperf-complete peer --verify --out "$work/simple"
./build.sh dperf-breakdown peer --verify --out "$work/dp"
```

每条命令应退出 0 并输出 MATCH。程序位于 `$work/simple/peer/bin/simpleperf-peer.debug` 和 `$work/dp/peer/bin/dperf-peer`。
现有 simpleperf 配置共用第一个程序，dperf 诊断和 UDP 对照共用第二个。每个输出目录均保存 `manifest.json` 和 `peer/toolchain.json`。这些命令不会部署程序或启动流量。

## 编译条件

- `configs/sources.json` 中 `archive/dperf-peer-measured` 固定到核对过的 `85cbcc4b42`。流量机实测库由这版 DPDK 生成。构建保留调试路径和源码相对布局，使用暂存安装目录。应用编译时依照历史调试信息，按 L1 数据缓存容量为各源文件选择 CPU。
- simpleperf 使用 `archive/peer-native` 构建静态库，应用来自 `profiling/simpleperf-peer`。使用 L1 数据缓存 48 KiB 的核心。
- 工具包与 `configs/peer-tools.sha256` 核对后只在新构建目录内解包，不改系统软件。原机使用 `/data/$USER` 作为历史路径前缀，必要时用 `SKIO_PEER_ROOT` 指定。它用于复现 ELF 中的路径，运行时不需要原源码目录。
- 在没有工具包的普通开发检出中，`peer` 沿用宿主编译器，可能生成不同 ELF。使用 `--verify` 时，如与历史指纹有差异会直接失败。
