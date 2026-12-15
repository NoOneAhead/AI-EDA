# F072 的外部 SCL 时序窗口与下降沿风险

## 复现

从仓库根执行，`$Package` 指向单一修订的完整交付目录，`$Out` 为已有输出目录。两项均依赖同级 [clock_feedback_053.py](../experiments/clock_feedback_053.py) 校验交付身份、端子、电阻、已装 MCU 和时钟记录。输出需用新文件名，两项都不写入交付目录或修改板。

```powershell
python -B experiments/clock_domain_053.py --package "$Package" --library library --out "$Out/domain.json" --mutate
python -B experiments/clock_ibis_053.py --package "$Package" --library library --ibis "$IbisArchive" --out "$Out/ibis.json" --mutate
```

第一项可增加 `--vendor <目录>`，按 [时序卡](../library/timing/STM32F072C8T6.json) 逐字节检查 f0.pdf、rmf0.pdf、ef.pdf 和 an.pdf。第二项只读取 [ST 对应型号页](https://www.st.com/en/microcontrollers-microprocessors/stm32f072c8.html) 所列 [STM32F0 IBIS v1.0](https://www.st.com/resource/en/ibis_model/stm32f0_ibis.zip)，压缩包 SHA-256 为 `891293d518a8ae6063a24e353630f05f0cf50b4aa9bd7fdbd4b6524c3eb4b756`。请将本地文件路径赋给 `$IbisArchive`。程序只读匹配数据，不下载或执行外部文件。资料和模型不随程序分发。

## 同一 MCU 的时钟可用条件

[DS9826 第 93–94 页](https://www.st.com/resource/en/datasheet/stm32f072c8.pdf#page=93) 给出外设正确配置时、按总线规范 Rev.03 的 Fast-mode 设计时序保证。独立检查沿用 [UM10204 Rev.7 表 10、11](https://www.nxp.com/docs/en/user-guide/UM10204.pdf#page=43) 的端口指标。前者并不逐周期承诺装配后的总线服务率。原需求指定 400 kHz 工况、总负载 120 pF 和上升不超过 300 ns，未指定本板必须作控制器或连续有效数据吞吐下限。针对外部单控制器、七位寻址、目标端不延展时钟的情形，保持完整 2500 ns 输入周期。原板作控制器的有效频率另列，两个角色的证据不可混合。

- [RM0091 Rev.10 第 633、635–640 页](https://www.st.com/resource/en/reference_manual/rm0091-stm32f0x1stm32f0x2stm32f0x8-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=635) 中 I²C2 与 APB 共用 PCLK。按 [AN4235 第 10–11 页](https://www.st.com/resource/en/application_note/an4235-i2c-timing-configuration-tool-for-stm32f3xxxx-and-stm32f0xxxx-microcontrollers-stmicroelectronics.pdf#page=10) 令 t 为内核周期，p=PRESC+1，d=DNF，q=p×SDADEL。将同步延迟取 2–3 拍，数据两种边沿均按 300 ns。模拟滤波延迟取 [a,b]，启用时为 50–260 ns，关闭时为零。表 67 本身给出可抑制的脉宽，滤波延迟另据 AN4235。
- 低、高、APB 条件分别为 `(4+d)t+b<1300`、`t<600`、`t<4×2500/3`。仅数字滤波时需 `d×t≥50`。保持要求 `(q+d+3)t+a≥300`，数据和应答有效要求 `(q+d+4)t+b+300≤900`，且后者须在低时段结束前至少 100 ns。编程建立要求 `p×(SCLDEL+1)t≥400`。所有量以 ns 计，按有理数求交，再用延迟端点和最小、最大单拍长度正向检查，允许各拍在区间内变化。
- [ES0223 第 17–19 页](https://www.st.com/resource/en/errata_sheet/dm00096495-stm32f072x8xb-device-errata-stmicroelectronics.pdf#page=17) §2.11.7 在 100 ns 对端建立时间下要求 t≤100 ns。限定运行态、无重载、无多控制器且非双重角色。APB/内核比为 1，避开 §2.11.12 中的 1.5–3 区间。未提供实际服务及时性保证，§2.11.11 描述的欠载漏报风险仍需保留。两个计时方案各检查六类异常，包括下界缩短和上界延长各 1 ps。
- 一组实装字段为 PRESC=0、SDADEL=6、SCLDEL=13、DNF=2，关闭模拟滤波。其目标端逐拍窗口为 [200/7,50] ns，即 20–35 MHz。保持前三项并改用模拟滤波、DNF=0 的反事实窗口为 [200/7,34] ns，即约 29.412–35 MHz。两者均需对端给出合规的实际波形和完整收发条件。此处不将控制器高低计数用于推导目标端输入速率。
- [RM0091 第 103–105、113、132 页](https://www.st.com/resource/en/reference_manual/rm0091-stm32f0x1stm32f0x2stm32f0x8-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=103) 允许对内部时钟进行分频、倍频。独立计算 HSI/2×8 与 HSI48/6×4，使用 [DS9826 表 41、43、45](https://www.st.com/resource/en/datasheet/stm32f072c8.pdf#page=71) 的 0–85 ℃、−10–85 ℃ 频偏表征并分别检查 PLL 输入和输出频率。静态角均落入两种目标端窗口。内部时钟表征仅在 VDDA=3.3 V，未覆盖全部板端电压。相邻周期抖动也不能代替绝对周期偏差。CSS 失去 HSE 后若直接回退 8 MHz，内核周期为 125 ns，两种窗口均不满足。上述备选不改变外置 8 MHz 晶体、双 UART、供电或实际起振的独立要求。

## 原厂模型的两夹具复核

[RM0091 表 138](https://www.st.com/resource/en/reference_manual/rm0091-stm32f0x1stm32f0x2stm32f0x8-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=923) 中 F07x 对应 0x448。只使用 `stm32f0_448_lqfp48.ibs` 中与实际引脚匹配的 `io8p_sudq_i2cin_lv_ft` 组，包含 PB10 和 PB11。模型声明来自 ELDO 仿真且不保证。三个 SPEED 标签按原文区分，未推断与 OSPEED 寄存器逐位等价。表 55 的 50 pF 条件不可线性外推到 120 pF。

1. 依据 [IBIS 4.2 波形定义](https://ibis.org/ver4.2/ver4_2.pdf#page=66)，取接电源与接地的两份 50 Ω 下降夹具波形并合并时间节点。分别在每段中点求解 `(Vfixture−V)/50−Ccomp×ΔV/Δt=Kd×Id(V)+Ku×Iu(Vref−V)`。一个波形较短时保持其末值。使用原始两条 I-V 曲线，校验可逆性、方程残差和最终状态。工作区近电源轨时忽略钳位。
2. 这是普通 I/O 的推算。移除上拉晶体管，将重建的 Kd 截到 [0,1]，同时报告原范围和截断区间数。用 `Vbus=Vdie+Rs×Kd×Id(Vdie)` 将封装引线和铜线电阻并入分段线性表。每个时间段的线性 RC 方程解析推进至下一个电压折点、门限或时间边界。另在标称板端条件下用 10 ps 显式中点法核对，时差须小于 0.001 ns。
3. 夹具反演用 Ccomp，板端只用一次总计 120 pF。扫描两个引脚、三个 SPEED、三个工艺列、两端阻值、两端上拉电源、两端泄漏、两个接收电源，共 288 种组合。原模型三列来自不同电源与温度，将各列固定投射到独立板端角属于敏感度分析。未重建真实工艺插值、封装电感、布线分布、内部开漏启动、释放和实际 ACK。六种错误输入应被拒绝。
4. 实装 1.8 kΩ 上拉的样本在 3.3 V 典型列得到约 3.48–5.62 ns 的下降时间，所有角点约 2.33–11.47 ns。表 10、11 的下降下界为 `20×VDD/5.5` ns，3.3 V 对应 12 ns，输出级和总线的上界分别为 250、300 ns。该模型提示下降过快风险，无法推翻原厂保证或确证实物失败。
5. `--series-ohm` 默认 120 Ω，仅用于反事实。把电容全部集中在该阻值远端时，模型的总线下降约 14.81–19.83 ns。该结果不覆盖器件自身引脚，也没有证明最差电容分配下的总线斜率。过大的串阻若使 0.4 V 不可达，程序停止并提示该状态。

## 独立判断串阻余量

依据 [UM10204 第 7.3–7.4 节](https://www.nxp.com/docs/en/user-guide/UM10204.pdf#page=53)，将串阻放在 MCU 与总线之间，上拉在总线侧。独立于 IBIS，假定驱动端可瞬时拉至其地电位，电压不能下冲。远端电容为 C，参考地各自偏移上限为 δ，助放电泄漏上界为 I，串阻最小值 R。上拉在该段只会减慢放电，故 70%→30% 下降耗时下界为 `RC ln[(0.7Vmin+2δ+RI)/(0.3Vmin+2δ+RI)]`。以该下界覆盖最大要求求得最小串阻。低状态取输出端 0.4 V，加最差上拉、线阻与参考地偏差，接收端不得超过 0.2Vmin。高状态不得低于 0.9Vmax。另将全部电容视为串阻后单个集中负载检查上升。电阻采用 1% 初差和 0.55% 温漂压力，按 1 mΩ 精度搜索。

给定至少 100 pF 远端电容、参考地各 ±10 mV，1.8 kΩ 上拉的串阻下界 150.552 Ω 超过上界 136.922 Ω。2.2 kΩ 上拉的独立筛查窗口约 150.552–166.903 Ω，两只 330 Ω 并联的 165 Ω 落入，但低电平噪声余量只剩约 2.33 mV，地偏移各 ±25 mV 又失效。所有这些电容分配、参考地和电阻均为探索条件。任一交集都不足以授权修改设计，还需实际分布、引脚斜率、重新布局布线与端到端复验。
