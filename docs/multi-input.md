# 同时驱动多个信号端

[两路激励和两路输出](../examples/composition/multi-input.json)是完整的 `hardware_project` 输入。A、B 经不同电阻接到 U、V，U 和 V 之间另有 2.2 kΩ，V 对地接电容。U 和 V 分别接 3.3 kΩ、10 kΩ 测量负载。求 U 时保留 V 的负载，反之亦然。可把同一输入交给 CLI 或 MCP。

```powershell
./target/release/aieda.exe hdi examples/composition/multi-input.json --out build/dual-input
```

在 `brief.electrical` 中保留 `input`、`source_ohm`、`bias_v`。新增的 `drives` 按连接器网名声明额外的对地戴维南源。每路给出有限直流偏置和正源阻抗，可选 `ac_ratio`。该比值以主输入的开路交流电压为基准，允许负值，省略时表示仅提供直流偏置，交流求解保留源阻抗。仅支持实数比例和原有线性模型。声明的外部激励不会进入板载 BOM。实际增加接口和器件必须显式编辑 `instances`。

例如在[双输入混合板](../output/composition-modules/multi-input/mix/input.json)上预览一次反相半幅激励。以下数组作为 `review_move` 的 `step.changes`，`step.from` 填入 `review_open` 返回的当前修订。沿用预览的 `next` 确认或撤销。

```json
[{"op":"constrain","electrical":{"drives":{"B":{"bias_v":0,"source_ohm":1000,"ac_ratio":-0.5}},"ac":[{"hz":800,"gain_db":[-18.6,-17.5]}]}}]
```

默认简报的 `transfer.drives` 给出端口实际电压和带符号电流，流入板为正。要求板级电热检查时，`rail_screen.ports` 须明确每路注入端和回流端。检查各焊盘的带符号电流、每网电流平衡、器件功耗和电源负载。激励条件不替代运放、稳压器、装配和负载模型的适用性验证。

## 冻结程序和结果

[冻结摘要](../output/composition-modules/multi-input/freeze.json)为 `d989d59de0aacbc4fd1c61e1852fbd8a35e537d40577886becc5f979cb65d33a`，353 份库数据。旧程序 `042c48b00729f7d16541c183b79179c8de7ef483927887c072056bd225784ad5` 在[相同输入](../output/composition-modules/multi-input/baseline)上全部拒绝未知的 `drives`。新程序一次冻结完成下列六份交付，未预填坐标或走线，保持同一器件库。

|设计|器件 / 网|输出直流 V|增益 dB|容差顶点|
|---|---:|---:|---|---:|
|[混合](../output/composition-modules/multi-input/mix/package)|4 / 4|0.250000|−6.0206，800 Hz|4|
|[反相半幅](../output/composition-modules/multi-input/opposed/edit/session.json)|4 / 4|0.250000|−18.0618，800 Hz|4|
|[第三路信号及电阻](../output/composition-modules/multi-input/third/edit/session.json)|6 / 5|0.600000|−10.4576，800 Hz|8|
|[双负载](../output/composition-modules/multi-input/taps/input.json)|6 / 5|U 0.979561，V 0.730117|100 Hz 下 −6.185、−11.787，8 kHz 下 −6.898、−14.314|16|
|[滤波器偏置 2.5 V](../output/composition-modules/multi-input/offset/input.json)|11 / 8|1.716135|−5.642、−6.086、−16.389，100 Hz、1 kHz、10 kHz|64|
|[偏置 0.25 V](../output/composition-modules/multi-input/shift/edit/session.json)|11 / 8|0.641918|同上|64|

反相与偏置修改保持 PCB、网表和 CAM 不变。第三路引入 R3 和 in2_J，改变三个网络、走线与制造文件。偏置调低后，调节端注入由 +71.259 µA 变成 −35.629 µA，电源及板级工况随之重算。单独保留原窗口会被[增益](../output/composition-modules/multi-input/refused/gain-direct.json)或[偏置](../output/composition-modules/multi-input/refused/offset_limit-direct.json)反例拦截。[第一份接线](../output/composition-modules/multi-input/refused/dangling_ground.json)只给 J1.4 接地，该网缺少第二个端点。加监测插座后通过，反例通过删除该插座复现。

六次直接交付与三次编辑分别通过结构、几何、CAM、M09、M10、M11 六项复核。126 个[冷算文件](../output/composition-modules/multi-input/cold.json)逐字节相同，三次撤销恢复父修订。独立脚本按器件和引脚重建网络，以诺顿电流注入和导纳求解，再用混合星形电路的解析解交叉检查。八个拒绝反例经 CLI、MCP 验证，67 个电压、激励、端电流和板面注入篡改被拦截。

[四次板面电流复算](../output/composition-modules/multi-input/currents)各含 7 网、134 节点、127 支路，最大节点电流残差 9.33×10⁻¹⁵ A，端电压差小于 9×10⁻¹⁶ V。假定均匀对流 12 W/(m²·K)，两版最高温升为 11.3391 K 和 11.2983 K。[热复算](../output/composition-modules/multi-input/loss)从 CAM 重建几何，共用内核的局部损耗输入。相同 8×8 铜面采样时热点单元一致，差值均小于 0.0000003 K。1 mm 网格改用 32×32 采样后温升最多降低 1.327 K，0.5 mm 网格降低约 0.187 K。网格、边界条件及实测有效性均未确认。

## 成本与复验

下表合计请求与应答，使用 o200k_base，耗时包含并行回归干扰。旧程序只产生错误简报，不能据此比较完成任务的速度。

|范围|调用数|字节|Token|秒|
|---|---:|---:|---:|---:|
|原程序拒绝|6|10,738|3,752|0.182|
|日常 CLI|6|22,846|8,209|1.340|
|MCP 编辑和撤销|18|69,895|24,602|1.287|
|详细冷算|6|199,607|74,241|1.906|
|编辑重放|3|11,745|4,445|1.155|
|电流矩阵及热源导出|8|357,566|242,191|0.944|
|反例 CLI 和 MCP|40|88,864|31,318|1.741|

CLI 日常进程合计采样 CPU 1.23 秒，峰值内存最大约 20.7 MiB。独立回读另用 2.777 秒和 1.535 秒。复用原工程入口、线性求解、容差覆盖、板面电流与热模型。Rust 通用逻辑 +98/−8 行，定向测试 +54 行，按板名增加的分支 0 行。Python 复核与用例 +368/−5 行。在同一库上用新程序重做 20 份已有工程，425 个交付文件与对照程序逐字节相同，120 项复核通过。开发试验不计入冻结公开题。

本分支 Rust 全量测试 893 项通过，按原配置忽略 1 项。当前检查器复验了 `dc-ports` 与 `series`。另从 `loads`、`ranges`、`supplies` 和 `dc-ports` 逐件重算 59 份旧板的电路。较早的 `loads`、`ranges`、`supplies`、`dissipation` 制造文件缺少成孔声明，前三组还使用旧盖油表达。当前 M09 拒绝，使用历史复核程序 `bf748ba7` 可重现当时结果。`multiple` 的旧布局摘要沿用 `2d8aecde` 复核。未改写旧证据。

```powershell
$env:PYTHONPATH = "build/gerberparser;build/em19/independent;experiments"
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/multi-input
```

[完整重做](../experiments/module_drives.py)调用 `study(folder, api, exe, before)`。传入全新目录、`composition` 模块、新旧两个程序路径。原归档和[旧版单输入实验](../output/composition-modules/dc-ports)保留。
