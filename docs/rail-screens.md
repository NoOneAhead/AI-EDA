# 从端口负载到实际铜版的直流与温升筛查

在[双输出稳压板](../examples/composition/rail-screen.json)上，5 V 输入分别供给 3.3 V 稳压器和 3.3 V 基准，两个输出在连接器处分别带 80 mA 和 5 mA。板框为 52 × 38 mm。所有布线、探针和发热端都由声明和器件模型推导。可直接查看[可编辑原理图](../output/composition-modules/rail-grid/wide_37/package/schematic.json)、[预览](../output/composition-modules/rail-grid/wide_37/package/page-001.svg)、[PCB 与网表](../output/composition-modules/rail-grid/wide_37/package/design.json)、[物料表](../output/composition-modules/rail-grid/wide_37/package/cam/BOM.csv)、[制造清单](../output/composition-modules/rail-grid/wide_37/package/cam/manifest.json)和[独立报告](../output/composition-modules/rail-grid/wide_37/independent.json)。

## 使用现有入口

从项目根目录运行，输出目录须为尚未创建的新路径。命令沿用独立验收环境。单次交付的回读核对几何、制造、负载和审阅记录。完整实验另从 Gerber 和钻孔重建热网络。

```powershell
$env:PYTHONPATH = "build/gerberparser;build/em19/independent;experiments"
build/screens/mesh.exe hdi examples/composition/rail-screen.json --out build/rail-example
python -B experiments/composition.py --audit build/rail-example
```

沿用 `hardware_project` 和 [`constrain` 修改](layer-edits.md)。下列操作适用于已打开的四层电源板。通过 `review_move` 的 `step.changes` 提交，`step.from` 取当前修订。先预览，再按预览中的 `next` 确认。以[切换工艺](../output/composition-modules/rail-grid/single_37/edit/session.json)和[修改负载](../output/composition-modules/rail-grid/two_next/edit/session.json)为例。对超限板，直接项目调用保留结构包供回读，预览只返回诊断并保留原分支。

```json
{"op":"constrain","copper_um":[70,35,35,70],"laminate_entry":37}
```

`brief.electrical.rail_screen` 是可选工况。将每个外接负载绑定到同一个连接器上的供电、回流触点，单位与[外部负载表](regulated-power.md)一致。每次设置整体替换该对象。

```json
{
  "ports":{"V33":["header_J.1","header_J.3"],"REF":["header_J.2","header_J.4"]},
  "pitch_um":[1000,500,250,200],
  "h_w_m2k":[5,10],
  "basis":"Assumed uniform film coefficient on both faces. Fixed full load. No enclosure data.",
  "spread":true
}
```

- 支持已建模的稳压供电、接地电阻和显式负载。输入供电与回流取自同一外接插座的角色。功率引脚按器件模型区分，单独的采样引脚不能作载流端。计入静态电流，稳压器损耗全放在功率回流焊盘，电阻损耗均分到两端。不接受调用者注入功耗、外接信号源或未识别的支路。
- 网格由粗到细给 2 至 4 个偶数节距，范围 100 至 1,500 µm，须整除长宽，每层至少 2 × 2，总层格数不超过 300,000。散热系数给 1 至 2 个递增值，范围 0.1 至 500 W/(m²·K)。在公共环境温度上端、最终探针和实际铜段上算全部组合。
- 启用 `spread` 时，四层板在布置探针前按发热量选择通往内层平面的焊盘。复用渐变线宽、间隙、连通、去耦、功率、铜平衡和开口检查，最多试 12 个方案，最多接受 4 处局部加宽。依旧复查最终铜版。工艺条目决定叠层、线距、孔与盘，不能只改温度计算的铜厚。
- 简报的 `written` 与 `artifacts` 指出可用文件。内置独立复核状态保持 `UNKNOWN`。查看 `rail_screen` 的最热工况、压降余量和稳压余量。任一收敛工况超限即 `FAIL`，无确定超限但有未收敛或超域时为 `UNKNOWN`。两者都拦截工程通过。全部满足仅标记 `screened`。检查 `risk`、`holds` 与 `next`，按需读 `review.json` 或[被拒预览的只读工况](../output/composition-modules/rail-grid/refused/two_full.json)。

## 同一负载下的铜厚和局部修改

[冻结清单](../output/composition-modules/rail-grid/freeze.json)绑定程序 SHA-256 `965cf87e2976cec563e17c225af220d12a448047052e8d574d0f1fc81215529a` 和 348 份库数据 `11269aaf1c3b0be30a5095074f7aab03b49ca258cfeeaba04eccfcce1de89260`。本组为开发实验。环境 45 °C，允许温升 30 K。每行比较同一叠层的八个工况。两只器件的接地引出段由程序局部加宽，复核时从原始布线重放每段宽度、起止点和铜版摘要。

