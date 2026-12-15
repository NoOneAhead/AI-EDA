# 外接石英晶体驱动与旁路时钟的筛查

公开四层 MCU 原文要求“外置 8 MHz 晶体”。只保留外接基频无源石英晶体。原题未要求晶体直接连在 MCU 的两个引脚上，也未规定启动秒数。本筛查保留 F072、原标称倍频和总线配置，便于对照，未将这些内部选择增加为用户条件。

## 复验

在仓库根目录使用普通 Python，依赖仓库内已有的公开包读取、装板证据与总线复算模块。命令中的摘要来自已核验公开归档。更换包时须换成该包由独立流程固定的回执 SHA256。不能读取任意包后用其自报摘要宣告身份通过。

```powershell
$package = "output/v0.58.0/project58/cold/initial/package"
$receipt = "eadc427243572b709357873d0afee3127aaa7b24e1399ba2212e51424b4aab39"
python -B experiments/clock_bypass_058.py $package --receipt $receipt --out build/bypass-058.json
python -B experiments/clock_bypass_controls_058.py $package --receipt $receipt
python -B experiments/clock_bypass_058.py $package --receipt $receipt --verify build/bypass-058.json
```

输出文件只能新建。默认向标准输出写精确复算后的 JSON。程序重读公开题、原始请求、回执全清单和设计包，复核实装器件、晶体、两端接地电容、PF0/PF1 的全部连接、供电及原时钟树，重建原装 M06、M07，所有替代件放在 candidates 中。校验要求完整的原报告逐项匹配。clock_bypass_refs_058.json 固定原厂 PDF 摘要、链接及页码，ECS 产品页用于核对型号后缀。复验使用已摘录的边界，不要求网络或留存整份 PDF。

## 替代路径

