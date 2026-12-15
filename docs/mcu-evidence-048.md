# F103 接口板器件与边界复核

本检查面向公开的 `examples/acceptance/mcu.json`，只读原始输入、历史导出、器件档案及本次候选。没有实际烧录、上电、测试或采购。成功退出表示所核对字段及计算一致。`qualified`、`measured` 保持假，整板验收状态仍为 `unknown`。

## 复核范围

- `library/mcu_carrier/parts.json` 与同名校验文件描述两个新增器件和四项替换映射。导入 `analog` 的 1 µF、`can485` 的 4.7 µF 与 TLV75533，并要求稳压器采用显式修订 `DBV0005A-01`。原件参数、原始电路和旧检验记录全部保留。
- 旧版直接核对 `output/v0.31.0/mcu` 的源文件、器件扁平库、BOM、坐标文件与走线。新版按工程端口约定逐件核对 29 件、15 种料号、119 个端子、18 网和 27 个 NC。独立脚位表取自器件图纸。支持 F103 接口家族的 UART 与 I²C 可行复用组合。未识别的器件或板型需要新证据。
- U2 的 1、9、24、36、48 脚同接 VCC，8、23、35、47 脚接 GND，5、6 脚接 HSE，7 脚接复位，20、44 脚提供启动选择，10 脚低有效状态灯，34、37 脚留给 SWD。J1 的 1/2 为输入，3/4 为外供负载和回流。J2.6 及 U1.4 保持 NC。UART1 和 UART2 是板端接口序号，实际 USART 编号由两组收发引脚独立推导。
- 几何坐标为俯视，X 向右、Y 向上。脚本独立重建本体、引脚、焊盘、开窗、钢网和孔。按顶底面实际铜线端点、共线分段、内交点及通孔建图验证逐端子可达性。原导出允许在焊盘中心 100 µm 范围内建立接触，范围小于最小半边长。电源内层按理想连通面处理。另在顶层铜图上复核 9 个旁路的中心距与最短路径、两条晶振树总长度及未换层。其结果不能证明实际铜面的连续性、工艺偏差后的绝缘性或装配质量。

## 替换依据

