# 0.32 工程验证与接口

基线 f049147。Rust 内核和库分别见 028f303、6ea9b1e。本次采用结构化需求，未部署外部 EDA、仿真或 GUI 后端。无新增运行时依赖。

## 公开第 5 类

原文见 [public.json](../examples/acceptance/public.json)。[USB 输入](../examples/acceptance/usb.json) 明确给出设计者另选的 115200 波特、限长、布线预算、90 Ω ±10% 与假设材料角点。采用无 PD 总线供电全速设备，逻辑 UART 无硬件流控、无对外供电。接口侧数据两路和 VBUS 有保护器件。CC 独立下拉，未评估额外 CC 保护。两种方向均有物理支路，未模拟完整连接器、线缆、引脚和钳位。

### 可编辑数据与算法

CLI 用 `hdi`，MCP 使用现有 `hdi` 主题及 `query` 字段。`op=usb_uart` 的 `stage` 可取 `netlist`、`place`、`route`。默认精简输出，`detail=true` 返回物料、网络、显式悬空列表、PCB 和阶段结果。原理图由网络到端子表表达，暂缺该格式的图形原理图导出。`netlist` 另附布局设置，可作为 `arrange` 输入。`route` 另附 `result.routes`，以 `op=check` 配合 `board`、`routes` 和 `link` 可重验电气限值。`ok` 只指所请求阶段，`qualified`、`measured` 始终为假。未完成或截面失败时 `cam=false`。本版 `usb_uart` 接口不接受任意中文句式、坐标或预布线。

1. 从有字节摘要的 [器件表](../library/usb_parts/parts.json) 按供电、工作点、材料和本地加工间隙进行预筛。GCT 定位孔壁至铜仅 175.100 µm，原 250 µm 要求未满足。QFN24 外扩后转角阻焊桥 7.071 µm，低于 80 µm。选择纯表贴插座和 QFN28，后者正好 80 µm。引脚按封装序号唯一分配，漏脚、重复、NC 被接入都会拒绝。TI DCK 和 DYA 非阻焊限定外扩分别按上限 70 和 50 µm 设计。裸露焊盘矩形包络、四个钢网方窗，未还原倒角。实装公差未知。
2. 先从连接关系约束去耦、保护器件、板边和通道。对高扇出电源网比较计入与省略其布局代价两种假设。按原指定叠层重新编译每个布局并完整走线。若双端 UART 网络失败，取桥端真实焊盘投影和排针庭院，缩紧该端子的沿边窗口再试排。所有结果均是 44 × 30 mm 四层、L2 地、外铜 18 µm、介质 80/568/80 µm，线宽 152 µm、铜间隙下限 150 µm。钻刀、成品孔和焊盘为 340/300/600 µm，成品最小 250 µm。`board.through_um` 与 `min_finished_um` 随板保存并在读回验证，未声明时保留历史策略。
3. 原始工程研究限值每极累计支线 4 mm，探索条件改为 8 mm，未更改引脚、工艺、主干定义、偏斜或搜索预算。限长采用几何检查，截面和传播估计只针对主干。每个候选单网预算 30000，布局试探上限 600000，换布局按新候选重新计费。这两份结果都没有计入冻结盲测。

|工况|三次连通数，分母 15|第三次扩展数|过孔|总线长|精简 / 详细字节|单次端到端秒|
|---|---|---|---|---|---|---|
|[4 mm](../output/v0.32.0/original/brief.json)|12、12、13|49750|33|205.663 mm，缺 DP、DM|1302 / 68850|1.101|
|[8 mm](../output/v0.32.0/exploration/brief.json)|12、14、15|53873|39|241.722 mm|1269 / 76298|1.367|

测量为同时有其他 CI 工作的墙钟单次观测，含子进程和输出，不能推算稳定吞吐。两种输入紧凑 JSON 各 527 字节。布局试探分别为 568502、391885、390955。原案输出最后一条失败诊断，DP 支线 4404 µm 已超预算，不能据此断言物理不可行。8 mm 案 DP、DM 支线实际 4704、5247 µm，主干各 9913 µm，其中 6917 µm 为平行耦合段。角点差分阻抗 84.903 至 92.519 Ω，最大估算时延 56.825 ps，主干偏斜 0 ps。偏斜不含分支负载。名义截面将网格步距减半后变化 0.699%，同一求解器的灵敏度不代表实际阻抗误差。

