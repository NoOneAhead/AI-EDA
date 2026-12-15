# 0.58 复验与四层 MCU 第 8 轮

[验收合同](acceptance-v1.md) · [首板记录](../output/v0.58.0/project58/contract.json) · [十题](../output/v0.58.0/current_public.json) · [用法](project-058.md) · [上一轮](validation-057.md)

## 交付身份与预算

Windows x64 使用 [原始中文任务](../examples/acceptance/hardware-project.json)，输入 SHA-256 为 `c30fc36f9b097accac0ad440544823ea6b8cfa8894adab764c3ad040c132d059`，引擎为 `1c245d75e75b91a9a222a2defacc6e1ad5d26a1167703b70a3af15659920d994`。每次[冷启动](../output/v0.58.0/project58/cold/cold.json)限定 8 个逻辑核、1800 秒、8192 MiB 和零次人工编辑。所有搜索和工程复核均离线，未调用外部设计模型。冷跑含导出，独立复验单独计时。

|进程|墙钟秒|CPU 秒|峰值工作集 B|请求/回复 B|输入/输出 Token|
|---|---:|---:|---:|---:|---:|
|首次|216.811|213.219|141291520|934 / 213779|306 / 80232|
|复建|215.967|211.219|141533184|934 / 213779|306 / 80232|

两次进程响应解析后只有 `elapsed_us` 不同。[回执](../output/v0.58.0/project58/cold/initial/package/receipt.json)和 24 项载荷逐字节一致，回执 SHA-256 为 `eadc427243572b709357873d0afee3127aaa7b24e1399ba2212e51424b4aab39`。主板修订 `85b73d59b5f38810dd1fb457f2031eec32ae605b04da1114a3d20771b1a89772`，板键 `b325c28c3ffb0cd7675b970284478b1358520cd01114370086d07cb72adb7b4d`。与上版主板相同。37 件、138 焊盘、32 NC、20 网、297 段、71 个布线孔。

## 供电端口的数值复核

[独立计算](../output/v0.58.0/independent/continuum.json)以实装板源、75 ℃ 均匀铜和理想等势圆盘为输入。保留原矩阵，另计算开启圆盘边界的两套完整导纳和端口响应。500、400 µm 两档各含 66102、96865 个节点，前后节点数不变。每档逐个复算 267 项端口、样例和压力观测。原生端口报告与独立重组观测量之差小于 0.000001 µV，这是同一离散系统的一致性。下表列出相对独立参考的最大绝对偏差区间，单位均为 µV。

|每圆边数|最大参考宽度|圆盘边界 500 µm|圆盘边界 400 µm|两档偏差能否分开|
|---:|---:|---:|---:|---|
|32|1.005011|0.875748–1.621552|0.698722–1.424956|否|
|64|0.253999|0.979699–1.233698|0.794555–1.037103|否|
|96|0.114156|1.046805–1.160962|0.850210–0.964366|是|
|128|0.064503|1.070654–1.135158|0.874058–0.938562|是|

四档的每个对应区间都有公共交集。最细参考下，旧台阶边界在 500 和 400 µm 的偏差分别为 3.606326–3.670830 和 5.256695–5.321199 µV，细化后反而增大。四套离散解的最差项均为压力下 VDDIO2 本地供电下界。圆盘边界的细档满足 1 µV 数值筛查，粗档仍未达到。两档仍有绝对最大额定压力的电流冲突，未把该压力当成工作电流。没有用新边界替换生成板的主评结果。

- [三角形积分核对](../output/v0.58.0/independent/energy_controls.json)独立使用面积矩，对三端带孔薄片的 3806 个单元核查两组注入的能量矩阵顺序，检查绝缘边、共边电流和终端守恒。[端口证明](terminal-bounds-058.md)保留割点前的负下界。9 项基础和 10 项端口反例均按预期处理。
- [方向复核](sign-058.md)在六个模型中重建正线 22 端对两个端差的 264 个单位响应。216 个为正，48 个由割点给出零。预载工作点成立且仅考虑这些正线模型时，最小顺序裕量约 4.79808 µV。SWD 反灌 2 mA 且 VDDA 多取 2 mA 可使端差上界低于 −1.427 µV。反例只检验方向，未测量或允许端口反灌。回流、上电、封装寄生和运行电流上界仍需另证。

