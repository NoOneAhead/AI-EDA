# HSE、负载电容和 I²C 联合复核

本操作读取完整四层控制器的板、走线和原理网表。目标是让电容替代与时钟风险可复算。即使操作成功，`qualified` 与 `measured` 仍为假。未使用实物、外部求解器、联网运行时或固件。

## 调用

将包内 `design.json` 对象放进下列请求的 `design` 字段，通过 `aieda hdi -` 输入 JSON。

```json
{
  "op": "clock_margin",
  "design": {},
  "anchor": {"dielectric_um": 180, "stray_pf": 10},
  "er": [4.1, 4.1],
  "ambient_c": [0, 75],
  "bus_pf": 120,
  "detail": true
}
```

- `anchor` 指相同铜图在基准外层介质厚度时的等效杂散。10 pF 取自 ST 粗估，尚未定标。若小于所建模的两端平板串联电容，拒绝请求。
- `er` 指两端点敏感度。4.1 是示例。环境加预计板温升后的元件温区由 `ambient_c` 给出，例中由 0–45°C 和 30 K 温升限组成。超出晶振温区拒绝。总线电容 `bus_pf` 包含芯片、板线、接头和外接负载。
- 可补 `"test":{"crystal_ma_rms":0.8,"motional_ff":10,"shunt_pf":5,"fall_ns":250}`。电流和下降时间为独立假设。动态电容 Cm 与静电容 C0 必须成对提供，示例没有当作所选晶振的厂家数据。无参数时保留未知，下降时间按 I²C Fast-mode 极限筛查。
- 默认只返回摘要。详细模式另给试料排序、几何积分、依据和候选。新分支仅改两只等值电容的料号和来源，原板键、原理图和铜不受影响。重新编译全板，检查开短路、网表端子、焊盘、本体、钢网、阻焊和来源。候选需重做制造、电热和时钟审查。

## 原厂边界与模型