### 证据和缺口

- [装配检查](../output/v0.32.0/exploration/audit.json) 独立核对 18 件、79 个端子、17 个明确悬空、15 网、28 个拒绝用例。最坏高门限处检测分压驱动裕量估算 13.506 µA。115200 波特桥与上拉典型合计 9.7 mA，缺整板最大值，90 mA 上限保持未知。
- [工程汇总](../output/v0.32.0/usb.json) 包括独立 Gerber、钻孔、装配一致性和铜连通性读回，13 文件、148 铜岛、39 孔。修改孔径、钻刀、最小孔径、支线、介质或阻抗共 6 种错误均被发现。仅 [8 mm 研究案](../output/v0.32.0/exploration/cam/manifest.json) 有 CAM。板级温升、压降、可测性、供应状态、真实阻抗、USB 合规与制造资格均未闭合。
- [11 组差分或接口试片](../output/v0.32.0/link.json) 分开保留几何、预算与电气结果，均独立回读，截面细化最大变化 0.796%。[两组无坐标布局](../output/v0.32.0/arrange/summary.json) 均重复一致并复核钻孔。详见[几何约束](arrange-032.md)、[差分模型](link-032.md)和[器件边界](usb-parts-032.md)。

## 复现

遵循 [上一版环境](validation-031.md)，历史程序及原始输入不变。PowerShell 7 下先准备空输出目录，设置 `AIEDA_LIBRARY`、`AIEDA_028`、`AIEDA_029` 和 Python 依赖。`routing_029.py prepare` 生成门限对照输入。单独的 ignored 测试应在隔离目录运行，复制相同的 `build/s29/ablation-input.json`，避免覆盖原始结果。

~~~powershell
cargo fmt --all -- --check
cargo clippy --all-targets --locked -- -D warnings
cargo test --locked *>build/s32/test.log
cargo build --locked --release --target-dir build/s29/prod
cargo test --locked --release --target-dir build/s29/prod *>build/s32/release.log
$env:AIEDA_EXE=(Resolve-Path build/s29/prod/release/aieda.exe).Path
$w=(Resolve-Path build/s32).Path
$line=(Select-String 'Running unittests' "$w/release.log" | Select-Object -First 1).Line
if ($line -notmatch '\((.*aieda-.*\.exe)\)') {throw 'test binary'}
$test=(Resolve-Path $Matches[1]).Path
New-Item -ItemType Directory -Force "$w/isolated/build/s29" | Out-Null
Copy-Item build/s29/ablation-input.json "$w/isolated/build/s29"
Push-Location "$w/isolated"
try {& $test --ignored legacy_gate_ablation *> "$w/ablation.log"} finally {Pop-Location}
python experiments/verify_032.py all
$env:AIEDA_PACKAGE_EXE=$env:AIEDA_EXE
python experiments/portable.py
~~~

`current` 单跑本轮，`gate` 复核所有已生成证据。

## 回归与发布依据

[验证清单](../output/v0.32.0/validation.json)绑定 Windows x64 程序摘要 `1e04bcc11a18691fc6b7f28739e94897bab7025ad136e861628ffaa558425e31`。Debug 和 Release 各通过 259 项，另在隔离目录通过 1 项旧拆线门限对照。Clippy 严格模式和格式检查通过。首次启动全量 Debug 时同目录程序正被专项测试占用，Windows 拒绝替换可执行文件，分开执行后完成全部测试。

35 板在 1200、20000 两档下各 6220/6220 网络全通，逐项与冻结的 0.29 路径摘要一致，分别 6236 和 6248 孔。8 个扩展输入保持连通，11 个固定端点样本中 IO55 仍缺 1 网。历史 1585 项断言通过，4 组 513 个故障用例结果保持原状，1080 个采样条件中联合通过仍为 266。只执行独立样本承诺和评分负例测试，未读取隐藏输入。
