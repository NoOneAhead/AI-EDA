# 电阻功耗约束与工程修订复验

公开十题正式 L3 维持 6/10。定向新增 0，L1 与 L2 各 9/10，L4 和原合同各 0/10，未分级 0。USB 定位、BGA 与综合板叠层工艺缺证、DDR 历史未连通和[开发复验](ddr-readback.md)仍保留。新实验只涉及声明组合与编辑，下一步降低相同修改的日常读取成本。

## 在原入口检查

[两层带载分压示例](../examples/composition/standard-dissipation.json) 用一个版本化排针模块和两只按料号实例化的电阻构成网络。在 `hardware_project.brief.electrical` 内声明 2 Ω 源、5 Ω 负载和区间检查。1 kΩ 并联支路与 33 Ω 串联支路均来自真实展开网表。将偏置改为 3 V 可用以下修改复现拒绝。各阶段使用同一个库，声明无权自行提高额定值。

```json
[{"op":"constrain","electrical":{"bias_v":3.0}}]
```

- 直接交付的简报包含 `transfer.dc_p70`，列出标准模式、适用数量、标称直流下利用率最高的器件、瓦数和上限。详细 `design.json` 的 `source.transfer.devices` 保存依据，`dissipation.nominal` 列每只功耗和余量，`corners.interval.power` 给出区间峰值。默认仍为独立复核 UNKNOWN，交付物用 `next` 回读。
- 修改通过 `review_move` 的 `step.changes` 预览，超限返回 `E_MODULE_LIMIT`，含位号、`violation.basis=standard_p70`、数值、范围和修正建议。有端点或内部极值时提供见证。根据负载和温度重新选型或调整电路后重新预览。试图通过 `p70` 提高额定值返回 `E_MODULE_MODEL`。拒绝保留原修订。
- 仅覆盖给出了相应电路条件的直流求解。标称值与容差峰值分开，交流发热、脉冲、漂移、膜温、温度降额、实测、认证及整板放行均未验证。没有电气声明时，几何交付不会自动获得电气资格。

## 可追溯的额定模式

