# 0.54 复验与四层 MCU 第 4 轮

[冻结合同](acceptance-v1.md) · [首板登记](first-board-050.md) · [上次记录](validation-053.md) · [本轮算法](project-054.md)

## 判定范围

历史失败、公开原题重建和独立封存题分别计数。以同一份最终原理图、端子、板和铜进行六组验收。原题文本、板框、150 µm 线宽与间距、成品孔下限、30 K 温升、3% 压降、8 逻辑核、8192 MiB、1800 秒及零人工编辑限制沿用原合同。封存题只核对登记与合成反例，未揭盲。软件合同与生产、实物、认证分列，后三项未知。

[当前十题](../output/v0.54.0/current_public.json) · [旧入口](../output/v0.54.0/briefs/matrix.json) · [整板判定](../output/v0.54.0/project54/contract.json) · [发布证据](../output/v0.54.0/validation.json)

十题 0 PASS、6 FAIL、4 UNKNOWN、0 UNSUPPORTED。第 2 题 UNKNOWN，合同第 1、5、6 组 PASS，第 2、3、4 组 UNKNOWN。M01 和 M10–M14 通过。M02–M09 均缺证，期初 8、解决 0、新增 0、剩余 8。硬失败和未支持各为 0。未通过的工程继续保留，`contract.json` 根文件是历史 0.51 工程的 FAIL，不能替代本轮第 2 题结果。另见 [40 项篡改](../output/v0.54.0/project54/controls.json)与 [16 项电源及铜面反例](../output/v0.54.0/project54/assurance.json)。

## 同一设计的证据

[独立冷启动](../output/v0.54.0/project54/cold/cold.json) · [原题](../output/v0.54.0/project54/cold/initial/input.json) · [搜索与候选回执](../output/v0.54.0/project54/cold/initial/package/receipt.json) · [可编辑板源](../output/v0.54.0/project54/cold/initial/package/source.json) · [装配图](../output/v0.54.0/project54/cold/initial/package/assembly.svg)

Windows x64 从原题分别执行 269.847 和 219.100 秒，进程 CPU 时间 253.391 和 213.375 秒，峰值工作集 142204928 和 143204352 B。均使用 8 个逻辑核，未调用外部 AI，人工布线和补坐标均为零。单次详细请求 934 B，返回 206237 B，按本地分词估算为 306 和 77554 个 Token。两次交付文件逐字节一致，CLI 回答的计时字段有差异。

- 修订 `92a634ad1fd9eb9fca9d1c8d60ed78751836980aa20fdca3bbb11594c9a03d8d`，铜摘要 `10ac039f83c3b2b2f507db80856f847a737a971509ef9a72461d342aedfdc657`。四层 54 × 40 mm，37 件、20/20 网、138 端子、29 NC、278 段、59 过孔，81 个孔，原理图 3 页。

- M02、M03 按 37 个实际料号实例和 138 个端子核对。五个排针的配对及多触点条件与 MCU 实际额定条件仍缺少保证。VCC 的 14 条和 VEXT 的 1 条输出支路缺少上界。VCC 已知小计约 19.400 mA，压力约 130.732 mA。VEXT 压力约 81.569 mA。以上均不能证明同时工作的最大需求。
- M04 保留初始端序问题及首次修复失败。开发候选 `8b4fcc66` 新增的热过孔绕开模拟供电脚，500/400 µm 声明样本分别为 −4.360/−4.340 µV。收紧源端和受控端绕行规则后，再从头生成，独立核对走线图及矩阵必经性。表面铜、热路径或负载改变后旧评估失效。
- M05 选功耗最高的工况，在 200 µm、7 W/(m²·K) 条件下对每次导热修复复查。额外的 6 W/(m²·K) 灵敏度试验仍有反例。不得从保留工况推断任意环境或封装结温。
- M06、M07 重排晶振负载电容。OSCOUT 对电源铜的间距由 193.198 µm 提升至 555.696 µm。重新复核晶体负载、起振及驱动，缺少装配后的保证。400000 Hz 计数器、约 400022 Hz 理想边沿上界与约 393196 Hz 有限边沿模型分别记录。不能据此证明 400 kHz 实际服务率。
- M08 在实际供电与回流矩阵上复算复位和启动偏置。静态余量不能证明开关动态、对端驱动条件或复位脉宽。
- M09 修复 C9.1 附近同网封闭缝，局部铜线增加 58 µm。最终外层铜按板面积和较密层面积两种分母复查。成品孔与钻刀的公差含义不同，排针插装也缺少公差保证。标准假设下最差焊环差额约 −28.21 µm。名义 DRC 通过不解除这些问题。

[500 µm](../output/v0.54.0/project54/500/report.json) 和 [400 µm](../output/v0.54.0/project54/400/report.json) 的电源和回流联合矩阵均确认模拟电源端是唯一进电必经点。声明分配最小端差分别 +66.1464 和 +66.0548 µV，独立分流下界 0 µV，供电余量分别 43.1602 和 43.1616 mV。KCL 残差均小于 2 × 10⁻¹⁰ A，独立端差与求解器最大差异小于 0.000001 µV。唯一进电的结论只适用于无反灌的正电导模型。端子真实负载、稳压误差和矩阵绝对误差尚未闭合。

[弱对流](../output/v0.54.0/project54/exposure/summary.json) 的 200 µm 最坏温升经两轮修复从 31.5634 降至 31.3854 和 28.9871 K。250 µm 为 29.5907 K，两网格差 0.6036 K，超过较弱的 0.4093 K 余量。[偏置核对](../output/v0.54.0/project54/audit/mcu_io.json) 使用 ±50 mV 的地差压力，两个网格求得的有符号差值落在 −6.136 至 +0.033 mV 之间。0.54 的稳压精度、热网格资格仍依赖未具备的证明字段，尚不能独立签发这两项正向结论。

