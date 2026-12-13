# STM32F103C8T6 最小系统设计与验证报告

2026-12-13 · AI-EDA v0.4.0 · 两层实验板 · **工程候选，未投板**

[设计源码](../examples/stm32.board) · [原理图 SVG](../output/v0.4.0/stm32/schematic.svg) · [PCB SVG](../output/v0.4.0/stm32/board.svg) · [BOM](../output/v0.4.0/stm32/bom.csv) · [装配坐标](../output/v0.4.0/stm32/placement.csv) · [制造样本](../output/v0.4.0/stm32/) · [ERC 与去耦实测](../output/v0.4.0/stm32/erc.json)

## 验证目标和选择

用同一套通用算法完成真实料号的原理图连接、布局、布线、覆铜和导出。共 41 个器件、17 种料号、45 个网络、165 个物理端子。全部器件使用 `device` 和 `auto`，输入只含用途、区域和约束，没有固定坐标或预布走线。J1 至 J7 各有板边放置范围，U1、U2、指示灯和按键也各有功能区域。四角各留 5 × 5 mm 放置及布线禁区，未开安装孔。

64 × 56 mm，网格 0.125 mm，双层 45°，普通线宽 0.20 mm，VIN、V33、GND 走线宽 0.25 mm，异网净距 0.20 mm，板边 0.40 mm，过孔外径 0.60 mm、孔径 0.30 mm。底层 GND 用 0.20 mm 宽的平行铜线、0.10 mm 行距裁剪填充，剔除浮岛。底层同时有信号线，连通检查不能证明高频回流连续。

[8 个候选的完整记录](../output/v0.4.0/stm32-candidates.json)中 3 个通过硬约束。分数越小越好，单位 µm，计算式为总走线长度 + 4000 × 过孔数 + 3 × SPI 极差超限量。总长不含孔壁和覆铜。主样本采用 **5 号**，理由是它唯一满足本项目的 SPI 软目标。若优先减少过孔和总长，自动排名第一的 **0 号** 更合适。两者的权衡保留在输出里。

| 方案 | 线长 mm | 过孔 | SPI 极差 mm | 罚分 µm | 总分 µm | 结果 |
|---|---:|---:|---:|---:|---:|---|
| [0](../output/v0.4.0/stm32-v0/) | 1393.017 | 57 | 9.191 | 3573 | 1624590 | 通过，综合分最低 |
| [4](../output/v0.4.0/stm32-v4/) | 1400.673 | 71 | 14.130 | 18390 | 1703063 | 通过 |
| [5](../output/v0.4.0/stm32/) | 1606.983 | 94 | 7.834 | 0 | 1982983 | 通过，主样本 |
| 1、2、6 | — | — | — | — | — | 3000 万节点用尽，停止在 GND |
| 3、7 | — | — | — | — | — | 72 轮后 B11/V33、B5/TX 仍有冲突 |

5 号经过 22 轮协商，累计拆线 307 网次，后续有 22 次改进。顶层拥挤区集中在 MCU 周围，见[分层热点与约束记录](../output/v0.4.0/stm32-analysis.json)。本轮开发早期使用 [ABLS 版输入](../output/v0.4.0/stm32-initial.board)，[原策略](../output/v0.4.0/stm32-initial.json)和[协商中间版本](../output/v0.4.0/stm32-negotiated.json)的日志只用于追溯。最终版改用较小的双端 ABM7 和具名无源件，要求晶振全程顶层。不同算法和输入的早期日志不纳入性能对照。

![PCB 布线与覆铜预览](../output/v0.4.0/stm32-board.png)

## 电源、复位和时钟