[Vishay 表 20035 第 2 页](https://www.vishay.com/docs/20035/dcrcwe3.pdf#page=2)在 D12/CRCW0805 e3 列分别给出标准模式 0.125 W 和扩展模式 0.25 W，两种模式允许的阻值漂移不同。能否实际承受表中功率还受安装条件及 155 °C 膜温上限影响。本次选择标准模式。原电气库记录 0.25 W 和 4.7 kΩ 装配库记录 0.125 W 均保留。[数据记录](../library/system/passive_ratings.json)绑定十个型号、电气模型 SHA-256、厂商、封装、额定电压和来源。只对相符的记录应用该模式。其余冲突仍按已有规则呈现并取较严限值。另按[第 11 页外形尺寸](https://www.vishay.com/docs/20035/dcrcwe3.pdf#page=11)补齐三个既有料号的最大本体包络，2.20 × 1.40 × 0.60 mm。

[程序、库与输入索引](../output/composition-modules/dissipation/freeze.json) · [对照](../output/composition-modules/dissipation/sizes-before.json) · [结果](../output/composition-modules/dissipation/sizes.json) · [证据摘要](../output/composition-modules/dissipation/summary.json) · [复验代码](../experiments/module_dissipation.py)

## 真实失败与复验

1. [历史三例](../output/composition-modules/dissipation/prior/summary.json)在原有 348 个库文件上，用 3 V 分别请求标称、端点和区间。三份均可出图，独立几何及制造复验和 63 个冷算文件均一致，但串联电阻的 185.856 mW 已超过标准模式。旧证据保留原判。
2. [早期扫描](../output/composition-modules/dissipation/envelope/sizes-before.json)中 3.3、3.9、6.8 kΩ 缺外形边界，低高工况共 6 次被拦。补齐外形后，原程序在同一最终库上仍放行了 16 个超限用例中的 15 个。4.7 kΩ 已受装配库上限约束。新程序拒绝全部 16 个超限和一次外部改写额定的请求。
3. 标准示例的标称功耗 117.000 mW，区间峰值 117.768 mW。改为 2.455 V 时，标称值 124.462 mW 通过，低阻端点 125.279 mW 被拦。[另一个分压网络](../output/composition-modules/dissipation/projects/divider/input.json)端点通过，R1 约 33.165 Ω 时达到 125.00025 mW，区间检查拒绝。独立验证从网表重新解支路电压，并用返回的端点或内部阻值复算实际越界值。
4. [初版](../output/composition-modules/dissipation/decimal/freeze.json)的 1 kΩ 声明把输入 10.892101332186005 V 落成 10.892101332186003 V，差一个浮点间距。[尝试全局精读](../output/composition-modules/dissipation/decimals/global.json)改变了旧 v0.12 评审快照中的 174 个数值，使原冲突误报为陈旧修订。最终程序仅对模块组合、对应的评审修改和制造复核等输入按原始十进制重读浮点数。新输入保持原值，[旧修订](../output/composition-modules/dissipation/decimals/before.json)与[新快照](../output/composition-modules/dissipation/decimals/wire.json)逐对象相同，合并仍报告原冲突。

同一最终程序交付 31 份声明，含同拓扑的多组声明，覆盖两层及四层、电阻网络、RC、运放、信号探测和接口组合。22 次局部修改全部冷算一致且撤销到父修订。直接工程与修改分别复核 L2、几何、CAM、M09、M10、M11，318 个判据通过。17 个负例均核对直接和修改路径。5 份未改动工程通过，篡改或删去额定依据的 45 份均被 Rust 和独立复核拦截。

9 次把串联的 1 kΩ 替换为其他阻值并调整偏置。实查网表连接、走线、两层铜、钻孔、锡膏和贴装坐标一致，BOM、原理图、工艺和制造清单更新。4.7 kΩ 的顶层阻焊开窗从 1.05 × 1.55 变为 1.01 × 1.51 mm，独立回读与器件数据一致。该例在 20 项收据条目中改变 11 项，另 8 次各改变 10 项。这里的相同走线指重算后的结果。

## 冻结程序与调用成本

|Windows 优化构建与数据|SHA-256|
|---|---|
|原程序 `2dc3063d`|5e032884b58b6c6ca0c9da54f0f984d6aaf6ee9c540cd6ebe109ec7f6bb52fc1|
|本次程序|600c3cec063a4299242d37ded50ebf306b468bc659ef81249bfd18f04cd4681a|
|共用的 349 份 JSON 库数据|713fc65a9a01e0439083e6b664a6b7745a3954fc91114039354f008d46e725bf|

每行记录实际传输字节和分词数。两组对照、交替复测和正式工程分开计量。MCP 每次依次打开、预览、确认、读差异、撤销、关闭。

|操作|调用|输入 B / Token|输出 B / Token|秒|
|---|---:|---:|---:|---:|
|旧程序同组正常输入|15|18,861 / 6,829|18,751 / 6,452|1.556|
|本次同组正常输入|15|18,861 / 6,829|20,060 / 6,911|5.939|
|旧程序反例组|17|17,086 / 5,900|18,250 / 6,112|1.006|
|本次反例组|17|17,086 / 5,900|7,290 / 1,995|0.293|
|直接工程|31|36,527 / 13,010|43,810 / 14,758|2.661|
|详细冷算|31|36,961 / 13,134|694,158 / 255,874|2.537|
|MCP 修改和回滚|132|59,040 / 21,370|240,113 / 83,408|1.974|
|修改冷算|22|30,412 / 11,025|26,629 / 10,312|1.987|
|制造复核及证据篡改|50|781,274 / 276,194|11,211 / 2,908|1.065|

首组正例中的 4.7 kΩ 用例外部耗时 4.278 秒，程序计时 38.094 毫秒。随后同一输入直接出图用时 43.756 毫秒。未确定异常来源，保留原始记录。[交替复测](../output/composition-modules/dissipation/alternating.json)轮换两程序的先后顺序，每轮各用 15 个相同的正例，四轮 120 份收据均与对应程序原记录一致。原程序用时 1.537、1.535、2.039、1.626 秒，中位 1.582 秒。本次程序用时 1.658、1.567、1.518、1.612 秒，中位 1.589 秒。新增功耗字段使首组正常输入多返回 459 个 Token。

直接与修改冷算逐字节核对 654 和 462 个文件，独立复核另计 9.140 与 4.475 秒。复用模块层级、网表、电路求解、端点与内部极值、分支预览、工艺约束、布局布线、CAM 及独立回读。相对 `2dc3063d` 通用 Rust +262/−11，测试 +135/−3，板型专用 Rust 0。Python +783/−26。离线 Rust 858 项通过，旧消融按设置忽略 1 项，Clippy 严格检查通过。尚未执行正式 Windows 发布门槛。

## 复验

第一条 Python 命令离线校验归档。第二条用本次及前次开发程序写入新目录，需准备相应程序和与上表一致的库。沿用[信号探测实验](signal-access.md)的独立验证依赖。早期缺证和舍弃方案只在原始归档中复验。

```powershell
$env:PYTHONPATH = "build/gerberparser;build/em19/independent;experiments"
$env:OPENBLAS_NUM_THREADS = "1"
$env:OMP_NUM_THREADS = "1"
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/dissipation
python -B -c "from pathlib import Path as P; import composition as a, module_dissipation as m; print(m.study(P('build/p70-repeat'),a,P('build/ratings/wire.exe'),P('build/access3/station.exe')))"
```
