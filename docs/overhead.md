# BC12 软件开销实验

在开发机的 SKIO 根目录运行。程序通过 SSH 管理板端和流量机两个进程。离线分析只读原始日志，可先用它检查换目录后的归档。

## 离线核对

假设 `SKIO-archive` 与本仓库同级。输出目录均须尚未创建。

```bash
E=experiments/overhead
A=../SKIO-archive/measurements/baseline/experiments
python3 "$E/test_archive.py" "$A"
python3 "$E/main.py" archive --runs "$A/dbchecker-pipelined-check" --out build/history
python3 "$E/main.py" archive --runs "$A/reproduction-20261203/board/runs" --out build/replay
```

`test_archive.py` 对照两批各 442 轮的原始日志、既有汇总表及发包设置。九、十月原始结果提供参考均值，十二月复测作为独立对照。参考表见 [overhead.csv](../configs/overhead.csv)。每行给出功能组、方向、大小、维护模式、核数、检查开关、缓存策略、节流间隔、实际 CPU 频率、发送秒数、是否为核心测点和历史指标。组名通过 [matrix.py](../experiments/overhead/matrix.py) 对应 [构建配置](../configs/experiments.json)。

## 从新构建运行

```bash
python3 experiments/overhead/main.py plan
python3 experiments/overhead/main.py plan --suite all
```

`plan` 列出配置名、板端文件名和对端文件名。按配置执行 `./build.sh 配置名 board --verify`。两个对端程序分别用 `simpleperf-complete` 和 `dperf-breakdown` 在[流量机编译](peer.md)，将对端文件取回开发机。板端使用 BC12，须先启动目标镜像。板端程序、对端程序和镜像目录都从开发机读取。若分散在不同构建目录，可多次指定 `--board-bin` 或 `--peer-bin`，每个所需文件应恰有一份。

下面的 Bash 命令要求先给两个 SSH 目标和三个目录环境变量赋值。若只是核对历史基线，可选用实测归档下的 `board`、`peer` 和 `skio` 三个目录。新构建验收应填写本轮产物路径。

```bash
E=experiments/overhead/main.py
hosts=(--board "${BOARD:?}" --peer "${PEER:?}")
bins=(--board-bin "${BOARD_BIN:?}" --peer-bin "${PEER_BIN:?}" --image-dir "${IMAGE_DIR:?}")
python3 "$E" preflight "${hosts[@]}" "${bins[@]}" --out build/check-ports
python3 "$E" run "${hosts[@]}" "${bins[@]}" --out build/core
python3 "$E" analyze --input build/core --out build/core-review
```

| 选择 | 配置数 | 默认重复 | 用途 |
|---|---:|---:|---|
| `--suite core`（默认） | 21 | 3 | 64 B 关键对照，包括低频 TX |
| `--suite formal` | 215 | 2 | 五组正式矩阵 |
| `--suite all` | 221 | 2 | 正式矩阵及 6 个低频 TX 补充配置 |

可附加 `--groups complete rx-stream one-entry low-tx cache-core breakdown` 的任意子集、`--sizes 64 128` 和 `--repeats 3`。筛选在套件内进行，要测较大包应选择 `all` 或 `formal`。同组同包长各轮正反交替。原始归档始终按两轮读取。

双机预检要求 SSH 密钥登录和已验证主机密钥，两端均有 Python 3、VFIO 权限、可写大页挂载和独占的 82599 测试口。板端为 01:00.0、1024 个空闲 2 MiB 页，流量机为 02:00.0、2048 个空闲页。流量机 CPU 3，板端单核为 CPU 2，双核为 1、2，四核为 0–3。板端需已启用 userspace 调频、CPU 1.325 GHz、PL 250 MHz、MMIO 附加延迟为 0、检查器空闲且无错误。端口与 MAC、UDP 地址及发包速率在 `matrix.py` 的 `udp_config` 中。只在专用测试链路执行。

`preflight` 会上传文件到独立临时目录，校验 ELF 与 [历史哈希](../configs/reference.sha256)、板端 `/mnt` 与指定镜像目录的 BOOT.bin、zynqmp.dtb，再核对签名、驱动与时钟。此步骤不发流量，也不切换镜像。板上启动分区匹配本身无法证明镜像已加载，须确认已重启。运行期间暂停原已开启的 kmemleak 周期扫描，调整 CPU 分频，结束时恢复并核对两端资源。失败时保留现场，远端路径见输出里的 `*-deployment.json`。断连或强制中断后先核对两端资源及板卡状态。

## 判读结果

`run` 将原始日志、采样配置、硬件状态和 SHA-256 清单保存在本轮目录，报告位于 `report/`。运行失败或不完整的批次不能作为正式结果。`analyze` 先核对原始文件和矩阵哈希。报告中 `trials.csv` 为逐轮值，`means.csv` 为算术均值、极差和历史偏差，`contrasts.csv` 为同实现、同频率的前后差值。退出码 2 在报告已写出时表示有周期数或吞吐均值超出 5% 的初筛范围。小增量需另看绝对差值和逐轮离散程度，不能由这个阈值推断统计等效。

| 结论 | 对照方式 |
|---|---|
| 最终软件维护与开启检查 | `complete` TX 和 `rx-stream` RX 分别比较 native_direct 与维护模式。最终 RX 在相同维护模式下进一步打开检查 |
| 工作集和残余维护开销 | `one-entry` 的 diag_full → diag_one 保留检查关闭。331.25 MHz 的 TX 需合并 `low-tx` 的 64–256 B 与 `one-entry` 同频的 512–1460 B |
| 真实缩表和屏障 | `cache-core` 的 original → compact 保留真实维护。 `breakdown` 的 full/single 和 on/off 分别改变工作集和屏障，检查均关闭 |

simpleperf 的 size 是不含 FCS 的帧长，dperf 是 UDP 负载字节数。Mpps 使用板端 stalls 窗口的成功提交或接收处理包数。多核先对各核速率求和，每包指标则以合计事件数除以同窗口总包数。L2D refill 在 cache-core 取 cache 窗口，其余取 stalls 窗口，单位为次/包。命中率还需独立的 L2 访问次数。dperf 对端实收使用第 15–25 秒日志，时间窗与 PMU 不严格同步。不同日期实现的绝对周期不宜拼接。
