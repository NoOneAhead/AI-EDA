# AI-EDA v0.63.0 工程与性能验证

[验收合同](acceptance-v1.md) · [分级判据](acceptance-stages-060.md) · [本轮接口](project-063.md) · [上轮](validation-062.md) · [整批十题记录](../output/v0.63.0/current_public.json)

## 公开题分级

公开题正式 L3 从 3/10 增至 4/10。精密采集新增 L3，USB 接口达到 L2，原有三个工程均保持 L3。共 5 题未分级。L3 仅完成无实物阶段的设计和制造数据复核。L4 及原合同仍为 0/10。封存 5 题没有参与搜索或评分。未投产、未实测、未认证。

|原题与证据|L1 设计|L2 连通|L3 制造数据|L4 整板离线|原合同|
|---|---|---|---|---|---|
|[1 两层模拟采集](../output/v0.63.0/project63/peers/1/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[2 四层 MCU](../output/v0.63.0/project63/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[3 多通道精密 ADC](../output/v0.63.0/project63/peers/3/contract.json)|PASS|PASS|PASS|UNSUPPORTED|UNSUPPORTED|
|4 多路 DC-DC|未分级|未分级|未分级|未分级|UNKNOWN|
|[5 USB 差分](../output/v0.63.0/project63/peers/5/contract.json)|PASS|PASS|UNKNOWN|UNSUPPORTED|UNSUPPORTED|
|[6 CAN 与 RS-485](../output/v0.63.0/project63/peers/6/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|9 高密度 BGA 数字|未分级|未分级|未分级|未分级|UNKNOWN|
|11 高速存储|未分级|未分级|未分级|未分级|FAIL|
|12 三相功率|未分级|未分级|未分级|未分级|FAIL|
|15 高密度综合|未分级|未分级|未分级|未分级|FAIL|
|累计通过|5/10|5/10|4/10|0/10|0/10|

原合同有 3 项 FAIL、5 项 UNKNOWN、2 项 UNSUPPORTED。第 3、5 题的 M12 缺修改及回滚重放。第 5 题历史热失败仍在，状态变化不代表旧问题已修复。第 11、12、15 题仍有硬失败。第 1 题原双层板约 38.15 K 温升与第 6 题低效率假设下的超限分别保留。第 2 题仍有负载、时钟和外部连接边界未决。[历史合同](../output/v0.63.0/contract.json)中修订 `12d8eefc` 的 M07 仍为 FAIL。

两次冷启动均从冻结输入开始，每次 8 个逻辑核、8,192 MiB、1,800 秒，不接收手工编辑。两次运行的文件数含工程回执。各份回执与 CAM 都绑定本次运行的板源和布线，同一文件集不能替代另一候选的证据。对第 1、2、6 题逐文件比较上版和本版的首次工程目录，包括回执在内全部逐字节一致。

|题号|修订前八位|两次墙钟 s|两次进程峰值 B|每次文件数|
|---|---|---:|---:|---:|
|[1](../output/v0.63.0/project63/peers/1/cold/cold.json)|`ea355ca9`|4.573 / 4.279|22,179,840 / 22,286,336|22|
|[2](../output/v0.63.0/project63/cold/cold.json)|`85b73d59`|261.320 / 207.668|142,438,400 / 142,077,952|25|
|[3](../output/v0.63.0/project63/peers/3/cold/cold.json)|`b7c339cf`|1.759 / 1.897|47,595,520 / 47,419,392|24|
|[5](../output/v0.63.0/project63/peers/5/cold/cold.json)|`e2d924ec`|29.533 / 30.077|61,980,672 / 61,526,016|24|
|[6](../output/v0.63.0/project63/peers/6/cold/cold.json)|`ff205d64`|27.075 / 24.719|96,849,920 / 97,243,136|24|

## 精密采集板

从[原始请求](../output/v0.63.0/project63/peers/3/cold/initial/input.json)重建 78 × 52 mm 四层板。输入没有料号、坐标、网络、路径或优选编号。原理图和布线分别导出。独立复核从同一修订核对物料和引脚，再按 Gerber 和孔壁重建实际连通分量。

- [工程图与实铜](../output/v0.63.0/project63/peers/3/cold/initial/package)包含 33 件、109 个端子、22 个网络和 11 个未连接脚。14 份制造文件，60 个镀孔。独立回读得到 33 个连通分量，其中 11 个为单独保留的未连接脚。第 2 层地、第 3 层 V33。地桥连接已有接地孔，探点在补铜后重算。无需新增运行时依赖。
- [制造数据](../output/v0.63.0/project63/peers/3/manufacturing.json)显示最终外层铜覆盖率相对差 0.48415%，内层 0.27716%。未检出开口窄缝或封闭空腔。异网铜距与最窄线宽均为 150 µm，阻焊桥最窄 100 µm。三项均无额外名义余量。钻孔偏移按两轴各 50 µm、刀径加 75 µm、环边损失 15 µm，同一侧最小孔环仅多 1.789 µm。GND、VIN、V33 和 VREF 的探针均有接触证据，最差钻孔避让在 V33，压力余量 137.789 µm。仍需工厂确认组合公差。
- [开发记录](../output/v0.63.0/independent/precision/trials.json)保留 22 次尝试。第 20 次已连通，但有 6 条窄缝和 1 个空腔。第 21 次局部重连 5 网后已清除两类几何问题，外层铜差仍为 81.073%。第 22 次在背面增加四条接地路径，增加铜面积约 174.18 mm²，其余 21 网保持。另留[落地图独立核对](../output/v0.63.0/independent/precision/lands_check.json)。开发程序和正式程序各自留有摘要，定向成绩不计入正式分级。
- [电气复算](../output/v0.63.0/project63/peers/3/electrical.json)中，假设参考负载绝对值 0.1 mA，2.5 mV 上限仅余约 25.88 µV。改为 10 mA 后超出 0.34607 mV。输入端漏电、参考纹波峰值和全温误差均未证。给定服务时序下每通道约 110.5 S/s，主机标称高电平相对最低 I/O 电源的余量为 −0.1485 V。单个离线工况温升 6.781 K。33 件物料的应用额定都有未决项。所有压力值和单工况值均不代表达到完整需求。
- 原始绑定、电气检查与制造回读分别核对设计修订、走线、器件卡和回执。检查包括拒绝对调输入、改动电源或参考路径、错误落地图、孔表漂移和假造通过状态。[合同及重新打开的异常记录](../output/v0.63.0/project63/peers/3/negative.json)单列。M12 仍缺整板修改与回滚重放。

## USB 差分接口

[工程资料](../output/v0.63.0/project63/peers/5/cold/initial/package)含 18 件、79 个端子、15 个网络和 17 个未连接脚。独立回读覆盖 42 个普通镀孔和 9 个填孔镀盖的盘中孔。CP2102N 裸露焊盘切角在铜和开窗中按真实方向表达。两条斜边投影各为 350 µm，切去 61,250 µm²，最近钢网口到切角距离 212.13 µm。避让、探点与装配均需按最终焊盘和实际孔位重查。

- [双向信号核对](../output/v0.63.0/project63/peers/5/electrical.json)从同一实铜分别追踪两个插入方向的 D+、D−，包含未激活分支、保护器件和换层位置。原生 21 个主干截面在声明角点下为 83.402–96.479 Ω，主干最大延迟 80.063 ps，对内偏斜在该模型下为 0 ps。独立检查覆盖几何与已存传播速度的时延积分，没有独立求解该设计的阻抗场。保留信号审查 HOLD。工作电流上界、休眠、对端负载、ESD 和整机信号质量仍未确认。
- [制造回读](../output/v0.63.0/project63/peers/5/manufacturing.json)复核 14 个文件。最窄线宽 152 µm、铜距 150 µm、阻焊桥 80 µm。两外层铜覆盖率约 8.154% 与 1.284%，两内层约 95.687% 与 1.701%。仅靠导出和名义净距无法消除层压问题。M09 仍有 `NO_REFERENCED_BUILDUP`。现有叠层与插座厚度、内铜、介质和混合孔工艺没有完整对应关系。
- [已登记备选材料](../output/v0.63.0/independent/usb/sections.json)的名义厚度为 620、1610、1970 µm，均不匹配 800 µm 插座要求。按当前走线直接代入另有内层残铜、外层平衡、边距、开窗和裸露焊盘孔阵列冲突。更换叠层须重新设计，不接受挪用旧版的场解。
- 本修订三个离线工况的温升分别为 2.663、25.939 和 26.778 K。[早期独立阻抗](usb-repair-046.md)的 99.1476 Ω 超过 99 Ω。[原热反例与替代压力算例](../output/v0.63.0/usb51/summary.json)含 46.036 K 和 31.955、33.636 K 超限。这些工况及铜版与本修订分开保存。原合同缺少完整的 M12，先前热与信号失败仍须保留。

## 使用成本

原有硬件简报 MCP 共 10 次，请求和响应分别为 4316 / 12604 B、1447 / 4148 Token。总耗时 88.42009 秒。下表单列各项整板操作的累计值。Token 采用 o200k_base。

|题号|操作|调用次数|请求/响应 B|输入/输出 Token|耗时 s|
|---|---|---:|---:|---:|---:|
|1|默认整板 CLI|1|908 / 824|312 / 310|4.31254|
|1|详细验收 CLI|2|1844 / 11430|632 / 4770|8.85242|
|1|默认整板 MCP|1|1020 / 1264|345 / 455|4.42392|
|1|读取回执与 BOM|2|683 / 7767|276 / 3382|0.00013|
|1|错误读取被拒|1|320 / 278|129 / 70|0.00008|
|1|修改审计 MCP|25|7499 / 306248|2687 / 127459|4.49593|
|1|修改冷算 CLI|1|1175 / 654|429 / 247|4.55464|
|2|默认整板 CLI|1|920 / 1518|302 / 473|154.31775|
|2|详细验收 CLI|2|1868 / 430330|612 / 161500|468.98776|
|2|默认整板 MCP|1|1032 / 2020|335 / 618|152.72537|
|2|读取回执与 BOM|8|2763 / 284930|1056 / 116893|0.00247|
|2|错误读取被拒|1|320 / 278|123 / 70|0.00010|
|2|修改审计 MCP|29|8677 / 1278024|3096 / 498094|197.91717|
|2|修改冷算 CLI|1|1188 / 651|419 / 262|169.09639|
|3|默认整板 CLI|1|837 / 810|279 / 298|1.71007|
|3|详细验收 CLI|2|1702 / 12676|566 / 5052|3.65527|
|3|默认整板 MCP|1|949 / 1250|312 / 448|1.82278|
|3|读取回执与 BOM|2|683 / 9020|286 / 3898|0.00038|
|3|错误读取被拒|1|320 / 278|134 / 70|0.00018|
|5|默认整板 CLI|1|846 / 754|283 / 289|29.22173|
|5|详细验收 CLI|2|1720 / 22648|574 / 8646|59.61013|
|5|默认整板 MCP|1|958 / 1189|316 / 431|28.93275|
|5|读取回执与 BOM|2|683 / 14332|274 / 6007|0.00016|
|5|错误读取被拒|1|320 / 278|128 / 70|0.00007|
|6|默认整板 CLI|1|861 / 1120|282 / 370|25.59836|
|6|详细验收 CLI|2|1750 / 43160|572 / 16498|51.79378|
|6|默认整板 MCP|1|973 / 1583|315 / 524|25.66898|
|6|读取回执与 BOM|2|683 / 27672|276 / 11468|0.00038|
|6|错误读取被拒|1|320 / 278|129 / 70|0.00012|

- 第 1 题默认 CLI 每次的响应字节较详细调用均值减少 85.58%，输出 Token 减少 87.00%。上版同题默认 CLI 的响应为 824 B、310 Token，耗时 4.77222 秒。
- 第 2 题默认 CLI 每次的响应字节较详细调用均值减少 99.29%，输出 Token 减少 99.41%。上版同题默认 CLI 的响应为 1518 B、473 Token，耗时 201.65111 秒。
- 第 3 题默认 CLI 每次的响应字节较详细调用均值减少 87.22%，输出 Token 减少 88.20%。上版未测同题整板调用。
- 第 5 题默认 CLI 每次的响应字节较详细调用均值减少 93.34%，输出 Token 减少 93.31%。上版未测同题整板调用。
- 第 6 题默认 CLI 每次的响应字节较详细调用均值减少 94.81%，输出 Token 减少 95.51%。上版同题默认 CLI 的响应为 1120 B、370 Token，耗时 30.11965 秒。

## Windows 和 ARM64 独立复算

[跨平台差异记录](../output/v0.63.0/independent/platform.json)按输入 SHA-256 和回执逐项匹配。CANNLab 复用同一最小源码快照 `445185cc…`、ARM64 可执行文件 `100e5d53…`。第 1、3、5、6 题并行计算的墙钟为 38.638 秒，CPU 合计 72.802 秒，核对 90 个条目。第 6 题保留上游阻断，批命令因此返回非零。第 2 题另行用 8 个逻辑核计算，核对 24 个条目。另保留第 5 题早期缺材料库时的失败任务号。

五份设计修订、可编辑板源与 CAM 全部逐字节相同。第 2、3、6 题连同回执逐字节相同。第 1 题 `source.json` 中 5 个数不同，最大绝对差 9.99 × 10⁻¹⁶。第 5 题 `source.json` 中 654 个数不同，最大绝对差 3.05 × 10⁻¹⁰，`review.json` 中 109 个数不同，最大绝对差 9.95 × 10⁻¹⁴。各文件内不同字段的单位不同，最大差值只用于定位跨平台漂移。三个文件的差异均为数值末位变化，回执随文件摘要改变。远端结果不计入 Windows 冷启动、正式分级与便携包核验。

## 程序、回归与维护成本

Windows 离线锁定依赖。主程序共 23,904,256 B，上版 23,738,880 B。被测文件 SHA-256 为 `cf9134ffded893aa36fabb6cb33955688da145a35ecdc4eaf9e8a1d71b16185b`。在独立目标目录重新构建得到 `2934c92089be9e71b0c9c50fbf8d6256c6108a904cb9b3f87bb9b8d11c14cafe`。[逐字节比较](../output/v0.63.0/rebuild.json)仅在 COFF 时间、三处调试时间和 PDB GUID 发现 24 字节不同。未实现完全可复现的 PE 构建。

- `cargo fmt --all --check`、`cargo check --locked --offline`、`cargo clippy --all-targets -- -D warnings` 通过。Debug 与 Release 各 16 组、585 项通过，另各显式运行一次默认忽略的 `legacy_gate_ablation`。两个冻结输入保留未连通网络。`reference_legacy_replay` 两种编译模式均通过。
- 按文件路径把 Rust 修改分开统计。通用和跨板代码含测试 18 文件 +1170/−188 行，含 CAN 的层压和接地算法迁移。采集目录 3 文件 +228/−15 行。USB 目录 4 文件 +449/−7 行。落地图数据 2 文件 +340 行。Python 独立审查和发布检查 20 文件 +3828/−88 行。这些数字用于复核维护成本。分级增量只来自对最终工程的实际复核。
- 同机交错比较 v0.62 和本版，沿用两档冻结预算，每档每版 35 板各三轮，每对走线摘要相同。表中为各轮整组耗时的中位数和全部个案中的进程峰值，旧版在左。保留[原始试次](../output/v0.63.0/paired.json)，不以一次测时断言性能提升。

| 搜索预算 | 整组搜索 ms | 整组冷调用 ms | 峰值工作集 B |
|---:|---:|---:|---:|
| 1200 | 992.960 → 939.002 | 1723.399 → 1666.389 | 28,045,312 → 35,741,696 |
| 20000 | 1728.981 → 1770.613 | 2451.301 → 2555.163 | 28,016,640 → 35,758,080 |

两档的峰值都出现在 `20 / 12`。按[上版实验](../output/v0.62.0/independent/peak.py)轮换旧版、本版、旧版副本、本版副本，各 4 次。[复测](../output/v0.63.0/independent/peak.json)低预算峰值工作集中位数依次为 28,051,456、35,837,952、28,030,976、28,073,984 B，峰值提交内存中位数为 25,352,192、25,350,144、25,337,856、25,380,864 B。高预算下本版及其逐字节副本的工作集中位数仍相差约 7.8 MB。原因未定，未抹掉原始增量。并发作业会影响耗时，工作集也不等于堆分配量。

```powershell
python -B experiments/paired_045.py --before $env:AIEDA_062 --current $env:AIEDA_EXE --out build/paired-063-repeat.json
python -B output/v0.62.0/independent/peak.py $env:AIEDA_062 $env:AIEDA_EXE
```

[七项发布作业](../output/v0.63.0/release_schedule.json)共 5497.565 秒，按墙钟计算，不含后续交叉核对、归档与打包。两档 35 板历史回归均为 6,220/6,220 网连通。见[汇总和证据清单](../output/v0.63.0/validation.json)。与上一轮的 4,890.016 秒相比，本轮新增两块板的完整工程、重复冷启动和接口测量，工作量不同。

## 复跑

在已配置的 Windows 验收环境中，从仓库根目录执行。项目脚本使用 CPython、Gerbonara、Shapely、SciPy、离线分词表和历史可执行程序。预先配置对应版本的 `AIEDA_0xx`、`AIEDA_PREVIOUS`、`AIEDA22` 等路径。配对程序为 `AIEDA_062`。复跑请选全新的目录后缀，例中的 `rerun` 需未使用。历史程序、数值复核依赖与开发脚本不在便携包内。保留 Python 断言。原题命令见[工程说明](project-063.md)。

```powershell
cargo fmt --all --check
cargo clippy --offline --locked --all-targets -- -D warnings
cargo test --offline --locked
cargo test --offline --locked --release
cargo build --offline --locked --release
python -B experiments/test_usb_signal.py
python -B experiments/test_interface_erc_062.py
python -B experiments/test_acceptance_stages.py
python -B experiments/holdout_v1.py check
python -B experiments/holdout_v1.py self-test
$env:OPENBLAS_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$env:AIEDA_RELEASE_RUN = 'rerun'
$run = "build/s63$env:AIEDA_RELEASE_RUN"
$env:AIEDA_EXE = (Resolve-Path target/release/aieda.exe).Path
$env:AIEDA_PACKAGE_EXE = $env:AIEDA_EXE
$env:CHECK29 = "$run/replay"
$env:ENDPOINTS30_OUT = "$run/results"
$env:CHECK31 = "$run/results"
$env:COPPER31_OUT = "$run/results/rc.json"
python -B experiments/release_058.py --current all
python -B experiments/contract_051.py --results "$run/results" --out "$run/results/contract.json"
python -B experiments/acceptance_stages.py "$run/results/project63" --detail
python -B experiments/acceptance_stages.py output/v0.63.0/project63 --detail
```
