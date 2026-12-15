# 0.57 复验与四层 MCU 第 7 轮

[冻结合同](acceptance-v1.md) · [上版](validation-056.md) · [使用方法](project-057.md) · [十题](../output/v0.57.0/current_public.json) · [首板](../output/v0.57.0/project57/contract.json)

## 同一修订的六组判定

公开题端到端 0/10，6 FAIL、4 UNKNOWN。第 2 题保持 UNKNOWN，组 1、4、5、6 通过，组 2、3 缺证据。期初与期末均为 0 个硬失败、7 个证据不足、0 个未支持。五题独立封存，未揭盲，未计算盲测通过率。没有生产、实测或认证。

[原始需求](../examples/acceptance/hardware-project.json) 摘要 `c30fc36f9b097accac0ad440544823ea6b8cfa8894adab764c3ad040c132d059`。Windows x64 引擎 `656c11714dc377bf85794483c5d56fb583ae976cfc0f99ca85f45e862eeb0be2`。[冷启动](../output/v0.57.0/project57/cold/cold.json)限定 8 个逻辑核、1800 秒、8192 MiB、手工编辑 0 次。

|进程|墙钟秒|CPU 秒|峰值工作集 B|请求/回复 B|输入/输出 Token|
|---|---:|---:|---:|---:|---:|
|首次|276.333|269.406|141053952|934 / 213779|306 / 80232|
|复建|199.891|196.703|141393920|934 / 213779|306 / 80232|

两次 [交付回执](../output/v0.57.0/project57/cold/initial/package/receipt.json) 和全部 24 个载荷的字节一致。修订 `85b73d59b5f38810dd1fb457f2031eec32ae605b04da1114a3d20771b1a89772`，板键 `b325c28c3ffb0cd7675b970284478b1358520cd01114370086d07cb72adb7b4d`，布线 `762c7386e1e7daf479783513dbc110fec7aea36ebcb6ca7e380c404adc07c799`。与 0.56 主板相同。37 件、138 焊盘、32 NC、20/20 网、297 段、71 个布线孔。冷启动计时含自主生成，独立验证和开发搜索分开记录。

- M01、M09–M14 在同一修订复核。主板独立检查包括网表、BOM、NC、Gerber、钻孔、贴装、极性及可测性。[修改与回滚](../output/v0.57.0/project57/branch/summary.json)只改变 VCC、GND，18 个网和 294/297 个原线段保留，新增 6 段，没有移动过孔。记录的局部操作 2876 µs，完整提交 17.774 秒，修改方案的冷重放 201.64 秒。这几个口径的工作内容不同。
- M02 仍有 5 只排针与 MCU 的应用级待证。器件检索和引脚映射已经完成。[配对](../output/v0.57.0/project57/physical/interface.json)未证明实际对接、全触点同时载流和接触温度。[替代排针](header-bank-057.md)未装上主板。当前程序按器件卡中待证条件逐件阻断，尚不能用新的应用证据自动清除全部待证项。
- M03 的 12 项上界缺口为 10 个直接并接的 MLCC、SWD 参考取流和 MCU 联合工作电流。[按温区选择探针](probe-057.md)给出 50 µA 条件上界，剩余 11 项仍无保证，原工程未绑定附件。[输入限流](limiter-057.md)无法证明真实工作需求，未装入保护开关。
- M04 [供电电位](../output/v0.57.0/project57/loads.json)在 500 和 400 µm 的矩阵含 66102 和 96865 个节点，电流残差 1.15×10⁻¹⁰ 与 1.30×10⁻¹⁰ A。声明样本的最小 VDDA 端差分别为 +54.103 和 +54.207 µV。启动时序、全工况电流与独立数值误差仍不充分。受控端为必经点的结论仅限声明的无源稳态模型。
- M05 的热响应有显著模型分歧，见下表。M06 未证明晶体起振、驱动和实际安装寄生。[时钟联合复核](clock-replay-057.md)保留七版历史及本轮新生成源的审查，包含 16、10、18、25 项反例。M07 标称计数防超速裕量约 −22 Hz、无源释放假设下约 +6804 Hz、有限边沿触达裕量约 −23331 Hz。[外部供时的单字节检查](clock-target-057.md)不能证明持续运行。M08 静态偏置结果无法覆盖复位、启动、开关弹跳、对端与多接口同时工作的边界。对端资格的通用证据接入仍待实现。

## 四组供电替代

[候选复验](../output/v0.57.0/project57/physical/alternate.json)与主板分开计分。原版连通为 16、16、17、17 网。本版四组均为 20/20 网，146 焊盘、34 NC，两个 EP 接地长度上界均为 1680 µm。四组均重查 DRC、旁路、极性、阻焊、钢网和探测。每组重新取实际布线，投影不能代替生成并独立回读本候选的全套 CAM。供电指标均针对 75 ℃ 固定铜温，两列端差取声明工况。输出裕量与铜损为零辅助电流的固定压力，分别取该板两网格的较低与较高值。

