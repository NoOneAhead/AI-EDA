# 0.59 复验与四层 MCU 第 9 轮

[冻结合同](acceptance-v1.md) · [原板门槛](../output/v0.59.0/project59/contract.json) · [公开题](../output/v0.59.0/current_public.json) · [物理模型](project-059.md) · [上一轮](validation-058.md)

## 同一交付的两次 Windows 重建

[中文输入](../examples/acceptance/hardware-project.json) 的 SHA-256 为 `c30fc36f9b097accac0ad440544823ea6b8cfa8894adab764c3ad040c132d059`。两个新进程用同一个 x64 程序 `85c774980edc71985ad2e13b379acd0d9a3b7e72b37f5d53a7457f8c40d691b2` 离线重建。每次 8 个逻辑核、1800 秒、8192 MiB、零人工编辑。下表为[生成含导出](../output/v0.59.0/project59/cold/cold.json)，额外验证及对照时间独立记录。未调用外部模型。

|进程|墙钟秒|CPU 秒|峰值工作集 B|请求/回复 B|输入/输出 Token|
|---|---:|---:|---:|---:|---:|
|首次|209.263|205.359|139743232|934 / 213779|306 / 80232|
|复建|191.336|188.312|140210176|934 / 213779|306 / 80232|

两次[回执](../output/v0.59.0/project59/cold/initial/package/receipt.json)及 24 项交付逐字节一致。回执 `eadc427243572b709357873d0afee3127aaa7b24e1399ba2212e51424b4aab39`，板源 `bc86dd5fe6f52e3e028499ebb99ab6ad6ec84e680dab6d36f95ddc9c5bc7d4d3`，修订 `85b73d59b5f38810dd1fb457f2031eec32ae605b04da1114a3d20771b1a89772`。与上一版同一装配，37 件、138 个焊盘、32 个 NC、20 条网络、297 段、71 个布线孔。后续开发中的跳接线、替代上拉或变动铜面均未用于本次计分。

## 首轮失败及复验隔离

[首次全量运行](../output/v0.59.0/independent/failed-pipeline.json)在工程复核阶段报出 `ValueError: unbound heat diagnostic`。当轮两次生成分别为 267.413、207.651 秒。VEXT 顶层第 1 号线段的标识在内存中使用元组，JSON 回读返回数组，导致结构比对失败。首次诊断文件摘要为 `e3913fbf8a3ba51eadc23e9ccf9a6b00a5315a82782b66edca6e64e7d02d6d8b`。保留原失败、首次资源和日志摘要。修复后生成端直接构造数组，回读仍比较完整对象。[往返反例](../experiments/test_channel_gate_059.py)覆盖恢复、反向变化、歧义和重复归属。

另用全新输出根重跑同一个可执行程序。通过环境变量 `AIEDA_RELEASE_RUN=r` 可将复验根改为 `build/s59r`。下文以空后缀示例，使用后缀时须同步修改相关输出路径。跨平台核验、两档交错试验、长消融和独立重建分别绑定程序摘要。

## M04 供电误差与原始失败

[独立参考](../output/v0.59.0/project59/physical/accuracy/reference.json)从同一回执的几何重新装配 128 边等势圆周模型，使用独立能量上下界与接触端子模型。比较条件为 75 ℃ 等温铜、声明的负载与源端。每档 267 个观测。每行两档的最大偏差区间均以 µV 计，端点向外取整。这里的 1 µV 是该离散误差子项的预算，并非整板工作精度。

|求解方法|500 µm 节点|400 µm 节点|500 µm 偏差|400 µm 偏差|判定|
|---|---:|---:|---:|---:|---|
|阶梯边界|66102|96865|3.60–3.68|5.25–5.33|两档均超出，细化后恶化|
|圆边界截距|66102|96865|1.07–1.14|0.87–0.94|粗档超出|
|等面积多边形与分片线性单元|45560|59398|0.683–0.748|0.544–0.609|两档在预算内，区间严格分离|

[自动比较](../output/v0.59.0/project59/physical/dc_resolution.json)保留全部尝试。最后一行的直接浮点最小端差分别为 −2.8087321×10⁻⁹、−1.3521305×10⁻⁸ µV。按原始符号条件两档均失败，没有截成零或另设宽容区间。[端口复核](../output/v0.59.0/project59/physical/accuracy/ports.json)使用铜图割点、基尔霍夫约束和互易电压区间，逐列核对激励和最差负载分配。两种非负负载集合均允许零，证明了这组模型下的下界严格等于零。此证明须与原始传递矩阵和连续参考同时成立。[方法及限制](project-059.md)详述可接受的条件。

本次修复还保留相邻层中心的半微米距离。例如铜厚 35 与 18 µm、介质 93 µm 的层距是 119.5 µm。原题四层均为 35 µm。另对接近零的端口容量差按输入浮点值严格比较。实际器件温度、封装压降、启动先后和端口反向电流不能由这套数值证明推知。

