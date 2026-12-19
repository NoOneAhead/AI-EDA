# 模块电源、外接负载与稳压器损耗

在 [双输出例子](../examples/composition/regulated.json)里，5 V 输入给 TLV75533PDBVR 稳压器与 REF3433IDBVR 基准供电。两个 3.3 V 输出各自独立。只用已有的 `hardware_project`、器件库、层级库与电气求解器。负载接在引出的输出与地之间，单位 mA。信号源与末端负载可另见[有源滤波器](../examples/composition/powered-filter.json)。例子可直接用作项目请求。

```json
{"op":"constrain","electrical":{"rail_load_ma":{"V33":120,"REF":8}}}
```

这条修改整体替换外接负载表。表中只填外部需求，板上元件电流由求解器计算。不接受输入电源、未引出的输出和负载不明的有源模型。省略电气夹具仍可做物理设计。控制板加稳压器的试验只验证供电连接、额定电压范围、去耦与制造文件，没有 MCU 动态电流模型。

[物理连接](../src/hdi/brief/modules/physical.rs)从已知电源出发，按依赖顺序给供电网络赋值。检查器件卡的并接脚、空脚、引脚范围、输出标称值、去耦及回流。拒绝环路、缺失输入、同网多源。[电气模型](../src/hdi/brief/modules/transfer/supply.rs)分别记录外部需求、板上电流与正向运放输出电流。串联稳压器的上游也承担下游电流。静态损耗包含输入电压乘自身静态电流。仅为标称 25 °C 下的固定输出和静态估计，不证明有效电容、稳定性、启动、瞬态、输出误差、板级压降、结温或安全裕量。被动容差区间只覆盖已有的传输与电阻功耗判据。

