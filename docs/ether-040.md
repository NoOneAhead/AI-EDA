# 以太网控制板综合与工程边界

公开需求 15 由 `hdi` 的 `ether_controller` 处理。输入见 [ether.json](../examples/acceptance/ether.json)。默认只综合可编辑原理连接、器件、约束和不带放置坐标的板源。请求 `stage=place` 时运行分组布局，回读 Board，逐网核对所有端子。两阶段的 `ok` 仅描述所选阶段，`qualified`、`routed`、`release`、`measured` 均为 false。需再进入真实布线、制造、电气和机械复核。

```powershell
aieda hdi examples/acceptance/ether.json
cargo test --offline --locked --bin aieda -- hdi::ether:: --test-threads=2
python experiments/ether_040.py --exe aieda --out build/ether-040
```

脚本加 `--netlist-only` 可省略布局。示例将 `detail` 打开以输出 `schematic`、`request` 和 `review`。精简模式下本次样本约 713 字节。完整响应中的 `request` 可原样交给 `hdi` 的 `arrange`。布局阶段额外输出 `placement.board`，可作为后续求解输入。该操作不直接输出 CAM。

## 综合路径

- `src/hdi/ether.rs` 验证单位、供电窗口、采样率、接口组合和器件库完整性。外设声明来自 EtherParts/1，按声明引入 bga、ddr、can485、usb_parts 和 analog 中的已签摘要记录。电源分支沿用 `buck::electrical` 的选型和 `footprint::preview` 的铜几何。电源筛选与其原有独立电源板布局解耦。
- `ether/mux.rs` 先保留全部供电、复位、启动和专用脚，再从原厂球表和复用函数解有冲突的数字资源组合。按剩余候选数排序，最多搜索 8192 个状态。同一接口组的球位距离平方和作为可检查的紧凑度指标。其后选取 ADC3 输入和 PHY 复位 GPIO。未分配球保留焊盘。没有写入单板坐标或预制线段。
- `ether/modules.rs` 和 `ether/power.rs` 独立装配上电域、时钟、Ethernet、CAN、USB、模拟、SWD。按每个模块的端子生成网络、器件表、接近性约束和局部分组。供电分支电感的禁走区域随器件移动。额外的 Micro-B 单面禁走投影依器件卡旋转，保留原器件机械焊盘。几何中包括 10 个磁性插座镀孔、2 个定位孔和 9 个 PHY 焊盘内过孔。过孔填孔盖铜和钢网转移仅是工艺假设。
- `ether/review.rs` 先对封装、引脚、NC、网络和源角色作独立重建，再计算时钟、模拟输入和 USB 检测的条件裕量。拒绝丢失散热孔、缺失源脚、换网和未声明的配置。几何合法性仍由 Board 冷检查。

固定接口族为 100BASE-TX、USB FS 外设、经典 CAN 和 SWD。可配置 1 至 8 路 ADC3、每路速率和误差门槛、输入上限、源阻、CAN 速率、板框与阻抗目标。示例中 Ethernet 100 Ω、USB 90 Ω、容差均 ±10%。差分约束中 500 µm 偏斜、单极 4 mm 总支线、2 次换层及 8/10 mm 非耦合段为工程探索条件，仍须结合实际走线验证。设备层不以工作频率或布线通过推断协议认证。

## 供电与外部端口

JPWR 的 1、2 为 12 V ±5% 和地。两路 LMR51420XFDDCR 输入共用 VIN，外部使能分别连本路 VIN。5 V 支路预留 0.2 A 容量给 REF3430，3.3 V 支路预留 1 A 给 MCU、时钟、CAN 和 PHY。EN 与本路输入直连，无法保证 VREF 与 VDDA 上下电顺序。电感后端和磁珠后端的 source 用来标记直流域，不能替代稳压模型。外部电源的反接、浪涌、保险、外壳接地策略、完整电流需求、动态效率、热余量、开关回路与反馈稳定性均未闭合。缺少原厂高度的电源 MLCC 暂占 3000 µm，禁止据此作机械签核。

