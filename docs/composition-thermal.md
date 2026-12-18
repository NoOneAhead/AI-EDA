# 5 V 双接口采集板的供电和厚铜试验

后续[组合板供电与工艺搜索](composition-stack.md)已把本页试过的声明放进一次候选比较。本页保留原程序、费用和反例。

从 [双通道采集、CAN 和 RS-485](composition-attached.md) 的 `589c3eb` 继续。所有设计走现有 `hardware_project`。保持 90 × 54 mm、四层、5 V ±5%、3.3 V ±3%、外接 80 mA、0 至 45 °C、30 K 限值、3% 压降限值。每项设计预算 1800 s、8192 MiB、8 个逻辑 CPU、0 次手工修改。两个 4.25 V 父修订仅用于历史回归和修改试验。

## 同一修订能说明什么

审阅包包含声明、可编辑原理图、实际网表、BOM、放置、PCB、CAM、测试点以及收据。生成阶段 `independent_review` 保持 `UNKNOWN`，另跑独立脚本验证相同修订。制造几何、装配和可测性与应用温升分开记录。即使 `ok=true`、六项独立检查全通过，`thermal_mesh_limit_exceeded` 仍然阻止把结果解释成温升合格。RS-485 的 70 mA 为情景值，带载上限未证实。稳压精度、功耗分配、热接触、启动、瞬态和实物都未验证。

### 不改输入，改铜层局部路径

原程序 `267813bcb3c2c4e2d62c8947934ffe3327f16097e724440bca360a03f6744a0a` 的 [5 V 原始失败](../output/composition-modules/attached-study/high_input/brief.json) 在相同的 [输入](../output/composition-modules/thermal-study/high_input/input.json) 可重现。最热工况为 5.25 V、45 °C、通道 2。主稳压器输出约 225.79 mA，模型把约 0.452 W 分配到输入、输出和地三个接点。单独把一段铜宽增到 600 µm 得到 32.81 K，1000 µm 已触犯 VIN 间距。仅做一组局部加宽为 30.42 K。详见[开发试算](../output/composition-modules/thermal-study/development.json)，其中未完成独立复核的试算保留失败和 UNKNOWN。

只有结构化组合板的唯一阻断项为供电或热分析、且温升超限时，才在相同布局、叠层、负载和约束下尝试局部修复。按热单元识别实际受热引脚，复用现有平面接入、铜间距和表层空腔检查。每次加孔后重算热点，第二条平面路径必须有合法钻孔和复算收益。按热点距离对同器件供电段逐段尝试加宽，上限为声明允许的 1600 µm。最多 3 轮，每轮最多检查 48 段。重新生成测试点，复验连接、去耦和所有工况后才采纳。失败候选不覆盖原解。

[共用稳压器](../output/composition-modules/thermal-study/high_input/brief.json) 增加 1 个通孔、加宽 15 段，默认网格由 33.90 降到 29.24 K。细网格的最高温升仍达 36.97 K。[分路稳压](../output/composition-modules/thermal-study/separate/brief.json) 使用 `spi_host@1.1.0` 的 `params.external_rail="independent"`。默认值为 `shared`，旧模块保持原样。J1.3 改接 VEXT，J1.4 为公共地。增加同型号稳压器、输入和输出电容以及预载电阻，主路输入约 145.83 mA，外路输入约 81.61 mA。不能把 VEXT 与 VCC 并联。分路改变布局，初始温升 41.39 K，经 1 个通孔、24 段加宽降至 26.69 K。地脚附近 1088 次钻孔尝试没有合法位置。细网格仍有 30.38 K。

通过更换 GPIO 选择做了额外试验。PA0、PA4 占脚冲突，PA1 有 GND 表层开口。PB1、PB10、PB0 的细网格超限，制造状态分别保存在开发记录中。所有正式对照保持 PA8。

## 加厚铜箔的作用

[固定走线对照](../output/composition-modules/thermal-study/fixed-copper.json) 绑定两份插入测试点后的实际 PCB 和同一最热工况。下表单位为 K。前三个加厚对照只改铜厚，最后两行同步改变压合介质。模型中允许改变几何参数作敏感性试算，未把试算写回原设计或 CAM。

|铜厚从顶层到底层，µm|介质，µm|共用 500 µm|分路 500 µm|共用 300 / 360 µm|分路 300 / 360 µm|
|---|---|---:|---:|---:|---:|
|35 / 35 / 35 / 35|93 / 230 / 93|29.24|26.69|36.27 / 36.97|29.98 / 30.38|
|70 / 35 / 35 / 70|93 / 230 / 93|25.53|23.84|未算|未算|
|35 / 70 / 70 / 35|93 / 230 / 93|26.13|22.86|未算|未算|
|70 / 70 / 70 / 70|93 / 230 / 93|22.64|20.19|未算|未算|
|70 / 35 / 35 / 70，条目 37|93 / 130 / 93|25.35|23.68|30.26 / 30.57|26.53 / 26.25|
|70 / 70 / 70 / 70，条目 46|305 / 630 / 305|28.75|29.41|32.54 / 33.77|29.39 / 31.14|

