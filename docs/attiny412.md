# ATtiny412-SSN 控制板核对记录

AI-EDA 0.3.0 · 2026-12-13 · 设计文件见 [mcu.board](../examples/mcu.board)

本例演示外部 3.3 V 供电、串口、I²C 和 UPDI。器件数据来自原厂文档。板上器件的连接、器件放置和下面的验收阈值由本项目选择。未制作样机，未运行固件。

## 器件依据

- [Microchip 产品信息 §37.1](https://onlinedocs.microchip.com/oxy/GUID-FA7143A4-373D-4A47-8178-62D2D9163DA2-en-US-6/GUID-4A7F32AD-E9D5-4A3B-B291-07C4FD60A5E6.html) 列出了 ATtiny412-SSN、8 引脚 SOIC 和 1.8 至 5.5 V 供电范围。ERC 只比较标称供电值。时钟频率与供电电压的组合需另行核对。
- [DS40002287A §5 的 8 引脚复用表](https://ww1.microchip.com/downloads/aemDocuments/documents/MCU08/ProductDocuments/DataSheets/ATtiny212-214-412-414-416-DataSheet-DS40002287A.pdf#page=18) 用于建立下表中前两列和接口功能。实际功能取决于外设、复用、熔丝和固件设置。
- [器件封装 §38.2](https://onlinedocs.microchip.com/oxy/GUID-FA7143A4-373D-4A47-8178-62D2D9163DA2-en-US-6/GUID-B030D52D-5547-4039-986E-F1D2226B3AD5.html) 的[焊盘图](https://onlinedocs.microchip.com/oxy/GUID-FA7143A4-373D-4A47-8178-62D2D9163DA2-en-US-6/GUID-5D6F450F-D5EB-40D2-893A-11AD34C5A57B-high.pdf)和 [C04-2057-SN Rev K](https://ww1.microchip.com/downloads/aemDocuments/documents/product-documents/package-drawings/08L-SOIC-150-3.9mm-SN-C04-00057k.pdf#page=3) 提供了焊盘几何。本项目采用 1.27 mm 脚距、5.40 mm 两排中心距、1.55 × 0.60 mm 矩形焊盘。专用 `SOIC8_SN` 与前一版演示用 `SOIC8` 的焊盘长度不同。

| 脚号 | 端口名 | 本例网络 | 本例假设 |
|---|---|---|---|
| 1 | VDD | VCC | 来自 J1.1 的 3.3 V |
| 2 | PA6 | TXD | MCU 为发送方 |
| 3 | PA7 | RXD | 外部主机从 J1.3 驱动 |
| 4 | PA1 | SDA | 开漏数据线，D_R 上拉 |
| 5 | PA2 | SCL | 开漏时钟线，K_R 上拉 |
| 6 | PA0 | UPDI | 保留用于在线编程，J2.2 |
| 7 | PA3 | NC | 板上留空，固件负责配置 |
| 8 | GND | GND | 与 J1.4 共地 |

J1 按脚号从 1 到 4 依次为 VCC、TXD、RXD、GND，收发方向以 MCU 为参考。J2 依次为 GND、UPDI、VCC 电压参考。J3 依次为 VCC、SDA、SCL、GND。J2 和 J3 的 VCC 未建模为独立供电源。排针沿用 2 mm 脚距演示封装，以上排列是项目自定义接口。

## 从逻辑到几何的检查

[Microchip 的 TWI 接线说明](https://onlinedocs.microchip.com/oxy/GUID-EF6FA2F3-5345-4829-9F5D-75388E2EF0C9-en-US-4/GUID-9B2CF48D-B138-4B04-A25C-ED560DF620AA.html) 说明了开漏总线的上拉要求。本例为 SDA 和 SCL 分别接一只 4.7 kΩ 电阻。ERC 只验证正阻值电阻直接接到已声明电源，且上拉电压与 MCU 标称电压一致。未计算负载电容、上升时间、灌电流或其他板卡上的并联上拉。

[AVR042 的电源去耦建议](https://ww1.microchip.com/downloads/en/Appnotes/atmel-2521-avr-hardware-design-considerations_applicationnote_avr042.pdf#page=5) 是放置近端去耦电容的设计依据。本引擎要求每个已建模 MCU 在其 VDD 与 GND 之间独占一只 100 nF 的 C0805。按器件声明顺序分配，优先匹配同一实例前缀的电容。多只符合条件时采用首只匹配项。

| 本项目的保守检查 | 示例 4 号方案 |
|---|---|
| VDD 与去耦正端焊盘中心距离不超过 3 mm | 2.264 mm |
| 顶层走线路径不超过 4 mm，不借助过孔和覆铜 | 2.180 mm |

两个阈值均为项目策略。第一项测量焊盘真实中心。第二项以焊盘内部的网格接入点为端点，按顶层铜线显式端点建图，求最短路径，每段四舍五入至微米。接入点可偏离焊盘中心，故两项数值不直接比较。验证器独立读取 Gerber 后重新测量，不依赖走线 JSON 的长度。未评估地回路面积、阻抗和电源完整性。

## 证据边界

程序中只收录这一种有具体料号的器件。`catalog` 输出名称、封装、供电范围、引脚和资料编号。`erc.json` 记录本设计的引脚角色、电源与上拉关系、自动约束和路径测量。`experiments/check_exports.py` 使用另一套解析器复核样例的铜层、钢网与阻焊开口，并将引脚映射与预期表比对。

电阻、电容、排针未确定采购料号。底层覆铜、焊盘开窗、可焊性、装配间距、板厂能力、接口电平、时钟、固件、实物通电与测量仍需单独验证。所有导出都是候选文件。
