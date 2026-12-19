# 同一份声明切换层数、外形和负载

从[两层双输出电源](../examples/composition/regulated.json)出发，向已有项目的预览提交一次修改。确认时仍需原修订号和预览摘要。

```json
{"op":"constrain","layers":4,"size_mm":[38,52],"electrical":{"rail_load_ma":{"V33":80,"REF":6}}}
```

[预览和回滚记录](../output/composition-modules/layers/taller/edit/session.json)与[新交付](../output/composition-modules/layers/taller/package/receipt.json)可直接对照。实例、网表和位号不动，修改影响内层、板框、测试接点、真实路径和电气计算。更换 R2 且打开区间容差判据的对照保留原布线。供电、模拟和直连器件组合复用 `module_assembly`，有 SPI 采集模块的混合板沿用 `mixed_capture`。

## 怎样选择候选

- [四层设计](../src/hdi/brief/modules/physical.rs)在布局前选库中叠层和 100 µm 最小阻焊桥。内二层接地，第三层优先去耦数量多、连接脚多的电源，最后按网名排序。没有相应电源则两层接地。来源带有策略字段，以便重放旧工程。
- [布局](../src/hdi/arrange/search.rs)为后续去耦留出空间。最多三次共用 120 万个位置和 35 万个路由节点，失败也扣预算。首轮几何搜索耗尽才改变拥挤度评分。返回受阻器件、试探数、次数和处理建议，不推断板框绝对无解。
- [补铜](../src/hdi/carrier/copper_bridge.rs)先试原宽度，外层铜不平衡时再由过孔尺寸和可用宽度生成候选。保持接地、端子和连通性，检查整段间隙。只在测点齐备后[复核接入](../src/hdi/dft.rs)，与首次接入共用预算。简报 `surface_estimate` 显示层面、外层铜平衡估计、窄缝相关网络和修改次数。生成时独立状态保留 UNKNOWN。
- [独立读回](../experiments/module_readback.py)从引脚、去耦和实际网表重建预期平面和端子，另验走线宽度、阻焊、Gerber、钻孔和贴装。内核估计不能替代独立判据。

## 开发验证

冻结[程序与输入](../output/composition-modules/layers/freeze.json)，SHA-256 为 `cb2f31208f414bf3cd2e99909025ac01436732511ee4f8ae9055a86c1039bb0d`。与 [473772b9 的程序](../output/composition-modules/layers/prior.json)共用 348 份库文件。相同 12 个四层输入，旧程序 3 个 E_AUTO，9 个交付均因 INNER_COPPER 未过 M09。新程序 12 个均通过六项检查。原来能交付的 9 个都保持原理图，实际内层铜变化。

[45 个直接工程](../output/composition-modules/layers/summary.json)含 41 个四层与 4 个两层对照。另有 16 个 MCP 编辑分支，包括 11 个外形或层数修改。两组的网表、几何、CAM、M09、M10、M11 共 366 项通过。45 次[详细冷算](../output/composition-modules/layers/cold.json)含收据 1,038 份文件逐字节相同，16 次确认、独立复核、分支冷算和回滚均通过。三层、六层、尺寸越界、两项拥挤、超负载共六组直接和修改反例均拒绝。另截获 49 处平面、规则、端子、宽度和策略篡改。

|实测设计|结果|
|---|---|
|20 × 18 mm 双输出|首轮在去耦电容处耗尽 30,238 个位置，次轮 37,068 个位置成功|
|25 × 25 mm 控制接口|前两轮各耗 18,718、72,858 个位置，第三轮 112,206 个位置成功，23 器件 13 网|
|SPI 主控、双 ADC、RS-485 与 CAN|54 器件 36 网，单次生成 23.348 秒，占 45 个工程的大部分时间|
|分压、缓冲、带滤波接口|铜桥宽 1,170、956、1,170 µm，最终按较密面归一化的外层面积差估计 10.34%、9.09%、0.01%|
|52 × 38 mm 双输出|REF 测点换路消耗 7,963 次检查，总计 22,244 / 120,000|

[搜索记录](../output/composition-modules/layers/placement.json)由六次详细简报取得，与最终交付的原理图、板、走线和审阅对象逐项核对。[六类设计各十个尺寸](../output/composition-modules/layers/sizes.json)另做单次压力扫描，有九项与直接工程重叠。46 项全部通过，12 项布局拒绝，36 × 28 mm 的两种控制板均有 GND 同网窄缝，M09 UNKNOWN。扫描保留请求摘要、简报、成本、独立结果和成功交付的收据摘要，临时工程未全量归档。

## 单机成本与复现

按 o200k_base 计 Token。前后 12 个使用相同输入，旧程序中的失败也计入。其余各行单列，避免把重叠样本累加。测量含进程启动，首次简报峰值采样最大 217.34 MiB。

|调用|输入 B / Token|输出 B / Token|秒|
|---|---:|---:|---:|
|旧 12 次|16,219 / 5,868|12,775 / 4,321|1.726|
|新 12 次|16,219 / 5,868|17,780 / 6,109|2.152|
|简报 45 次|60,218 / 21,540|61,701 / 21,014|31.392|
|详细冷算 45 次|60,848 / 21,720|1,159,786 / 453,015|30.955|
|MCP 96 次|46,458 / 17,136|182,051 / 64,656|6.367|
|分支冷算 16 次|26,120 / 9,587|18,993 / 7,518|5.959|
|直接拒绝 6 次|8,098 / 2,833|1,799 / 497|0.117|
|详细搜索记录 6 次|3,620 / 1,303|367,452 / 140,150|1.019|
|尺寸扫描 60 次|86,850 / 31,460|74,761 / 25,731|10.285|

独立复核另用 19.827 秒，分支 7.250 秒，扫描的独立复核耗时未单测。相对 473772b9，通用 Rust +510/−118 行，Rust 测试 +178/−4 行，板型专用 Rust 0 行。复用原有组合、分支、负例和复核编排，Python +558/−5 行。Rust 831 项通过，历史消融 1 项忽略。另回读既有 catalog、transfer、ranges、patterns、supplies 归档。

下列前两行复核归档。第三行用两份本机程序、同一器件库和新目录重做实验。重编译需另记摘要。`--two-layer` 是既有组合实验的归档分派参数，实际层数以每份输入和 CAM 为准。

```powershell
$env:PYTHONPATH = "build/gerberparser;build/em19/independent;experiments"
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/layers
python -B -c "from pathlib import Path as P; import composition as a, module_layers as m; print(m.study(P('build/layers-repeat'), a, P('build/rails4/panel.exe'), P('build/regulate/rail.exe')))"
```

以上只计开发证据。[冻结公开题](validation-071.md) L3 为 6/10，L4 为 0/10，盲题封存。六项通过不能证明应用功能、热稳定性、生产资格或实物表现。