|序号|走线摘要|铜缝访问|500 µm 最小端差 µV|400 µm 最小端差 µV|输出裕量 mV|铜损上界 mW|
|---:|---|---:|---:|---:|---:|---:|
|0|b077369e|56450|57.954410|57.880783|25.756672|2.097577|
|1|28a3e4d9|60220|57.954379|57.880749|25.537951|2.126631|
|2|c17437ce|56899|57.942970|57.873424|25.753622|2.113048|
|3|8209d849|60669|57.942940|57.873390|25.536878|2.141942|

[独立矩阵](../output/v0.57.0/project57/physical/supply/network/bank/report.json)共 8 张。两个输出脚分别验证必经点，16 次均成立。每张矩阵 512 组端点，合计 4096 组。直接注入与降阶复算最大电压差 1.095×10⁻¹² V 以内。KCL 残差最高 1.935×10⁻¹¹ A，功率残差最高 1.111×10⁻¹³ W。固定压力分流下最小端差 +24.213186 µV。模型允许输入端反向电流约 32.58 mA，需另查封装和器件约束。未证明真实负载与动态工作。

[替代板未扩铜](../output/v0.57.0/project57/physical/branch_thermal.json)的 64 项 Windows 压力均收敛且超过 30 K，全部保留。另做的 [384 项几何和电热比较](branch-thermal-057.md)有 160 项超限、224 项在筛查范围内。非常小的正裕量不能覆盖热边界、投影和网格误差，未授予任何候选主板资格。

## 主板热流和跨平台复核

所有温升均以 K 表示，最高功率压力，外界 45 ℃，平面细化倍率为 1。每个格子对应一次独立回执。500、250、200 µm 是基础网格步长。局部模型还细化热源、孔壁及焊盘附近的单元。最后一列额外按首轮的热流排序选择父格。

|换热 W/(m²·K)|步长 µm|点热源|焊盘|分片|局部|局部再按热流细化|新增父格|最终节点|
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
|7|500|25.89692|31.40775|26.57918|26.50262|26.72583|313|297428|
|7|250|26.65492|31.18199|28.04656|26.70439|26.75214|386|250456|
|7|200|27.67880|27.68886|28.26507|26.74786|26.78677|386|297908|
|6|200|未跑|未跑|31.06124|29.55222|29.59132|386|297908|

[热流重放](../output/v0.57.0/project57/physical/transport.json)最多申请 386 个父格，500 µm 受节点预算限制只新增 313 个。每个网格另有 24 项变异检查。一次细化改变了峰值，并未证明真实板温收敛。18 组对照保留三项超限，主板其余压力与环境外推另见 M05。不得用额外结果替换合同里的不利证据。

- [ARM64 回执](../output/v0.57.0/independent/secondary.json)来自一次 455.979 秒的离线构建，原题重建 164.765 秒。原题按 8 核，A/B/C/D/E 分区分别为 2、4、6、4、8 核，总数至多 24，预留 6 核。E 组固定板回归有 14 项 Rust 检查、18 组电源和 7 组温升。追加的分支计算复用该构建，均未作为 Windows 验收。
- [构建输入核对](../output/v0.57.0/independent/snapshot.json)逐一检查 491 个文件，覆盖 425 个源码和嵌入页面。ARM 构建后 Clippy 要求调整测试模块位置。3 份文件移动各自的 `cfg(test)` 模块至末尾后，逐字节恢复 Windows 源，其余 488 份原样一致。
- [交付包](../output/v0.57.0/independent/portable.json)的 24 项相同，回执 SHA-256 为 `eadc427243572b709357873d0afee3127aaa7b24e1399ba2212e51424b4aab39`。跨平台比较用于检验复现性，不能充当独立物理模型或实测标定。
- [18 组热电复核](../output/v0.57.0/independent/projections.json)在两台机器的最大温升差 8.46×10⁻⁸ K 以内，端电压差 1.28×10⁻¹³ V 以内。热点和判定一致。400 µm 供电请求和回答、两项时钟请求的回答、四张供电替代板的完整结果按 JSON 内容一致。

## 性能与回归

[配对测量](../output/v0.57.0/paired.json)在同机交替运行两版，各预算 35 板，重复 3 轮，共 420 次。每轮汇总后取中位数，耗时单位秒，峰值工作集单位 B。测试时有并发编译与回归。

