# USB 转 UART 器件与独立复核

本轮审查 USB 2.0 全速、总线供电、无 PD、无硬件流控、3.3 V 逻辑 UART 的设计。14 个库条目包括相互排斥的选项。**QFN24 在原 ML23 工艺下失败。QFN28 的最小阻焊桥恰好达到 80 µm，公差余量为零。** 两项结果分开保存。两者都缺少实板、USB 合规、对端电气兼容和生产验证。

## 离线数据与坐标

[器件档案](../library/usb_parts/parts.json) 使用 `UsbParts/1`，由同目录 `parts.sha256` 校验字节。`parts` 按料号索引。`source`、`locator` 和 `scope` 记录原厂依据、定位和适用范围。部分下载的资料附原始字节摘要。代码运行不请求原厂网站。`parameters` 中的典型值、`limits` 中的条件额定和 `interfaces.*.engineering` 中的设计选择分开记录。缺失最大值保持 `null`。

`pins`、`functions`、`roles` 和 `pads_um` 按同一顺序排列。板端编号从 1 起，封装端名保留在 `pins`，含合并焊盘和裸露焊盘 EP。局部坐标为顶视图，向右为 +X，向上为 +Y。焊盘为 `[中心 x,中心 y,宽,高]`，圆形非金属化孔为 `[中心 x,中心 y,直径]`，单位均为 µm。`geometry` 的 `lands(...)` 只负责编码矩形铜面，定位孔、阻焊和分窗钢网需单独传递。普通器件以中心为原点，两个 USB-C 插座均以板边接口中心为原点，+Y 进入板内。平移到封装中心后必须保留该基准。`body_basis` 和 `height_basis` 区分最大、基本尺寸和标称值。TSM 高度未含底部支撑间隙。

## 插座、引脚与额定