器件入口为 `library/hse/parts.json`，沿用 `library/mcu_carrier` 的 16 pF 和 ABM7 电路。新增 [12 pF ±5%](https://search.kemet.com/component-documentation/download/specsheet/C0805C120J5GACTU)、[13 pF ±5%](https://search.kemet.com/component-documentation/download/specsheet/C0805C130J5GACTU)、[15 pF ±1%](https://search.kemet.com/component-documentation/download/specsheet/C0805C150F5GACTU)、[15 pF ±5%](https://search.kemet.com/component-documentation/download/specsheet/C0805C150J5GACTU)。各器件均有 KEMET 单卡及摘要校验。尺寸与 [C1003_C0G 表3](https://content.kemet.com/datasheets/kem_c1003_c0g_smd.pdf#page=12) 0805 密度 B 焊盘匹配。TCC 30 ppm/K 的原厂条件为以 25°C 为参考、直流零偏、1 MHz、1 Vrms。温漂乘公差仅用于比较。实际 8 MHz 摆幅下的偏差仍未知。未找到同系列 14 pF 同条件单卡的直接证据，未将其放进选料池。

1. 以顶层焊盘和圆头走线的并集为导体。按垂直截面求与 L2 地平面的重叠，扣除异网孔避空、板边和 NPTH，截面积分步长为 1 和 0.5 µm。两档差仅反映数值敏感度。单端平板电容改变量按 `ε0 εr A (1/h − 1/h0)` 计算，分别叠加到两只电容后取串联值再加基准杂散。没有重复加入旧平板项。边缘场、互容、引脚、阻焊、蚀刻、铜厚变化的附加量及地平面高频电位未求解。原料容差与温漂按乘积组合，取给定 εr 端点和名义中点。最小化各抽样角点中相对 18 pF 的最大绝对差，再按名义偏差、保持原料、料号排序。`reaches_target_in_range` 仅表示区间夹住目标，没有声明某个偏差可接受。
2. [DS5319 Rev 20 表22、41](https://www.st.com/resource/en/datasheet/stm32f103c8.pdf) 与 [AN2867 Rev 25 §§3.3–3.5](https://www.st.com/resource/en/application_note/an2867-oscillator-design-guide-for-stm8afals-stm32-mcus-and-mpus-stmicroelectronics.pdf) 给出条件模型。对称负载且准确匹配时，`gmcrit = 4 ESR [2πf(C0+CL)]²`。按 [ABM7 Rev T](https://abracon.com/Resonators/ABM7.pdf) 的 100 Ω、7 pF、18 pF 与 ST 25 mA/V 得 0.631655 mA/V、比值 39.5786，高于 5。此结论不能推广到失配、温变或未测板。2 ms 启动时间为典型值。驱动按 `I²rms ESR` 计算，在 100 Ω 上限时 100 µW 对应 1 mA RMS。ST 另列的 1 mA 输出驱动测试条件不能充当实装晶体 RMS 电流。频率牵引仅在显式给定 Cm、C0 时按 AN2867 第 7 页式 4 的近似模型以额定负载归一化。
3. 采用 [RM0008 Rev 21 §26.6.8](https://www.st.com/resource/en/reference_manual/rm0008-stm32f103xx-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=782) 的 Fast-mode 分频。外部 8 MHz，PLL ×5，APB1 ÷2，CCR=2，DUTY=16/9。对两只 2.2 kΩ 按 +1%、55 K ×100 ppm/K 做压力组合。以 30% 和 70% 为上升沿阈值，120 pF 的 RC 上升时间 227.166 ns。SCL 高、低宽度分别扣除上升和下降沿。额定负载下叠加晶体初差、温稳及首年老化的 +105 ppm 敏感度，理想速率 400042 Hz。快角容许下降沿 299.832 ns，代入 300 ns 后低电平裕量 −0.168 ns。首年老化只在厂家规定温度下有依据。实际总线的模拟滤波延迟、下降沿、漏电、阈值、外接负载及协议时序未知。上升时间达标不推导整条总线通过。

## 对照与异常注入

开发期用 v0.48 原包及 v0.51 的 70/70 µm 铜、80 µm 外介质候选。读取 Gerber 并用独立几何运算核对面积，原始铜投影约 7.60477、7.68243 mm²。两网独立几何与 Rust 的面积差各约 1.6 µm²。180 µm 板保留 16 pF，在示例假设下名义 18.000 pF。80 µm 方案原料名义 18.96347 pF，极限偏差 1.37607 pF。15 pF ±1% 分支名义 18.46347 pF、极限偏差 0.54983 pF，仍未夹住目标。此处没有修改介质假设、验收输入或制造条件。

```powershell
python experiments/clock_parts_052.py --package <新包目录> --exe <aieda.exe> --out <新证据目录> --mutate
```

脚本默认用 `output/v0.48.0/carrier48/package` 作母版。输出目录需为空。测试重新解析母板、重算键、枚举两端电容独立公差、数值二分求 RC 过阈时间、冷重放候选，并检查 4 组工况、13 个输入反例及 10 个结果篡改。1.1 mA、180 pF 压力点在指定假设下分别触发驱动和上升时间越限。0.8 mA、250 ns 下降沿使相应局部裕量为正，快角理想速率问题仍保留。

## 完整时钟条件

增加 `"contract":true` 后，`candidate` 仍只改负载电容，`contract.candidate` 再比较晶体料号。输入原理图与 PCB 上的两只上拉必须有相同的料号，来源摘要、封装、极性和实际连线都要匹配。根据物理引脚选择 I²C 实例。PB6/PB7 与 PB8/PB9 分别是 I²C1 默认和重映射，PB10/PB11 是 I²C2。即使逻辑网沿用 `I2C1_SCL`，也不能据此推断硬件实例。并联预载电阻、限流电阻都不计入上拉。新板上所有贴片阻焊按每轴取原开口与铜宽加 100 µm 的较大者，通孔仍沿用原定义。只有匹配该工艺的整板才可采用这一分支。

可在 `test` 中指定 `face_um` 和 `peer_count`。前者允许保留外层介质压合厚度，与整微米的 PCB IR 相差不能超过 0.5 µm。后者为连接的其他设备数，默认一台，范围 1 到 128。新的同尺寸 C0G 备选为 KEMET [16 pF](https://search.kemet.com/component-documentation/download/specsheet/C0805C160F5GACTU)、[18 pF](https://search.kemet.com/component-documentation/download/specsheet/C0805C180F5GACTU)、[24 pF](https://search.kemet.com/component-documentation/download/specsheet/C0805C240F5GACTU)，均为 ±1%。[ABM7-8.000MHZ-D2Y-T](https://abracon.com/parametric/crystals/ABM7-8.000MHZ-D2Y-T) 额定 18 pF、8 MHz，用初差 ±20 ppm、温稳 ±30 ppm 和首年老化 ±5 ppm 构造 55 ppm 压力点。老化只在 25±3°C 有依据。实际装板频率、其他温度寿命、噪声和 PLL 周期抖动没有闭合。

### 电气边沿

1. 根据当前板逐网合计导线电阻、导通孔和接头镀孔壁电阻。每网只计算一次总负载。用两网较大电阻和 [Vishay CRCW0805 e3](https://www.vishay.com/docs/20035/dcrcwe3.pdf) 的电阻上限串联构成单极点模型。取 20°C 为参考，在 0–75°C 内做 ±55 K 压力计算。上拉电压和接收域独立取 3.201、3.399 V 最差组合，地电位相同。
2. [UM10204 Rev 7 表 10、11](https://www.nxp.com/docs/en/user-guide/UM10204.pdf#page=43) 指定 Fast-mode 电气条件。以每个端口 10 µA 的不利输入电流为条件，用 `V∞ = Vpull − R·I`，`tr = R C ln[(V∞ − 0.3Vref)/(V∞ − 0.7Vref)]`。终值达不到阈值时直接返回空值和失败。反向求允许总泄漏与最大电容。端口条件仅针对阈值区间，无法从实板推导外接端点漏电。ST 的 FT 脚特定漏电测试使用 5 V，不能移用到整个 3.3 V 工作区。
3. 低电平按最小上拉阻值、最大上拉电压和反向泄漏检查。VOL 为 0.4 V 时 MCU 的 8 mA 与外设 3 mA 是静态测试点。输出级最大下降时间 250 ns 和整条总线下降时间 300 ns 分开记录。把静态电流视作全程恒流只给出敏感度，实际下降时间与外接驱动仍未知。

### 分频与硬条件

`bus` 是当前晶体及所装上拉的简单 RC 结果。完整电气结果看 `contract.electrical`，晶体比较后的时钟看 `contract.clock_tree.selected`。采用 2.2 kΩ 时沿用 40 MHz HCLK、20 MHz APB1、16:9、CCR=2。采用两只 1.8 kΩ 时，8 MHz 经 ÷2、PLL ×15、AHB ÷2 得 30 MHz，两个 APB 均不分频，CCR=25、低高比 2:1，TRISE=10。后者需要重新核算上拉电流、时钟功耗和 UART 分频。两者标称为 400 kHz。

[DS5319 Rev 20 表 9、27、41 和图 32](https://www.st.com/resource/en/datasheet/stm32f103c8.pdf#page=68) 与 [RM0008 Rev 21 §§7、26.6.8–9](https://www.st.com/resource/en/reference_manual/rm0008-stm32f103xx-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=781) 限制 PLL、总线频率、CCR、占空比和时序。枚举外部晶体直通或进 PLL 的固定比值，APB2 等于 HCLK，APB1 采用整 MHz，55 ppm 双向角点下得到 129 种时钟树。49 个组合满足理想 400 kHz 等式，其中 32 个不满足 APB1 为 10 MHz 整数倍的要求，余 17 个。表 42 的 36 MHz、4.7 kΩ 示例及容差不用于当前板。

RM0008 第 758 页说明高低计数从发出对应边沿开始。第 782 页将上升沿计入高周期，下降沿计入低周期。若在 TRISE 窗口到期时反馈仍为低才会暂停高计数。不得把上升时间重复计入完整周期，也不能把 50 ns 毛刺抑制能力或 PLL 抖动当作保证的最小时延。[ES096 Rev 15 §2.8](https://www.st.com/resource/en/errata_sheet/es096-stm32f101x8b-stm32f102x8b-and-stm32f103x8b-mediumdensity-device-limitations-stmicroelectronics.pdf#page=17) 记录启动后 BUSY 等限制，没有给出逐周期的最小附加时延。本文不假定主机软件已经处理了这些限制。

在额定匹配晶体的固定分频模型里，同时要求标称 ≥400000 Hz、源频率可能正偏 55 ppm、最坏 ≤400000 Hz 会产生冲突。若没有保证的额外延迟，上界预算给出的最大标称为 399978.001210 Hz。取标称 400000 Hz 时快角为 400022 Hz，需要至少 0.13749244 ns 的逐周期附加延迟，或上界不超过 −54.996975 ppm 的修正。将名义值调低不符合原输入。快角模型失败与实际频率未测是两项独立结论。

### 公开题 2 的开发期重放

实际四层 APT35 图形取外介质 92.5 µm、示例 Dk 4.45。每个版本都重新从 Gerber 和 PCB 读投影。180 µm、10 pF 的锚点是同一图形的假想条件，不能在换板后视为沿用实测数据。下表均用替代晶体，取两端共 20 µA、总负载 120 pF、下降 300 ns。键仅用于识别开发版证据。

| 设计键前缀 | 上拉 | 上升 ns | 高电平裕量 ns | 低电平裕量 ns | 等效负载 pF |
| --- | ---: | ---: | ---: | ---: | ---: |
| 8e0d7f99c358 | 2.2 kΩ | 271.209 | 28.742 | −0.088 | 18.213–18.385 |
| 214ed354eb18 | 1.8 kΩ | 220.450 | 12.838 | 66.575 | 18.199–18.372 |
| 4514ec319e68 | 1.8 kΩ | 220.454 | 12.834 | 66.575 | 18.213–18.385 |

最后一行的上升时间距 300 ns 约 79.546 ns，计入高电平时间后，仅余约 12.834 ns，对应本模型总负载上限约 126.986 pF。上升时间在条件内达标，不能据此推导最高频率或协议通过。等效负载范围没有夹住晶体的 18 pF 标称。反解负载牵引所需 Cm 仅为条件需求。ABM7 未给出 Cm 下界。偏离额定负载后，启动和频率依据也会改变。

### 启动与驱动

`clock_limits_052.py` 独立复核上述候选。采用 AN2867 §3.5.2 的正弦近似，`Ctot = C1 + ΔC1 + Cs/2 + Cprobe`，`Irms = 2πf Ctot Vpp/(2√2)`。以键 4514ec319e68 为例，假设探头电容为零，额定 ESR 上界 100 Ω 下不超过 100 µW 要求 OSC_IN 峰峰值不高于约 2.588 V。假设 3.399 Vpp 时得到约 172.5 µW，实际振幅未测。按 §3.5.3 用 15 pF 计算的初试串阻为 1326 Ω。将它计入等值、准确匹配时的增益公式，增益比约 2.775，低于 5。该模型在 +55 ppm 时要求串阻严格低于 691.485 Ω。未增设未经验证的串阻。启动时间、功耗及板上负阻仍未确认。

### 外部时钟与桥接器边界

- [TI CDCE913](https://www.ti.com/lit/ds/symlink/cdce913.pdf#page=4) 的 8–32 MHz 晶体输入需额外 1.8 V 电源。[SCAA085A 第 6–7 页](https://www.ti.com/lit/an/scaa085a/scaa085a.pdf#page=6) 给出的无压控模式建议 C0 小于 6 pF，ABM7 仅保证不超过 7 pF。最小压控范围不能从指定晶体推广到 ABM7。推荐系列 [KDS DSX530GA](https://ftp.kds.info/products/DSX530GA_en.pdf) 在 8 MHz 档的 ESR 上界 150 Ω 超过 CDCE913 的 100 Ω。若只看 8 MHz 输入和输出，在先忽略 Q、P、R 与 VCO 边缘偏差的范围更大模型中，满足快角限制的最近较低比例为 4095/4096，标称 399902.34375 Hz。该比例仅作不可行边界，不用于替代。
- [Micro Crystal CC1A-T1AH](https://www.microcrystal.com/fileadmin/Media/Products/MHzAT/Datasheet/CC1A-T1AH.pdf) 在 8 MHz 档所列动态电容是典型和最大值，不能提供负频偏所需的下界。
- [SC18IS604 表 7](https://www.nxp.com/docs/en/data-sheet/SC18IS604.pdf#page=6) 和 [SC18IM704 §9.2.5](https://www.nxp.com/docs/en/data-sheet/SC18IM704.pdf#page=11) 支持 Fast-mode，但最小分频对应 375 kHz。未选入物料库。改由外部设备主控或使用 XO 直接取代晶体也不作为该题通过的理由。

### 重放方法

对同铜旧包运行第一条命令。对重新布线的 APT35 试验包运行后两条。APT11 应按实际压合高度将 92.5 改为 119.5，不能只改 PCB IR。

```powershell
python experiments/clock_contract_052.py --exe <aieda.exe> --package <同铜包> --out <空目录1> --mutate
python experiments/clock_contract_052.py --exe <aieda.exe> --package <APT35包> --out <空目录2> --revised --face-um 92.5 --er 4.45 --mutate
python experiments/clock_limits_052.py --package <APT35包> --results <空目录2> --out <新文件.json> --mutate
```

脚本独立枚举每个 CCR 值，按电压积分 16384 个区间对照上升时间，核实封装、版图、哈希、物料、晶振牵引和时钟分频。2.2 kΩ 包覆盖 6 组工况，1.8 kΩ 包覆盖 8 组，均拒绝 18 个异常输入和结果变异。极限复核另拦截 5 个篡改。最后一步要求晶体和电容已与选型结果一致。没有在真实硬件上运行上述试验。
