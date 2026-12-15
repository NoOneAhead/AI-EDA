# 四层 MCU 的 I²C 器件端条件与 HSE 原厂证据

## 结论与复算

公开第 2 题指定 400 kHz、总负载 120 pF、上升时间不超过 300 ns，未指定控制器或器件角色。本项保留题面和历版判据，单列外部主机提供完整 Fast-mode 激励、板端不拉伸 SCL 的条件结果。用同一块板可以证明 **孤立一字节读、写各自的引脚时序窗口非空**。三项标量本身不决定占空、主机建立、下降、缓冲或实际本地时钟边界。没有取得持续吞吐、主动主机 400 kHz 或整板通过证据。M06 和 M07 在 0.56 包上均保持 UNKNOWN。

在项目根目录运行。核对的回执哈希来自已验证的公开 0.56 冷启动包。重跑其他版本时，传入该次可信生成过程记录的回执哈希并选择新的输出文件。省略哈希只做包内一致性核验，报告标记 `receipt_pinned=false`。

```powershell
$p = 'output/v0.56.0/project56/cold/initial/package'
$r = 'eadc427243572b709357873d0afee3127aaa7b24e1399ba2212e51424b4aab39'
python -B experiments/clock_target_057.py --package $p --expect-receipt $r --out build/target56.json
python -B experiments/clock_target_057.py --package $p --expect-receipt $r --verify build/target56.json
```

脚本使用 Python 标准库及现有 `clock_replay_057.current_inputs`、`clock_service_056.audit` 等公开复核模块。无需原厂文件、本机临时目录或网络。输出绑定当前回执、设计、装配、板上实装器件、路由、材料卡和校验方法。独立重建阈值穿越及有理数时序区间，并交叉核对同一包中 `external_scl` 的九项裕量。退出成功表示复核符合预期。外部配对、实测、生产、整板记分与主动主机借分均关闭。

## 实装资源与激励