## 六组门槛

公开题 0/10，其中 6 项 FAIL，4 项 UNKNOWN。第 2 题保持 UNKNOWN。门槛 1、4、5、6 通过，2、3 缺证据，未出现退化。M01、M09–M14 通过，M02–M08 共 7 项 UNKNOWN。期初 7，解决 0，新增 0，期末 7。硬失败与未支持期初、期末均为 0。五道独立题的承诺摘要和合成自检通过，真实题目仍封存，未计算盲测通过率。未生产、未通电、未认证。

## 接口和物料

- M01、M09–M14 的核对对象固定为上述修订。分别复查实际网表、BOM、ERC、DRC、开窗、极性、接触、探测及制造回读。[局部修改](../output/v0.58.0/project58/branch/summary.json)只改变 GND 和 VCC，保留 18 个网络。修改后的同题冷算耗时 227.314 秒，得到相同分支修订。增量请求全程 19.919 秒，局部布线阶段 2.987 毫秒。撤销恢复原设计和回执，失败尝试没有覆盖有效版本。
- M02 复核 37 件的来源、封装和连接。应用条件仍缺五个连接器的 22 个触点和 MCU 的 48 个引脚的联合工况证据。入库需绑定实装回执、规则、物料、端子、来源及审查依据。33 项反例均拒绝，受信清单目前没有对应条目。
- M03 保留 10 个直接并联电容的漏电、调试口参考取流和 MCU 同时运行电流缺口。M04 原生 500 和 400 µm 声明样本最小端差分别约为 +54.103、+54.207 µV。数值参考、稳态电流和启动顺序分别核查。缺少全工况稳压及动态工作证据。
- M06 保留外置晶体起振、驱动功耗、安装寄生和时钟容差缺口。[旁路筛查](clock-bypass-058.md)有 40 个对照。[时钟计数](clock-tree-058.md)在主动主机压力下保留约 −22 Hz 防超速裕量与 −23331 Hz 有限边沿触达裕量。附加压力不直接改写原文。
- M07 [分布 RC](clock-rc-058.md)在宽初态假设下，原装 1.8 kΩ 的上界约 308.40 ns。同封装搜索选出 1.74 kΩ，最慢线为 297.795409 ns，双路电源额外需求最多约 0.132273 mA。28 个双极点对照、8 项输入域和 11 项一致性反例保留。未装入替代件。静态灌电流和上升沿条件不足以证明连续 400 kHz 工作。
- M08 在原板上复核[接口关系](io-058.md)。60 项控制及逐个删除 238 个证据字段的试验都按预期阻断或放行。复位、启动、对端、触点和多接口同时运行条件尚不完备。

## M05 温升和替代方案

主板使用环境温度 45 ℃、最高功率压力和 30 K 限制。[18 组重放](../output/v0.58.0/independent/projections.json)中三个工况超过限制。换热系数 7 W/(m²·K) 时，500 和 250 µm 焊盘投影分别为 31.408、31.182 K。系数 6 时，200 µm 分片为 31.061 K。前两项的系数相同、空间步长不同。系数 7 且 200 µm 的分片约 28.265 K。这些结果不能相互替代。

