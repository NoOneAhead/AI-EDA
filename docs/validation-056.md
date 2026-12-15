# 0.56 复验与四层 MCU 第 6 轮

[冻结合同](acceptance-v1.md) · [上版](validation-055.md) · [算法与使用方法](project-056.md) · [十题](../output/v0.56.0/current_public.json) · [本轮首板](../output/v0.56.0/project56/contract.json)

## 同一板的六组门槛

公开题保持 0/10，6 FAIL、4 UNKNOWN。第 2 题仍为 UNKNOWN。第 1、4、5、6 组通过，第 2、3 组缺证据。首板期初 0 个硬失败、7 个未知项、0 个未支持，本轮均无新增或消除。五题独立封存，未计算盲测通过率。未采购、送厂、上电或认证。

[原始输入](../examples/acceptance/hardware-project.json) SHA-256 为 `c30fc36f9b097accac0ad440544823ea6b8cfa8894adab764c3ad040c132d059`。Windows x64 程序为 `98b42b041db4c279034d0b9e44c35b9fdf14b199a98fba27dbf7ac2030c533c8`。两次跨进程冷启动耗时 237.555 和 210.283 秒，工作集峰值 141463552 和 141844480 B。8 个逻辑核、1800 秒、8192 MiB、零手工编辑。命令回复仅耗时不同。24 项交付物及[回执](../output/v0.56.0/project56/cold/initial/package/receipt.json)的字节摘要相等。37 件、138 焊盘、32 NC、20 网全通、297 段、71 个布线孔。相对上版多了 20 段，器件、板键和过孔数不变。

- 修订 `85b73d59b5f38810dd1fb457f2031eec32ae605b04da1114a3d20771b1a89772`。板键 `b325c28c3ffb0cd7675b970284478b1358520cd01114370086d07cb72adb7b4d`。线路 `762c7386e1e7daf479783513dbc110fec7aea36ebcb6ca7e380c404adc07c799`。各项判断绑定完整修订，板键本身不能区分本轮和上轮的线路。
- M02 [器件额定](../output/v0.56.0/project56/audit/electrical.json)剩 5 个排针及 MCU。核对 22 个排针端子。校正尺寸基准后，对配板间距按当前假设推得 [12305, 12795) µm，比旧压力窗口窄 150 µm。未证实实际插座、同时负载、接触温度或热降额。
- M03 [负载](../output/v0.56.0/project56/physical/leakage.json)仍有 12 个输出支路缺工作上界。10 只 MLCC、SWD 参考和 MCU 供电组分列。电容绝缘试验、芯片绝对压力、HSE 旁路测试及外接晶体典型电流各有适用条件。未把复位电容再算作一条正电源直连负载。
- M04 [两档电源](../output/v0.56.0/project56/loads.json)的节点数为 66102 和 96865，电流残差 1.15×10⁻¹⁰ 和 1.30×10⁻¹⁰ A。供电必经点和受控端的正负差由独立矩阵复算。两个网格均证明受控端是供电必经点，声明样本最小端差 +54.103 和 +54.207 µV，较上轮各低约 0.004 µV。不能推出全部工况的稳压、起动和时序都合格。 四组[替代电源](../output/v0.56.0/project56/physical/alternate.json)从新网表出发，各 146 焊盘、34 NC，分别打通 16、16、17、17 网。地脚下孔、输入供电及信号受阻，部分旁路超过 4 mm。候选全部保留在原失败状态，未迁移上版额定、布线或压降结果。
- M05 的投影和换热分歧见下表。M06 在给定寄生及跨导压力下，同一晶体将 15/15 pF 换为 16/13 pF 后，负载最坏偏差从 0.3935 降至 0.2132 pF，条件增益下界也从 5.258 降至 5.116。互耦取 3 pF 且跨导取 20 mS 时没有通过筛选的替换。未更换实装物料。见[双电容搜索](../output/v0.56.0/project56/physical/mounted_pressure.json)。
- M07 [时钟服务](../output/v0.56.0/project56/physical/service.json)保留早期理想计数约 −22 Hz、被动边沿防超速约 +6804 Hz 和有限边沿工况距目标约 −23331 Hz 三种结果。120 pF 下上升时间与能否保证 400 kHz 服务分别验证。M08 [偏置复核](../output/v0.56.0/project56/physical/contacts.json)包含 6144 组静态角点。仍缺开关局部环境、启动设置、复位动态、对端、调试器和双串口同时工作证据。
- M09–M11 的[工艺](../output/v0.56.0/project56/audit/mcu_factory.json)、装配标记和探针复验基于最终板。外层两面铜面积之差相对于铜量较多的一面为 0.002735%，高于上一版的 0.000971%。M12 [分支修改](../output/v0.56.0/project56/branch/summary.json)只改变 GND 与 VCC，保留 18 网和 294/297 段，新增 6 段，过孔位置未变。局部计算 3166 µs，含校验的提交耗时 19.880 秒，独立重放 183.334 秒，修改结果一致。拒绝无效修改并逐项校验撤销。