|外至内对称铜厚 µm|介质 µm|原峰值 K|加宽后峰值 K|加宽后最热网格 µm|判定|
|---|---|---:|---:|---:|---|
|35 / 35|93 / 230 / 93|35.675|26.795|200|条件满足|
|70 / 35|93 / 130 / 93|31.331|22.842|200|条件满足|
|70 / 70|305 / 630 / 305|59.475|31.470|500|超限|

[工艺 37 未加宽](../output/composition-modules/rail-grid/standard_37/package/review.json)在 500、250、200 µm 的六个工况里最高 29.791 K。加入 1,000 µm 后最高 31.331 K，保留超限。叠层同时改变介质厚度、孔盘和布线规则，全层加厚也可能超过目标。网格差异本身需要继续查明。

[固定图形和名义总厚度](../output/composition-modules/rail-grid/sensitivity.json)另算 h = 10 W/(m²·K) 下的敏感性。改变外层铜时只调整中心介质厚度。两层交付仍用 35 µm，70 与 105 µm 均为模型假设。四层对照在常规加宽板上固定内层 35 µm，保留原孔、线形与器件位置。假设叠层都没有制造放行。

|板型及网格|外层 35 µm|外层 70 µm|外层 105 µm|
|---|---:|---:|---:|
|两层 500 µm|100.85 K|79.85 K|70.41 K|
|两层 250 µm|125.97 K|98.35 K|85.65 K|
|四层 500 µm|19.92 K|18.27 K|17.90 K|
|四层 250 µm|22.32 K|18.32 K|16.40 K|

## 独立检查和修改

[25 份项目](../output/composition-modules/rail-grid/summary.json)包含 22 份电热筛查和 3 份相同电路的基线。80 个工况下，14 份设计满足全部声明条件、7 份超限、1 份超域。每个项目的六项独立复核覆盖 M09、M10、M11、L2、几何与 CAM，150 项通过。9 次声明修改同样通过 54 项。直接项目的 [557 个冷算文件](../output/composition-modules/rail-grid/cold.json)含收据逐字节相同，另有 201 个分支文件。负载从 10 mA 改为 12 mA 时布线与制造文件不动，改变请求、源、设计和审查记录。层数改变则重新布局布线。

- 15 份无效声明分别由 CLI 和 MCP 拒绝。覆盖工艺错配、无效网格、散热参数、错误端子、功耗注入与欠压。3 次有物理结果的预览被拒，原修订未被替换。可按返回摘要查看工况，错误摘要、跨修订或文件混用共 9 次被拒。篡改模型、端口、功率、工况、热点、判定或公共约束共 427 次均被拦下。
- [3.799 V](../output/composition-modules/rail-grid/refused/undervoltage-direct.json)低于基准源允许的输入。[3.801 V](../output/composition-modules/rail-grid/lost/package/review.json)在名义直流模型中有 1 mV 余量，计入往返铜损后最低余量 −0.423 mV，变成 `regulation_lost`。[3.802 V](../output/composition-modules/rail-grid/margin/package/review.json)用同一图形得到 +0.577 mV。这个边界只验证判断逻辑。另一个[两层工况](../output/composition-modules/rail-grid/tight_drop/package/review.json)收紧压降比到 0.00001，温升 14.77 K 仍因压降被拦下。公共板型的限制保持原样。
- [250 mA 压力工况](../output/composition-modules/rail-grid/outside/package/review.json)超出热模型范围，保留 `UNKNOWN`。拒绝把中间迭代值当稳态温升。
- [16 次局部移动](../output/composition-modules/rail-grid/moves.json)分别以 3,000 步为限。7 次因过孔、装配边界或间距冲突拒绝。[9 次生成新修订](../output/composition-modules/rail-grid/local.json)，预览实际求解 18 个工况，受保护确认复用 18 个，冷算重求全部工况。复核 197 个分支文件，均回滚到父修订。8 次独立复核全过，1 次 M09 为 `UNKNOWN`。两层板分流电阻向 +X 移动 100 µm 后，V33 焊盘和探针支线之间出现 [90 µm 窄缝](../output/composition-modules/rail-grid/shunt_two/shift_01/independent.json)。改为向 −Y 移动 100 µm 后[通过](../output/composition-modules/rail-grid/shunt_two/shift_04/independent.json)。两次都保留原来的 73/76 个线段和全部测试接点。
- [独立热复算](../output/composition-modules/rail-grid/loss)从 Gerber 和钻孔重建薄层热网络，以独立稀疏求解器计算。固定来自 Rust 的电阻损耗分布，另由端口电流和往返压降核对铜损和，重新按器件焊盘注入热量。15 个工况在相同离散条件下热点均相符，峰值最大绝对差 1.102 × 10⁻⁶ K 以内。计入积分密度变化共 29 次独立求解，用时 127.404 秒，最大能量不平衡小于 8.1 × 10⁻¹² W。铜损场仅在离线核验时单独读取，简报不传场数据。

