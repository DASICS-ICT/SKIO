# 论文图 4、图 5 的双机测量

开发机通过 SSH 协调同一块 MPSoC 和原流量机。两端的 82599 测试口须独占并已绑定 vfio-pci，管理连接另走管理口。板端 1024 页、流量机 2048 页，每页 2 MiB。CPU、对端 MAC 和物理端口见 [link.json](../configs/udp/link.json)。仅用于本实验室直连链路。需要开发机 SSH 配置中的已验证主机和无交互登录，板卡使用 root，流量机沿用有 VFIO 权限的测试账号。

## 准备

先用 `./build.sh all board --verify --out build/arm` 取得板端程序，再按[流量机说明](peer.md)生成对端程序。板端的 `udp-native`、`udp-skio-nc`、`udp-skio-c`、`udp-idmauth` 用于图 4。图 5 的 `queue-native` 和 `queue-skio-nc` 提高每向队列上限并回读实际生效深度。两类对端都使用 `dperf-peer`。本机历史参考表见 [paper.json](../configs/udp/paper.json)。

批量构建会按硬件版本汇总文件。使用 `./build.sh all image --out build/images` 时，实测入口传各自完整的构建目录下的 `image/bin`，例如 `build/images/build/udp-native/image/bin` 和 `build/images/build/udp-idmauth/image/bin`。每个构建目录根部保留 manifest.json。只运行某一平台时可以单独构建。

```bash
./build.sh udp-skio-nc image --out build/skio
./build.sh udp-idmauth image --out build/auth
./experiment.sh udp plan --platform skio --repeats 1
./experiment.sh udp plan --platform idmauth --repeats 1
```

## 切换与测量

以下示例使用两个单独构建的目录。先设定 BOARD、PEER 为本机 SSH 目标，PEER_BIN 指向已取回的流量机程序目录，CURRENT 指向当前已启动的 BOOT.bin、zynqmp.dtb 所在目录。若初始状态为实测 BC12，CURRENT 对应归档的 measured/20261213/skio。

切换命令会写 SD 卡并重启。运行前应确认板卡无人使用，供电稳定，有现场回退条件。命令核对当前镜像指纹、设备挂载和空闲状态，把旧文件另存在板上根分区，写入后回读，最后核对新启动 ID、驱动及指纹。写入异常时会尝试恢复，若新镜像无法启动且 SSH 不通，需要关机后在 SD 启动分区恢复原来的两份文件。切换不会改写 Image、rootfs 或流量机配置。

```bash
hosts=(--board "${BOARD:?}" --peer "${PEER:?}")
bins=(--board-bin build/arm/bin --peer-bin "${PEER_BIN:?}")
skio=build/skio/image/bin
auth=build/auth/image/bin

./experiment.sh switch --board "$BOARD" --current "${CURRENT:?}" --target "$skio" --out build/boot1 --reboot
./experiment.sh udp run "${hosts[@]}" "${bins[@]}" --platform skio --image-dir "$skio" --out build/skio-net
./experiment.sh switch --board "$BOARD" --current "$skio" --target "$auth" --out build/boot2 --reboot
./experiment.sh udp run "${hosts[@]}" "${bins[@]}" --platform idmauth --image-dir "$auth" --out build/auth-net
./experiment.sh switch --board "$BOARD" --current "$auth" --target "$CURRENT" --out build/restore --reboot
./experiment.sh udp analyze build/skio-net build/auth-net --out build/review
```

每条命令需成功后再继续。一次只能运行一个实验。错误现场会保留，重新运行请用新目录。默认测核心点三轮，偶数轮逆序。用 `--figure 4` 或 `--figure 5` 单独测一张图，`--suite all` 覆盖图 4 六档包长。例子 `--only skio-nc-96ns-64B-ssh` 仅测指定条件，取 plan 的行名去掉末尾轮号。每批先测 20、96、20 ns，核对时钟、使能、延迟和错误寄存器。保留逐秒吞吐、丢包、配置和寄存器记录，分析时核验 SHA256SUMS。

## 读数

- 图 4 用板端第 15–25 秒的 bitsTx。64 B 为 UDP 负载。每个条件的均值相除，论文柱高以 Native 为分母，倍数以同一延迟、包长的 iDMAAUTH 为分母。board 表示板内采样。ssh 表示给 SKIO 增加历史 SSH 读取的负载。两种分开报告，额外读取本身会占用 CPU。
- 图 5 用同一时间窗的 bitsRx，64 B、96 ns。横轴为 RXD 与 TXD 之和，对端每向固定 4096。板端每向从 1024 增至 8192。perf 在服务端第 17 秒左右附加，持续 10 秒。计算 L2D 命中率用 1 减去 refill 与 access 之比。IPC 为指令数除以周期数。
- comparison.csv 的 review 标出相对论文偏差超过 5% 的读数。该阈值用于复核。imissed 表示饱和时的接收丢包，需要与吞吐一起解读。图 5 同时改变基础 I/O 和元数据工作集，若要单独分析元数据影响，再对照[固定队列的诊断实验](overhead.md)。