既有 2.2 µF 器件 C2012X7R1C225K085AB 补入最大外廓 2200 × 1450 × 1000 µm。依据 [TDK 第 37 页料号表](https://product.tdk.com/en/system/files/dam/doc/product/capacitor/ceramic/mlcc/catalog/mlcc_commercial_general_en.pdf#page=37)和[第 3 页 C2012 尺寸表](https://product.tdk.com/info/en/catalog/spec/mlccspec_commercial_general_midvoltage_en.pdf#page=3)。[证据摘要](../library/system/evidence/C2012X7R1C225K085AB.json)只校验转录数据。旧料号的供货和选用仍需复核。

## 冻结程序和证据

[程序与 348 份数据清单](../output/composition-modules/supplies/freeze.json)的程序 SHA-256 为 `71168c7377a91716ebf0ece1578d63d51cadaefbe2bd4e70dc924bd69eb02058`。[10 份两层交付及 6 次修改](../output/composition-modules/supplies/summary.json)分别经独立网表、几何、CAM、M09、M10、M11 复核，合计 96 项通过。10 次详细冷算含收据 212 份文件逐字节相同。MCP 修改都通过预览、确认、分支冷算和原修订回滚。生成器独立复核状态仍为 UNKNOWN，原始审阅风险保留。

|变化|器件 / 网 / 去耦|可复核结果|
|---|---|---|
|双输出改为逐脚声明|8 / 4 / 4|物理板、原理图、BOM、CAM、去耦、夹具和电气结果相同，仅来源相关文件变化|
|外接负载 80、5 改成 120、8 mA|8 / 4 / 4|稳压器与基准从 136.125、8.86 mW 变为 204.125、13.96 mW，走线不变|
|稳压器另加 1 kΩ 分流|9 / 4 / 4|需求 83.3 mA，损耗 141.735 mW，装配图与铜层更新|
|分别移除基准或稳压器|各 5 / 3 / 2|留下对应的输出与两颗电容，接口重新绑定|
|滤波输出负载 100 kΩ 改成 10 kΩ|9 / 7 / 3|约 5.130 → 5.220 mA，布线不变，R/C 32 个顶点和区间重算|
|MCU 与 RS-485 加板载稳压器|20 / 12 / 8 → 23 / 13 / 10|新增输入网、稳压器、两颗电容和实际铜层连接|

[12 组错误](../experiments/module_supply.py)在直接调用和受保护的预览中均被拒绝，不留新包。采样脚错误返回[两端引脚、网络和纠正建议](../output/composition-modules/supplies/refused/sense-direct.json)。外接 499.875 mA，运放自身 0.120 mA，输出约 0.010 mA，合计约 500.005 mA，[超过额定值](../output/composition-modules/supplies/refused/over_buffer-direct.json)。独立 Python 求解器按原始脚表重建连接、列方程并重算负载和功耗，核对三处超限，拒绝 116 处数据篡改。

[对照与失败](../output/composition-modules/supplies/pressure/results.json)保留旧程序无法识别 NC、基准和负载的结果。开发初版在 VIN 留下窄缝，M09 为 UNKNOWN。平行线间只有局部相切时，改为核对整个带状区域是否已覆盖。修复保留器件、过孔、探点和原线路，仅增加两段 VIN 铜，独立 M09 通过。四层双输出在 49,970 次布局候选后失败，四层控制板虽能交付但内层铜分布导致 M09 失败。两项均不计入两层通过数。

## 成本与复验

使用相同的七份已有设计和同一数据目录交叉运行。两版本每份收据一致，首次独立复核分别耗时 1.436、1.452 秒。时间差不足以据此判断性能变化。简报与详细冷算分开计。Token 按本地 `o200k_base` 计算。

|调用|输入 B / Token|输出 B / Token|秒|
|---|---:|---:|---:|
|旧 7 次|9,999 / 3,707|9,847 / 3,468|1.415|
|新 7 次|9,999 / 3,707|9,847 / 3,475|1.407|
|新 7 次|9,999 / 3,707|9,847 / 3,482|1.417|
|旧 7 次|9,999 / 3,707|9,847 / 3,475|1.395|
|另存简报 10 次|12,991 / 4,564|14,540 / 5,064|2.522|
|详细冷算 10 次|13,131 / 4,604|307,760 / 116,095|2.492|
|MCP 36 次|17,380 / 6,318|73,226 / 26,004|2.609|
|分支冷算 6 次|9,433 / 3,400|7,583 / 2,994|2.461|
|直接拒绝 12 次|16,327 / 5,850|3,243 / 872|0.279|

另存的首次独立复核用时 3.441 秒，六次分支 1.887 秒。相对 `68d64fe4`，通用 Rust +352/−59 行，Rust 测试 +172 行，专用板型 Rust 0 行。复用已有组合验证、交叉测量、受保护的编辑与冷算编排，Python +669/−85 行。Rust 826 项通过，既有消融忽略 1 项。历史 catalog、transfer、ranges、patterns 和本组归档通过复验。[公开十题](validation-071.md) L3 保持 6/10，L4 保持 0/10，盲题封存。开发数据不代替实物及认证。

在项目根目录复核归档只需前两行。重做交叉对照用全新目录和三份程序。旧版为 `68d64fe4`，窄缝对照是开发调试程序。要复现相同几何缺陷，可在独立副本中只把 `src/hdi/carrier/seams/fill.rs`、`src/hdi/carrier/slot_guard.rs` 和 `src/hdi/carrier/slot_guard/bridge.rs` 三个文件退回 `68d64fe4` 并构建，重新编译后的摘要应另记。所有程序在当前工作目录读取相同器件数据。

```powershell
$env:PYTHONPATH = "build/gerberparser;build/em19/independent;experiments"
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/supplies
python -B -c "from pathlib import Path as P; import composition as a, module_supply as m; print(m.study(P('build/rail-repeat'), a, P('build/regulate/rail.exe'), P('build/limits/patterns.exe'), P('build/regulate/driver1.exe')))"
```
