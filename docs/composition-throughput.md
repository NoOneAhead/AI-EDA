# 多工况搜索提速与独立复核

开发分支以 `f8d2f196` 为对照。保留原有 `hardware_project`、`stack_search`、器件库、工艺数据和独立回读器。两份程序均用 Windows 本机 Rust release，离线锁定依赖，关闭 LTO，64 个 codegen units，开启增量构建，优化级别 2。以程序和 344 份库 JSON 的 SHA-256 锁定每轮实验。没有向求解器传入旧结果或历史几何。

## 计算与边界

同一版板和同一组布线才可共享导体图，索引另含网络、网格间距与平面细分倍数。作用域结束即失效，弱引用不保留已经不用的网格。各工况有独立的注入电流、温度、器件功率、热网格和每轮反馈。连通关系可以共享，发热焊盘随选通路径变化，仍单独投影。共轭梯度迭代、浮点累加顺序、收敛阈值和网格限制保持原样。

沿用原有复核调度器。先检查已有的最热工况，再分批求解其余细网格工况。每组接触网格分别处理，按声明顺序接收结果。每批最多 4 个工况，同时受申报 CPU、可用并行度和内存预算约束。普通工况按每个 1,024 MiB，显式接触网格按每个 2,048 MiB 分配并发额度。这些值用于调度，未实现操作系统级内存硬限。缺预算或有线程局部计量时串行。一个批次可能提前算完第一个失败之后的工况，报告只接收截至第一个失败的结果，后续批次不启动。遇到时间预算耗尽仍拦截。

## 整板搜索对照

[双总线输入](../output/composition-modules/contact-study/bus/input.json)含 MCU、双路 ADC、RS-485 和 CAN，采用 5 V 分路供电。两组接触网格分别为 500/250 和 300/150 µm。[压力输入](../output/composition-modules/contact-study/pressure/input.json)含 MCU、双路 ADC 和 RS-485，采用 4.25 V 共用电源。除标称配置外，还复算了每层铜减薄 5 µm、外侧介质增厚 10 µm、两面换热系数降到 8 的假设工况。两者均使用 37 号叠层和 70/35/35/70 µm 订购铜厚，均计算全部四个环境温度与通道组合。

按双总线、压力的顺序先测[基线](../output/composition-modules/throughput-study/previous.json)，再测[候选](../output/composition-modules/throughput-study/current.json)。每项单独启动 CLI 一次，使用同一份输入和默认简报，包括写包。计时期间没有并发启动其他整板实验、编译或 Rust 回归。各项只测一次，不推断其他主机的加速比。Windows 进程 CPU 秒与峰值工作集由 psutil 每 25 ms 采样。

| 工况 | 经过秒 | CPU 秒 | 峰值 MiB | 请求 B / Token | 回复 B / Token |
|---|---:|---:|---:|---:|---:|
| 双总线旧 |183.745|249.31|305.68|1917 / 668|1900 / 577|
| 双总线新 |124.165|328.48|473.21|1917 / 668|1908 / 579|
| 压力旧 |139.943|281.52|461.25|1848 / 625|1635 / 488|
| 压力新 |97.263|294.17|384.84|1848 / 625|1642 / 490|

两组分别缩短 32.43% 和 30.50%，合计从 323.69 秒降到 221.43 秒。CPU 消耗合计增加 91.83 秒，双总线峰值工作集增加 167.53 MiB。Token 为本机 o200k_base 计数，未计模型费用。回复差异来自计时与下一步命令中的目标目录，校验时只归一这两个字段。完整包逐文件比对，两块板各 26 个条目及回执原始字节一致。温升余量仍为 2.053 K 和 8.456 K。

### 独立检查与负例

- 新旧两份程序的两个包都通过了独立 L2、几何、CAM、M09、M10、M11 核对。每份程序拒绝了 14 + 23 项选型记录篡改。基线两次复核用时 3.24 和 2.63 秒，候选 3.37 和 2.85 秒。复核可与其他开发实验重叠，单列成本。未重新独立求整板温度场。
- 另对[500/10 µm 超预算请求](../output/composition-modules/contact-study/unknown/input.json)做一次[详细复验](../output/composition-modules/throughput-study/unknown.json)。原样返回首个工况的 `E_REFINED child budget`、UNKNOWN、无输出包。耗时 101.80 秒，与其他实验重叠，排除在提速对照之外。
- 新增小板对照试验，检查不同网格、注入量和发热功率在 1、2、4 CPU 预算下与串行冷算的详细结果相等，并拦截无效子间距。测试最初误用圆形发热焊盘，触发原模型限制。改用同一测试板的矩形热源后通过，产品限制保留。全量 Rust 测试通过 740 项，忽略 1 项。通用 Rust 改动含测试 +334 / −106，实验脚本 +54，专用板型代码 0。

## 复验

从[上一轮记录](composition-contact.md)沿用 Python 独立验证环境。每份程序指定一个空缺的结果目录。仓库复用既有的 [bus](../output/composition-modules/contact-study/bus/package/receipt.json) 和 [pressure](../output/composition-modules/contact-study/pressure/package/receipt.json) 文件作为字节对照，只归档本轮摘要。以下命令在仓库根目录用 PowerShell 执行。

```powershell
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = 'build/gerberparser;build/em19/independent;experiments'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$env:CARGO_PROFILE_RELEASE_LTO = 'false'
$env:CARGO_PROFILE_RELEASE_CODEGEN_UNITS = '64'
$env:CARGO_PROFILE_RELEASE_INCREMENTAL = 'true'
$env:CARGO_PROFILE_RELEASE_OPT_LEVEL = '2'
cargo build --locked --offline --release --jobs 4 --target-dir target/composition
python -B -c "from pathlib import Path; import composition as api, module_contacts as c; exe=Path('target/composition/release/aieda.exe').resolve(); p=Path('build/repeat-throughput'); c.timing_run(exe,p,api); c.timing_check(exe,p,api)"
```

仅核对超预算反例时，在上述两个函数中传入相同的 `names=('unknown',)` 并另设目录。程序摘要固定的是本次本机产物，重编后应重新记录。保留原有失败和盲题封存。开发实验不计入冻结十题，L3 仍为 6/10，完整编辑回滚证据仍为两块。未做实物测试、L4 或认证，未运行正式 Windows 发布门槛。
