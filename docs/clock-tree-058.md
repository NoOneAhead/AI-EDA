# 8 MHz 外置晶体与主动 SCL 的两个可证边界

## 如何理解结论

[公开原题](../examples/acceptance/public.json)写明外置 8 MHz 晶体、I²C 在 400 kHz 下总负载 120 pF 和上升时间不超过 300 ns。它没有另行说明主从角色、每周期最低服务率、零周期误差、计数校准或独立时钟源。[冻结合同](acceptance-v1.md)要求按原条件给出可复验证据。当前实现保留主动主机和原有附加压力。以下两条推导彼此独立，补充已有装配证明，均无权修改分数。0.58 包的 M06 及 M07 仍为 UNKNOWN。

## 现有同步器判据的必要条件

[RM0091 Rev 10 第 639、640 页](https://www.st.com/resource/en/reference_manual/rm0091-stm32f0x1stm32f0x2stm32f0x8-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=640) 给出内部检测后的时延。[AN4235 第 8、11、12 页](https://www.st.com/resource/en/application_note/an4235-i2c-timing-configuration-tool-for-stm32f3xxxx-and-stm32f0xxxx-microcontrollers-stmicroelectronics.pdf#page=12) 给出 Fast-mode 的 600 ns 高、1300 ns 低、300 ns 下降上限及边沿分解。现有 `src/hdi/clock/contract/synchronized.rs` 的 `early_high`、`early_low` 在此之上再要求覆盖内部检测早于远端的压力。令 H、L 为不计边沿但包含数字滤波与最快同步的两段时长，W 为从最低 30% 到最高 70% 的宽阈值充电时间，F 为下降压力。

```text
H ≥ 600 + W
L ≥ 1300 + F
Tpin,min ≥ H + L + tr,min
```

第三行已放宽为最快下降用时为零。无需要求固定 80 个周期，也无需计入另一个被动释放最短延时判据。复核对原实装 1.8 kΩ 和 120 pF 用相同电源、容差、温漂与 20 µA 压力。令 τ=RC、A 为含泄漏的渐近电压，起止阈值为 x 和 y，取 τ ln((A−x)/(A−y))。用正项 2 atanh 展开前 18 项为下界，舍掉正的铜阻贡献，再向下舍到 1 ps，尽量有利于可行性。铜阻非负使充电到同一阈值的时间不减。还按同一包的原始时序复核各项输入及裕量。

- W 至少 226.429 ns，tr,min 至少 154.989 ns，F 取 300 ns。于是 H+L 至少 2426.429 ns，最终最短周期至少 2581.418 ns。该模型最快上界 387383.988181 Hz，离 2500 ns 至少差 81.418 ns。单改整数计数、晶体精度、PLL 倍频或预分频不能消除这个缺口。
- 若进一步要求原独立区间的最慢角也不超过 2500 ns，最慢上升至少 220.437 ns，另取 300 ns 下降。连两个额外同步 tick 及频偏都省略后，最慢周期下界仍为 2946.866 ns。在这套区间判据中，只要 F=300 ns 且 W 和 tr 为正，1900+2F 已耗尽周期。这是保守区间和附加判据的冲突，不能推断实物的不同边沿误差真能独立同向叠加。
- 实际回读可能让计数时延、阈值和上升在同一次边沿中相互关联。若将来替换物理模型，应以原厂有界延迟、阈值及同周期相位为依据重建相关性，并保留原判据对照。此次没有改计数、配置或合同。

## 单一数字时基的周期格点

另行放开上面的模拟边沿和所有内部提前压力。考察一个理想、无抖动、硬件只在单一时钟网格上启动同类 SCL 边沿、每次启动到引脚过阈延迟相同的稳态角点。这个角点是数学模型，不是对实物相位的测量。令核频 K，目标 r=400000 Hz。若逐周期既要求至少 r 又不允许快于 r，则边沿间隔必须恰好 1/r。相同过阈延迟相消，必要条件为 K/r 是正整数。

[RM0091 第 98、99、105、113、114、132、133 页](https://www.st.com/resource/en/reference_manual/rm0091-stm32f0x1stm32f0x2stm32f0x8-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=113) 给出本系列时钟来源。I²C1 可选 SYSCLK 或 HSI，I²C2 取 PCLK。HSE 输入 f 到核时钟的关系可写为 K=fM/D，其中 M 为 1 或 2 至 16，D 为预分频、AHB 和 APB 正整数因子之积。I²C1 走 SYSCLK 时不计 AHB/APB。实装 PB10、PB11 绑定 I²C2。DS9826 [表 24](https://www.st.com/resource/en/datasheet/stm32f072c8.pdf#page=53)、[表 45](https://www.st.com/resource/en/datasheet/stm32f072c8.pdf#page=74) 给出总线最高 48 MHz，PLL 输入 1 至 24 MHz、输出 16 至 48 MHz。300 ps 是周期到周期抖动，并非绝对周期误差。[ES0223 §2.11.7](https://www.st.com/resource/en/errata_sheet/dm00096495-stm32f072x8xb-device-errata-stmicroelectronics.pdf#page=17) 在对端仅给 100 ns 数据建立时要求核周期不超过 100 ns。额外放宽这个限制另算。

选 8,000,001 Hz，相对标称仅 +0.125 ppm，属于本次晶体的 ±55 ppm 压力。它与 400000 互素，因而 rD 整除 fM 需要 400000 整除 M，与 M≤16 冲突。即使允许按每个角点重选全部分频器，此点也没有精确解。±55 ppm 是 [ABM7](https://abracon.com/Resonators/ABM7.pdf) 初差、温稳及首年老化的额定压力合计，缺少实装负载牵引与全温误差证明。此反例只说明现有频率包络不足以保证，不声称该具体角点已在实板出现。

对单个 K，允许任选正整数 tick、忽略一切其他损耗，则守住上限的最快值是 K/ceil(K/r)。在全区间 [A,B] 内固定 tick 的保证上界为 A/ceil(B/r)。若每个角点都能最优选 tick，取 A/ceil(A/r) 与所有 k·r∈[A,B) 处右极限 kr/(k+1) 的最小值。不能漏掉右侧跳变，也不能把右端点误算为跳变。脚本用有理数逐项验证。

| 额定 ±55 ppm 全区间 | 倍分频路径 | 不同核频 | 乐观保证速率上界 |
| --- | ---: | ---: | ---: |
| I²C1，外晶体经 SYSCLK | 40 | 26 | 398731.962617 Hz |
| I²C2，外晶体经 PCLK | 104 | 38 | 398731.962617 Hz |
| 实装核频 32 MHz，计数可逐角重选 | 1 | 1 | 395061.728396 Hz |
| 实装核频 32 MHz，跨角固定整数计数 | 1 | 1 | 395040 Hz |

前两行采用固定时钟树，允许按角点选整数计数。最高界对应 ×16÷3、107 tick，仅为放松后的数学上界。该结果没有证明配置可部署。48 MHz 标称在正频偏下会越过 48 MHz 限制。另去掉 10 MHz 下限，仅在 +1 Hz 角点取所有允许路径，HSE 仍有 2205 条不同分频组合、288 种核频，却无精确解。独立 HSI 取 8,000,001 Hz、HSI48 取 47,999,999 Hz 也给出互素反例，处于 [DS9826 表 41、43 的独立 RC 范围](https://www.st.com/resource/en/datasheet/stm32f072c8.pdf#page=73)。不据此宣称三源实测同时偏到上述数值。

## 反例与复算

8 MHz 恰为标称时 ×4 再计 80 tick 可以达到理想 400 kHz，因此脚本不会无条件否决标称值。8,000,001 Hz 经 ×4 时若每十万周期有一次计 81、其他计 80，平均可达 400 kHz，但短周期为 400000.05 Hz，已超过逐周期上限。放开 F0 的倍频范围，也能为单个偏频点单独设计一个大整数变换。以上证明不涵盖独立精密时间参考、模拟相位插值、可变边沿相位补偿或只考核均值的模式。没有编写固件、替换晶体或接触硬件。

根目录运行，`--st` 可选，指向与历史复核相同的四份 ST 原始资料。默认只按项目中已审查的器件资料和来源摘要离线计算。

```powershell
$p = 'output/v0.58.0/project58/cold/initial/package'
$h = 'eadc427243572b709357873d0afee3127aaa7b24e1399ba2212e51424b4aab39'
python -B experiments/clock_tree_058.py --package $p --expect-receipt $h --out build/tree058-new.json
python -B experiments/clock_tree_058.py --package $p --expect-receipt $h --verify build/tree058-new.json
```
