# 工程审查记录 · 0.6.0

**五块板都是设计候选。** [工程脚本](../experiments/validate_060.py) 保存每次请求和结果。[四个 MCU 工况](../output/v0.6.0/mcu-review.json) 把外部负载、逻辑电平和阈值列作试验输入。原工程器件、引脚与去耦依据见 [ATtiny412](attiny412.md)、[STM32F103](stm32.md)、[STM32F405](boards-050.md)。分析没有更换四块基准板的 BOM、板框和布线规则。

## 低压信号调理板

[源设计](../examples/conditioner.board) · [电气 IR](../output/v0.6.0/conditioner-ir.json) · [原理图](../output/v0.6.0/conditioner/schematic.svg) · [PCB](../output/v0.6.0/conditioner/board.svg) · [BOM](../output/v0.6.0/conditioner/bom.csv) · [坐标](../output/v0.6.0/conditioner/placement.csv) · [制造清单](../output/v0.6.0/conditioner/manifest.json) · [选型、仿真与容差原始记录](../output/v0.6.0/conditioning.json)

![调理板自动布局布线](../output/v0.6.0/conditioner.png)

此样板选择 4.75–5.25 V 实验电源、3.3 V 模拟域、中心 1.65 V、峰值偏移 0.5 V 的低阻传感器，目标低通截止 140–175 Hz。ADC 端以 1 MΩ 等效静态负载检查。项目接口为双排排针，J1.1/3 供电、J1.2/4 接地，J2.1 接传感器、J2.3 保留，J3.1 输出至 ADC、J3.3 为缓冲参考、J3.5 为 V33，偶数脚地。未设计反接、隔离、热插拔或工业抗扰度等级。

