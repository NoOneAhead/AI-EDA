# 双输入、双输出稳压器的联合直流复验

本模块独立复核公开四层 MCU 的供电替代设计。Rust 只负责从布线后的真实铜生成端点与电导矩阵。Python 使用独立线性代数求解、分配求极值和结构复核。每组只使用同一份最终板和走线，禁止与其他候选拼接。范围是固定温度、板级线性电阻和附带明确条件的无源封装模型。未做热反馈、实测、模拟环路稳定性、启动或制造认证。

## 为何需要联合提取

- src/hdi/physics/rail.rs 的普通 Load 只能指定一对电源参考。rail/envelope.rs 的 Domain 可以把电流分给多个负载，但相同正网的 source 必须相同。给两个 OUT 各建一份全额负载会重复计流，给它们各分一半会排除端部工况。
- board::banks 的多脚识别只解决 ERC 对同一物理驱动器的身份判断。它不赋予两脚相同电位，也不保证相同电流。
- 这里从最终 access.board 和 access.routes 生成 rail_envelope 请求，观察电流为零，仅导出四张原生导纳图。提取返回的 ok 不代表电气通过。读取矩阵时核实每个物理引脚、实际料号、器件卡定义、旁路路径、板键、原题文件、试验摘要和布线摘要。新分支必须指定 repair，拒绝的候选逐项留档，缺少分支则报错。
- 原厂证据来自 [ADI LT3062 Rev A](https://www.analog.com/media/en/technical-documentation/data-sheets/3062fa.pdf) 第 3–4、10 页。3/4 是输出，5/6 是输入，7 为 SHDN，8 和裸露焊盘 9 必须直接相连并接 PCB 地。地脚电流保证点有固定输入与负载条件，在压差不足时会增加。现有工作区下未取得地脚及使能电流的连续上界。数据手册的负载、输入电压和温度范围仍受限流折返等条件约束。单向额定电流和温度范围不提供各脚分流证据。

## 电流守恒与端口

电流符号按注入 PCB 为正。令每个稳压器总外部输出电流为 I，非使能辅助耗流为 B，使能耗流为 S。主输入端总供电为 I+B+S，IN 两脚合计吸收 I+B，SHDN 吸收 S，OUT 两脚合计注入 I。负载正网取走 I，实际对应的地引脚注入 I。稳压器两个地脚合计只注入 B+S，外部输入连接器地回收 I+B+S。所有稳压器共用同一个输入和地网络，逐支路叠加。每个 Bundle 在每张导体图上的注入和必须为零。

采用原审查的下游压力域与负载端口集合，不迁移旧稳压器输入耗流、引脚编号或封装模型。固定域总电流、域内负载及回流的独立非负分配构成保守压力集合。放宽域总量至 [0,I] 仅用于额外差分压力情形。原始 MCU 10 mA 档及其他支路单独用直接注入法回放。压力档不是工作额定，未知的上拉、漏电、接口实际加载条件等继续阻断。新电容的漏电不按零保证。

## 不预设分流的证明

假设同功能双触点的内部连接是线性无源正电阻网络，只与一个汇总电流端耦合。消去内部节点后，板端可表示为 λI 与 (1−λ)I 的电流源，再在两脚之间并联内部电导 g。这里 0≤λ≤1，g≥0。输入方向相反。λ、g 对不同功能组相互独立，构成对满足前提的实际封装的放宽包络。不能覆盖独立有源驱动、反灌保护动作、内部跨网耦合或任意内部电流源。

在固定电导下，电压和板端净注入对 λ 线性，两个端点即足够。单独改变一条触点桥导纳时，任意线性观察量是 g 的线性分式函数，分母为 1+gR，R 为去掉该桥后的正等效电阻。因此每条桥只需比较断开与理想短接极限。后者两脚等电位，分配系数失去作用。每个双脚组只有三个必要角点，即第一脚全注入、第二脚全注入、短接。短接状态保留真实 PCB 引脚并从原铜导纳行回算净注入，允许某脚反向。只枚举两个非负端点无法覆盖此种环流。

矩阵在一个任意铜节点接地定标，对端口施加成对单位激励得到阻抗矩阵 Z。令 C 的列是被短接脚对的差分向量。等电位约束后的端口响应为

~~~text
Zs = Z − Z C (Cᵀ Z C)⁻¹ Cᵀ Z
~~~

每个角点只解小矩阵。对每个号向的线性指标，负载单纯形由系数最大或最小的端点给出极值。各域独立选点但同一物理注入组方向必须一致。B≥0、S≥0、B+S≤h 的假设下，最坏变化斜率为 max(0,cB,cS)，不会累计两个 h。输出中给出的 h 上确界只是铜压降的外推灵敏度。它可能远高于绝对额定，不能充当许可工作量。实际 B、S 无上界时只能报告零辅助电流截距、每安响应和条件阈值。

如果稳压参考位于两个输出触点和两个地触点各自的电位凸包，端口负载电压为 Vreg + φ供电脚 − φ参考输出脚 + φ参考地脚 − φ负载地脚。逐一枚举参考触点和实际负载端。输入和使能分别以连接器两端为边界。封装内部反馈参考超出端电位凸包、未知键合线额外压降时，绝对电压保证仍缺证。相同铜网上 VDDA−VDD 的差分不需要这个外加稳压参考假设。

## 固定温度铜损上界

设去掉所有封装内桥后的定标导纳为 K，内桥导纳的正半定增量为 H。固定电流注入 i 时，铜损 vᵀKv ≤ vᵀ(K+H)v = iᵀ(K+H)⁻¹i ≤ iᵀK⁻¹i。最右项是注入电流的凸二次型，其在允许分流集合上的最大值可在角点取得。loss.py 对每张导体图分别搜索，每个同方向同触点组只算一次。电流为零的角点不改变结果。保存逐网功耗和达到极值的激励向量，再用原始导纳独立核对。所列上界只针对 75 ℃ 铜、固定下游压力总量、B=S=0，未包括稳压器耗散、漏电流、封装热量和热反馈。

## 双向复验与判读

- bank.py 对小网用有理数消元。matrix.py 从导纳稀疏因子求各端口响应并施加成组短路。proof.py 独立重装导纳，在图层面并点或加有限桥，使用另一种排序和独立定标做直接电流注入，核对端子净流、极值、KCL 和铜加桥的功率守恒。
- 每组每档执行 100 项 VIN 与 352 项 VCC 直接重放。修订分支另用 endpoint.py 做独立逐域注入复算，按每档 512 个零辅助电流的输入、使能与输出端点上下界核对，要求与伴随法的最大差值小于 10⁻¹⁰ V。100 µΩ、1 mΩ 及 50% 内部驱动是反例参数，不是 LT3062 的已知参数。
- verify_cut.py 先在未并脚的真实图中去掉受控高电位点，再用 BFS 重建所有相邻分量。每一个合法 OUT 都必须与全部受约束的低端隔离。另一个实现把全部 OUT 先用无源连边相接再对每个低端检查。两者结果必须一致。该结构若成立，非负提款下可由离散最大值原理证明电位次序。未成立只代表该证明不可用，分流试验另给反例。没有裁掉负数或按显示精度置零。
- 上述证明仅对导纳图、非负负载、理想点焊盘成立。焊盘扩散、内部有源机制、板温变化和实物工艺仍需独立证据。两档相近不能替代网格误差上界或实物证据。

## 归档与独立复验

在项目根目录运行。包导入名为 experiments.bank_pressure，模块也能从自身目录直接运行。要求 Python 3.10 及以上、NumPy、SciPy，建议在独立进程内执行。已验证的 Windows 环境使用 Python 3.13.3、NumPy 2.4.4、SciPy 1.17.1。原生程序只在重新提取时需要。归档重放无需程序、原始工作目录或网络。

~~~powershell
python -B -m unittest discover -s experiments/bank_pressure -t .
python -B -m experiments.bank_pressure.run source.json trials.json library ai-eda.exe run --stage repair
python -B -m experiments.bank_pressure.archive pack source.json trials.json library run evidence.zip
python -B -m experiments.bank_pressure.archive pack source.json trials.json library run evidence --directory
python -B -m experiments.bank_pressure.archive check evidence.zip --sha256 $trustedZip
python -B -m experiments.bank_pressure.archive check evidence --sha256 $trustedManifest
~~~

run 的输出目录必须全新。只在同一采集任务续算时可用 --resume。入口先验证源、器件书、原始布线和最终修复布线的绑定，再按 500 和 400 µm 顺次提取。归档只接受 repair 阶段，逐行以 layout[i].repair.access 为准，保留拒绝行与扇出失败原因。未成功的行不伪造矩阵。pack 不自动覆盖既有目标。pack 返回摘要，后续核验应从独立固定的发布记录获得所需摘要。ZIP 以整个文件为锚，文本目录以 manifest.json 的原始字节为锚。必须保留原始换行与编码，建议在仓库中针对证据路径禁止换行转换。两种载体内部结构一致。

~~~text
manifest.json
source.json
trials.json
library/mcu_fit56/parts.json
bank/{evidence,fanout,report}.json
bank/{500,400}/{receipt,summary,primal}.json
bank/{500,400}/<从零开始的有效候选序号>/{request,answer,pressure}.json
~~~

AI-EDA.bank-pressure/1 的 manifest 有 schema、stage、solver_sha256、case_count、files。files 将每个相对路径映射为 bytes 与 sha256。只打包上列公开数据文件，禁止目录递归收录。四个有效候选需 36 个载荷及一份 manifest。程序、凭据、临时日志和其他工作目录文件均不应放入归档。采集前须确认输入就是允许归档的公开设计，字段筛查不能代替输入审查。

~~~python
from experiments.bank_pressure.archive import pack, check
record = pack(source, trials, library, run, destination, directory=False)
result = check(destination, trusted_sha256, solver_sha256=trusted_solver_sha256)
~~~

check 支持可选 --solver-sha256 核对生成程序摘要，可选 --scratch 指向可写临时目录。默认在新目录验证允许的相对路径、摘要、端口对应、两次几何身份、请求、旁路/接地、扇出和切点证明，然后从已保存的原始电导矩阵重算两档压力与直接注入，要求逐文件字节一致。不同 BLAS、浮点环境或换行约定造成差异时会拒绝复验。--structural 仅检查归档与拓扑，跳过数值重算。check 的 API 另有 structural 和 scratch 参数。命令失败退出码为 1，JSON 包含 archive_verified=false、error、message，Python 接口抛出异常。

成功结果中的 archive_verified 仅表示指定 scope 已核验。source_sha256、trials_sha256、solver_sha256 和 report_sha256 用于绑定。cases 表示原始分母，analyzed 为已计算行数，rejected 是拒绝行序号列表。matrix_replays 为重算次数，结构模式下为 0。two_grid_cut_count 统计双档全部接触证明成立的候选数。数值模式的 scope 为 stored_matrix_numerical_replay_and_topology，结构模式为 archive_integrity_and_topology。excludes 明示未验证范围。归档没有重新执行原生几何提取，需重提时请另用 run 生成新证据。

## W8 开发期对照，保留历史结果

下表只取同一组修复后的铜图。程序摘要 ffda1031、源 bc86dd5f、试验 c6a2e9f0、报告 582b6b6e。声明工况使用原始 10 mA 档。条件输出裕量与铜损另按原始固定压力和零辅助电流截距计算，不与声明工况合并。

|顺序|铜摘要|500 µm 的 VDDA−VDD₂ / µV|400 µm 的 VDDA−VDD₂ / µV|最小条件输出裕量 / mV|最大条件铜损 / mW|
|---|---|---:|---:|---:|---:|
|0|0d68435a|57.954410|57.880783|25.756672|2.097577|
|1|8d58dc56|58.094577|58.021002|25.537951|2.127118|
|2|dbe01a5a|57.942970|57.873424|25.753622|2.113048|
|3|8209d849|57.942940|57.873390|25.536878|2.141942|

四组均为 20/20 网。16 条显式旁路中最长 3209 µm，两个 EP 直连均 1680 µm。两档均为四倍细化。共 16 个逐源切点均获独立确认。固定压力任意分流的最小端差 +24.213186 µV，放宽至零总电流的浮点下界最低 −4.818474114488241×10⁻⁸ µV，保留原始符号。非负下界依赖结构前提。两档声明工况最大差 0.082840 µV。4096 个零辅助电流端点复验最大差 1.099×10⁻¹² V，直接求解电流残差最高 1.944×10⁻¹¹ A，功率残差最高 1.117×10⁻¹³ W。模型允许输入端子回送至约 32.5833 mA，需额外证据约束封装。压力包络无法证明 MCU、外部接口和漏电的实际工作上界。

上述 W8 结果只用于追踪开发过程。此前三张板的开窗问题在 W9 修复后，全部板均以各自的最终铜重新提取，不能沿用上表。正式 W9 目录位于 output/v0.57.0/project57/physical/supply/network。有关摘要和对照见 [Windows 复核记录](../../docs/validation-057.md)。
