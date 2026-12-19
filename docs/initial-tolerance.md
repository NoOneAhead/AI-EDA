# 用同一份器件声明复核初始容差

后续[同焊盘换件试验](pattern-edits.md)保留三段 RC 的原始失败记录，检查本体尺寸变化对重新布局和铜层的影响。

给 `hardware_project.brief.electrical` 加一个 `tolerance` 字段。沿用[端口、供电与负载定义](catalog-projects.md)，电阻和电容的初始容差从与实际 BOM 匹配的本地电气模型读取，实例分别变化。多个器件即使料号相同也独立计入。接线、器件、封装和模型都由工程解析。调用方不能传入仿真支路、隐含替代料或自报的精度。

|值|计算与限制|
|---|---|
|`nominal` 或省略|原来的 25 °C 标称直流和小信号交流结果|
|`corners`|额外遍历全部独立上下限组合。只约束所列端点，可能漏掉内部超限|
|`interval`|在端点之上检查整个初始 R/C 区间的直流与指定频率增益，核对已建模电阻的内部功耗峰值。缺少充分依据会返回 `E_MODULE_UNRESOLVED`|

一次可检查 1 至 12 个独立 R/C，最多 4,096 个组合、16 个指定频率。该限制不改变标称模式。省略的外部连接器负载视为开路。使用原模型中的理想电源、固定夹具与线性运放等效支路。未计温漂、偏压失容、器件相关性、寄生、带宽、压摆率、供电动态或噪声。报告中的 `conditional` 与 `application_unverified` 始终保留。本轮结果不能代表板级工作条件合格。

## 调用与修订

[直接输入](../output/composition-modules/ranges/cascade_range/input.json)可在根目录运行。首次使用前按[开发构建](ddr-readback.md)编译，将 `$exe` 指向生成的程序。

```powershell
Get-Content -Raw -Encoding utf8 output/composition-modules/ranges/cascade_range/input.json | & $exe hdi - --out build/filter-demo
python -B experiments/composition.py --audit build/filter-demo
```

从[原设计](../output/composition-modules/ranges/cascade/input.json)的 `review_open` 返回值取得修订号。下面是 `review_move.step` 的结构，使用 `preview: true` 预览，再按返回的 `next` 确认。

```json
{
  "from": "<parent revision>",
  "changes": [
    {"op":"constrain","electrical":{"tolerance":"interval"}},
    {"op":"set","id":"R1","param":"mpn","value":"ERA6AEB472V"}
  ]
}
```

`constrain` 按顶层字段更新电气夹具，未列出的字段保留，提供的 `ac` 列表整体替换。原设计没有夹具时需提供完整声明。与换料、改接或增删实例一起编译，任一约束失败则原修订保持不变。`impact.electrical` 列出要求改动，`impact.transfer` 列出修改前后响应。检查实际制造文件差异还需读取 `impact.artifacts`。

[超限预览](../output/composition-modules/ranges/refused/gain.json)的 `diagnostic.violation` 给出指标、实际值、允许范围和适用频率。`corner.high` 与 `low` 列出取值方向。`largest_step` 是只翻转一个器件时测得的最大变化。它提供灵敏度信息，仍需对新的完整声明复算。[内部反例](../output/composition-modules/ranges/refused/notch.json)使用 `interior.values_si`，未列出的器件取标称值。CLI 直接拒绝时这些字段位于顶层，未创建工程包。

## 区间算法及复核边界

* 复用电气内核的节点矩阵、稀疏分解、额定检查和交流测量。在本模型里，电容的直流导纳恒为零，因此每种电阻组合只算一次直流。独立复核从物理引脚和器件卡重建约化节点矩阵，每个组合都重算直流和各频点。
* 固定拓扑时，每个可变电阻的电导、每个电容的电容量分别乘一个秩一矩阵。行列式 D 和克拉默法则中的分子 N 对每一维单独为仿射函数，区间内的 (N,D) 因而可以用全部顶点的共同非负权重表示。直流 D 同号时电压落在端点范围内。固定一颗电阻后，最大绝对压降在其他维度的顶点取到。沿该电阻的边，电压电流对落在两端点的连线上，检查乘积的端点和二次函数内部驻点。独立复核另从端点电压电流计算戴维南电阻，重放所报峰值。
* 交流端口从固定单位理想电压源测量。令各顶点的相位 `d = D / |D|`，复数增益为 h。取单位方向 a 与 b。如果对所有顶点都有 `dot(a,d·h) ≥ L > 0`、`dot(b,d) ≥ |h| / U > 0`，由共同权重和三角不等式，整个区间满足 `L ≤ |h| ≤ U`。Rust 从带行置换的分解恢复相位，搜索公共正投影，再遍历全部顶点核对所选方向。独立复核用不同矩阵的 `slogdet`，以首个顶点为相位基准复算不等式。
* 这是理想线性模型上的浮点筛查。增益界对外扩 10⁻⁸ dB，额定功耗相对余量不足 10⁻¹⁰ 时保留未决。没有严格的浮点舍入证明，也未在所列频率之间插值。投影无法证明覆盖时，用至多 256 次有界试算寻找具体内部反例。搜索失败仍保留[未决结果](../output/composition-modules/ranges/refused/numeric.json)。