## 温升与独立复查

下表列出两平台共同计算的 14 组温升，单位 K。网格标注为热网格的基准节距，局部细分另外计算。最大允许温升 30 K。表中的空缺表示两端未共同计算。叠层、功率和环境固定，换热系数 h 的单位为 W/(m²·K)。

|热源和铜模型|h|500 µm|250 µm|200 µm|
|---|---:|---:|---:|---:|
|点热源|7|25.897|26.655|27.679|
|焊盘面积|7|31.408|31.182|27.689|
|分片铜|7|26.579|28.047|28.265|
|过孔与焊盘局部细化|7|26.503|26.704|26.748|
|分片铜|6|—|—|31.061|
|过孔与焊盘局部细化|6|—|—|29.552|

- 7 W/(m²·K) 下 200 µm 分片铜压力温升较上一版下降 0.875 K。粗网格焊盘投影两次超限，点模型最后一步变化大于前一步。h 降到 6 时，局部细化与分片铜分居 30 K 两侧，保留超限。数值收敛与实际换热有不同的证据要求。
- [局部网格](../output/v0.56.0/project56/physical/mesh.json)在 h 为 7 时有 174472、214172、275248 个节点，三次热峰值跨度 0.245 K。另用 [8×6 mm 四层小板](../output/v0.56.0/project56/coupon.json)在五档网格独立重组稀疏系统。原生全场与 SciPy 最大差 2.739×10⁻⁶ K 以内，16 项反例被拒绝。 在 [开关覆盖区域](../output/v0.56.0/project56/physical/temperature.json)另做 6 组 Windows 复验，S1、S2 覆盖区板面温度最高分别为 66.291 和 64.791 °C，不能代替空气温度。h 为 6 时，500、250、200 µm 分片铜分别为 29.374、30.826、31.061 K，其中后两项超限。200 µm 与上表重复，250 µm 为表外新增超限。h 为 7 且平面二分时三档分别为 26.579、28.046、28.265 K。
- [ARM64 分组](../output/v0.56.0/independent/secondary.json)只用于独立复核。一次构建 453.628 秒，公开第 2 题重建一次 164.614 秒。复用该构建的 5 个作业按 2、4、6、4、8 核分配给替代供电、压降、热、时钟、固定样本回归，核集合互斥，最多 24 核。工作进程与数值库线程计入作业配额。固定 0.52 板完成 14 项测试、18 组压降、7 组温升。正式计时取 Windows。
- [跨平台交付比较](../output/v0.56.0/independent/portable.json)中两侧回执均为 `eadc427243572b709357873d0afee3127aaa7b24e1399ba2212e51424b4aab39`。400 µm 的电源请求和返回矩阵字节一致。[热与电源对照](../output/v0.56.0/independent/projections.json)涵盖表中 14 组，最大温升差 8.46×10⁻⁸ K 以内，最大端子电压差 1.28×10⁻¹³ V 以内，三项超限判定一致。独立计算的迭代次数可能不同。两档晶体压力响应及四组供电替换布局的 JSON 解码后相同。这些差值衡量跨平台复现，不能作为实物测量精度。

## 性能与回归

[420 次交替运行](../output/v0.56.0/paired.json)每档每轮 35 板，各跑三轮。搜索和冷跑均为合计秒数的中位数。工作集为单次采样峰值，单位 B。每对走线散列相同。