- [四种供电重布](../output/v0.58.0/project58/physical/alternate.json)均保持 20/20 网连通。原始未扩铜的 64 个端点温升为 30.8600–31.3448 K，全部超限。保留对应的初始失败、旁路、工艺和回滚记录。
- [热支路再搜索](../output/v0.58.0/independent/side/verification.json)考察 428 个位置，40 个进入详细检查，28 个被拒绝。中段扩铜、侧向孔和两步合成各对照 4 份，12/12 复现独立几何。21 项原生输入、17 项细化和 6 项能量反例均通过。未采纳热支路。
- 独立热档按来源分开，沿用上一版的 384 份响应，增加 384 份，同输入和输出摘要交叉核查，共 544 份处于筛查范围，224 份超限。另有 92 份细化复核，12 份处于筛查范围，80 份超限。侧向孔在 200 µm 分片下有 64/64 个端点超限。详见[原始范围](thermal-sensitivity-058.md)。这些计数只统计不同计算条件，不代表独立成功板数或合格率。
- [18 份供电复算](../output/v0.58.0/independent/power.json)按两个网格分别纳入主板、四个重布候选和四个侧孔候选。新增检查包括地耗、使能、电容偏置与联合工作条件。16 项联合复核测试通过。
- [膜系数与热量核对](../output/v0.58.0/independent/film.json)覆盖主板 8 份和侧孔 220 份，其中 80 份超限。最大端口功率差约 2.17×10⁻¹⁹ W，归档热守恒残差最大值约 1.73×10⁻⁸ W。上述是对同一批响应按不同目的切片，计数不能相加。环境换热、结温传递、主板和候选运行电流均无完整保证。

## 回归成本

[同机配对](../output/v0.58.0/paired.json)对每档 35 块板交替调用两个发行程序，三轮共 420 次。每轮合计后取中位数。测试期间存在并行构建和工程复核。各对输出的线路摘要均相同。耗时单位秒，峰值工作集单位 B。

|每网预算|0.57 搜索|0.58 搜索|0.57 冷跑|0.58 冷跑|0.57 峰值|0.58 峰值|
|---:|---:|---:|---:|---:|---:|---:|
|1200|0.974757|0.886776|1.737421|1.618612|27938816|28487680|
|20000|1.485071|1.497407|2.249649|2.219164|27852800|28418048|

低档搜索中位数减少 9.03%，高档增加 0.83%，峰值工作集增加约 0.52–0.54 MiB。不推断通用路由加速。

- Windows Debug 和 Release 各 512 项通过，均含 `reference_legacy_replay`。追加长消融分别通过，耗时 391.47 与 37.08 秒。原 v0.53 失败保留。[长消融复验](../output/v0.58.0/ablation.json)保留原输入、回退行为与展开量。格式与 Clippy 通过。
- [独立构建](../output/v0.58.0/rebuild.json)有 23 个字节差异，均在时间戳或 CodeView GUID，代码段和规范化摘要一致。可执行文件从 22806528 增至 22929920 B。
- [ARM64 构建输入](../output/v0.58.0/independent/snapshot.json)的 498 个文件含 432 份内核源码和嵌入资源，全部相同。一次离线构建耗时 460.837 秒，公开原题重建用时 164.164 秒。[交付比对](../output/v0.58.0/independent/portable.json)全部 24 项相同。
- [工程复核](../output/v0.58.0/independent/secondary.json)的 A 至 E 五项作业共享构建，分别使用 2、4、6、4、8 核，合计最多 24 核。原题自身仍限 8 核。E 在 0.52 固定板上复核 15 项 Rust 测试、18 组压降和 7 组温升。ARM64 数据仅作为独立工程对照。
- [同板交叉检查](../output/v0.58.0/independent/projections.json)核对 18 个热工况。热点位置、收敛和判定一致。最大温升差 8.46×10⁻⁸ K 以内，最大端电压差 1.28×10⁻¹³ V 以内。两档圆盘电源请求解析后相同，原始回答字节相同。四种供电布局的回答字节相同，两项时钟回答解析后一致。

## 数值适用范围

本版的整数层中心距遇到相邻铜厚奇偶性不同时可能损失 0.5 µm。以铜厚 35 与 18 µm、介质 93 µm 为例，真实中心距 119.5 µm，层序翻转前后旧计算会给出 120 或 119 µm。不使用本版为此类层叠签发亚微米精度的孔壁电阻结论。本题层叠四层铜均为 35 µm，三段介质 93、230、93 µm，未触发该问题。另有电流容量比较在 10⁻¹⁴ A 附近的极端输入可能容许极小的超额，不能用于这类边界的精密判定。修复和反例在后续独立开发中验证。

温升模型对投影、实际铜接触和边界换热敏感。任何筛查值小于 30 K 都需要结合相同工况的网格误差复核。本轮没有通过筛掉不利网格或拼接不同候选的结果为首板计分。

## 冻结结果和历史反例