- J1 输入标称 5 V。U2 使用 TLV75533PDBVR，1 脚 IN 和 3 脚 EN 接 VIN，2 脚接地，4 脚 NC，5 脚输出 V33。项目输入窗口为 4.0～5.5 V，芯片输入工作范围和固定输出所需压差需分别考虑。C8、C9 各 2.2 µF，仍需在偏压、温度和容差下核实有效电容大于 0.47 µF，复核瞬态、压差和散热。标称输入下稳压器耗散近似为 1.7 × 负载电流 A，单位 W。资料见 [TI TLV755P 表 4-1、5.3、7.1.1 和 DBV0005A](https://www.ti.com/lit/ds/symlink/tlv755p.pdf)。
- 对照 [ST DS5319 Rev 20 图 8 和表 5](https://www.st.com/resource/en/datasheet/stm32f103c8.pdf)，VDD 24、36、48 脚、VDDA 9 脚、VBAT 1 脚均接 3.3 V。VSS 23、35、47 脚和 VSSA 8 脚接 GND。未接后备电池。PC13、PC14、PC15 显式 NC，未用低速晶振。去耦配置参考 [ST AN2586 供电章节](https://www.st.com/resource/en/application_note/an2586-getting-started-with-stm32f10xxx-hardware-development-stmicroelectronics.pdf#page=8)。C14、C15 各 100 nF 就近服务 J6、J7，不抵扣 MCU 和 LDO 的专用电容。
- S1 将 NRST 短接到地，R1 10 kΩ 上拉，C12 100 nF 对地，J5 也引出复位。BOOT0 和 PB2/BOOT1 分别经 R2、R3 10 kΩ 下拉，J6.11 和 J6.12 可外部配置。复位采样期间外接模块须避免误驱动。
- Y1 为双端 [Abracon ABM7-8.000MHZ-18，Rev T](https://abracon.com/Resonators/ABM7.pdf)，8 MHz、标称负载 18 pF、ESR 上限 100 Ω。接 PD0/OSC_IN 与 PD1/OSC_OUT，C10、C11 选 27 pF。估算负载为 27/2 + 4.5 = 18 pF，**4.5 pF 为假设的综合寄生值**。包含负载支路在内的两个网络分别长 11.432 和 12.502 mm，全顶层、零过孔，均在项目 16 mm 上限内。未测寄生、起振裕量、驱动功率、频偏和温漂。

### 九条独立去耦路径

表中单位为 mm，列出指定电容正端与供电脚的中心直线距离及顶层直接铜路径。每个电容只能用于一个要求。两项上限都是本次建模采用的工程约束。地端通过连通性检查，尚未测量交流回路电感。

| 电容 | 对应端子 | 标称值 | 中心 / 上限 | 走线 / 上限 |
|---|---|---|---:|---:|
| C1 | U1.24 VDD_1 | 100 nF | 2.375 / 3 | 2.789 / 4 |
| C2 | U1.36 VDD_2 | 100 nF | 2.375 / 3 | 2.375 / 4 |
| C3 | U1.48 VDD_3 | 100 nF | 2.375 / 3 | 3.307 / 4 |
| C4 | U1.9 VDDA | 100 nF | 2.375 / 3 | 2.375 / 4 |
| C5 | U1.1 VBAT | 100 nF | 2.404 / 3 | 2.530 / 4 |
| C6 | U1.9 VDDA | 1 µF | 3.729 / 5.5 | 4.799 / 7 |
| C7 | U1.24 VDD_1 | 10 µF | 3.729 / 6.5 | 5.445 / 8.5 |
| C8 | U2.1 IN | 2.2 µF | 2.051 / 3 | 2.104 / 4 |
| C9 | U2.5 OUT | 2.2 µF | 2.076 / 3 | 2.155 / 4 |

## 接口和引脚复用

接口按物理脚号递增列出。连接器零度顶视图上排为奇数，装配时结合坐标表角度和一脚位置，不可按图中左右猜测极性。J2～J7 的 V33 为板上电源引出或调试电压参考，禁止多路电源直接并联。J5 是项目自定义 2×3 排针。

| 接口 | 从 1 脚起的网络 | 用途 |
|---|---|---|
| J1 | VIN、GND、VIN、GND | 外部稳压 5 V |
| J2 | V33、GND、RXD、TXD | USART1，PA10 收，PA9 经 R12 33 Ω 发 |
| J3 | V33、GND、SCL、SDA | I²C1，PB6、PB7 开漏，R5、R6 各 4.7 kΩ 上拉 |
| J4 | V33、GND、SCK、SDO、SDI、CS | SPI1，PA5、PA7、PA6、PA4。时钟、MOSI、片选各串 33 Ω |
| J5 | V33、GND、SWDIO、SWCLK、NRST、SWO | PA13、PA14、复位和 PB3 |
| J6 | V33、GND、PA1、PA2、PA3、PB1、PB4、PB5、PB8、PB9、BOOT0、PB2 | 扩展和启动配置 |
| J7 | V33、GND、PB10、PB11、PB12、PB13、PB14、PB15、PA8、PA11、PA12、PA15 | 扩展 |

S2 控制 PA0，R4 10 kΩ 上拉、C13 100 nF 对地，按下为低。D1 为电源灯，D2 接 PB0 低电平点亮，各串 1 kΩ。调试与扩展共用的 PA15、PB4 等须在固件里配置 SWJ，保留 SWD 并释放相应 JTAG 引脚。ERC 假设外接设备驱动 J2.3、J4.5、J5.4。未接外设时应检查输入默认状态。SPI 软约束只比较 SCK、SDO、SDI 三条网，未合并串阻前段或验证端到端时序。I²C 总线负载和上升时间也需按实际模块复核。

![原理图端子与网络预览](../output/v0.4.0/stm32-schematic.png)

## 封装及依据

以下尺寸单位为 mm，跨距指相对焊盘中心距。原厂资料链接、模型版本及校验值见 [library](../library/) 和 [manifest](../output/v0.4.0/stm32/manifest.json)。下表区分资料尺寸和项目采用的近似或工艺选择。

| 器件 | 采用的几何及依据 |
|---|---|
| U1 | [ST DS5319 图 56](https://www.st.com/resource/en/datasheet/stm32f103c8.pdf) LQFP48，节距 0.50，跨距 8.50，焊盘 1.20 × 0.30，外沿 9.70、内沿 7.30 |
| U2 | [TI DBV0005A](https://www.ti.com/lit/ds/symlink/tlv755p.pdf) 五脚，节距 0.95，跨距 2.60，焊盘 1.10 × 0.60。用矩形近似示例的 R0.05 圆角 |
| Y1 | [Abracon ABM7](https://abracon.com/Resonators/ABM7.pdf) 跨距 4.30，焊盘 1.90 × 2.60 |
| S1、S2 | [Omron B3U-1000P 第 2 页](https://omronfs.omron.com/en_US/ecb/products/pdf/en-b3u.pdf#page=2) 无定位柱版，跨距 3.40，焊盘 0.80 × 1.70，零度一脚在右 |
| D1、D2 | [Kingbright APT2012SRCPRV](https://www.kingbrightusa.com/images/catalog/SPEC/APT2012SRCPRV.pdf) 跨距 2.35，焊盘 1.25 × 1.10，零度一脚阴极在左 |
| J1～J7 | [Samtec TSW-D](https://suddendocs.samtec.com/prints/tsw-d.pdf) 双排 2、3 或 6 列，间距 2.54，孔径 1.02，项目选外径 1.80 |
| R1～R12 | [Vishay CRCW0805 e3 第 3、11 页](https://www.vishay.com/docs/20035/dcrcwe3.pdf#page=11) 33 Ω、1 kΩ、4.7 kΩ 和 10 kΩ，跨距 1.95，焊盘 0.95 × 1.45 |
| C1～C15 | [TDK 料号表](https://product.tdk.com/system/files/dam/tvcl/partslist_mlcc_en.pdf) 和 [KEMET 27 pF C0G](https://search.kemet.com/download/specsheet/C0805C270K5GACTU)。共用 [TDK C2012 回流焊盘窗口](https://product.tdk.com/en/system/files/dam/doc/product/capacitor/ceramic/mlcc/specification/mlccspec_commercial_general_midvoltage_en.pdf#page=19) 内选取的间隙 1.10、焊盘 0.90 × 1.20，跨距 2.00。项目占位包络 2.20 × 1.46，KEMET 共用焊盘需装配复核 |

主样本贴片焊盘的阻焊单边外扩 0.05，钢网开口按铜焊盘 1:1。庭院、铜外形近似、孔公差、焊盘露铜及钢网仍需与加工和装配厂确认。

## 验收层次和复现

1. **软件验证已完成。** ERC、几何 DRC、硬约束、内部回读通过。主样本 603 条走线段、3364 条覆铜描边、94 个过孔及 48 个排针孔。独立的 [Python 检查](../experiments/verify_stm32.py)使用 Gerbonara 解析 Gerber 和钻孔，按引脚表、装配位置和实际铜图形用 GEOS 重建连通性。主样本 4368 个铜图元、142 个钻孔、45 网、4 个独立 NC，另两个候选也通过所检项目。见[独立回读结果](../output/v0.4.0/external-stm32.json)和[增量分支与回滚结果](../output/v0.4.0/incremental-checks.json)。
2. **工程审查仅完成资料与模型核对。** 尚需独立设计复审、检查器件可购性、铜厚与载流、回流、接口保护、热设计、丝印极性和板厂 DFM。当前 CAM 范围没有丝印或贴装厂专用工艺文件。
3. **未做仿真。** 无 SPICE、SI、PI、电磁、热或晶振起振仿真。
4. **未做实物验证。** 没有制板、焊接、上电、固件运行、通信测试及环境测试证据。

在便携包根目录运行，导出路径须为未使用的新目录。独立检查环境和计时命令见[性能报告](performance-040.md)。

```powershell
.\dist\aieda.exe erc examples/stm32.board
.\dist\aieda.exe explore examples/stm32.board
.\dist\aieda.exe analyze examples/stm32.board
.\dist\aieda.exe export examples/stm32.board --out build/stm32-check --views
.\dist\aieda.exe verify build/stm32-check
```