## 冻结开发证据

[冻结记录](../output/composition-modules/ranges/freeze.json)覆盖 347 个库文件，Windows 可执行程序 SHA-256 为 `3c40f2f4825b132f10333cbba357b4e087d5fc543feacb15ffde19401a36fdc7`。原题、正式 L3 6/10、盲题和实物状态不变。以下各组保持同一电压、负载、频率和验收窗口。

|旧设计中触发失败的条件|原端点，dB|只改一颗电阻|新区间界，dB|
|---|---:|---|---:|
|[缓冲 10 kHz](../output/composition-modules/ranges/cascade_range/edit/session.json) ≥ −10|−10.032573|R1 改为同值 4.7 kΩ ERA6AEB472V|−9.962607 至 −9.791172|
|[放大 100 Hz](../output/composition-modules/ranges/gain_range/edit/session.json) ≤ 6.1|6.103997|R2 改为同值 10 kΩ ERA6AEB103V|5.968972 至 6.064824|
|[三级 RC 1 kHz](../output/composition-modules/ranges/three_range/edit/session.json) ≥ −7.1|−7.119994|slow_R1 改为同值 10 kΩ ERA6AEB103V|−7.080240 至 −6.889385|

三处精度均从 ±1% 改为 ±0.1%。只换[末级电阻](../output/composition-modules/ranges/refused/last.json)仍得到 −7.101082 dB。没有改动原模块的料号白名单，按同一器件库把中间一级展开成两个直接实例，保留位号和引脚连接。单独[展开原料号](../output/composition-modules/ranges/contrast/expanded/input.json)时 PCB 和走线不变。[只换料](../output/composition-modules/ranges/contrast/precision/input.json)便复现了布局变化。最大本体宽从 1,400 改到 1,350 µm，高度从 600 改到 700 µm。这一轮该板所有 5 个网络都重新走线。另 6 次修改的走线不变，其中缓冲板的顶层阻焊仍然发生了变化。

[两份独立反例](../output/composition-modules/ranges/refused)用于展示内部漏检。
* [双 T 网络](../examples/composition/twin-t.json)在 1.6 kHz 人为设置了上下限。256 个端点增益均在 −100 至 −30 dB 内。第 3 次内部试算在四个 9,947.214 Ω 处得到约 1.41×10⁻⁶ V/V，低于 10⁻⁵。
* [临界分压](../output/composition-modules/ranges/divider/input.json)的 33 Ω 电阻标称和两个端点均低于 0.25 W，33.165 Ω 处达到 0.2500005 W。微小差异只检验算法。

[汇总](../output/composition-modules/ranges/summary.json)包含 7 份标称基准、7 份区间复验和 2 份故意只查端点的反例。16 份直接工程及 7 份分支冷算各通过 6 项独立物理与制造检查。7 次确认均能回滚，各自与直算的 20 个交付文件相同。另做 16 次[详细冷启动](../output/composition-modules/ranges/cold.json)，含收据共 336 个文件逐字节相同。7 份区间结果共 216 个端点、864 次独立直流和交流求解及 18 次功耗峰值重放。独立复核拒绝 70 次篡改。CLI 与 MCP 复现相同的 8 组拒绝或未决结果。

### 成本和重放

- [同输入对照](../output/composition-modules/ranges/cost.json)每轮七次冷启动 `hardware_project`，七份标称输入相同，合计 9,129 B / 3,362 Token。旧版两轮 0.864、0.838 秒，返回 9,441、9,440 B，各 3,287 Token。新版两轮 0.863、0.790 秒，返回 9,442、9,440 B，3,301、3,287 Token。各自所有工程文件和收据相同。仅两轮测量不能推断稳态速度。
- 开启区间与换料后输入有变化。七次合计 9,326 B / 3,411 Token，两轮分别 1.030、0.941 秒，输出 12,033、12,032 B，4,337、4,330 Token。单独的 16 次详细冷启动合计 2.312 秒，输入 21,194 B / 7,764 Token，输出 372,328 B / 138,838 Token。16 次独立直接复核约 2.67 秒。
- 七次分支编辑共 42 次 MCP 调用，输入 20,416 B / 7,543 Token，输出 91,470 B / 33,039 Token，合计 2.184 秒。分支 CLI 冷算另用 1.824 秒，独立复核 1.281 秒。Token 为本地 `o200k_base`，未计外部推理。调用成本不含本机编译。
- 相对 `429ede35`，通用内核、声明和测试 +1,070/−29 行，板型专用 Rust 0 行。复用电路矩阵、声明重编译、分支审查和组合实验，Python +727/−43 行。Rust 回归 820 项通过，保留历史消融 1 项忽略。原标称和器件组合的 23 份历史工程及编辑记录重放维持原状态。

第一条命令在项目根目录只读复核。第二条另用全新输出目录，替换开发程序路径后运行。要记录与历史程序的同输入对照，可向 `study` 传入第四个参数作为前一程序路径。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/ranges
python -B -c "from pathlib import Path as P; import composition as a, module_ranges as r; print(r.study(P('build/ranges-repeat'),a,P('target/composition/release/aieda.exe').resolve()))"
```