[ST AN5225 第 10 页](https://www.st.com/resource/en/application_note/an5225-introduction-to-usb-typec-power-delivery-for-stm32-mcus-and-mpus-stmicroelectronics.pdf#page=10) 给出受电端两个 CC 引脚的独立 Rd。两款插座均按原厂顶视布置将 16 触点映射为 12 个信号焊盘，加 4 个外壳焊盘。1、12 接地，2、11 接 VBUS，4、10 分别接 5.1 kΩ ±1% 到地，6、8 同接 D+，5、7 同接 D−，3、9 保留未接。外壳 13 至 16 接板地是本次设计决定。额定电流不代表上游已授予相应电流。

| 插座 | 工程依据 | 本轮判定 |
|---|---|---|
| [GCT USB4110-GF-A 图纸 B4](https://gct.co/files/drawings/usb4110.pdf) | VBUS 合计 5 A，GND 合计 6.25 A。两只 Ø650 定位孔中心位于 (±2890, 6280) | 最近孔壁至铜 `hypot(500,10)−325 = 175.100 µm`。原 250 µm 及 200 µm 规则均失败 |
| [BBJconn 126-221-160018-H8G 产品页](https://www.bbjconn.com/page/cn/p_view?id=10508)与[图纸 0482-1 A0](https://www.bbjconn.com/upfile/20260326/202603261856544566.pdf) | 20 V、5 A，板厚 0.80 mm，纯表贴。信号焊盘下沿 6100、上沿 7250，推得中心 6675、高 1150。内侧宽 350，外侧宽 650 | 最小同封装铜间隙 150 µm。无定位孔，孔间隙项不适用。板厚按叠层标称总厚度筛查 |

[PCBWay 工艺页](https://www.pcbway.com/pcb_prototype/PCB_Manufacturing_tolerances.html) 的外层 1 至 4 oz 常规 200 µm 和最小 150 µm 分开比较。GCT 在 150 µm 下仅有标称几何余量，不能套用于 18 µm 外铜、内层、钻偏或任意板厂，也不能计入原规则通过数。板边坐标复核不涵盖实际外壳开口、插头配合、焊接强度及公差堆叠。

## CP2102N 双封装

依据 [Silicon Labs Rev 1.5](https://www.silabs.com/documents/public/data-sheets/cp2102n-datasheet.pdf) 表 1.1、5.1、5.2 和图 2.1、2.5。`usb_uart` 和 `usb_uart_28` 分别绑定完整料号。下表接地编号包含 EP，输入上拉列按 RI、CTS、DSR、DCD 顺序。

| 料号 | GND | D+ / D− | VIO | RX / TX | 强制 NC | 输入上拉 |
|---|---|---|---|---|---|---|
| CP2102N-A02-GQFN24 | 2、25 | 3 / 4 | 5 接 VDD | 20 / 21 | 10、16 | 1、18、22、24 |
| CP2102N-A02-GQFN28 | 3、29 | 4 / 5 | 内部 VDD，表 3.1 注 3 | 25 / 26 | 10 | 2、23、27、1 |

两者的 6 为 VDD 输出，7 为 VREGIN 输入，8 为 VBUS 检测，9 为复位。VREGIN 接总线，检测脚经上臂 22.1 kΩ、下臂 47.5 kΩ 分压，方向对照[原厂评估板 R24、R25](https://www.silabs.com/documents/public/schematic-files/CP2102N-EB-SCH.pdf#page=1)。复位经 1 kΩ 上拉 VDD。每个独立电源引脚配置 4.7 µF 和 100 nF 至地，24 脚版本覆盖 5、6、7，28 脚版本覆盖 6、7。同网并联数量可由网表检查，物理邻近性仍需布板复核。

低有效输入各自经 47.5 kΩ 上拉 VDD 是本例的工程选择，假设禁用调制解调器握手与流控、RI 未切换为时钟。未使用输出和默认 GPIO 悬空，GPIO 默认状态见 §4.3.1，强制 NC 单独记录。设备若重配置须重新核验。

[QFN24 焊盘图与注释](https://www.silabs.com/documents/public/data-sheets/cp2102n-datasheet.pdf#page=39) 和 [QFN28 焊盘图与注释](https://www.silabs.com/documents/public/data-sheets/cp2102n-datasheet.pdf#page=35) 均要求 NSMD 各边至少外扩 60 µm，建议 125 µm 钢网，外围焊盘按 1 比 1 开口。

| 封装 | EP 边长与倒角 µm | EP 2×2 方窗边长 / 节距 µm | 最小阻焊桥 µm |
|---|---|---|---|
| QFN24 | 2550、C250 | 900 / 1200 | 转角铜间隙 `hypot(125,125)`，外扩后 `hypot(5,5) = 7.071` |
| QFN28 | 3350、C350 | 1200 / 1500 | 同边 `500−300−2×60 = 80` |

保留倒角参数并用矩形包络检查，尚未证明倒角和钢网厚度在 CAM 中准确实现。不得通过合并开窗或缩减外扩量消除 QFN24 失败。

## 电气边界

依照数据手册表 3.1、3.2、3.6、3.7，当前仅在供电端稳态 4.75 至 5.25 V 的设计窗口计算。VREGIN ≥4.1 V、总负载 1 至 100 mA 时，内部稳压器 VDD 为 3.1 至 3.6 V，典型 3.3 V。100 mA 包含桥自身负载。UART 不对外供电。

- 取最坏高门限 `3.6−0.6 = 3.0 V`，上臂 +1%、下臂 −1%，在门限处节点净注入 `(4.75−3)/22321−3/47025−1.1e−6 = 13.506 µA`。门限以下的等效电压裕量约 204.43 mV。5 V 空载分压 3.412 V，分压支路最大约 76.19 µA。高于 VIO 后漏电条件改变，不将空载值或等效裕量作为实测脚压。上电、掉电、反灌及外部驱动未覆盖。
- 115200 波特双向活动典型 9.5 mA，3 Mbaud 典型 13.7 mA。另计 USB 上拉典型 200 µA、最大 230 µA。115200 波特活动与挂起加典型上拉分别为 9.7 mA、395 µA，未计外围网络。缺少活动最大值，不给整板电流上限或挂起合规结论。挂起场景也超出上述稳压负载下界。
- 低驱动模式在源出 4.75 mA 时 VOH ≥ VIO−0.7 V，灌入 6.5 mA 时 VOL ≤ 0.6 V。待核验对端电平、共地和负载。此处为逻辑 UART，不能直连 RS-232 电平。

## 外围器件

- [TI TPD2E2U06DCKR](https://www.ti.com/lit/ds/symlink/tpd2e2u06.pdf) 的 1、2 分别并接 D+、D−，3 接地。0 至 5.5 V，2.5 V、1 MHz 时每线 1.5 pF 典型、1.9 pF 最大。DCK 的 NSMD 外扩上限 70 µm。[TI TPD1E10B06DYAR](https://www.ti.com/lit/ds/symlink/tpd1e10b06.pdf) 在 VBUS 和地之间双向并接，±5.5 V，DYA 的 NSMD 外扩上限 50 µm。两份图纸左图为 NSMD 最大外扩，右图为 SMD 最小覆盖。设计选用左图的上限，较小的正外扩须另核工艺能力。R50 圆角用包络近似。器件额定、8/20 µs 钳位和板端防护须分别评估，CC 未加独立防护。
- [Samtec TSM-103-01-L-SV](https://www.samtec.com/products/tsm-103-01-l-sv) 为 1×3、2.54 mm、无定位柱。[焊盘图 D 图 1](https://suddendocs.samtec.com/prints/tsm-1xx-xx-xx-sv-xx-xxx-xx-footprint.pdf) 顶视右下为 1，中上为 2，左下为 3，依次接 GND、桥 TX、桥 RX。[目录](https://suddendocs.samtec.com/catalog_english/tsm.pdf) 的 4.7 A 仅适用 SSW 配对、两触点载流条件。
- [Vishay CRCW0805](https://www.vishay.com/docs/20035/dcrcwe3.pdf) 四款依原厂订货码推导并与只读本地索引核对。1%、P70 0.125 W、工作电压上限 150 V，同时受功率限制。未核库存或脉冲降额。
- [KEMET 100 nF](https://search.kemet.com/component-documentation/download/specsheet/C0805C104K5RACTU)、[Murata 4.7 µF](https://www.murata.com/en-eu/api/pdfdownloadapi?cate=luCeramicCapacitorsSMD&partno=GRM32ER71H475KA88L) 复用历史资料及封装证据。[TDK 4.7 µF](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R1E475K125AB) 使用产品页回流尺寸区间内的焊盘。额定电压依次为 50、50、25 V。偏压、温度、老化后的有效容值与布局寄生待核。

## 复核方法

在仓库根目录使用 Python 3.10 以上。默认读取 `target/release/aieda.exe`，可用 `AIEDA_EXE` 指向本次构建。第一条命令无需生成设计，第二条读取生成的装配 JSON。

```powershell
python experiments/usb_parts_032.py --out build/s32/catalog/audit.json
python experiments/usb_parts_032.py --assembly assembly.json --out build/s32/catalog/assembly-audit.json
```

脚本对 14 个档案逐一调用原生 `footprint` 回读矩形铜面，另用独立算式验算定位孔、QFN 排列、钢网、阻焊桥与直流条件。基础负例共 10 项。装配输入含 `bom` 位号到料号、`nets` 网到端子列表、`nc` 未接端子列表和 `board` HDI 板描述。按料号与图连接关系识别器件，不依赖固定网络名或位号。附加 18 项负例覆盖反插接线、极性、CC 短路、漏脚、重复连接、分压、网表与板绑定、错封装、差分约束缺失和钢网删除等。结果保存输入摘要。退出码 0 表示本次检查执行完毕且所给装配无列出的几何问题，1 为发现几何问题，2 为输入、档案、连接契约或执行错误。

开发阶段两份未放置输入分别为 QFN24 的 20 件、15 网、79 端、12 未接和 QFN28 的 18 件、15 网、79 端、17 未接。各拦截 28 项负例。早期 24 脚输入的两种 ESD 焊盘外扩均低于各自上限。28 脚输入通过本脚本的有限筛查。无坐标时 `edge_um` 为 `null`，不能推断板边定位。上述数据不包含正式布线、阻抗、跨器件间距、制造文件回读或实物试验。脚本始终返回 `qualified=false`。
