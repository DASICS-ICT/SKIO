# 图 6 的 NVMe 只读实验

## 从源码编译

在 SKIO 根目录执行。保留当前开发机的 Vitis 2020.2 交叉工具链、Meson 1.9.1、Ninja、autotools、pkg-config 和 qemu-aarch64。默认从相邻归档目录取 ARM GCC 10.2 和配套 sysroot，也可显式指定路径。输出目录必须不存在。

```sh
archive=../SKIO-archive/verification/storage-local
./build.sh storage --toolchain "$archive/arm-gcc10.tar.gz" --out build/fig6 --verify
./experiment.sh storage check build/fig6
./experiment.sh storage history "$archive/history"
```

- `--mode native|skio-c|skio-nc|idmauth` 可以只编一种模式。默认编全套。每次从固定 Git 提交独立导出 fio、SPDK、DPDK 和 ISA-L 依赖。安装暂存在构建目录。构建清单记录版本和指纹。
- `--verify` 比较 fio 和选定历史插件的 ARM 指令段 `.text`，并用 QEMU 加载生成的各款引擎。完整 ELF 含调试路径和构建标识，另记其哈希。`check` 用 QEMU 调用 fio 的 `--readonly --parse-only` 解析全部作业，两个步骤均不访问实盘。
- `history` 核验原始日志指纹并从 28 个测点重算论文数据。历史 Native 和 iDMAAUTH 只有 fio 文本，缺少同期 MMIO 寄存器记录。另两款取 JSON 及寄存器。16 KiB 顺读用 2418.80 / 1607 得到约 1.51 倍。

## 版本和模式

[源码锁](../configs/sources.json)固定组件提交，[实验配置](../configs/storage.json)选择硬件、驱动、检查状态、负载和对照值。[历史指令指纹](../configs/storage-text.sha256)从原始 ELF 提取。

| 模式 | 硬件 | 程序 |
| --- | --- | --- |
| native | archive/refill-64b | 跳过元数据维护及检查器初始化 |
| skio-c | archive/refill-64b | 数据页和 PRP 列表元数据允许缓存 |
| skio-nc | archive/refill-64b | 数据页和 PRP 列表元数据不缓存，队列元数据仍可缓存 |
| idmauth | baseline/idmauth | 使用 iDMAAUTH 的 NVMe 驱动和 DPDK |

fio 使用 GCC 9.2。SPDK 使用 GCC 10.2。前三种模式使用 SPDK 固定的 DPDK，按 GCC 10.2 编译。iDMAAUTH 的 DPDK 按历史记录改用 GCC 9.2，SPDK 关闭 ISA-L。两款 iDMAAUTH 插件均使用同一历史 NVMe 驱动。

- `spdk_nvme_idmauth-original` 使用 SPDK 历史提交和 VFIO 链接规则，用于比对历史指令。旧退出逻辑可能先释放 DPDK 再访问元数据表。运行入口不下发此文件。
- `spdk_nvme_idmauth` 保留现有 SPDK 环境初始化检查及退出顺序修正，先释放元数据表再清理 DPDK。此文件单独记录指纹并检查引擎加载，不能用它声称完整复刻历史二进制。

## 在板上测量

存储测试和网络实验共用板上 PCIe 插槽。安排关机后将网卡换成历史 CA5-8D256 NVMe（设备 ID 1e95:3500，PCIe Gen3 ×4）。板上 0000:01:00.0 必须为该 SSD、已独占绑定 vfio-pci，目标为 namespace 1。需在 /mnt 挂载启动分区、在 /dev/hugepages 挂载 hugetlbfs，SSH 使用已登记主机密钥的受信账号。程序检查启动文件和设备身份，不切换镜像、不改绑设备。运行前确认板子已从目标镜像启动，启动分区文件本身不能证明当前运行的硬件版本。

在两次命令之间切换并重启至匹配镜像。默认核对历史镜像的 BOOT.bin 和设备树。使用新编镜像时，每条命令分别加 `--image 对应的镜像构建根目录`，该目录需包含 manifest.json。两个结果目录都必须是新目录。

```sh
# 先启动 archive/refill-64b
./experiment.sh storage run --host "$BOARD" --build build/fig6 --mode skio-c --prepare --out build/fig6-c

# 再启动 baseline/idmauth
./experiment.sh storage run --host "$BOARD" --build build/fig6 --mode idmauth --prepare --out build/fig6-auth

./experiment.sh storage analyze build/fig6-c build/fig6-auth
```

默认运行三轮 16 KiB 顺读，单任务、队列深度 64、预热 5 秒、测量 10 秒。可选 `--workload sr_4k|sr_8k|sr_16k|sr_32k|sr_64k|sr_128k|rr`。rr 为 4 KiB 随机读，测量 30 秒。所有作业固定 `--readonly`，检查 fio 错误、实际读量及零写入、零 trim。采集进程启动后第 7 秒和第 12 秒的寄存器快照。

`--prepare` 临时申请 4096 个 2 MiB 大页，设置 19 周期附加延迟（总延迟约 96 ns）及适用的 64 B 回填，结束时恢复原值。省略时要求已满足这些条件。异常掉电或 SSH 中断后需复核现场。结果目录保存原始输出、运行参数、程序指纹及错误日志。分析给出单项中位数、相对历史偏差以及同一负载下的 SKIO-C/iDMAAUTH 比值。中位数偏差超过 5% 时返回非零，保留样本；这个阈值仅供工程复核。