|预算|0.55 搜索|0.56 搜索|0.55 冷跑|0.56 冷跑|0.55 峰值|0.56 峰值|
|---|---:|---:|---:|---:|---:|---:|
|1200|0.847506|0.861312|1.546408|1.541248|27852800|28745728|
|20000|1.491114|1.513523|2.211563|2.196909|27860992|28864512|

搜索分别慢约 1.63% 和 1.50%，冷跑合计略有降低。测量时有并行编译及回归。冻结 35 板的两个预算均 35/35、6220/6220 网，分别展开 1851716、2665069 次。保留 1585 项历史回归和 1080 条加厚样本的原始判定。

- Debug 和 Release 均 491 通过，`reference_legacy_replay` 均通过。[长消融](../output/v0.56.0/ablation.json)单跑 Debug 340.14 秒，Release 36.55 秒。额外做的整文件散列检查最初报差异，逐字段核对后仅 4 个 search_us 值变化。三次实跑分别保留计时，核对相同输入、阈值、展开、拆线和未通网络。没有用不同编译档位的耗时计算提速。
- [Windows 程序重建](../output/v0.56.0/rebuild.json)差异 24 字节，均属于允许变化的时间戳和 CodeView GUID，代码段摘要相同。两次越界篡改均被拒绝。程序从 22186496 B 增至 22668800 B。
- 第一次汇总失败。共用 0.55 的验收函数时误改了反例错误码，原先启动的进程仍持有错误字符串。恢复 `E_PROJECTION` 后在新进程执行 `python -B experiments/release_056.py gate`。相同 59 项拒绝中有 23 项命中此错误码，保留原门槛。重算正式合同、篡改检查、工艺和十题汇总。另行复算的 [0.51 恢复样本](../output/v0.56.0/contract.json)仍为 FAIL，不能与自主项目的合同互换。

## 独立证据与复验命令

归档包括首板矩阵、热响应、全量控制器文件、拒绝证据及精选历史摘要。全量回归的文件清单还引用本地复算时生成的中间结果。用 [ablation_056.py](../experiments/ablation_056.py) 的 `--previous`、`--debug` 与 `--release` 指向三份包含 `ablation-input.json` 和 `ablation-result.json` 的目录，另给新的 `--out` 路径。单跑长测试时，以独立工作目录的 `build/s29` 放入同一冻结输入，运行两档测试程序并指定 `--ignored --exact hdi::route::flow::tests::legacy_gate_ablation`。

在新的构建与结果目录中执行。按[前一版](validation-055.md)准备历史引擎、验证依赖和路径，新增 `AIEDA_055` 指向校验过的 0.55 程序。将 `CHECK29` 改为 `build/s56/replay`，`CHECK31` 和 `ENDPOINTS30_OUT` 改为 `build/s56/results`，`COPPER31_OUT` 指向其 `rc.json`。校验脚本保留断言，允许独立复核使用数值库，便携内核运行时不依赖这些库。

~~~powershell
cargo fmt --all -- --check
cargo clippy --all-targets --locked --offline -- -D warnings
cargo test --locked --offline -j 2 -- --test-threads=5
cargo test --release --locked --offline -j 1 -- --test-threads=5
cargo build --release --locked --offline -j 1
$env:AIEDA_LIBRARY = (Resolve-Path library).Path
$env:AIEDA_EXE = (Resolve-Path target/release/aieda.exe).Path
$env:AIEDA_PACKAGE_EXE = $env:AIEDA_EXE
python -B experiments/test_ablation_056.py
python -B experiments/holdout_v1.py check
python -B experiments/holdout_v1.py self-test
python -B experiments/release_056.py all
python -B experiments/contract_051.py --results build/s56/results --out build/s56/results/contract.json
python -B experiments/paired_045.py --before $env:AIEDA_055 --current $env:AIEDA_EXE --out build/s56/results/paired.json
cargo build --release --locked --offline -j 1 --target-dir build/s56/rebuilt
python -B experiments/pe_compare_046.py --shipping $env:AIEDA_EXE --rebuild build/s56/rebuilt/release/aieda.exe --out build/s56/results/rebuild.json
python -B experiments/portable.py
~~~
