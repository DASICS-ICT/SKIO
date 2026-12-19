# 同一镜像上的 Native 与 Offloading 对照

本实验只面向专用的 82599ES 直连测试链路。Native 由可信控制端在启动时选择，会绕过逐笔检查。带切换功能的程序单独构建，不进入正常 PMD。v0.11 的整机时序仍有违例，性能结果仅用于原型验证。

## 离线复核

在 SKIO 根目录执行以下命令，读取 72 次脱敏测量。脚本按时钟计数重算包率，核对两端包数，再输出每组均值和六对相对变化的 95% 区间。采样窗口为预热两秒之后的六秒。全程包数包括预热和排空，不能除以六秒代替窗口包率。

```sh
python3 experiments/offloading-ab/report.py
```

## 重建程序

使用与 SKIO 相同的交叉编译工具链。以下命令导出锁定的 DPDK 源码，仅在隔离副本上应用实验补丁，并校验可执行文件。输出目录须为新路径。

```sh
python3 experiments/offloading-ab/build.py build/offloading-ab
```

对端程序需要在原流量机上使用历史工具包构建。先按[流量机构建说明](../../docs/peer.md)准备源码和工具，在流量机的 SKIO 根目录执行下列命令。开发机默认使用本机编译器，本次本机构建的 ELF 指纹与历史值不同。原流量机归档的复核程序与实测程序逐字节一致，72 次测试均使用同一指纹。

```sh
./build.sh offloading peer --verify --out build/offloading-peer
```

实验板程序为 `build/offloading-ab/bin/simpleperf-offloading.debug`。对端程序为 `build/offloading-peer/peer/bin/simpleperf-peer.debug`。即使文件名相同，也不能用常规板端程序替代实验程序。常规版本不接受实验模式切换。

## 实机复测

以下命令会在专用链路上发送饱和流量。脚本不部署程序、不改设备绑定、不重启设备。测试前需确认两端空闲、链路隔离，板端已加载参考镜像，网卡和检查器已绑定 VFIO。板端与对端的 PCI 地址、逻辑核和大页配置见 [remote.py](remote.py)。两端各自使用归当前登录用户所有、权限 0700 的独立目录，把相应可执行文件放在目录下，名为 `simpleperf`。

在未入库的新目录 `build/ab-run` 下准备 `hosts.json`。顶层为 `board` 和 `peer` 两个对象，各提供以下字符串字段。

| 字段 | 内容 |
|---|---|
| ssh | 对应机器的 SSH 配置别名，需已验证主机密钥 |
| hostname | 远端内核主机名 |
| path | 上述专用目录的绝对路径 |
| mac | 本端测试口的 MAC 地址 |
| boot | 仅板端，已核对启动镜像的本次 Linux boot ID |
| kernel_sha256 | 仅板端，已核对的 SD 卡 Image 文件 SHA-256 |

```sh
export SKIO_AB_DIR="$PWD/build/ab-run"
python3 experiments/offloading-ab/bench.py matrix
python3 experiments/offloading-ab/summary.py
python3 experiments/offloading-ab/report.py "$SKIO_AB_DIR/measurements.csv"
```

每轮交换 Native 与 Offloading 的先后顺序，依次比较 64、512、1500 B 的单向收发。仅统计实际启用所选路径、检查器无拒绝且停队成功的测量。接收网卡饱和漏收单独核算。任一校验出错即终止，保留 `runs/` 下的现场。不要使用 Python 的优化模式。汇总程序只在本地重读配对日志，生成 `measurements.csv` 和 `summary.json`，其中 overhead_pct 为相对吞吐损失，与 report.py 表示的吞吐变化符号相反。
