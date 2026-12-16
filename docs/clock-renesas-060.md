# RA4M2 外置晶体与专用 IIC 备选复核

## 范围和结果

公开第 2 题保持原文，外置 8 MHz 无源晶体、400 kHz、每线总计 120 pF、上升时间至多 300 ns。原文未指定主从、容差、净吞吐或对端。原装 STM32F072C8T6 的 M06、M07 仍为 UNKNOWN。本项为独立离线候选，未替换、布线或点亮任何板。先前工况和固定板级失败保留。

候选能同时分配引脚，有原厂 8 MHz 样品和全外设时钟供电公式，并存在满足输入脉宽窗口的 25 MHz 外设时基。按下述压力盒，固定同步计数无法同时保证无超频和最低 400 kHz。零容差双向压力单列，未增列客户硬要求。外部主机输入时序窗口无权替代本地主控发钟、对端电气或应答证据。

## 复验

从仓库根目录执行。仅依赖 Python 标准库及仓库已有的 clock_release_059 和依赖链。参数 2 来自可信的归档回执，必须与参数 1 对应。复验不会从未受信报告抄取回执。脚本、资料索引和原始输入变更需重新审查。

```powershell
$r = 'build'
$p = 'output/v0.58.0/project58/cold/initial/package'
$h = 'eadc427243572b709357873d0afee3127aaa7b24e1399ba2212e51424b4aab39'
python -B "experiments/clock_renesas_060.py" $p $h > "$r/summary.json"
python -B "experiments/clock_renesas_060.py" $p $h --verify "$r/summary.json"
python -B "experiments/clock_renesas_controls_060.py" $p $h
```

无需供应商 PDF 或网络。测试使用 output/v0.59.0/project59/cold/initial/package 生成，再对上述只读归档独立重算并全量比对。二者为相同设计，不能作两次独立设计通过。29 个拒绝反例覆盖接脚、模式、分频、假回执、报告改写等。34,224 组同步计数对交叉核算。报告逐字段负控调用与 verify 相同的严格比对函数。另以求和、枚举和标准库对数函数对照了频率、离散域和上升沿。

## 器件和引脚