默认热网格为 500 µm，平面细分 4。附加网格为 300 和 360 µm，平面细分 2，测试的是两种离散化的联合敏感性。250 µm 配细分 4 不整除，配细分 2 共 311040 个单元，超过 300000 的求解器上限。没有按缺失结果推断收敛。日常简报只筛默认最热工况，附加结果有任一有效温升超限就标记 FAIL，证据不足为 UNKNOWN，两个结果都在范围内也只标记 screened。

[APTPCB 层压表](https://aptpcb.com/en/pcb/multi-layer-laminated-structure)中按 L1 至 L4 识别四铜层组，37 和 46 是表中条目。条目 37 成品约 0.59 mm，条目 46 约 1.59 mm，均要求内层剩铜大于 60%。[板厂能力表](https://aptpcb.com/en/capabilities/rigid-pcb)给出 2 oz 的规则。项目沿用已有厚铜工艺筛查，同时考虑公制和英制栏、整数网格、钻刀及偏心压力。线宽和间距至少 154 µm，名义钻刀到焊盘边缘的径向余量至少 178 µm。原板独立回读是 150 / 150 µm 和 175 µm。厚铜声明因此需要重新布局布线和重新出图。板厂接单、孔壁、阻抗、刚性及器件装配适配仍需另证。
## 使用厚铜规则重新布线

同一份 `hardware_project` 的 `brief.copper_um` 从顶层到背面按 µm 指定四个数。缺省沿用 35 µm 叠层选择。显式的非标准层序必须匹配[登记数据](../library/laminate/four_heavy.json)。四层扩展记录绑定原六层数据的 SHA-256，复用同一套工艺筛查和孔径排序。仅在四层结构化组合入口开放。

|实际交付修订|供电|条目|默认温升 K|300 / 360 µm 温升 K|独立检查|
|---|---|---:|---:|---:|---|
|[2c09bceb21](../output/composition-modules/copper-study/shared/audit.json)|共用|37|29.62|32.86 / 38.08|M09 同网铜面开口 UNKNOWN，其余五项 PASS|
|[a51d445451](../output/composition-modules/copper-study/outside/audit.json)|分路|37|24.07|27.95 / 27.55|六项 PASS|
|[cef5cefe3f](../output/composition-modules/copper-study/all/audit.json)|分路|46|29.02|28.88 / 31.20|六项 PASS，温升超限|

以上各行只针对同一修订，细网格列取默认最热工况。首选继续审阅[分路加外层厚铜](../output/composition-modules/copper-study/outside/input.json)，与[分路原板](../output/composition-modules/thermal-study/separate/input.json)之间仅增加 `"copper_um":[70,35,35,70]`。58 个器件的位姿、BOM 和 37 个网络的连接相同。重新布线改变 37 个网络的线段记录，过孔从 108 个变为 106 个。加宽 23 段、增加 1 个通孔是对该次新布线中间解的局部修复。[实际收据](../output/composition-modules/copper-study/outside/package/receipt.json)绑定全部 25 个交付文件。独立回读实测图形最小线宽及间距均为 154 µm，边缘为 400 µm，三项余量都是零。钻刀、孔径、焊盘为 390 / 350 / 750 µm，名义径向余量比筛查下限多 2 µm。

[四工况细网格复算](../output/composition-modules/copper-study/outside/meshes.json)共 8 次，最高 27.946973834 K，距离上限约 2.05 K。原生求解器按交付文件再读入后，和包内最热工况的两次差值约 2.86×10⁻⁹、1.46×10⁻⁹ K。两次均未达到初始 10⁻⁹ K 的数值一致性要求，原始差值和失败标志保留。后续对照记录 10⁻⁶ K 范围内是否相符，热点坐标、层和限值判定也要相同。该容差仅用于比对浮点输出，求解器迭代停止条件和 30 K 限值未改。直接生成和详细冷算的 25 个文件及收据逐字节一致。独立回读检查输入、工况、能量分配、连接和制造输出，热复算仍来自同一求解器。

### 可复现性和费用

两次冻结的区别是第二次增加受约束的铜厚声明和四层数据。首次冻结程序为 `7afec39fa40b893f0c73356b0a032ccc6837e00a49f8ec60ade886d13eb39770`，343 份库 JSON。四次生成和三次编辑见[总表](../output/composition-modules/thermal-study/summary.json)。第二次程序为 `49d05805728b9a0374a8d8e3e9acbc616d86e12aa9c96ef3c85b5e2a2e58f1f4`，344 份库 JSON。[分路 35 µm 重算](../output/composition-modules/copper-study/baseline-replay.json)复现前一程序的相同收据和全部文件。程序及库摘要也写入[厚铜记录](../output/composition-modules/copper-study/outside/summary.json)。独立脚本冷算对比使用同一组输入。工况对照和正式生成的开销分开记录，Token 为 o200k_base 等效值。部分编译和求解同时运行，单次耗时受负载影响。

|调用|次数|输入 / 输出字节|输入 / 输出 Token|墙钟 s|独立验收 s|
|---|---:|---:|---:|---:|---:|
|原程序同一 5 V 输入拒绝|1|1719 / 446|609 / 119|34.88| |
|首次冻结，5 V 共用|1|1719 / 1762|609 / 564|73.91|2.70|
|首次冻结，5 V 分路|1|1749 / 1907|617 / 605|73.03|3.18|
|4.25 V 改 5 V，含撤销|6|3346 / 8317|1225 / 2929|297.34| |
|上述修改冷回放|1|2043 / 882|746 / 346|156.30|5.11|
|共用改分路，含撤销|6|4044 / 9363|1455 / 3269|334.61| |
|上述修改冷回放|1|2389 / 882|861 / 356|196.86|3.55|
|第二次冻结，分路 35 µm|1|1749 / 1895|617 / 605|86.86| |
|分路条目 37 简报|1|1775 / 2010|629 / 646|83.20|3.55|
|分路条目 37 详细冷算|1|1789 / 32283|633 / 12053|110.09| |
|分路条目 37 全工况细网格|8|754976 / 39490|299224 / 14917|65.76| |

修改经原有 MCP 打开、预览、提交、读差异、撤销、关闭，再从原声明 CLI 冷回放。其中更改供电采用在一笔事务内移除旧控制器声明并按同一 ID 加回新版控制器。改变输入电压不改变 BOM 或网络连接，分路仅增加 C13、C14、R7、U3，影响 GND、VCC、VEXT、VIN。每次冷算的交付文件都与直接生成相符，分支收据另含父修订和操作记录。

[10 K 反例](../output/composition-modules/thermal-study/lower_limit/brief.json)在三轮尝试后拒绝且未输出审阅包。原 12 个组合反例、两组各 9 个热与供电篡改反例、[5 个不合法铜厚声明](../output/composition-modules/copper-study/controls.json)分别拒绝。厚铜每板 29 个制造反例包含减小线宽和间距、减小过孔焊盘、错配铜厚及虚报候选数量。两层模块[定向回归](../output/composition-modules/thermal-study/regression.json)对照 12 个直接修订、7 个编辑修订和 26 个拒绝，均与上次一致。10 个引脚组合只有 6 个通过，保留其他尝试。

### 本地复验

在仓库根目录执行。沿用本项目的 Python 验证依赖。输出路径使用尚不存在的目录。程序按开发构建设置编译，未执行正式 Windows 便携发布。

```powershell
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = 'build/gerberparser;build/em19/independent;experiments'
$env:CARGO_PROFILE_RELEASE_LTO = 'false'
$env:CARGO_PROFILE_RELEASE_CODEGEN_UNITS = '64'
$env:CARGO_PROFILE_RELEASE_INCREMENTAL = 'true'
$env:CARGO_PROFILE_RELEASE_OPT_LEVEL = '2'
cargo build --locked --offline --release --jobs 4 --target-dir target/composition
$exe = 'target/composition/release/aieda.exe'
$lab = 'output/composition-modules'
& $exe hdi "$lab/copper-study/outside/input.json" --out build/repeat-outer
python -B experiments/composition.py --audit build/repeat-outer --exe $exe
python -B experiments/composition.py --audit-edit "$lab/thermal-study/separate"
python -B experiments/composition.py --modules --with-can --exe $exe --out build/repeat-supply
python -B experiments/composition.py --modules --exe $exe --out build/repeat-leaves
python -B -c "from pathlib import Path; from module_trials import replay_copper; print(replay_copper(Path('target/composition/release/aieda.exe').resolve(), Path('output/composition-modules/thermal-study')))"
```

用同目录的 `shared/input.json` 和 `all/input.json` 替换 `outside/input.json` 可分别复验共用稳压器和全厚铜。单独使用 `--audit` 只跑回读。附带 `--exe` 时，对含热筛查记录的板额外跑全部工况。固定铜层的 [18 次重放](../output/composition-modules/thermal-study/copper-replay.json)校验各次输入摘要、热平衡和热点。较早版本的拒绝对照可给 `--modules --with-can` 追加 `--before` 及原程序路径。

复用层级编译、供电分路、平面接入、厚铜工艺筛查、DFT、CAM 及独立回读。通用 Rust 实现和测试 12 个文件增加 777 行、删除 28 行，实验与回读 7 个文件增加 656 行、删除 38 行，版本化模块和叠层数据 3 个文件增加 213 行。按具体板名新增专用代码 0 行。fmt、Clippy 全目标零警告，锁定离线测试 730 通过、0 失败、1 忽略。

以上均为开发试验。冻结公开十题仍为 L3 6/10，完整修改回滚证据 2 块。保留 USB、BGA、综合板制造证据缺口及 DDR 未连通记录。盲题保持封存。没有新增 L4、实物验证或认证结论。
