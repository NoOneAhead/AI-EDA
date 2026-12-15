# 0.35 双路模拟采集器件与独立检查

公开第 1 类的核查条件取自 [冻结请求](../examples/acceptance/public.json)。两路分别接收 0.2 至 3.0 V，源阻抗 100 Ω。工作点取 5 V ±5%，0 至 45 °C，容差分析允许再升温 30 K。交流筛选与供电估算均使用可追溯器件。**本次两层板仍有热筛查失败，未通过工程验收。** 未做实物操作。

## 证据与装配约束

[离线数据](../library/analog/parts.json) 有 19 个料号，包含备选电阻。计算使用 SI 单位，焊盘用 µm，顶视图 X 向右、Y 向上。每个料号保留来源、定位、适用条件、顺序引脚、矩形焊盘和包络。库的 SHA-256 可检出文件被改写，不能证明厂商可交付。

| 功能 | 选择与原厂证据 | 用法及限制 |
|---|---|---|
| ADC | [AD7476ABRMZ，Rev G](https://www.analog.com/media/en/technical-documentation/data-sheets/AD7476A_7477A_7478A.pdf)，表 1、4、6，图 6、24、33 | 两片 B 级 12 位 RM-8，VDD 同时作基准。1 VDD、2 SDATA、3 低有效片选、4 和 5 悬空、6 SCLK、7 GND、8 VIN。脚号与六脚封装不同。 |
| ADC 焊盘 | [ADI RM-8 焊盘示例图 77](https://www.analog.com/media/en/technical-documentation/data-sheets/ada4523-1.pdf#page=26) | 引用同厂另一款 RM-8 的封装建议。节距 650，焊盘 900 × 420，内间隙 3350，外跨度 5150。尚须装联审查。 |
| 精密基准兼供电 | [REF3433IDBVR，SBAS804G](https://www.ti.com/lit/ds/symlink/ref34.pdf)，第 4、6、7、19、26、27 页 | GND_F 与 GND_S 接地，EN 与 IN 接输入，OUT_S 与 OUT_F 接本地 3.3 V。10 mA 输出时留 0.5 V 压差。输入旁路 100 nF。输出及两个 ADC 各 1 µF，双运放 100 nF，初始总计 2.79 至 3.41 µF，落在 0.1 至 10 µF 窗口。直流偏压、老化和分布电感待核。 |
| 双缓冲 | [TLV9002IDR，SBOS833R](https://www.ti.com/lit/ds/symlink/tlv9002.pdf) §7.10 | 两通道电压跟随，各自反相输入接输出。5 V 中点和全温失调上限 2 mV，输入偏流 5 pA 仅典型。旧 HDI 库外形 6000 × 5000 × 1750，复核含引脚包络 6200 × 5010 × 1760。XY 有庭院留量，Z 未核准。 |
| 滤波及上拉 | [Vishay CRCW0805 订货编码与回流焊尺寸](https://www.vishay.com/docs/20035/dcrcwe3.pdf)，[KEMET 10 nF C0G](https://search.kemet.com/component-documentation/download/specsheet/C0805C103J5GACTU)，[C1003 表 3](https://content.kemet.com/datasheets/kem_c1003_c0g_smd.pdf#page=12) | 电阻 1%、100 ppm/K，4.70 kΩ 片选上拉。C0G 为 5%、30 ppm/K，原厂测试在 1 kHz、1 Vrms、零直流偏置。电阻料号按厂家规则组合，未核库存。 |
| 旁路 | [TDK C2012X7R1E105K125AB](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R1E105K125AB)，[KEMET C0805C104K5RACTU](https://search.kemet.com/component-documentation/download/specsheet/C0805C104K5RACTU) | X7R，分别 25 V/1 µF 与 50 V/100 nF，初始容差各 10%。保留 25 V 料号和对应回流焊尺寸。 |
| 接口 | [Samtec TSM-SV 图 1](https://suddendocs.samtec.com/prints/tsm-1xx-xx-xx-sv-xx-xxx-xx-footprint.pdf)、[两针](https://www.samtec.com/products/tsm-102-01-l-sv)、[六针](https://www.samtec.com/products/tsm-106-01-l-sv) | 2.54 mm 全贴装，首脚右下，焊尾交错。三组两针首脚为电源或模拟输入，第二脚接地。六针顺序为 GND、SCLK、SDATA、两路低有效 CS、VREF 高阻测量端。引出方向、配对件及装配高度待核。 |

## 三态总线的判据

主机必须先让两片 CS 为高，待电源稳定后每片丢弃一个完整转换帧。2 MHz SCLK 空闲高，50% 占空比。下降沿读取四个前导零与十二位数据。从 CS 下降沿算，第一个时钟下降沿在 250 ns，第十六个在 7750 ns，CS 在 8000 ns 拉高。两片轮流每 25 µs 选一片，每通道 20 kS/s，通道相差 25 µs。

图 24 中 t8 从第十六下降沿计，最长 36 ns。t3 是使能延时上界，后片可能立即驱动。前片最晚 7786 ns 释放，下一片起始前有 17214 ns。两次选择之间统一扣除 50 ns 静默，余 17164 ns。还要检查跨周期边界。第一位建立时间可用 228 ns，后续 460 ns，保持余量基值为 9.5 ns。各值未扣主机门限、偏斜和板级延迟。原厂表 4 的输入沿为 5 ns，测试负载条件随参数变化。

SDATA 只允许主机接收。另片关断仍有至多 1 µA 漏电、5 pF 负载，200 µA 直流测试条件下给主机最多分配 199 µA。CS 低电平时单路上拉约 0.7142 mA，主机还须覆盖漏电和切换电流。CS 引脚漏电只有典型值。未提供主机型号，复位时不争用、无回灌和主机时序均未核准。

## 数值核查

独立脚本对十档电阻各取 0、25、75 °C，分别穷举两种器件的容差与温漂符号，共 480 个组合。每种数值按标称 × (1 ± 容差) × (1 ± 温漂 × 温差) 计算。按 τ = (100 Ω + R) C 排序，分别以 τ 最大和最小者检查 100 Hz、10 kHz。与 Rust Electrical IR 比较两端复幅值，开发版最大差约 2.5 × 10⁻¹⁶。该一致性只针对无负载 RC 模型。

| 电阻 kΩ | 最大通带衰减 dB | 最小阻带衰减 dB | 判据 |
|---:|---:|---:|---|
| 51 | 0.482 | 29.548 | 阻带不足 |
| 56 | 0.575 | 30.358 | 两项满足，最小裕量最高 |
| 62 | 0.695 | 31.240 | 两项满足 |
| 68 | 0.823 | 32.040 | 两项满足 |
| 75 | 0.982 | 32.889 | 两项满足 |
| 82 | 1.150 | 33.663 | 通带不足 |

用 56 kΩ 时，若没有缓冲，0.5 µA 输入漏电可单独造成约 28.47 mV 误差。缓冲方案按 2.8 V 跨度取 28 mV 限值。基准误差筛查相加初始 500 ppm、全温箱式 990 ppm、线性调节 129.75 ppm、满负载调节 300 ppm。线性调节按测试区间 3.35 至 12 V，负载按 10 mA。再计 ADC 总未调整误差 2 LSB、量化预算 0.5 LSB、借用的 5 V 中点失调与典型偏流，折算约 9.79 mV。没有重复叠加 INL、增益及零点。输出静态负载筛查约 4.49 mA，含单路拉低和 200 µA 输出测试负荷。

ADC 表 1 有 20 MHz、1 MSPS 等条件，基准精度测试有 10 µF 输出条件，运放 3.3 V 全输入范围偏流、失调、输出摆幅与采样回踢缺少完整边界。故保证误差保留为空。未模拟电容有效容量、上电浪涌、串扰与实测噪声。

## 复跑与失败保留

从源码根目录运行。第二条核查命令接受含 schematic、solution、electrical 的详细 JSON。独立 CAM 读回另需 Gerbonara 和 Shapely。将路径变量指向本次生成的响应和 CAM 目录。

```powershell
$env:AIEDA_EXE = (Resolve-Path target/release/aieda.exe)
$env:AIEDA_LIBRARY = (Resolve-Path library)
python experiments/analog_parts_035.py --out build/analog-components.json
python experiments/analog_parts_035.py --assembly $response --out build/analog-board.json
python experiments/readback_034.py --design $response --cam $cam --out build/analog-cam.json --require-access --compare-old
```

部件与拓扑核查计 19 件、64 端子、13 网，拒绝 34 个反例。包括错用 SC70、NC 落地、错误输入极性、偏移焊盘、短片选、跨周期争用、漏算静默、主机保持时间不足、隐去失败滤波组合和擅自宣称保证值。器件脚本返回码仅说明独立核查是否完成，原始物理失败保留在 `reported_status` 和 `reported_ok`。

研发中早期分支曾遗留 VREF 开路。后续 CAM 清单 SHA-256 为 `7b152dc5ab19321c97879904c674dae3adc82cf40147bd5a1e6b2dbf37a83611` 的双层分支独立回读 28 孔、3 个电源测试端子，最小网络间隙 150 µm。31 次篡改均被拒收，旧读取器接受其中 15 项。该分支单针集中热源温升约 38.15 K，超过 30 K，按多个引脚分摊约 16.34 K。保留 `geometry_only_screen_failed`，没有据此排除单针失败或认定结温。
