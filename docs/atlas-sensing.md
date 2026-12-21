# 用一份冻结程序复验两类电路

本轮把 [串行接口和采集板](atlas-link.md) 与 [电压检测板](../examples/composition/sensing) 放在一次只读 Atlas MCP 会话中。AI 选择参考位置和保留的支路，明确声明本地替代、负载与约束。通用投影脚本从源图板取数，交给已有 `hardware_project` 生成实际交付件。设计声明不含器件坐标、走线或预制 PCB。没有调用第三方 EDA 布局布线程序。

## 可复验的证据

- [会话与冻结摘要](../output/atlas-link/joint/session.json) 包含两份原始报告的 SHA-256、选型与取证分项成本。[检测板报告](../output/atlas-link/joint/sensing/report.json) 和 [接口及采集板报告](../output/atlas-link/joint/atlas/report.json) 保留所有修订、检查、反例和测量。二者字节未重排。
- [原件抽核](https://github.com/NoOneAhead/OpenHardwareAtlas/blob/36186810978f095c5705339ee98292ce5a390b7d/docs/sensing-replay.json) 检查 4 个位置和 30 个符号，覆盖局部端子、值、原始图板及布线尺寸。并未独立重建整棵层级图。保留 [筛选、端子映射和首次失败](../output/atlas-link/joint/sensing/projection.json)。
- Rust 可执行文件 `ff1aabf8b2f3945b880cb5053451019242117810162a0f611878ce3a1c595c68` 与上一轮 70 µm 实验相同。新检测板接入前扩展了 Python 投影与独立读图。联合复验开始后锁定同一程序、353 个库文件、839 个实验脚本、74 个 Atlas Python 文件和两组声明。快照为 `d5c90ea1acd4c58771654378e67dbac20afbf2377e33778857943ddcb1d1bbdd`。摘要首尾相同。运行环境及 Python 依赖未做字节级冻结。
- 12 个设计与 9 个编辑分支通过 M09、M10、M11、l2 脚本、几何和 CAM 复核。再次对 33 份交付包共 700 个清单条目重算文件摘要。12 对直接构建与冷算逐字节相同，9 个编辑分支的回滚修订均为父修订。改型分支的物理修订等于直接构建结果，分支修订还记录了父关系。全部 21 个修订与分开运行时一致。30 次拒绝检查按用例名去重后为 21 类。开发实验不改动公开十题、盲题、既有失败、实物及认证结论。

## 用开源原理图和 PCB 组装电压检测板

|参考位置|可核对的事实|本地设计决策|
|---|---|---|
|[silkscreen-pcb U3](https://github.com/iandchasse/silkscreen-pcb/blob/f111ee719efa5462f153375f9c36fe331b275ad7/silkscreen_pcb.kicad_pcb)|图板核对覆盖 96%，两层，观测最细 200 µm。1、3 脚接输入，4 脚显式悬空|复用 TLV75533PDBVR 及本地供电模块的去耦。另一个 U7 的 4 脚接地，与本地 NC 要求冲突。此取舍只针对所选模块。[TI 的 DBV 管脚表](https://www.ti.com/lit/ds/symlink/tlv755p.pdf#page=3) 将 4 脚列为内部未连接。|
|[WICI D3、R14](https://github.com/tmierzwa/WICI/blob/2da1363be892e240268d4bb1f2b278261882e94b/hardware/dev-bench/cad/plytka-nosna.kicad_sch)|图板核对覆盖 81%，两层，观测最细 187.4 µm。D3 两端接地和 3.3 V，中点接检测网。同一修订的 R14 为 100 kΩ，R15 为 20 kΩ，C5 为 100 nF|保留分压和滤波，替换本地 R/C。用两只 10 kΩ 串联代替 R15，必须核对总值且中点 MID 无其他负载。另做无 D3 的独立版本，检验负载与缓冲的差别。|

来源线宽、层数和文件摘要参与筛选。源板设置、实际几何、目标工艺分别保存。目标板 52 × 38 mm，两层，线宽与间距 150 µm，最小成品过孔 250 µm。每版有一页原理图和 12 个 CAM 文件。稳压输入 VIN 与信号 AIN 独立。两个内部串联端子不计为复用端子。库中缓冲器为 TLV9002IDR。不能继承来源的制造能力、许可、实测指标或应用额定值。

|设计|器件 / 网络|来源端子 / 全板|线段 / 过孔|简报输入 / 输出 Token|构建 / 复核秒|
|---|---:|---:|---:|---:|---:|
|monitor 分压与双二极管|10 / 6|14 / 28|72 / 3|471 / 345|0.124 / 0.321|
|follower 加缓冲器|12 / 8|14 / 38|98 / 3|513 / 344|0.194 / 0.290|
|linear 无二极管|9 / 6|11 / 25|56 / 0|548 / 695|0.165 / 0.269|
|buffered 无二极管，带缓冲|11 / 8|11 / 35|100 / 3|586 / 709|0.261 / 0.407|

R15a 沿 X 移动 100 µm 后，只有 MID 与 SENSE 两网改变。BOM 和逻辑网表未变。两个加缓冲器的编辑均增加 2 个器件，并重算 8 条网，分别移动 8 和 9 个原有器件。功能改型尚未达到同等的布局局部性。

## 失败与电气边界

首次生成 monitor 时，独立读图器不支持三脚 SOT。保留原修订 `e92c09d7` 与未支持记录。补齐按脚距、行距和焊盘尺寸重建三脚 SOT 的通用规则后，同一份包通过复核。原理图、网表、器件身份、实际焊盘、走线、钻孔和 CAM 由已有独立脚本读回。

仅在未装二极管的两版中计算线性传递。声明信号源 1.5 V、50 Ω，负载 100 kΩ，供电外部负载 5 mA。直接输出为 0.214194 V，加缓冲后为 0.249893 V。初始容差 64、128 个角点的直流范围分别为 0.213858–0.214531 V、0.249477–0.250310 V。每个角点独立求直流及 10、100、1000 Hz 的增益，报告还保留区间校核与功耗。下臂一只 10 kΩ 误换成 100 kΩ 时得到 0.515456 V，越限拒绝。总阻值不符和中点额外分支在组装阶段拒绝。

带 BAT54SLT1G 的版本只完成结构与制造回读。强行使用线性求解会得到 `E_MODULE_MODEL`，不能用无二极管版本替代。[onsemi 数据表](https://www.onsemi.com/pdf/datasheet/bat54slt1-d.pdf#page=2) 的反向漏电界限带有特定测试条件，不能直接当作本电路低反压和全温界限。还缺漏电、过压瞬态、实际源和负载、温升与样机测量。

## 费用和复现

整轮 244.48 秒，含 25.40 秒的 Atlas 启动。预算沿用每个设计 1,800 秒、8 GiB、8 个逻辑核、零手工编辑。进程采样无法保证瞬时峰值。以下 Token 为 `o200k_base` 的业务载荷计数，未包括工具定义、协议封套和大模型推理。选型、详细读取和负例分开。编排和磁盘统计计入总时间。

|操作|调用|输入 / 输出字节|输入 / 输出 Token|秒|
|---|---:|---:|---:|---:|
|Atlas 简短选型|4|777 / 4258|256 / 1672|1.311|
|Atlas 详细取证|8|1013 / 42917|362 / 15545|2.512|
|Atlas 取反例|2|227 / 11932|81 / 4564|1.744|
|直接构建简报|12|20115 / 15358|7310 / 5180|42.979|
|独立冷算详报|12|20283 / 413149|7358 / 162195|42.913|
|MCP 修改与回滚|54|30221 / 88029|11226 / 31311|52.544|
|修改的冷算|9|17925 / 8937|6693 / 3565|53.139|
|求解拒绝，计时包括本地检查|9|13819 / 2459|5011 / 598|0.488|

直接构建与编辑的独立读图分别共 11.335 和 8.188 秒。保留逐次数据，缺测项不估算。按 [Windows 构建说明](atlas-link.md) 设置 `$exe`。在空目录运行。仅重建 [12 个标准输入](../output/atlas-link/requests) 中的一个设计时，使用以下两条命令，无需数据库。

```powershell
& $exe hdi output/atlas-link/requests/follower.json --out build/one-follower
python -B experiments/composition.py --audit build/one-follower
```

复验来源与全部编辑需要本地 Atlas 快照、对应原件和各自的 Python 环境。依赖同一份库和源文件，构建环境不同可导致 exe 摘要变化。保留原始输出目录。

```powershell
python -B experiments/composition.py --exe $exe --out build/atlas-joint-new --atlas ../OpenHardwareAtlas --atlas-python ../OpenHardwareAtlas/.venv/Scripts/python.exe --atlas-input examples/composition/sensing --atlas-input examples/composition/atlas
```