- [TI TLV755P](https://www.ti.com/lit/ds/symlink/tlv755p.pdf#page=5) 的 3.3 V 固定版 EN 接 IN，Cin/Cout 用 [TDK C2012X7R1C225K125AB](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R1C225K125AB) 各 2.2 µF。对 10 mA 预算、输入两端点计算最坏名义损耗 19.63 mW，上限 50 mW。仍需核对工作偏置下的有效电容及稳压器热环境。
- [TLV9002IDR](https://www.ti.com/lit/ds/symlink/tlv9002.pdf) 用双通道 D0008A 图和推荐跨距 5.4 mm、焊盘 1.55 × 0.60 mm。A 通道缓冲参考，R1/R2 从 1、4.7、10 kΩ 中求得各 10 kΩ，分压电流 165 µA。C4 旁路参考，C3 是 VDD 局部去耦。取有限开环增益 100 dB 作低频情景，来自 1.8 V、10 kΩ 条件下的手册数据，外推到 3.3 V。静态供电按每通道 60 µA 估计，未包含输出驱动的动态取电。
- R3 串联 1 kΩ，D1 采用 [onsemi BAT54SLT1G](https://www.onsemi.com/pdf/datasheet/bat54slt1-d.pdf)，1 接地、2 接 V33、3 接 CLAMP。依据 Case 318，焊盘 0.95 × 0.56 mm，双脚间距 1.9 mm。用 25 °C、1 mA 和 10 mA 典型正向点拟合结曲线。正常输入时反偏漏电只能作为估计。保护电路向电源轨注入电流的能力、上电顺序和异常过压必须另审。
- R3/C5 无源预滤，R4 输入、R5 与 C6 并联作 B 通道反相有源滤波，R6/C7 再低通。由库存偏好和 160 Hz 目标反求 [10 kΩ](https://www.vishay.com/docs/20035/dcrcwe3.pdf) 和 [100 nF](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R2A104K125AA)，单极点 159.155 Hz。程序先核对反解 MPN 与板上 R1/R2、R5/C6、U1，再用同一板网表求整体响应。离散搜索未覆盖每一种在产器件。

| 已算工况 | 结果 |
|---|---|
| 1.65 V 直流输入 | REF 1.64998 V，ADC 1.64829 V，稳压器模型损耗 0.610 mW |
| 1.15 / 2.15 V 直流输入 | ADC 2.10237 / 1.19421 V，反相 |
| 1 Hz 至 10 kHz，1001 点 | 峰值 0.90815 V/V，整体 −3 dB 频率 156.37 Hz |
| 100 Hz，1.65 ± 0.5 V，30 ms，2 µs 步长 | ADC 1.25807–2.03140 V，15001 点，包含启动到周期响应的过渡 |
| R1、R2、R4、R5 各 ±1%，16 个端点组合 | 中心输出 1.61653–1.68004 V，16 组均在 1.61–1.69 V 内 |
| R5 ±1%，C6 ±10%，独立均匀分布，种子 606，100 次 | 截止 142.20–171.74 Hz，均值 156.42 Hz，P05/P95 为 143.66/170.26 Hz。仅此批样本满足 130–180 Hz 筛查窗 |
| 单轴灵敏度 | C6 两端点造成 30.47 Hz 跨度，R5 两端点造成 3.03 Hz 跨度 |

[频响 SVG](../output/v0.6.0/conditioning-ac/wave.svg) · [复数频谱 CSV](../output/v0.6.0/conditioning-ac/wave.csv) · [瞬态 SVG](../output/v0.6.0/conditioning-tran/wave.svg) · [时域 CSV](../output/v0.6.0/conditioning-tran/wave.csv) · [独立对照](accuracy-060.md)

布局只指定器件区域、去耦关系与设计规则。自动结果为 46 × 36 mm 双层，19 件、10 网、56 端子、7 过孔、239.934 mm 走线，3 对去耦约束通过。按 U2.VDD 120 µA 与 R1.1 165 µA 从 U1.OUT 取电，单独提取 V33 分支图，得到 3.32 和 7.67 µV 供电压降估计。地回路未计，不能据此推断 ADC 总误差。

## MCU 工作模式

输入电压只试三个离散点。ATtiny 外接 3.0、3.3、3.6 V，假设 MCU 与扩展共 10 mA。其余板外接 4.75、5.0、5.25 V，外部 UART、SPI、SWD 为高阻接收或静态控制。F103 的 MCU 与外部负载合计 40 mA，F405 主域 80 mA、扩展域 20 mA。以上均为用户可替换的预算，未测固件电流。按键释放，用户 LED 输出下拉。I²C 空闲，另查低电平灌电流。电平试验采用外设 VOH 2.9、VIH 2.31、VOL 0.4、VIL 0.99 V，名义高低裕量均 0.59 V。实际接口双方的数据手册阈值、速度、线缆和固件复用仍未核实。

| 输入 | 名义 VDD 电容之和 | 5 V 输入时稳压器电流 / 损耗 | 源端到负载端的正线压降 |
|---|---:|---|---|
| ATtiny412 双层 | 100 nF | 外部供电，无板载 LDO | VCC 到 M_U.VDD 0.216 mV |
| F103 双层 | 13.9 µF | 42.8 mA / 72.885 mW | VIN 到 U2.IN 1.437 mV |
| F103 四层 | 13.9 µF | 42.8 mA / 72.885 mW | VIN 到 U2.IN 1.437 mV |
| F405 六层 | 主域 14.4 µF，VEXT 2.5 µF | 主域 82.8 mA / 140.885 mW，扩展 20 mA / 34.125 mW | VBUS 到 U2.IN 1.391 mV、U3.IN 0.780 mV |

- F103 和 F405 的 LED 用 1 kΩ 串联。取 Vf 1.8 V、用户低电平 0.2 V 得电源灯 1.5 mA、用户灯 1.3 mA。此处 Vf 为假设。[Kingbright 资料](https://www.kingbrightusa.com/images/catalog/SPEC/APT2012SRCPRV.pdf) 的 1.85 V 典型点对应 20 mA。两个稳压器均按 25 µA 零负载典型地电流和 238 mV 满载高温压差筛查，4.75 V 输入余量 1.212 V。F405 的 VEXT 与 V33 分开计算。
- STM32 的 NRST 外部 10 kΩ、100 nF，时间常数 1 ms。忽略内部上拉，按 70% 门限，释放约 1.204 ms。BOOT0 与 BOOT1 外接 10 kΩ 下拉，实际采样受外接扩展和芯片启动模式影响。ATtiny 走 UPDI，没有上述两根 BOOT 线、板载 LED 或同型外部复位 RC。
- 四块板使用 4.7 kΩ 上拉。100 pF 假定总线按 [TI SLVA689](https://www.ti.com/lit/an/slva689/slva689.pdf) 的 30% 到 70% 时间计算 398.23 ns。1 µs 目标通过，**300 ns 目标两条线都失败**。在 3.3 V、VOL 0.4 V、可灌 3 mA 情景下，以裕量择优的 E24 示例为 1.8 kΩ，约 152.51 ns。未修改基准 BOM。
- 芯片资料见 [Microchip DS40002287A](https://ww1.microchip.com/downloads/aemDocuments/documents/MCU08/ProductDocuments/DataSheets/ATtiny212-214-412-414-416-DataSheet-DS40002287A.pdf)、[ST DS5319](https://www.st.com/resource/en/datasheet/stm32f103c8.pdf) 和 [ST DS8626](https://www.st.com/resource/en/datasheet/stm32f405vg.pdf)。沿用库中供电范围与项目限制，未覆盖所有电源斜率、低电压频率组合、晶振起振、内部负载、ADC 采样保持、USB 合规与数字逻辑。因此四板在名义工况均为 `unknown`，超限工况为 `fail`。

铜压降采用退火铜近似，20 °C 电阻率 1.724×10⁻⁸ Ω·m、温度系数 0.00393/K、试验 25 °C、孔壁 20 µm，材料常数参考 [NBS 铜线表](https://nvlpubs.nist.gov/nistpubs/Legacy/circ/nbscircular31e2.pdf)。镀厚、成品孔、接触和回流均待板厂或实测确认。[独立 CAM 结果](../output/v0.6.0/external.json) 与 [旧例回读](../output/v0.6.0/small-cam.json) 仅验证文件表达及已覆盖几何。