以 0.56 冷启动包为例。按 [DS9826 表14至16](https://www.st.com/resource/en/datasheet/stm32f072c8.pdf#page=39) 核对封装脚、外设、实体网络与排针。网名 I2C1_SCL/SDA 实际为 I²C2 AF1，PB10、PB11 是 FT 引脚，未按 FTf 提升电流。USART2 在 PA2/3、USART1 在 PA9/10、SWD 在 PA13/14、HSE 在 PF0/1，另有 PA0、BOOT0 和 NRST。资源和端子可同时分配。该检查不替代通信吞吐或全板电气验证。

- [DS9826 §6.3.22](https://www.st.com/resource/en/datasheet/stm32f072c8.pdf#page=93) 给出正确配置下的 I²C 设计保证和开漏限制。条件为常电、无回灌、稳态运行。外部对端需符合 Fast-mode 且满足电平、滤波和实际阈值。不得从直流灌电流推出 120 pF 下的实际下降沿，也不能外推通用 GPIO 小负载表。
- [RM0091 第635、638至640页](https://www.st.com/resource/en/reference_manual/rm0091-stm32f0x1stm32f0x2stm32f0x8-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=639) 区分共用数据延时和主机 SCLH/L。器件端不拉伸时由外部主机提供 SCL。脚本读取实装条件，仅读取用于核验的配置，无寄存器写入。
- [RM0091 第645至652页](https://www.st.com/resource/en/reference_manual/rm0091-stm32f0x1stm32f0x2stm32f0x8-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=645) 和 [ES0223 §2.11](https://www.st.com/resource/en/errata_sheet/dm00096495-stm32f072x8xb-device-errata-stmicroelectronics.pdf#page=15) 限定单主机、单个匹配的七位地址，禁止 Stop 低功耗、字节控制、重载和主从重叠。前次停止标志已清。读前发送字节已准备，写前接收缓冲为空。每例地址及应答、一个数据字节及应答或否认共 18 个时钟。连续写须在下一字节的第九脉冲前取走数据。§2.11.11 指出欠载时可能静默发出 0xFF。空缓冲和及时服务均为显式条件。
- [UM10204 表10、11和图38](https://www.nxp.com/docs/en/user-guide/UM10204.pdf#page=43) 确定阈值、位周期及起止条件。总线下降不超过 300 ns，器件 SDA 输出级不超过 250 ns。外部主机保证建立至少 100 ns，保持非负，数据与应答有效不晚于 900 ns，START 保持、重复 START 建立和 STOP 建立至少 600 ns，总线空闲至少 1300 ns。[AN4235 表2](https://www.st.com/resource/en/application_note/an4235-i2c-timing-configuration-tool-for-stm32f3xxxx-and-stm32f0xxxx-microcontrollers-stmicroelectronics.pdf#page=8) 的旧版附加下沿为 20+0.1Cb，120 pF 时 32 ns。此处保留该压力。

## 计算边界

实装上拉标称 1.8 kΩ，0 至 75 °C 温度压力，3.201 至 3.399 V 独立供电范围，共地，按每条线含对端和互连在内总计 120 pF、20 µA 合计泄漏、无额外上拉计算。外部灌电流假设为 0.4 V 下至少 3 mA，需求 1.71225 mA。未实测连接器、线缆或外部器件。对每条线使用实装铜阻与上拉容差，按 `RC ln((V∞−V起)/(V∞−V止))` 计算充电时间。单接收端 30% 到 70% 最慢 220.451 ns。另取 30% 最低电压到 70% 最高电压的跨端包络，SCL 最慢 226.439 ns，SDA 最慢 226.444 ns。

SCL 周期固定 2500 ns。阈值低电平至少 1300 ns，高电平至少 600 ns。取跨端最差上升及 300 ns 下降后，低电平可选区间为 1300 至 1373.561 ns。示例自动取区间中点 1336.780 ns，高电平至少 636.780 ns。低电平 1299 ns 或在最慢边沿下选 1380 ns，尽管同为 400 kHz，仍不合要求。因此仅指定频率、总电容、无拉伸无法推出任意外部激励均能成功。

32 MHz PCLK、数字滤波 2、模拟滤波关闭、PRESC 0、SDADEL 6、SCLDEL 13。用额定 ±55 ppm 压力得到核周期 T 约 31.24828 至 31.25172 ns。以纳秒为单位，

- 抑制尖峰要求 2T ≥ 50，器件端保持要求 11T ≥ 300，编程建立要求 14T ≥ 400。按 ES0223 §2.11.7，主机建立时间还须覆盖一个核周期。
- 数据及 ACK 最迟 12T+300 = 675.021，余量 224.979。单独以 0 V 释放至 70% 计算，最迟 680.799。零电平释放至高阈值的时间含到达 30% 之前的时间，不能与规范的 30% 至 70% 上升时间直接比较。
- 第639页明确 tAF 项仅在启用模拟滤波时计入。另把同页上升沿不等式中的 260 ns 当附加压力，加到器件端较慢的 SDA 上升或器件输出级 250 ns 上，得到 885.021，余量 14.979。该项不表示实际模拟滤波开启。
- 数字与规范时序单独反推 T 范围约 28.57143 至 50 ns，包含额外压力后缩至 28.57143 至 32.5 ns。该区间仅对应列出的 I²C 不等式。额定 ppm 压力之外还能容纳约 1.24828 ns 的对称单周期误差。晶体实际负载、PLL 绝对单周期抖动和实际边沿尚无这一全域保证。

回归包含 31 项电气、边沿、时序、模式、缓冲及激励反例，另有 4 项资源冲突、复用、排针和开漏反例。仅对内存副本扰动主机计数，验证器件端结果不随控制器分频计数变化。没有手改板包或迁移这些结果给主动主机。0.56 原主动主机有限边沿上限距目标约 23.331 kHz 的缺口继续保留。

## M06 的原厂证据边界

[DS9826 表39及图17](https://www.st.com/resource/en/datasheet/stm32f072c8.pdf#page=68) 对 8 MHz 振荡器给出启动跨导下界 10 mS。200 kΩ 反馈电阻和 2 ms 启动时间是典型值，10 pF 为板与引脚粗估。8.5 mA 为启动期间电源电流，不能用作晶体支路电流。[AN2867 Rev25 §3.5](https://www.st.com/resource/en/application_note/an2867-guidelines-for-oscillator-design-on-stm8afals-and-stm32-mcusmpus-stmicroelectronics.pdf#page=14) 的晶体耗散计算仍需有界电流或摆幅。若原厂给出覆盖实装条件的负载、温度、动参、摆幅和频偏保证，可用于软件层保守校验。不能把算例典型值写成上界。

| ST 原厂资料 | 可确认内容 | 留下的缺口 |
|---|---|---|
| [AN2867 第29页](https://www.st.com/resource/en/application_note/an2867-guidelines-for-oscillator-design-on-stm8afals-and-stm32-mcusmpus-stmicroelectronics.pdf#page=29) | §5.1 表6 是 HSE 频段和供应商指引 | 表7 的 STM32 兼容晶体是 32.768 kHz LSE |
| [AN2867 第43页](https://www.st.com/resource/en/application_note/an2867-guidelines-for-oscillator-design-on-stm8afals-and-stm32-mcusmpus-stmicroelectronics.pdf#page=43) | 表8和表9列出 8 MHz 型号 | 适用 STM8AF/AL/S，不能移给 STM32F072 |
| [UM1714 §2.3 表6](https://www.st.com/resource/en/user_manual/um1714-evaluation-board-for-stm32-f0-series-with-stm32f072vb-mcu-stmicroelectronics.pdf#page=15) | F072VBT6 评估板默认以带插座的 8 MHz X2 接 PF0/1 | 同系列实例，不覆盖 C8T6 的封装、板级寄生和驱动全角点 |
| [MB1076 D02 第3页](https://www.st.com/resource/en/schematic_pack/mb1076-f072b-d02_schematic.pdf#page=3) | 有 X3 的 8 MHz 电路 | 标为 DNF |
| [UM1724 第25页](https://www.st.com/resource/en/user_manual/um1724-stm32-nucleo64-boards-mb1136-stmicroelectronics.pdf#page=25) | X3 选件 8 MHz、16 pF、20 ppm | 未供应该晶体，无实装配对保证 |

在上述资料中未找到可直接覆盖 C8T6 和本板实装无源晶体的全边界证明。保留既有晶体组合筛查和所有原失败。无实物、固件或认证结论。