[ST DS9826 Rev 6，第 35、37、66–67、74 页](https://www.st.com/resource/en/datasheet/stm32f072c8.pdf#page=66)及 [RM0091，第 102 页](https://www.st.com/resource/en/reference_manual/rm0091-stm32f0x1stm32f0x2stm32f0x8-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=102) 是接收端基准。旁路需 OSC_IN 呈现稳定有效时钟。拟释放 OSC_OUT，原直接挂在 MCU 的晶体与两只负载电容都需重新设计。原板调试时钟、寄生量和闭环启动条件不转用。未实施固件、采购、原理图替换、布局或装板。

| 外部驱动链 | 名义负载与状态 | 适用限制 |
|---|---|---|
| [CDCS502PWR](https://www.ti.com/lit/ds/symlink/cdcs502.pdf#page=2) 直通 | 10 pF，FS、SSC_SEL0/1 均低 | 零展频 ×1 旁路 PLL，45–55% 占空保证仅限 PLL 工作 |
| 同驱动器 ×4 | FS 高，零展频，输出标称 32 MHz | 原 MCU PLL 输入上界 24 MHz，原倍率下输出会超过 48 MHz，快角也超过 HSE 32 MHz |
| 同驱动器 ×4 加 [542MILFT](https://www.renesas.com/en/document/dst/542-datasheet#page=2) ÷4 | 10 pF，驱动 6 脚到分频器 1 脚，S1、S0、OE 均高，7 脚到 PF0，8 脚不用 | 分频片放 10 nF 同面去耦，VDD 到电容不换层。超过一英寸时须复核串联端接。额定 3.3 V ±5%、工业温区内给出 VDD/2 处占空 45–55% |
| [5P35021B-000NDGI8](https://www.renesas.com/en/document/dst/5p35021-datasheet#page=19) | 非 DCO 模式 6–10 pF，8 pF 工况列出 100 µW 上界 | 末尾 -000 表示空白配置，未证明出厂 8 MHz 直通及电容值。SE1 参考输出的 40–60% 只有条件意义 |

[ECX-53B](https://ecsxtal.com/store/pdf/ECX-53B.pdf#page=1) 的 [ECS-80-10-30B-CWN-TR](https://ecsxtal.com/products/crystals/surface-mount-crystals/ecs-80-10-30b-cwn-tr/) 为 10 pF、100 Ω、5 pF、100 µW。1/3 脚接驱动，2/4 脚接地。初差、温稳和首年老化同向取 10+15+5 ppm，老化条件 25±3 °C。[Raltron H130SA-8.000-8-50150-EXT2-TR](https://www.raltron.com/webproducts/specs/CRYSTAL/H130SA-8.000-8-50150-EXT2-TR.pdf#page=1) 为两脚 8 pF、100 Ω、5 pF、500 µW，对应 50+150+2 ppm。两者均按额定 CL，老化为附加灵敏度。两条低角分别比驱动芯片的标称选型下界低 240、1616 Hz，原厂没有在此说明选型下界是否同样约束瞬时频率，单列风险。

CDCS502 功率 50 µW 位于 MIN 栏，仅按晶体允许耗散最低要求使用。其 180 Ω 上限对应 C0 为 5 pF，不能把 80 Ω 规格差换算为负阻。5P35021 在 8 pF 的驱动差额有条件为 400 µW，但 ESR 余量为零。非 8 pF 场景不借用驱动上界。两款晶体和四条路径交叉筛查，4 条按当前配置排除，另 4 条缺证据。缺少实装负载、频率、启动增益下界、功耗、负载及上电顺序等。原装跨导、典型时间与环路锁定数据都不能补足。尚无覆盖全部条件的替代器件组合。

## 直流与动态余量

按原合同 3.201–3.399 V 的静态目标做独立角点，假设共地。分频器 ICLK 按 VDD/2±1 V 门限，TI 轻载 100 µA 试验点给出高低余量 200.5、500.5 mV。[ICS542 第 4 页](https://www.renesas.com/en/document/dst/542-datasheet#page=4) 的输出额定点为 25 mA、2.4 V 和 0.4 V，对 ST 的 0.7/0.3 VDD 门限仅余 20.7、560.3 mV。若把该输出包络外推到轻载、采用 33 Ω、无地差且不计铜阻，静态高电平允许电流上限约 627.27 µA。627 和 628 µA 是分界反例，均非板上电流。上冲、下冲、供电温漂、输入漏电和动态总负载未证。

ST 图 15 要求按 10%–90% 复核上升与下降时间。分频器 0.8–2 V 的 1 ns 和 TI 20%–80% 的 0.75 ns 都是典型值。下式用目标极限反推需补证的裕量，未将典型值换算为保证值。

- 令 T 为最短输出周期，D 为高电平占比，E 为每个接收边沿相对驱动中点的独立绝对时间偏移上限，均扣除共同延迟。假设单调过渡、阈值和幅度匹配。若两个边沿在接收端均不超过 20 ns，安全侧的高低时间下界为 min(Dmin, 1−Dmax) × T − 40 ns − 2E，要求至少 15 ns。
- 相邻三个边沿偏移 a、b、c 时，对 PLL 占空门槛 r，判据高宽减 r 倍周期的偏移为 b − (1−r)a − rc，因此绝对值至多为 2E。分别代入 r=0.4 和 0.6。测试对三个偏移和两个占空端点做有理数穷举。
- ECS 以 ±30 ppm、理想倍率、无新增抖动、D=45–55% 得 T≥124.996250 ns。E=0 时两段均至少 16.248313 ns。仍需证明实际偏移不超过 0.624156 ns，或在 E=0 时证明额外周期缩短不超过 2.774028 ns。两个独立上限不可同时耗尽。若 E=0.625 ns，脉宽保守下界即低于门槛。保守界不足本身无法证明器件失效。

## 对现有 400 kHz 模型的影响

使用同一回执的 BOM、端子和两条铜线，沿用已实现的 clock_service_056 模型。固定 120 pF、1.8 kΩ、32 MHz、最少 80 个周期，只改额定频率压力。54×40 mm 原题并未要求沿用这些计时器设置。对照限于当前主动控制器工况。

| 同向频差压力 | 被动稳定释放上界 Hz | AN4235 条件上界 Hz | 距 400 kHz 仍差 Hz |
|---|---:|---:|---:|
| ECS ±30 ppm | 393186.30 | 376659.98 | 23340.02 |
| Raltron ±202 ppm | 393252.78 | 376720.98 | 23279.02 |

以最短边沿附加时间 d，反推仅靠加速时钟所需的最小相对偏移。设 T0 为 80/32 MHz，目标周期 2500 ns，则偏移下界为 T0/(2500 ns−d)−1。对稳定释放和 AN4235 两个条件分别要求约 +17666 和 +66093 ppm，超过两款晶体的额定压力。不能据此把快角当保证时钟，更不能据此放宽速率判据或判定其他硬件路线不可行。

原公开 .56 与同回执 .57 复验使用相同板和走线。40 个正反检查涵盖回执、引脚、替代物料、缺证据升格、额定值、时序极值和总线反推。原装 M06、M07 仍为 UNKNOWN。筛查不计入合同通过数，制造、实物测试与认证均未执行。