| 端口 | 连接与前置条件 |
| --- | --- |
| JETH | HALO 磁性插座，1/2 发送、3/6 接收，抽头 4/5 接滤波 E33。8/9/10 为独立 SHIELD，不将其当成数字地。绝缘和机壳连接待审查。 |
| JUSB | `usb_port=micro_ab` 对应 GCT USB3085-30-A，只允许 Micro-B 插头。可选 `micro_b` 对应 ZX62-B-5PA(33)，机械垫 8/9 保留无外接线，壳内导通待核。ID 悬空，自供电，不支持主机或 OTG。 |
| JCAN | H、L、GND。JTERM 短接时串入 120 Ω，作为总线中间节点时保持开路。ESD 与总线保护的实效未知。 |
| JSWD | GND、SWDIO、SWCLK、NRST、V33。NRST 应为开漏控制，V33 仅作感知。 |
| JADC | 1 为 GND，后续按输入序号连接。复用编号由 `schematic.mux.assigned` 给出，减少通道时未用端子保持空置。 |

STM32F469NIH6 资源示例采用 PH0 的 24 MHz 旁路时钟，VOS1，主 PLL M16/N192/P2/Q6。标称 SYSCLK 144 MHz，USB 48 MHz，APB1/2 分别 36/72 MHz。CAN 分频 2、BS1 14、BS2 3、SJW 1，标称 1 Mbit/s。±20 ppm 的正角点为 1,000,020 bit/s，超出额定标称数值，双方时钟容差与采样窗口尚未验证。VDDDSI 与 VSSDSI 接各自电源，停用 DSI 时 VCAPDSI 与 VDD12DSI 独立短接，依据 [ST DS11189](https://www.st.com/resource/en/datasheet/stm32f469ni.pdf) 第 28–29 页。两只主 VCAP 各 2.2 µF，不作为外部供电端。参考第 89、162 页配置 VDD、VDDUSB、VDDA、VREF 和复位旁路。

LAN8742AI 的 REF_CLK IN 用 50 MHz 源经两路独立 33 Ω 串阻送 MCU 和 PHY。按 DS11189 表 75 与 [LAN8742A 表 5-13](https://ww1.microchip.com/downloads/aemDocuments/documents/OTH/ProductDocuments/DataSheets/DS_LAN8742_00001989A.pdf) 及 +20 ppm，忽略板级延迟与抖动时，RXD 建立/保持约 2.4996/1.0 ns，TXD 约 4.9996/4.5 ns。CRS_DV 异步断言不在同步余量内。还需验证输出负载、抖动、两支路偏斜和反射。MODE=111、PHYAD=0，电源和时钟有效后保持复位至少 25 ms，保证低脉宽至少 100 µs。VDDCR 采用手册第 13 页 1 µF 与 470 pF。若按原厂核对表第 7 页有效容量至少 1 µF、ESR 至多 1 Ω的要求，负公差后的 0.90 µF 已不足。偏压和回路稳定性仍待复核。

USB PA9 按 [AN4879 分压检测](https://www.st.com/content/st_com/en/technical-documents/an4879-introduction-to-usb-hardware-and-pcb-guidelines-using-stm32-mcus-stmicroelectronics_asset/chunk-003-topic-an4879-vbus-sensing-detection.html) 作为普通高阻 GPIO，禁用 FS/HS 硬件 VBUS 检测。PB13 保留 RMII。4.7 kΩ 与 10 kΩ 分压在 4.4 至 5.5 V 输入、±3 µA 灵敏度下约 2.9790 至 3.7568 V。ST 第 150 页硬件检测典型 200 µA 与这一假设不相容，掉电和超 VDD 范围的漏电上界未知。未验证总线回灌、插拔、浪涌、电源时序或固件行为。

## 数值复核

每路 1 kΩ 与 49.9 kΩ 分压，ADC 端并 10 nF C0G。0 至 3 V 源端的未折算标称误差为 1.9646%，**超过 1%**。若系统明确约定按 50.9/49.9 还原量程，则可作条件静态筛查。算法对电阻初始误差与 25 ppm/K 按乘法取极值，考虑源阻、输入漏电和 18 MHz 的 ±4 LSB TUE 表征值，不叠加已计入 TUE 的增益、偏移和线性误差。按 [REF34 手册](https://www.ti.com/lit/ds/symlink/ref34.pdf) 的初始、全温箱式、线性调整、负载调整给出 500 + 990 + 127.5 + 300 = 1917.5 ppm 灵敏度。输出总标称电容为 5.91 µF，与 10 µF 数据条件有差异。ADC 480 周期采样加 12 周期转换，在 8 路顺序扫描下理论上限约 4573.17 S/s/路。时钟正偏时超过精确的 18 MHz 测试点。上限不含主控额外开销。

| 声明 | Rust 误差上界 | Python 64 角点最大值 | 条件判定 |
| --- | ---: | ---: | --- |
| 源阻 0 至 100 Ω，默认 | 0.535115% | 0.533063% | 折算后的静态筛查满足 |
| 源阻 0 Ω | 0.334962% | 0.334382% | 折算后的静态筛查满足 |
| 源阻 0 至 1 kΩ | 2.301704% | 2.292882% | 误差超限 |
| 每路要求 5000 S/s | 0.535115% | 0.533063% | 采样率不够 |

脚本按电阻、源阻、参考、漏电和代码偏差的 64 种组合做独立十进制节点计算，并复核四通道、500 kbit/s 的降配需求。五组共 320 次，不代表独立实测。没有覆盖低端负偏、滤波器建立、输入变化率、ADC 回踢、参考和电源动态、地电位差或板上干扰。绝不以此证明全量程精度。

## 布局与保留失败

`placement_policy=initial` 为初始对照。另有 `distributed` 将 MCU 关联旁路与复位电容置于背面，限定指定球至器件中心不超过 8 mm，加 HSE、参考源、电感和自举近邻。`edge` 进一步限定普通排针边缘候选和 PHY 外围。以下记录来自开发隔离版同一组工艺、无预置坐标的实跑，正式集成版应重跑。直距数字包含平面投影，不计层间孔壁、铜实际路径或安装 ESL。

| 接口 | 策略 | 器件 / 端子 / 网络 | 试探数 | 指定球至 33 只电容最大投影直距 | HSE 球至时钟中心 |
| --- | --- | --- | ---: | ---: | ---: |
| Micro-AB | initial | 131 / 549 / 67 | 488715 | 16.5 mm | 40.458 mm |
| Micro-AB | distributed | 131 / 549 / 67 | 515369 | 5.7 mm | 3.305 mm |
| Micro-AB | edge | 131 / 549 / 67 | 524107 | 5.7 mm | 3.305 mm |
| Micro-B | initial | 131 / 551 / 67 | 488781 | 16.5 mm | 40.782 mm |
| Micro-B | distributed | 131 / 551 / 67 | 515409 | 5.7 mm | 3.305 mm |
| Micro-B | edge | 131 / 551 / 67 | 524133 | 5.7 mm | 3.305 mm |

六个布局通过端子回读。初版 Micro-AB 有 23 只 MCU 关联电容距离超过后续 8 mm 探索门槛。背面去耦会压缩 BGA 端部引出空间。调试过的两种额外探索分别在 CD20、CD14 无法放置，未放宽硬规则。第一版时钟电阻 33 Ω 的 ±0.1% 档不在相应供应范围，已改为 ±0.5% TNPW040233R0DEED。早期 Micro-B 受括号料号解析阻塞，修复时保留原厂名称。6 项 Rust 测试与脚本的 9 种非法输入均经过负例验证。可布通、可制造、满足电源与高速接口指标、实物通过是独立判据。