| 功能 | 历史用料 | 新候选和范围 |
|---|---|---|
| Y1 | ABM7-8.000MHZ-18，标准温区 −10 至 60°C | [ABM7 Rev T pp.1–3](https://abracon.com/Resonators/ABM7.pdf) 的 D 选项适用 −40 至 85°C。按订货规则组合 ABM7-8.000MHZ-18-D。标准 ESR 最大 100 Ω，静电容最大 7 pF，负载 18 pF，驱动典型 10 µW、最高 100 µW。未获得这一组合的单独出货凭证。 |
| C11、C12 | 27 pF ±10%，仅在假定 4.5 pF 等效杂散时标称匹配 | [C0805C160J5GACTU](https://search.kemet.com/component-documentation/download/specsheet/C0805C160J5GACTU) 16 pF ±5%，C0G、50 V。[C1003_C0G p12 表3](https://content.kemet.com/datasheets/kem_c1003_c0g_smd.pdf#page=12) 下方图中 C 是元件中心至单个焊盘中心的偏移。密度 B 采用 ±900 µm、单盘 1150×1450 µm，内间距 650 µm。旧记录中把 C 当成内间距的推导不能直接沿用。 |
| C1、C2 | C2012X7R1C225K085AB | [C2012X7R1E475K125AB](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R1E475K125AB) 4.7 µF、25 V、±10%、X7R。需要偏压与老化后的实效电容。 |
| C8 | C2012X7R1C105K125AA | [C2012X7R1E105K125AB](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R1E105K125AB) 1 µF、25 V、±10%、X7R。 |

其余器件的边界按下列资料复核。

- [STM32F103x8/xB，DS5319 Rev 20](https://www.st.com/resource/en/datasheet/stm32f103r8.pdf) 表 5、13、14、22、39、图 8 和图 56。C8 档 64 KiB Flash、20 KiB SRAM、32 位，LQFP48 推荐焊盘中心跨距 8.50 mm，长宽 1.20×0.30 mm，节距 0.50 mm。外部引脚矩形按标称 9×9 mm，包络与实际贴装偏差需另审。
- [TLV755P SBVS320D](https://www.ti.com/lit/ds/symlink/tlv755p.pdf) 第 3–6 页、§7.1.1 和 DBV0005A 示例。铜盘 1100×600 µm，横跨 2600 µm，行距 950 µm。向外各 50 µm 开窗，R50 圆角仍为矩形近似。125 µm 钢网厚度来自示例，未核实板厂工艺。
- [TDK 100 nF](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R2A104K125AA) 与 [TDK 10 µF](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X5R1A106K085AB) 以及本次两种新 MLCC 的回流焊推荐 PA、PB、PC 范围覆盖 1100、900、1200 µm。10 µF 原厂状态为 NRND，厚度 0.85±0.15 mm，当前 1.45 mm 是保守预留。无偏压曲线适用性或供应保证。
- [Samtec TSW-D 焊盘图](https://suddendocs.samtec.com/prints/tsw-d.pdf) 和 [TSW 订货与结构图](https://suddendocs.samtec.com/prints/tsw-xxx-xx-xxx-x-xx-xxx-mkt.pdf) 第 1、2、6 页。双排 2.54 mm，列优先、每列由上至下为工程定义，无防反插保证。−07 针柱 5.84 mm，基座标称 2.54 mm，板上高度按 9 mm 预留。TSW-102/103 长度按标称 5.08/7.62 mm 加 ±0.381 mm 与两端最大切边毛刺预留，分别取 6.6/9.1 mm，宽度留 5.4 mm。方针标称边长 0.64 mm。1.02 mm 按成孔解释，20 µm 孔壁、1.06 mm 刀径、1.80 mm 铜盘属于工程设定。尚缺实际公差叠加、插拔件、键位与板背尾脚空间。
- [Vishay CRCW0805 e3](https://www.vishay.com/docs/20035/dcrcwe3.pdf) 的 FKEA 系列用 ±1%、±100 ppm/K。按 [Kingbright APT2012SRCPRV](https://www.kingbrightusa.com/images/catalog/SPEC/APT2012SRCPRV.pdf) 第 1–2 页，1 脚阴极接 PA0，2 脚阳极经 1.8 kΩ 到 VCC。LED 20 mA 的亮度规格不能外推到实际约 1 mA。
- [Omron B3U-1000P](https://omronfs.omron.com/en_US/ecb/products/pdf/en-b3u.pdf) 第 1–2 页，常开，1 脚向右。电阻负载额定 3–12 V、1–50 mA，10 µA / 1 V 是参考最小负荷。45°C 环境本身在范围内，局部上限 70°C 和湿度仍需复核。以 VCC 最高 3.399 V、NRST 内置上拉 30–50 kΩ 计算，BOOT0 与 NRST 闭合稳态上界约 0.345 和 0.459 mA，低于额定负载区间。复位 100 nF 初始能量约 0.578 µJ。放电峰值、接触可靠性及弹跳未验证。

## 条件计算

[ST AN2867 §3.4](https://www.st.com/content/ccc/resource/technical/document/application_note/c6/eb/5e/11/e3/69/43/eb/CD00221665.pdf/files/CD00221665.pdf/jcr%3Acontent/translations/en.CD00221665.pdf) 的小信号筛查使用 `gmcrit = 4 × ESR × (2πf)² × (C0 + CL)²`。按 18 pF 负载、最大静电容与 ESR 计算约 0.632 mA/V。应用 DS5319 表 22 的启动 gm 最小表征值 25 mA/V，外部电容容差和 50 K 温差后新候选的比值压力约 38.30，高于建议 5。27 pF 在建议典型 5–25 pF 区间外。新案采用手册的 10 pF 粗估作为等效杂散假设，负载范围 17.589–18.413 pF。若装配后仍为旧假设 4.5 pF，新案标称仅 12.5 pF。实际杂散、频率牵引、启动时间及驱动功耗没有闭合。

按 [TI SLVA689](https://www.ti.com/lit/an/slva689/slva689.pdf) 取 30%–70% 上升时间 `ln(7/3) RC`。总线声明 120 pF，无其它上拉。2.2 kΩ 同时施加 ±1% 和 55 K 的 ±100 ppm/K 后为 2166.021–2234.221 Ω。最坏上升时间 227.166 ns，距 300 ns 余 72.834 ns。0.4 V 低电平下最大 1.385 mA，低于 3 mA 筛选值。PCLK1 为 20 MHz 的理想时序候选满足手册的 10 MHz 整倍数条件，8 MHz ×5 后 APB1 二分频，16∶9 占空配置、CCR=2 给出 400 kHz，理想高低电平 0.9/1.6 µs。晶体初差、温稳与首年老化按 50+50+5 ppm 同向叠加，正差敏感性达到 400042 Hz。无严格最大速率余量，实际高低电平、滤波、负载和配置未验证。

5 V ±5% 输入，3.3 V ±3% 允许 3.201–3.399 V。TLV755 的 ±1.5% 仅按标称输出加 0.5 V、1 mA、EN=IN 等手册条件筛查。以 3.2505 V 下界计算，负载回路负向余量 49.5 mV。应用 500 mA、DBV 的 238 mV 压差上界后仍有 1.1625 V 静态裕量。输入与输出本地电容分别要求至少 1 µF。4.7 µF 在容差与温度因数 0.9×0.85 外仍需至少 27.81% 保留率，旧 2.2 µF 对应 59.42%。

保留原 10 mA 核心假设、J1.3/J1.4 外供 80 mA 以及旧版 94.95539 mA。两条总线均拉低，LED 正压降按零上界，用 3.399 V 与电阻低角重算约 95.05643 mA。按键同时闭合的额外敏感性约 95.86019 mA。DS5319 的外部 8 MHz、PLL、全外设使能、空载静态输入、Flash 运行表仅在 36/48/72 MHz 提供 28.6/36.1/50 mA 等离散数值。40 MHz 上限保留空值。运行表、休眠表、绝对最大额定和指定负载分别处理。输出负载变化、接地脚电流和封装结温仍无全工况保证。

## 脚本复现

在项目根目录运行。对独立 CAM 复核使用仓内 `cam_022.py`，需要 Shapely。其余检查只用 Python 3.10+ 的标准库和同仓脚本。输出文件与目录均须新建。

```powershell
python experiments/carrier_048.py --exe target/release/aieda.exe --out build/check-f103 --sweep
python experiments/mcu_evidence_048.py --legacy-review build/check-f103/historical.json --logic build/check-f103/carrier.json --cam build/check-f103/cam --stress-dir build/check-f103 --mutate --out build/f103-evidence.json
```

- 单独启动 `mcu_evidence_048.py --mutate` 复核冻结的 v0.31.0 基线和器件资料。加 `--legacy-review` 再核对原始 0°C/4.75 V 和 45°C/5.25 V 两端点。设计输入由公开样本限定，拒绝调低总线负载、改供电要求及漂移假设。
- `--logic` 读取含 `source`、`design` 与可选 `review` 的详单。复核申请板、原布线、加测点后布线的实针与归属。可附带 `--solution` 核对另外的 `board/routes`。无布线和部分布线单独报告，不能据此认定整板连通。
- `--cam` 核对候选清单摘要并独立重读 Gerber、钻孔、BOM、坐标与叠层。 `--stress-dir` 核对五组另算的压力工况。每组都重新检查板、线路、端口、外供电流、分散热功率及热点裕量。
- `--pdf 目录` 仅在本地有相同版本原始资料时启用。文件名为 `k16.pdf`、`abm7.pdf`、`kemet.pdf`、`tsw.pdf`、`tsw_full.pdf`、`apt.pdf`、`b3u.pdf`。哈希仅识别原始字节。厂商在线生成的 PDF 即使电气数据未变也可能更新生成日期。没有下载、上传或分发厂商 PDF 的运行时行为。
- `--mutate` 验证不应放行的器件、端子、复用、坐标镜像、掩膜、钢网、钻孔、漏接、探针、电源与温度注入。要求每个变异命中相应诊断。硬件压力工况失败同时留在 `sensitivity`，独立核对一致不改变其工程结论。

电热复核独立重建源端和回流对、十路负载、电流平衡、器件热功率、供电下界及压差裕量。电位和温度来自原生求解器，没有另外求解同一偏微分方程。最低电压与上界热源组合会比同一静态工作点多计 1.48–1.74 mW，和温度方程热量残差分别报告。首轮 HDI 探索使用默认板边 300 µm 和未显式置输入的 PB2，仅作迁移对照。本次核对要求电源线宽 250 µm、禁止缩颈、板边 400 µm、BOOT1 输入、显式回流。

## 本轮实测

保留 v0.31.0 原设计 0/45°C 两端点温升 17.264/22.658 K。新版 400 µm 候选分摊热源、500 µm 热网格、面加密倍数 4，原负载两端点温升 17.728/23.218 K。另加 55 K 电阻温漂、3.399 V 上侧负载及空载地电流 40 µA 压力，45°C / 5.25 V 时 23.263 K，外供估算下界 3.249827 V。原端点 25 µA 和压力 40 µA 都是所选空载数据，工作负载下的地电流上限仍缺。实际静态电流、热源分配及供电动态没有经过实验验证。

| 另算工况 | 热网格 / 平面细分 | 温升 K | 30 K 筛查 |
|---|---:|---:|---|
| 10 mA，分摊热源 | 500 µm / 1 | 23.2634 | 条件内 |
| 10 mA，分摊热源 | 250 µm / 2 | 26.1003 | 条件内 |
| 10 mA，集中热源 | 500 µm / 4 | 55.1579 | 失败 |
| 36.1 mA，分摊热源 | 500 µm / 4 | 31.5936 | 失败 |
| 50 mA，分摊热源 | 500 µm / 4 | 36.0311 | 失败 |

独立中心线重建覆盖全部 18 网，9 个旁路顶层路径均在原限制内，OSCIN/OSCOUT 总长为 7.738/8.236 mm。制造读回 13 个载荷文件及 1 份清单，含 119 个焊盘、3 个测点与 75 个钻孔。保留 400 µm 真正制造文件，仅将设计侧板边假报 300 µm 或删去字段，两次均在 L2 图形比对中拒绝。完整命令共检出 73 个变异，含原端点一致性、时钟、负载、热和制造文件检查。网格敏感性及三条热失败仍然成立，不能据此把整板定为合格。

## 未采纳的稳压器备选

另查 [TI TPS7A20 SBVS338H](https://www.ti.com/lit/ds/symlink/tps7a20.pdf) 第 4–7、45、56–58 页。TPS7A2033PDBVR 是原厂列出的 DBV0005A 五脚 3.3 V 型，IN/GND/EN/NC/OUT 及示例焊盘与本案相同。−40 至 125°C 结温范围内，DBV 3.3 V 档的 ±1.5% 输出容差覆盖 VIN 3.6–6.0 V 及 1–300 mA。该行仍沿用 EN=1 V、输入输出各 1 µF 测试条件。手册要求输出有效电容至少 0.47 µF 且不超过 200 µF、ESR 至多 100 mΩ。DBV 300 mA 压差上限 145 mV。满载 6 V 地电流 2000 µA 为典型值。该备选资料可扩大输入及负载覆盖，未在本案替换、重算或批准，不能凭相同封装继承原有压降、温升或稳定性结论。