## 跨平台验证

[ARM64 各独立作业](../output/v0.54.0/independent/secondary.json) · [同题交付逐文件比较](../output/v0.54.0/independent/portable.json)

同一离线 Rust 构建复用于固定板及本次同题重建。固定板跑 12 个供电测试、18 组压降和 7 组温升。Windows 计分过程没有使用 ARM64 输出。独立作业回传后逐文件核对摘要。另行记录以下结果。

- B 组 400 µm 四分成功导出并复核矩阵，250 µm 四分因不是整数微米被拒。400 µm 五分超过导出节点预算，250 µm 五分超过局部网格预算，三项拒绝原样保留。另算不导出矩阵的 400 µm 五分和 250 µm 二分，控制器压降分别 6.33696 和 6.33916 mV。两次摘要均不计为独立矩阵验证。
- C 组 200 µm、换热系数 6 W/(m²·K) 温升 31.76456 K，超限 1.76456 K。7 W/(m²·K) 时两种细化分别为 28.98711 和 28.98683 K，250 µm 同条件为 29.59075 K。8 与 9 W/(m²·K) 的 200 µm 结果为 26.90378 和 25.28312 K。

Linux ARM64 复用公开题离线构建，24 个交付条目相同。回执有两处未选候选的时间裕量浮点末位不同，最大绝对差 1.14 × 10⁻¹³ ns。板、修订、实际原理图与制造文件一致。ARM64 对照没有替代 Windows 回滚和预算验收，也没有验证所有最新 Python 检查器。

## 同机性能

[交替测量的 420 条样本](../output/v0.54.0/paired.json)。35 板每个预算交替运行三轮，每格时间为每轮 35 板合计的中位数，单位秒。峰值为采样到的单进程最大工作集，单位 B。

|预算|0.53 搜索|0.54 搜索|0.53 冷跑|0.54 冷跑|0.53 峰值|0.54 峰值|
|---|---:|---:|---:|---:|---:|---:|
|1200|1.229193|1.220465|2.341691|2.224456|27938816|39309312|
|20000|1.907414|2.009308|2.965851|3.093807|27959296|39292928|

全部走线摘要一致。低预算搜索中位数下降约 0.71%，高预算上升约 5.34%。两档峰值分别增加约 11.37 MB、11.33 MB。同期有编译和回归，短时差异不足以判断稳定加速。

## 回归与重建

- Debug 与 Release 均 461 个通过，1 个长测试默认忽略。单独运行该消融测试通过，耗时 272.55 秒。历史 `reference_legacy_replay` 两种配置均通过。新增 29 项 Python 定向测试通过。五组独立盲题封存检查与合成反例通过，未揭盲。保留原 1585 项验证、1080 条样本和旧失败。
- 每网 1200 和 20000 两档均 35/35 板、6220/6220 网。展开量 1851716 和 2665069，长度 39773102 和 39516822 µm，过孔 6236 和 6248。供电树 20 例中 19 例不变，保留差异与失败。详见[汇总](../output/v0.54.0/validation.json)。
- [局部重放](../output/v0.54.0/project54/branch/summary.json)只改变 GND 和 VCC，18 网保持，保留 275/278 段，增加 6 段，没有移动过孔。冷重放 211.153 秒，与增量一致，拒绝非法修改且回滚恢复原设计。
- [独立构建](../output/v0.54.0/rebuild.json)的 PE 有 24 字节差异，时间戳与 CodeView 标识归一后相同，代码段逐字节一致。发行程序 21964800 B，SHA-256 为 `7f3157c815e598966fd719fc7c010460678484750e384069bde427155d69d6f4`。首次汇总时缺少预期的 test.log 文件，保留原日志并将同轮 debug-all.log 原样复制到约定位置后重新执行完整 gate。


从干净验证目录执行。历史基准需要原版可执行文件、独立数值库及制造文件解析器。按[上一版](validation-053.md)配置历史程序路径、验证变量和 Python 路径，新增 `AIEDA_053` 指向已校验的 0.53 程序，`CHECK29` 使用 `build/s54/replay`，`CHECK31` 和 `ENDPOINTS30_OUT` 使用 `build/s54/results`，`COPPER31_OUT` 使用该目录的 `rc.json`。运行时的便携包无需这些测试依赖。

~~~powershell
cargo fmt --all --check
cargo clippy --all-targets --locked --offline -- -D warnings
New-Item -ItemType Directory -Force build/s54
cargo test --locked --offline *>build/s54/test.log
cargo test --release --locked --offline -j 1 *>build/s54/release.log
cargo build --release --locked --offline -j 1
$env:AIEDA_LIBRARY = (Resolve-Path library).Path
$env:AIEDA_EXE = (Resolve-Path target/release/aieda.exe).Path
$env:AIEDA_PACKAGE_EXE = $env:AIEDA_EXE
python -B experiments/holdout_v1.py check
python -B experiments/holdout_v1.py self-test
python -B experiments/release_054.py all
python -B experiments/contract_051.py --results build/s54/results --out build/s54/results/contract.json
python -B experiments/paired_045.py --before $env:AIEDA_053 --current $env:AIEDA_EXE --out build/s54/results/paired.json
cargo build --release --locked --offline -j 1 --target-dir build/s54/rebuilt
python -B experiments/pe_compare_046.py --shipping $env:AIEDA_EXE --rebuild build/s54/rebuilt/release/aieda.exe --out build/s54/results/rebuild.json
python -B experiments/portable.py
~~~