## M05 温升与重建

以 45 ℃ 环境、30 K 上限、同一最高总注热压力测试。[局部重建](../output/v0.59.0/project59/physical/channel_detail.json)仅改变热离散，板上铜、元件和压力不变。500 µm、换热 7 W/(m²·K) 时，诊断前后均有 161 个受审段。一次重建使节点从 174472 增至 174868，连通段从 132 增到 133，分离段从 8 降到 7，歧义仍有 21 个。恢复的仅为 VEXT 的顶层一段。温升从 29.28365 变为 28.75733 K。这是计算差异，未发生实体降温。

[同板工况记录](../output/v0.59.0/independent/projections.json)共 20 项，保留诊断和未能细化的条件。孔壁模型在 250 和 200 µm 的温升分别为 27.22784 与 27.07932 K，换热 6 时 200 µm 为 29.88433 K。这三项请求再细化均返回 `refinement_unavailable`，不能当成三次独立收敛。焊盘投影在 500 和 250 µm、换热 7 时分别为 31.408 和 31.182 K。200 µm 分片、换热 6 时为 31.061 K。三个超限仍保留。几何接触、对流、实际同时负载与器件热分布的不确定性仍影响整板判定。

## 首板六组门槛

公开第 2 题为 UNKNOWN。门槛 1、4、5、6 通过，2、3 缺证据。M01 和 M09–M14 通过，M02–M08 保留。首板硬失败 0、未支持 0，均无增减。证据不足期初 7、解决 0、新增 0、剩余 7。公开组共 6 个 FAIL、4 个 UNKNOWN，端到端 0/10。五题承诺摘要和合成自检保持通过，真实题目仍封存。未生产、未通电、未认证。

- M01、M09–M14 以同一份原理图、BOM、引脚分区、网络、实体铜、阻焊、钢网、探点和制造文件进行复核。[独立回读](../output/v0.59.0/project59/audit/fabrication.json)和[修改回滚](../output/v0.59.0/project59/branch/summary.json)各自绑定输入。修改影响 GND 和 VCC，保留 18 条网络、294 段，增加 6 段，无过孔移动。局部布线为 2.856 ms，完整修改请求 20.179 秒。冷重建相同修改用时 163.076 秒。失败不覆盖已提交状态，撤销恢复原设计。
- M02、M03 缺排针和控制器接口同时运行额定依据。实装 10 颗直接并联电容的工作漏电、调试参考取流及 MCU 的联合工作电流仍未知。[热筛与实装漏电](mlcc-screen-059.md)保留厂家筛查条件和装板反例，未把抽检点当成应用极值。
- M04 的[温度和负载预算](rail-budget-059.md)独立考虑异温铜和局部参考地。上面的等温计算排除了离散误差过大这一项，实装负载上界、稳压器动态、上电先后及反灌仍待证。绝对额定压力单独保留。
- M05 的多工况比较保留全部超限项。没有采用其他板的导热支路、对流条件或最优载荷来覆盖主板结果。
- M06 的[外置驱动](clock-guard-059.md)和[原厂配对](clock-match-059.md)保留试验电路与适用设备。没有可移植到本板所有角点的起振、功耗和容差保证。
- M07 [同一接收器释放边沿](clock-release-059.md)在 120 pF 下两线分别不高于 273.135 和 274.288 ns。跨供电阈值压力达到 306.325 ns，超过 300 ns。保留主动主机的防超速及连续服务压力。[受控上拉](clock-edge-059.md)未作为已装物料。没有完整的 400 kHz 服务证明。
- M08 复位、启动、触点寿命、环境和外部对端的联合条件仍缺失。收发、端口压力和全板认证各自判断。

## 回归和成本

[三轮交错对照](../output/v0.59.0/paired.json)在相同本机上使用 35 块冻结板，两个程序交错执行，共 420 次。每个单元是三轮整组时间合计的中位数，单位秒。峰值列为三轮内的最大工作集，单位 B。所有原始样本保留。其他验证任务有并发执行，不能把时间差归因于某个算法。

|每网预算|0.58 搜索|0.59 搜索|0.58 冷跑|0.59 冷跑|0.58 峰值|0.59 峰值|
|---|---:|---:|---:|---:|---:|---:|
|1200|0.958059|0.983344|1.745278|1.819586|27914240|37949440|
|20000|1.447004|1.463573|2.161518|2.198484|27897856|37965824|

两档搜索和冷跑时间中位数均有增加。两档固定回归分别为 35/35 板、6220/6220 网。每网预算 1200 和 20000 分别展开 1851716 和 2665069 次，线长 39773102 和 39516822 µm，过孔 6236 和 6248。保留 [0.51 恢复样本](../output/v0.59.0/contract.json) 的 M07 失败和 −42 Hz 裕量。该修订与当前原题独立。[调度记录](../output/v0.59.0/release_schedule.json)与物理详细输出另存。