[Renesas 订货表](https://www.renesas.com/en/products/ra4m2)列有 R7FA4M2AD3CFM#AA0 散盘和 #BA0 整箱。采用前者作候选。64 脚 PLQP0064KB-C，32 位 Cortex-M33，512 KiB 程序 Flash、128 KiB SRAM。未锁库存、价格或订单。[数据表 R01DS0367EJ0150](https://www.renesas.com/en/document/dst/ra4m2-group-datasheet) 表 1.17 和[硬件手册 R01UH0892EJ0150](https://www.renesas.com/en/document/man/ra4m2-group-users-manual-hardware?language=en&r=25571631)第 83、445–446、1584、1589 页给出以下分配。手册 PDF SHA-256 见 JSON。

|功能|64 脚编号|范围|
|---|---|---|
|专用 IIC0|1 P400, 2 P401|SCL0_A、SDA0_A，同组。P410/P411 的无后缀 SCL0/SDA0 属 SCI|
|无源晶体|9 P213、10 P212|XTAL、EXTAL，保留实晶体|
|UART|12/13、34/35|TXD0/RXD0、TXD9/RXD9。后者可在启动阶段复用为 SCI 引导|
|SWD|32、33|SWCLK、SWDIO，不占用 SWO 或 JTAG|
|复位、引导、指示灯|25、26、29|RES、MD、P303。解除复位时 MD 高为正常模式，低为 SCI/USB 引导。偏置方向需重做|
|供电|见 assignment.supply_and_references|VCC、AVCC0、VCC_USB、VBATT、参考电压按手册第 1611 页条件约束。VCL 单独去耦，勿作供电端|

仅证明所列板级功能引脚无冲突。对端选择、SCI9 上电共享、UART 电平、启动偏置、复位、过渡态、封装安装和全部供电均需重核。不能原位复用旧 MCU 的地网、引脚和负载。

## M06 晶体与时基

[Renesas R01AN7202EJ0102](https://www.renesas.com/ja/document/apn/renesas-rx-and-ra-families-design-guide-main-clock-circuits-and-sub-clock-circuits-rev102?language=en&r=25572996)第 5–7 页将 RA4M2 归入组 1。8 MHz 样品设 CL 8 pF、外置各 8 pF、串阻 0 Ω，样本负阻 −3760 Ω，建议 ESR 不超过 750 Ω。其 2.56 V 和 −0.04 V 读数仅属评估样品。供应商明示不能外推全部工况。原板 ABM7 为 18 pF，不能借用此行。

|候选晶体|8 MHz、CL 8 pF 的额定|筛查|
|---|---|---|
|[NDK NX8045GB STD-CSF-6](https://www.ndk.com/cn/products/upload/lineup/pdf/NDKX03-00001_en.pdf) 表 1、2|−40 至 85 °C、ESR ≤200 Ω、激励 ≤500 µW、初始 ±30 和温漂 ±50 ppm|原厂列 8.000 MHz。样本负阻模与额定 ESR 比 18.8。仅作选型。STD-CSF-4 工作上限 70 °C，未覆盖局部 75 °C，不能借用储存上限|
|[Kyocera CX3225SA08000D0PPTL1](https://ele.kyocera.com/assets/products/crystal-device/specification/CX3225SA08000D0PPTL1_e.pdf)第 3 页|−40 至 85 °C，ESR ≤500 Ω，激励 0.01 至 200 µW，初始 ±50 和温漂 ±100 ppm|样本比 7.52，实际激励上下界均缺证。首年老化项仅特定温度|

取动臂电流有效值 mA，耗散 µW 等于它的平方乘动臂电阻 Ω。额定 ESR 上界适用时，两件分别要求电流平方最多 2.5 和 0.4 mA² 来保证耗散上限。无实际电流、动臂等效参数或经评审的最小负阻曲线，不能由样本引脚电平直接计算实装耗散。

[村田 GRM1555C1H8R0BA01D](https://pim.murata.com/asset/pim4/ceramicCapacitorSMD/GRM1555C1H8R0BA01-01A-EN_PDF_CERAMICCAPACITORSMD?lastModifiedDatetime=20250813143745)标称 8 pF ±0.1，室温 1 MHz ±0.1。两颗串联 3.95 至 4.05 pF。要恰达中心 8 pF，所需额外有效负载随器件变化，区间为 3.95 至 4.05 pF，且与两件取值反向关联。该区间不代表允许偏差。缺少 8 MHz 实装寄生、频率牵引和温度边界。

手册第 128–130、139、153、159、1616–1617、1625–1626 页。MODRV 有专用公称 8 MHz 档。MOSC 与 PLL 输入均列 8 至 24 MHz，PLL 输出 100 至 200 MHz。公称 8 × 25 合法，ICLK、PCLKA、PCLKD 为 50 MHz，PCLKB、PCLKC、FCLK 为 25 MHz，满足分频关系。高性能模式、全外设时钟、PLL 200 MHz 时，表 47.7 注 3 最大电流公式 0.53 × ICLK(MHz) + 12 给 38.5 mA。排除 IO 驱动、内部上拉、BGO，模拟支路另计。未将公式跨 PLL 外推。

若限值按连续实际频率核对，则 8 MHz 经 ×25 的输入只能恰为 8 MHz。原 ±55 ppm 压力下最低 7,999,560 Hz，最高 PLL 为 200,011,000 Hz。NDK 未老化初始及温漂合并，乘积保守上界 ±80.0015 ppm。×24.5 可恢复输出余量，但失去 200 MHz 电流公式条件，也未消除输入低角。不擅自假定名义频率之外存在厂商允许偏差。该条件缺证，未推断 8 MHz 公称晶体必然无法工作。

## M07 两种角色与电流

保持原 3.201 至 3.399 V、0 至 75 °C 压力、每线 120 pF、总绝对漏电 20 µA 的条件。投影现用信号线及触点路径上界。沿用 clock_rc_058 和 clock_release_059 的无源网络压测，要求两套模型同时满足筛查。每条边内基准固定，30% 和 70% 可取不同参考。此处接收门限来自硬件手册表 47.4 的专用 IIC 模式。不能套到普通 UART、GPIO 或 SMBus。表 47.6 给出 0.4 V 下 3 mA 的静态输出测试点。漏电仅给特定测试电压，不得替代动态漏电保证。

|同点上拉候选|SCL、SDA 上升上界 ns|100 µs 最坏平均电流上界 mA|
|---|---|---|
|1.74 kΩ，CRCW08051K74FKEA|295.731、295.886|2.008257，满足中驱动 4 mA 压力，低驱动 2 mA 未证|
|原 1.8 kΩ 各并 CRCW080562K0FKEA|297.334、297.488|1.997803，低驱动仅约 2.2 µA 余量|

[电阻系列原厂表](https://www.vishay.com/docs/20035/dcrcwe3.pdf)与本地 analog/parts.json 绑定。检索 28 种单件和 11 种同点并接。并接等效 1749.2163 Ω，两支按容差和温漂同步取极端，此候选要求上拉接同一点。分支附加铜线、实际并接地点和负载增加需再提取。

按手册表 47.5 的 100 µs 平均窗，无源开漏网络由节点电荷守恒得平均灌流上界。假定开漏只吸电流，节点下界为零，计入漏电造成初末电压两侧偏移。令 I 为漏电总界，R 为上拉，D 为投影路径界，V 为电源上界，附加电压界 δ=(Rmax+D)I，则上界取 V/Rmin+I+C(V+2δ)/100µs。未证明瞬时峰值或全端口合计。未确证电流路径、负压、对端、回流或外部注入时不得放行。

**外部主机输入。** 依据手册第 987–988、1002、1021、1648 页及 [NXP UM10204 Rev7 表 10–11](https://www.nxp.com/docs/en/user-guide/UM10204.pdf)。专用 IIC0_A，禁用唤醒，4 级滤波。PCLKB=25 MHz、CKS=0、原 ±55 ppm 压力下，要求 SCL 高低宽各需至多 540.014 ns，数据建立至多需 90.003 ns，满足 600/1300/100 ns 最小窗口。12.5 MHz 的高宽和建立不满足，400 pF 上限本身不能证明波形。BRL 超过数据建立时间且至少为 5。该窗口不保证 ACK、数据有效时间、无延长传输或实际对端。

**主动主机。** 手册第 990 页明确 SCLE=0 仅供查验设定速率。第 1002–1003 页的四个正常同步分支可写成 T=N/PCLKB+tr+tf。N=(BRH+BRL+2k)×2^CKS，CKS=0 时 k=3+滤波级数，分频后 k=2+滤波级数。禁用数字滤波时级数为零。逐端 BR 在启用时至少为级数加一。全计数域是正整数子集。

压力盒内避免超频需 N≥ceil((2500−tr_min−tf_min)×f_fast/10⁹)，保持最低 400 kHz 需 N≤floor((2500−tr_max−tf_max)×f_slow/10⁹)。时间用 ns。1.74 kΩ 方案取 SCL 上升 144.818167 至 295.730649 ns，下降按总线 20×V/5.5 至 300 ns，结果 N≥59 且 N≤47。保持旧 32 至 250 ns 压力则 N≥59 且 N≤48。器件输出级与总线的下降规范分别保留。同点并接仍为 59 与 47。理想同参考单 RC、1.74 kΩ、下降取 100 ns 的单点所需 N 在 55.577105 至 55.577106 之间，邻计数分居目标两侧。该下降值仅为反例激励。

对 NDK 初始温漂压力，枚举 MOSC→PLL→PCLKB→IIC 公称范围内 26 个 PLL、131 个外设分频组合、1048 个参考选择。48 个参考选择通过输入筛查，涉及 37 个父时钟组合。每一组合用全部正整数作计数超集，主动双向压力无交集。压力盒外包络不必是可实现波形的精确集合。此结论只排除利用现有边界证明全域固定计数，不排除获得更窄、相关且可信的边沿数据后复算。没有更改任何历史裁定。