两档均为 35/35 板、6220/6220 网且全连接。每网 1200 和 20000 两档分别展开 1851716、2665069，线路总长 39773102、39516822 µm，过孔 6236、6248。测试保留 [0.51 恢复样本](../output/v0.58.0/contract.json) 的 M07 失败，时钟裕量 −42 Hz。该历史样本的修订为 `12d8eefc`，不与新生成的第 2 题合并。回归执行安排见[实跑记录](../output/v0.58.0/release_schedule.json)。旧证据保持只读。

## 运行方法

Windows 下在仓库根目录执行，使用未占用的输出目录。分析脚本保留 Python 断言。依赖准备和历史程序见[上版](validation-057.md)。另将 `AIEDA_057` 指向经核对的上一版程序。使用原冻结输入执行长消融，分别将 Debug 和 Release 的独立结果交给 `ablation_056.py`，与 0.57 原记录核对。

~~~powershell
cargo fmt --all -- --check
cargo clippy --all-targets --locked --offline -- -D warnings
cargo test --locked --offline -j 2 -- --test-threads=5
cargo test --release --locked --offline -j 1 -- --test-threads=5
cargo build --release --locked --offline -j 1
$env:AIEDA_LIBRARY = (Resolve-Path library).Path
$env:AIEDA_EXE = (Resolve-Path target/release/aieda.exe).Path
$env:AIEDA_PACKAGE_EXE = $env:AIEDA_EXE
$env:CHECK29 = "build/s58/replay"
$env:CHECK31 = "build/s58/results"
$env:ENDPOINTS30_OUT = $env:CHECK31
$env:COPPER31_OUT = "$env:CHECK31/rc.json"
$env:OPENBLAS_NUM_THREADS = "1"
$env:OMP_NUM_THREADS = "1"
python -B experiments/test_ablation_056.py
python -B experiments/holdout_v1.py check
python -B experiments/holdout_v1.py self-test
python -B experiments/release_058.py all
python -B experiments/contract_051.py --results build/s58/results --out build/s58/results/contract.json
python -B experiments/paired_045.py --before $env:AIEDA_057 --current $env:AIEDA_EXE --out build/s58/results/paired.json
cargo build --release --locked --offline -j 1 --target-dir build/s58/rebuilt
python -B experiments/pe_compare_046.py --shipping $env:AIEDA_EXE --rebuild build/s58/rebuilt/release/aieda.exe --out build/s58/results/rebuild.json
python -B experiments/portable.py
~~~

### 同回执独立复核

只回放已归档的工程时，先准备相同发布程序、库与验证环境。独立片阻计算需要 NumPy、SciPy，单线程复验并预留稀疏分解内存。重复运行要更换输出路径。矩阵重建使用此板的实际请求，程序摘要需与 `loads.json` 相符。受主机和稀疏分解影响，耗时及末位可能改变。以新计算结果重新核对区间。

~~~powershell
$env:PYTHONPATH = "experiments;$env:PYTHONPATH"
$root = "output/v0.58.0"
$p = "$root/project58"
$env:RAIL_SIGN_PROJECT = $p
python -B -m unittest sheet_review.test_port_bound sheet_review.test_integer test_power_replay_058 test_rail_sign_058 test_rail_topology_058
python -B -m sheet_review.energy_check
python -B experiments/sheet_energy_058.py
python -B -m sheet_review.run $p build/check58-sheets $env:AIEDA_EXE build/check58-continuum.json
@'
from pathlib import Path
from common_024 import read
from contract_053 import audit, verify_report
p = Path("output/v0.58.0/project58")
live = audit(p, read(p / "inputs.json"), generation=58)
result = verify_report(live, read(p / "contract.json"))
print(result["revision"], result["counts"], result["groups"])
'@ | python -B -
~~~

[端子取流](sign-058.md)和[局部地反例](rail-topology-058.md)可用原始归档执行，需提供已核验的独立摘要。新增[热分支重建](thermal-sensitivity-058.md)、[稳压复核](power-replay-058.md)与[能量检查](film-058.md)均保留原始未收敛或超限时的判定。正式便携包只包含设计运行、示例和文档，独立验收需要仓库及历史依赖。