|预算|0.56 搜索|0.57 搜索|0.56 冷跑|0.57 冷跑|0.56 峰值|0.57 峰值|
|---:|---:|---:|---:|---:|---:|---:|
|1200|1.027436|1.083413|1.961454|1.955625|27914240|34267136|
|20000|1.690593|1.688045|2.526394|2.485814|27967488|34344960|

低档搜索慢约 5.45%，高档快约 0.15%。工作集峰值增加约 6.1 MiB。没有证据说明通用路由提速。每对走线散列相同，冻结的两档仍为 35/35 板、6220/6220 网。

- Windows Debug 和 Release 各 499 项通过，含 `reference_legacy_replay`。[长消融](../output/v0.57.0/ablation.json)独立运行，Debug 409.70 秒，Release 40.16 秒。核对展开量、预算、回退行为和未通记录，时间分档保留。
- [独立重建](../output/v0.57.0/rebuild.json)的两份程序有 24 个字节差异，仅在时间戳和 CodeView GUID，代码段相同。程序从 22668800 B 增至 22806528 B。
- 独立审查发现，旧版的汇总接口单独调用时可以接受自行改写的一组一致标签，正式门槛另有实时合同复算。已改成在汇总时要求代际并执行相应复核器，同时比对两个交付源的铜、身份和反例原因。另有[19 项负控](../output/v0.57.0/project57/score_controls.json)。0.52–0.56 的历史汇总兼容测试保持 0/10，历史文件只读。
- 早期替代板验证器可同时接受伪造温升和伪造状态。补充两面能量下界、逐轮阻尼、冷启动、热矩阵和残差检查。原有 23 项和新增 18 项反例均拒绝。回传数据的 160 项超限全部保留。必要条件复核本身无法排除一个完整伪造的温度场，复验还需要核对输入及输出的可信摘要。

## 首轮失败与恢复

运行期间修正了合同复核器的拒绝原因校验。时间靠前的时钟证据固定了此前的复核器摘要，首次合同重放报 `M05 clock_replay mismatch`。其中 M05 是共用检查函数的历史错误前缀。逐字段比较确定差别限于两处复核脚本摘要和一项总摘要。已留存首次结果，从相同包重建时钟证据，再重新计算物理报告、合同、异常注入和全量汇总。保留了两次 Windows 冷启动及未变的原始矩阵、热响应、CAM 和修改回滚。详见[运行时间表](../output/v0.57.0/release_schedule.json)，其中现场复核时间包含诊断间隔。

## 独立证据与复验命令

仓库版本保留首板完整目录、独立对照和历史精选结果。全量回归文件索引还包括本机可重建的中间结果。便携包用于原生执行，复核程序与原始档案由仓库提供。按上一版准备验证依赖，并保留原始换行。以下命令在仓库根目录执行。

~~~powershell
$env:PYTHONPATH = 'experiments;build/gerberparser;build/em19/independent;knowledge'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$root = 'output/v0.57.0/project57'
python -B -m experiments.bank_pressure.archive check "$root/physical/supply/network" --sha256 7a49954efa407f2f5fd45ee495898d9bea53c2a27e0fe952d506092c4778d0bc --solver-sha256 656c11714dc377bf85794483c5d56fb583ae976cfc0f99ca85f45e862eeb0be2
python -B experiments/public_guard_057.py
@'
from pathlib import Path
from common_024 import read
from contract_053 import audit, verify_report
p = Path("output/v0.57.0/project57")
live = audit(p, read(p / "inputs.json"), generation=57)
result = verify_report(live, read(p / "contract.json"))
print(result["revision"], result["counts"], result["groups"])
'@ | python -B -
~~~

替代板离线热复验见[独立入口](branch-thermal-057.md)。全量复算需要新目录。按[上版](validation-056.md)准备历史程序，新增 `AIEDA_056` 指向经校验的 0.56 可执行文件。将 `CHECK29` 改为 `build/s57/replay`，`CHECK31` 和 `ENDPOINTS30_OUT` 改为 `build/s57/results`，`COPPER31_OUT` 指向其 `rc.json`。长消融仍使用 `ablation_056.py` 与相同冻结输入，分别指定上版、Debug、Release 三个独立工作目录。保留 Python 断言。旧版本及历史样本全程只读。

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
python -B experiments/release_057.py all
python -B experiments/contract_051.py --results build/s57/results --out build/s57/results/contract.json
python -B experiments/paired_045.py --before $env:AIEDA_056 --current $env:AIEDA_EXE --out build/s57/results/paired.json
cargo build --release --locked --offline -j 1 --target-dir build/s57/rebuilt
python -B experiments/pe_compare_046.py --shipping $env:AIEDA_EXE --rebuild build/s57/rebuilt/release/aieda.exe --out build/s57/results/rebuild.json
python -B experiments/portable.py
~~~