[全层 70 µm 加宽后的 500 µm 工况](../output/composition-modules/rail-grid/loss/wide_46-1.json)在每边 8、16、32 个采样点时分别为 31.470、28.683、27.380 K，跨过 30 K 限值。分歧未解，保留原超限。[外层 70 µm、内层 35 µm 加宽后的 200 µm 工况](../output/composition-modules/rail-grid/loss/wide_37-3.json)分别为 22.842、23.068、22.823 K。两者都不能以采样中最有利的一项定案。

当前没有结温、接触热阻、实际风道、外壳、容差和动态负载验证。网格和散热假设均未获工程确认，`mesh_qualified`、`qualified`、`measured` 保持假。公开组 L1、L2 各 9/10，L3 6/10，待正式复验 0，完整修改回滚 2，L4 0/10。原合同 UNKNOWN 6、FAIL 3、UNSUPPORTED 1。保留 USB、BGA、综合板制造缺证及 DDR 原失败，另见 [DDR 开发复验](ddr-readback.md)。不计入盲测、投产、实物或认证。

## 预算和复现

[交叉计时](../output/composition-modules/rail-grid/cost.json)使用三个相同输入，依次旧程序、新程序、新程序加筛查、新程序加筛查、新程序、旧程序。基本请求逐个核对收据和所有文件。另列完整试验，Token 用 `o200k_base` 统计传输内容。时间为本机分项合计，不含编译和归档重读。

|路径|调用|输入字节 / Token|返回字节 / Token|秒|
|---|---:|---:|---:|---:|
|原声明旧程序|6|6,390 / 2,166|8,589 / 3,016|0.721|
|原声明新程序|6|6,390 / 2,166|8,589 / 3,013|0.687|
|新程序加两个工况|6|7,672 / 2,548|10,212 / 3,545|2.194|
|全部项目简报|25|31,985 / 10,672|46,365 / 15,626|185.655|
|全部项目详细冷算|25|32,335 / 10,772|678,882 / 251,355|188.943|
|声明修改 MCP|54|26,010 / 9,181|125,947 / 43,290|4.950|
|声明分支冷算|9|13,841 / 4,797|13,306 / 5,085|4.781|
|局部移动 MCP|54|25,107 / 8,922|117,655 / 40,611|5.004|
|局部分支冷算|9|13,911 / 4,848|13,686 / 5,330|4.799|
|无效声明 CLI|15|17,566 / 5,793|3,815 / 850|0.318|
|无效声明 MCP|60|32,627 / 10,897|82,606 / 29,220|5.199|
|工程拒绝 MCP|12|6,547 / 2,207|20,422 / 7,185|1.066|
|额外诊断与拒绝 MCP|12|3,990 / 1,461|6,290 / 1,983|0.002|
|局部拒绝 MCP|28|15,393 / 5,242|40,763 / 14,641|2.107|
|单独的铜厚敏感性|8|99,232 / 39,496|13,626 / 4,746|18.303|
|离线导出铜损场|15|186,343 / 73,731|18,049,929 / 10,737,019|94.741|

首次独立复核分别用 12.836 秒、4.297 秒和 5.535 秒。简报和详细冷算采样 CPU 合计各 345.406 和 351.359 秒，采样峰值常驻内存最高 189.42 MiB。复用组合编译、工艺库、变宽候选、直流电气与板级热求解、试验编排、MCP 修改和制造回读。相对 `3534a267`，通用 Rust +596/−28，Rust 测试 +139/−2，专用板型 Rust 0。独立验证及实验 Python +1,092/−36。离线 Rust 836 项通过，1 项既有消融忽略，Clippy 严格检查通过。

复核归档使用下面前四行。完整实验在新目录生成，程序采用同库的 Windows 优化构建。基线为 `3534a267`，当前为本次提交。开发程序启用 release、优化等级 2、64 个代码生成单元、增量编译，关闭 LTO。重编译需重记程序摘要。

```powershell
$env:PYTHONPATH = "build/gerberparser;build/em19/independent;experiments"
$env:OPENBLAS_NUM_THREADS = "1"
$env:OMP_NUM_THREADS = "1"
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/rail-grid
python -B -c "from pathlib import Path as P; import composition as a, module_screen as m; print(m.study(P('build/grid-repeat'),a,P('build/screens/mesh.exe'),P('build/rails4/slide.exe')))"
```