- Windows Debug、Release 各通过 528 项，均含 `reference_legacy_replay`。两套测试默认忽略的一项[长消融](../output/v0.59.0/ablation.json)单独执行，分别通过，用时 421.88、36.55 秒。保留 0.53 的历史故障。格式、Clippy、长消融脚本反例均通过。
- [独立构建](../output/v0.59.0/rebuild.json)对照发现 24 个不同字节，只涉及时间戳和 CodeView GUID。代码段和规范化摘要相同。程序从 22929920 B 增到 23135232 B。
- [ARM64 源码清单](../output/v0.59.0/independent/snapshot.json)的 505 份文件含 439 份内核源码及嵌入文件，逐项一致。离线构建 464.999 秒，原题重建 164.363 秒。[交付比较](../output/v0.59.0/independent/portable.json)的 24 项文件相同。CPU 空间只用于工程复核。
- [并行复核](../output/v0.59.0/independent/secondary.json)共享一次构建。候选搜索、双档压降、20 项热工况、时钟和固定回归分别分配 2、4、6、4、8 核，合计最多 24 核。原题自身上限 8 核。固定回归复核 20 个 Rust 测试和 0.52 的 18 组压降、7 组温升。四种供电布局为独立候选，均未替换主板。[两平台压降](../output/v0.59.0/independent/crossrail.json)按矩阵和端口复核，浮点末位单列。

## 重放

复用[上一版验证环境](validation-058.md)的历史程序、器件库和独立验收依赖，另将 `AIEDA_058` 指向已核对的 0.58 程序。Python 必须启用断言。独立参考需要 NumPy、SciPy 及稀疏矩阵内存。以下命令在仓库根执行，各次重跑使用新的空输出路径。几何与物理验证不会打开封存题。离线便携包不携带独立验收依赖和全部历史归档。

~~~powershell
cargo fmt --all -- --check
cargo clippy --all-targets --locked --offline -- -D warnings
cargo test --locked --offline -j 2 -- --test-threads=5
cargo test --release --locked --offline -j 1 -- --test-threads=5
cargo build --release --locked --offline -j 1
$env:AIEDA_LIBRARY = (Resolve-Path library).Path
$env:AIEDA_EXE = (Resolve-Path target/release/aieda.exe).Path
$env:AIEDA_PACKAGE_EXE = $env:AIEDA_EXE
$env:CHECK29 = "build/s59/replay"
$env:CHECK31 = "build/s59/results"
$env:ENDPOINTS30_OUT = $env:CHECK31
$env:COPPER31_OUT = "$env:CHECK31/rc.json"
$env:OPENBLAS_NUM_THREADS = "1"
$env:OMP_NUM_THREADS = "1"
python -B experiments/test_ablation_056.py
python -B experiments/holdout_v1.py check
python -B experiments/holdout_v1.py self-test
$env:AIEDA_TOTAL_WORKERS = "5"
$env:AIEDA_MATRIX_WORKERS = "3"
python -B experiments/release_059.py all
python -B experiments/contract_051.py --results build/s59/results --out build/s59/results/contract.json
python -B experiments/paired_045.py --before $env:AIEDA_058 --current $env:AIEDA_EXE --out build/s59/results/paired.json
cargo build --release --locked --offline -j 1 --target-dir build/s59/rebuilt
python -B experiments/pe_compare_046.py --shipping $env:AIEDA_EXE --rebuild build/s59/rebuilt/release/aieda.exe --out build/s59/results/rebuild.json
python -B experiments/portable.py
~~~

另执行两次长消融，使用原冻结输入和各自独立的工作目录，按 [ablation_056.py](../experiments/ablation_056.py) 核对。仅需复核第 2 题时，可用 [工程入口](project-059.md)。已具备完整结果时，使用 `python -B experiments/release_059.py gate` 重新核对。归档中的控制试件、接收器边沿反例、端口符号审查与热网格检查见[控制结果](../output/v0.59.0/project59/physics_controls.json)。可选原厂资料的 15 项筛查另行执行，未随便携包分发厂商原件。

## 复核范围与待修正项

本轮实际运行检查了撤销后的板源与回执。M12 的旧归档只记录调用摘要，离线读者无法从摘要单独验证撤销前后的字节。M13 对真实计量器记录的两份完整资源数据做了复查，旧回读器对人为构造的布尔数值和负 CPU 编号校验不足。M02、M08 还需排除部分彼此矛盾的合成应用额定和接口档案。部分电源与时钟诊断只接受当前缺证状态，补入上界后可能提前停止。原题没有这些合成输入，现有设计仍缺电气和环境证据。M05 集中于单格的功率上界过宽，无法据此确定实际温升。以上限制保留为后续回归项。
