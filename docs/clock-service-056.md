# M07 实装物料与总线时序独立复验

## 适用范围

此脚本审查 F072、外置无源晶体、双电阻上拉、I²C2 自供时、无拉伸的现行路径。冻结题见 `examples/acceptance/public.json` 第 2 题。它指定外置 8 MHz 晶体、400 kHz 工况、总负载 120 pF、上升时间不超过 300 ns。没有指定对端料号或主从角色。[RM0091 第 101 页](https://www.st.com/resource/en/reference_manual/rm0091-stm32f0x1stm32f0x2stm32f0x8-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=101) 的外部时钟旁路和晶体振荡接法不同。换成有源时钟会取消原题的无源晶体接口，这里保留晶体。外部供时试算只作为边界压力，不能用来宣称板载控制器实际服务率通过。

`docs/acceptance-v1.md` 第三组门槛要求电气硬条件具有证据。当前 `src/hdi/clock/proof/admission.rs` 对 `period_ns` 额外采用误差外扩后区间完全落在 [2500,2500] ns 的条件。这比题面列出的数字更严格，任何非零误差包络均无法满足。脚本保持这项判据，另列实际值、模型差额及假设，不把精确零误差当作原厂承诺。M06/M07 都保留 UNKNOWN。

## 执行与集成

在仓库根目录运行，输出文件须尚未创建。

```powershell
python -B experiments/clock_service_056.py --package output/v0.56.0/project56/cold/initial/package --compare output/v0.55.0/project55/cold/initial/package --mutate --out build/check-clock-056.json
```

可选传入 `--vendor` 指向 Vishay 原厂 PDF、`--st` 指向本地 ST 资料目录以核对来源摘要。离线回放没有这些原件时，`bytes_checked` 和 `st_bytes_checked` 均为 false。复核脚本读取实装信号端子、铜和证据卡。合同从同一板卡的 `audit(package,mutate=True)["scopes"]` 生成 M07 的 `service_audit`。

`audit` 在结构、来源、数值或声明不符时拒绝。执行成功仅说明算术和回执可复现。检查范围包括回执条目、CAM BOM、原始要求、装配引脚、网表、物料变更、卡片摘要、供电支路、铜几何电阻、晶体额定范围、计数器反查、原生余量和装配证据。通过指数响应的时间二分解反算 30%→70% 斜率，并对照已有积分和原生结果。22 个内存反例覆盖料号、物料历史、引脚、版本、供电、计数、同步级、漏电、丢失残差和伪造通过等。两版实际铜不同，`compare(package,previous)` 还会尝试调换完整身份并要求拒绝。本脚本只覆盖已经存在这些证据的分支。未知料号、协议或拓扑不应继承结论。

## 同板复算

本轮开发板的修订前缀为 85b73d59，旧版为 4c6de24f。板键均为 b325c28c，铜分别为 762c7386 和 7be5193b。两版实装 BOM、SCL/SDA 及控制器时序相同，改铜涉及 VCC 和 GND。共享零偏移地模型下数字相同，实际地偏移仍需按各自铜重新校核。两版均拒绝全部 22 项突变和跨包身份混用。

以实装脚位为准，U2.21、U2.22 通过 PB10/PB11 的 AF1 对应 I²C2，信号网名保留 I2C1 前缀。J3.3/J3.4 为 Harwin M20-8760242，旧排针为 TSW-102-07-G-D。R3/R4 的 [Vishay CRCW0805 FKEA](https://www.vishay.com/docs/20035/dcrcwe3.pdf#page=2) 从 2.2 kΩ 换到 1.8 kΩ。按 1%、100 ppm/K、20 °C 基准及 0 至 75 °C 压力计算，最小 1772.199 Ω，最大 1827.999 Ω。走线热端串联电阻分别为 0.072218 Ω 和 0.110750 Ω。总负载按每根导线包含连接器、引脚及铜的 120 pF 计算。不能断言换连接器自动降低外部负载。

晶体旧额定档 [ABM7-8.000MHZ-18-D](https://abracon.com/Resonators/ABM7.pdf) 与新档 [ABM7-8.000MHZ-D2Y-T](https://abracon.com/parametric/crystals/ABM7-8.000MHZ-D2Y-T) 的 18 pF 额定条件压力分别为 ±105 ppm、±55 ppm，取初始公差、温稳和首年老化相加。C12/C13 从 C0805C160J5GACTU 换到 C0805C150F5GACTU。脚本沿变更链查验料号，不把电容调整折算为未经证实的装配频偏改善。旧档指时钟优化前的额定档，原始料号和中间档另见 `binding.history`。

下表仅对最终铜、最终计数和不同物料参数做隔离敏感度计算。前三行都是反事实。

| 组合 | 最坏上升 ns | 两路电源电流上界 mA | 零下降服务上界 Hz | 距目标 Hz |
|---|---:|---:|---:|---:|
| 2.2 kΩ、旧额定档 | 271.208 | 3.138 | 371984.255 | 28015.745 |
| 1.8 kΩ、旧额定档 | 220.451 | 3.836 | 376686.575 | 23313.425 |
| 2.2 kΩ、新额定档 | 271.208 | 3.138 | 371966.962 | 28033.038 |
| 1.8 kΩ、新额定档，实装物料 | 220.451 | 3.836 | 376668.842 | 23331.158 |

主要改善来自上拉。换料后上升缩短 50.757 ns，两路电源电流上界增加 0.697 mA。收紧额定 ppm 会降低最快角点的乐观速率上界，不证明实际变慢。

## 计数与残差

[DS9826 §6.3.22](https://www.st.com/resource/en/datasheet/stm32f072c8.pdf#page=93)、[RM0091 §26.4](https://www.st.com/resource/en/reference_manual/rm0091-stm32f0x1stm32f0x2stm32f0x8-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=653)、[AN4235 Rev 2 第 8–12 页](https://www.st.com/resource/en/application_note/an4235-i2c-timing-configuration-tool-for-stm32f3xxxx-and-stm32f0xxxx-microcontrollers-stmicroelectronics.pdf#page=8) 和 [ES0223 §2.11](https://www.st.com/resource/en/errata_sheet/dm00096495-stm32f072x8xb-device-errata-stmicroelectronics.pdf#page=17) 支持有前提的数字计算。按 32 MHz、PRESC=0、SCLL=47、SCLH=23、SCLDEL=13、SDADEL=6、数字滤波 2、模拟滤波关闭，计数为 48+24，每边再加 2 个数字滤波周期和 2 至 3 个同步周期。总计 80 至 82 个周期。扫描重现 625 组零斜率额定计数解。快端余量仅 0.137492 ns。附加提前检测压力给出的逐周期绝对误差预算为 0.479051 ns，受低电平约束。数据手册中的周期抖动没有给出该绝对误差保证。

- 额定零斜率计数为 400000 Hz，正偏角零斜率上界为 400022 Hz。
- 若释放前已经达到稳定低电平，至低阈值至少 43.398582 ns。以此单独估计的上界为 393195.966 Hz。原 `frequency_margin_hz` 对应防超速余量 +6804.034 Hz。
- 有限边沿 30%→70% 为 154.989414 至 220.451025 ns。按 0 至 300 ns 下降压力，频率范围为 324349.714 至 376668.842 Hz，`signed_target_margin_hz` 为 −23331.158 Hz。下降取 0 仅用于给出乐观上界。若额外采用 ST 旧版规范表中 120 pF 对应的 32 ns 最小转换时间，乐观上界进一步降至 372182.773 Hz。
- 固定上拉、同一快端基础周期 T。通过当前稳态释放防超速充分条件需要 T ≥ 2456.601418 ns，有限边沿可触及目标需要 T ≤ 2345.010586 ns，两项间隔 111.590833 ns。两项使用不同时间片，不能相加或互相替代。两式冲突仅排除在这组模型下单改计数通过，不能据此推断硬件绝对不可能。
- 以共享零偏移地、3.201 至 3.399 V、对端在 0.4 V 可吸 3 mA、总漏电 ±20 µA 为条件，DC 约束使最低实际电阻为 (3.399−0.4)/(0.003−0.000020)。结合温度与公差，连续名义电阻的筛查区间为 1022.163 至 2424.573 Ω。最快角充电积分核 CR/(V−v+IR) 对 R 的导数为 C(V−v)/(V−v+IR)²，大于零。取 DC 下界可得最乐观上升 88.823176 ns。冻结实装计数，哪怕零下降也仅 386296.415 Hz，无法靠调整这类电阻消除 13703.585 Hz 的缺口。

3 mA、20 µA、稳态释放、零地偏移和无外部并联上拉均是条件。对端、实际下降和滤波、协议时序、绝对时钟误差、晶体装配频率、起振与耗散均缺少完整证据。受时模式只有条件窗口。未进行硬件操作、实测、生产或认证。
