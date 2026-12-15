# 0.36 高密度 MCU 器件、复用与去耦复核

公开第 9 类使用 80 × 60 mm 八层板，输入 5 V ±5%。独立脚本核对物料、球位、可并发功能、电源条件与去耦分配。几何连通、协议时序、静态压降、热验证和实物验证分别判断。本文数据来自离线设计和仿真前提，没有实测结果。

## 料号和封装

[STM32F413ZHJ6 原厂产品页](https://estore.st.com/en/stm32f413zhj6-cpn.html) 对应 1536 KiB Flash、320 KiB SRAM、UFBGA144、0.8 mm 节距。[ST DS11581 Rev 7](https://www.st.com/resource/en/datasheet/stm32f413mh.pdf) 图 17 为顶视图，表 111–112 给出尺寸与焊盘。12 行从 A 到 M 跳过 I，共 12 列。第一列在左，A 行在上，中心坐标 A1 为 (−4400, 4400) µm。采用公制最大本体 10050 × 10050 × 600 µm，球盘 400、阻焊开口 550、钢网开口 400、引线 120 µm。NSMD 阻焊直径为典型值，原厂钢网厚度 100 至 125 µm。位置容差 50 µm 和庭院 200 µm 为软件假设，工艺尚未经板厂核准。

[板级器件册](../library/bga/parts.json) 沿用 Book，外围元件放在 parts，球阵与功能放在 interfaces.mcu。生成时使用 ST 官方 [封装引脚 XML](https://github.com/STMicroelectronics/STM32_open_pin_data/blob/45c04599e2e0a788c5ed9b6218dc5a28a36041f7/mcu/STM32F413Z%28G-H%29Jx.xml) 与 [GPIO 复用 XML](https://github.com/STMicroelectronics/STM32_open_pin_data/blob/45c04599e2e0a788c5ed9b6218dc5a28a36041f7/mcu/IP/GPIO-STM32F413_gpio_v1_0_Modes.xml)，两份源文件摘要保留在封装 source。CAM [独立脚表](../knowledge/data22/oracle-STM32F413ZHJ6.json) 逐位对照图 17 和 XML，再按表 111 的 8800 µm 标称跨距均分 11 段重算，与运行时焊盘生成分开。144 个位置均相符。运行时和复核脚本均离线。

## 接口选择与时钟边界

项目要求中 SPI、UART、SWD 和 16 个独立 GPIO 同时引出。XML 与表 12 的候选功能相交，按球位分配，禁止两种功能占用同一个球。30 个非 GPIO 必接端子和 31 个选中的复用端子合计 61 球，其余 83 个 GPIO 保留焊盘且不接线。未用引脚的低功耗模式需系统定义。另有稳压器 NC 悬空。引脚核查使用网络与引脚集合，不依赖布局坐标或器件编号。

| 功能 | 复核分支选用的球 | 连接器顺序 |
|---|---|---|
| SWD | A12、A11、F1 | V33、SWDIO、GND、SWCLK、NRST |
| SPI1 | J3、K3、L3、M3，AF5 | NSS、SCK、MISO、MOSI、GND |
| SPI2 | M11、M12、L11、L12，AF5 | NSS、SCK、MISO、MOSI、GND |
| USART1 | D12、D11，AF7 | TX、RX、GND |
| USART2 | L2、M2，AF7 | TX、RX、GND |
| GPIO | 另选 16 个球 | 两组，各 8 路和一个末端 GND |

排针使用 Samtec [TSM-SV 原厂脚图](https://suddendocs.samtec.com/prints/tsm-1xx-xx-xx-sv-xx-xxx-xx-footprint.pdf)，2.54 mm、交错焊尾。[五针](https://www.samtec.com/products/tsm-105-01-l-sv) 与[九针](https://www.samtec.com/products/tsm-109-01-l-sv) 按同一图纸展开。初版 USART1 曾分配 PA15 和 PB3，同时涉及默认 JTAG 功能，存在上电和调试争用风险。保留 startup_review 判据，后续分支避开。PC13–15 和振荡器端子不分配给普通 GPIO。BOOT0 与 PB2/BOOT1 分别以 4.7 kΩ 下拉，两路低有效 NSS 各以 4.7 kΩ 上拉。复位按图 37 接 100 nF。调试器不得向板载电源反灌。

[RM0430](https://www.st.com/resource/en/reference_manual/dm00305666-stm32f413-423-advanced-arm-based-32-bit-mcus-stmicroelectronics.pdf) 的时钟树与 DS11581 表 45、47、67 用于筛查。HSI 标称 16 MHz，M=10、N=200、P=4，VCO 320 MHz，AHB 80 MHz，APB1 40 MHz、APB2 80 MHz。SPI2 二分频，SPI1 四分频。两者标称均为 20 MHz。表 45 在 3.3 V、PLL 关闭、−10 至 85 °C 的 ±4% 表征对应 19.2 至 20.8 MHz 敏感性范围。表 67 主机参数要求 30 pF 测试负载、OSPEEDRy 为二进制 10，输入建立 2.5 ns、保持 5 ns。未提供外接器件、线缆、端接、通信误差容限和 UART 波特率，无法认定带载时序和实物速率达标。

## 电源与负载

[TLV75533PDBVR](https://www.ti.com/lit/ds/symlink/tlv755p.pdf) 输出 3.3 V，EN 连接输入，输入和输出各接 4.7 µF。PDR_ON 接 V33，BYPASS_REG 接 GND。VDD、VDDA、VREF+、VDDUSB、VBAT 共享电源，每类端子独立配电容。VSSA、VREF− 与 VSS 共地。按 DS11581 图 21、表 19 与 [AN4488 第 9 页](https://www.st.com/resource/en/application_note/an4488-getting-started-with-stm32f4xxxx-mcu-hardware-development-stmicroelectronics.pdf#page=9) 检查。

| 电源端 | 电容与试算依据 |
|---|---|
| VDD | 11 个球各 100 nF，另放 4.7 µF。表 27 的 43.17 mA 对应外部时钟、PLL、100 MHz、3.6 V、85 °C、ART 关闭的表征条件。 |
| VDDA、VREF+ | 各 100 nF 和 1 µF。表 75 转换模式 1.8 mA 和 0.5 mA。VDDA 再加表 47 的 432 MHz VCO 负载 0.85 mA 作敏感性分析。 |
| VDDUSB | 100 nF 和 1 µF。不用 USB 时工作电流上界未知。普通试算排除此项，另一工况按表 15 绝对极限 25 mA 施加边界条件。禁止用极限值认定可持续工作。 |
| VBAT | 接 V33 并用 100 nF。表 37 中 3.8 µA 来自 3.6 V、85 °C、高驱动 LSE 及 RTC 开启的备用模式。 |
| VCAP1、VCAP2 | 每脚独立接一颗 [TDK 2.2 µF](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R1C225K125AB) 至地，要求 ESR 小于 2 Ω。资料仅支持标称值，实际 ESR 与偏压后容量未闭合。内部稳压模式不向外供电、不注入电源。 |

各模式的测试条件不同。两路 NSS 同时拉低的试算合计约 1.448 mA。LDO 地电流采用空载 40 µA 条件，实际有载值未知。对 35 和 42 条支路分别检查源、回流、每球注入及聚合电流。VIN 合计约 47.812 和 72.812 mA。这两组均分激励不证明最坏电流分布，也不替代压降求解。VCAP 只按无外部负载处理。

## 复跑与反例

从仓库根目录运行。独立复核详细路由响应时，`$response` 指向含 schematic、solution、mux 和 decoupling 的 JSON。拆分结果时可将布局响应传给 `--assembly`，另以 `--routed` 指定含 board 和 routes 的最终解。

```powershell
$env:AIEDA_EXE = (Resolve-Path target/release/aieda.exe)
$env:AIEDA_LIBRARY = (Resolve-Path library)
python experiments/bga_parts_036.py --out build/bga-library.json
python experiments/bga_parts_036.py --assembly $response --out build/bga-binding.json
```

详细路由开发样本 SHA-256 为 `085f8eb717adf27a0b11b7a2af11473961476a1004fe667eeb33ad25aedd8b9d`。独立核查 38 件、38 网、144 球。只用器件册的检查拒绝 14 个错误，带完整路由与供电域信息时共拒绝 35 个反例。覆盖虚构 AF、球位偏移、错误开窗、电源极性、GPIO 重用、重复使用同一去耦电容、错绑回流、负载遗漏、VCAP 支路断线和冒充实测等。

20 项按球位指定的去耦均有独立物料。对同供电域、同网络、同料号的焊盘执行二分阈值搜索与二部图增广匹配，最小可达最大焊盘中心直距及已装配对均为 9350 µm。该指标不计铜路径、回流与互感。另按每层铜中心和通孔追踪 VCAP1、VCAP2 至各自电容的正向中心线，分别约 6903 和 9369 µm。测点末端新增 6000 和 2500 µm 表层线，计入剩余孔壁后从分叉到测点约 7130 和 3372 µm。探点仅按高阻开路的几何可达性审查，负载、稳定性及探针寄生未核准。布局直距限制不代表实际布线长度或电气合格。
