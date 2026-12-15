# 以太网控制板器件证据与独立核验

`library/ether/parts.json` 存放 15 个新记录及独立的 TFBGA216 资源表。坐标是从器件面看，向右、向上为正，单位 µm。板边器件原点在板边中点，未旋转时插口朝下，板内为正 y。旧库按 `interfaces.imports` 精确料号读取。电源支路另用 `library/power/devices`。选型不依赖联网，不包含原厂 PDF 或库存承诺。

## 器件及接口

- [STM32F469 数据手册 DS11189 Rev 8](https://www.st.com/resource/en/datasheet/stm32f469ae.pdf) 第 54 页图 20 与 [ST 引脚表](https://github.com/STMicroelectronics/STM32_open_pin_data/blob/45c04599e2e0a788c5ed9b6218dc5a28a36041f7/mcu/STM32F469NIHx.xml) 和 [复用表](https://github.com/STMicroelectronics/STM32_open_pin_data/blob/45c04599e2e0a788c5ed9b6218dc5a28a36041f7/mcu/IP/GPIO-STM32F469_gpio_v1_0_Modes.xml) 分开核对。以 PDF 行列标签中心给每个球名分配行列，再据 800 µm 节距投影到器件中心，独立归档在 `knowledge/data22/oracle-STM32F469NIH6.json`。216 处坐标一致。E1/F1/G1/H1/M5/N3 采用 XML 完整别名，E5/L5 归一分隔符，G11 图示 VDDDUSB 按表和 XML 采用 VDDUSB。焊盘、阻焊和钢网直径按表 124 分别为 400、470、400 µm。模板厚度 100–125 µm、焊盘引出宽度 120 µm 是该表的示例条件，需按实际板厂复核。
- USB FS、RMII、CAN1、SWD、外部 HSE、八路 ADC3 及 PHY 复位共核对 26 个功能位置。仅覆盖已声明的复用子集。未使用 DSI 时 G13 与 K12 直连，H11 供电，G12 接地。表 77 注释与第 162 页合读，TFBGA216 引出独立 VREF±。图 24 的供电和旁路逐脚检查。VREF 受独立 5 V 支路驱动，起落过程是否始终不高于 VDDA 未知。
- [LAN8742Ai DS00001989A](https://ww1.microchip.com/downloads/aemDocuments/documents/OTH/ProductDocuments/DataSheets/DS_LAN8742_00001989A.pdf) 图 2-1、表 5-3、5-11、5-13、第 118 页 C04-2143A 及 [原厂检查表](https://ww1.microchip.com/downloads/aemDocuments/documents/OTH/ProductDocuments/SupportingCollateral/LAN8742AQFNRevASchematicChecklist.pdf)。以 50 MHz 输入模式、地址 0、MODE111 和内部 LDO 为条件。MDIO 上拉 1.5 kΩ。硬件复位至少 100 µs，外部电源达到工作值后至少 25 ms 才释放，启动配置建立及保持 200 ns、1 ns。第 108 页特定掉电重启情形要求 50 ms。100/10 Mbit/s 带磁件通信电流 92/129 mA 仅典型值。管脚 6 只供芯片内部，原厂标称 1 µF 并 470 pF；检查表要求至少 1 µF，ESR ≤1 Ω。标称 1 µF 在 −10% 即 0.9 µF，不能保证下限，另缺直流偏压及 ESR。470 pF 靠近引脚、避免过孔须检查实际路径。
- PHY 外围焊盘 840 × 300 µm，在原厂长度上限 850 内，至中心焊盘间隔 230 µm。中心焊盘 2600 × 2600 µm，9 个 1 mm 间距导热孔。原厂给出 300 µm 孔径，按成孔解释，刀径 340 µm、孔壁 20 µm、盘径 500 µm、填孔盖铜及 2×2 钢网均属工程方案。八层填孔能力、平整度和印刷转移未验证。
- [HALO HFJ11-E2450HRL](https://www.haloelectronics.com/pdf/fastjack-100baset.pdf) 使用无灯 Footprint A。板边伸出假设 2500 µm，依外壳端面到定位孔中心 10900 µm 确定 y=8400 µm，8 个信号孔按两排交错，最小中心距 2540 µm。采用图纸公制值解释为成孔，刀径和铜环属工程选择。1/2 为 TX±，3/6 为 RX±，4/5 为中心抽头，7 悬空，8 及库定义的两处壳脚 9/10 同接 SHIELD，与逻辑地分开。内部 4×75 Ω 和 1 nF/2 kV 终端不重复构建。板壳配合、屏蔽弹片余量、浪涌与整板绝缘均需另验。
- [Hirose ZX62-B-5PA(33)](https://www.hirose.com/en/product/p/CL0242-0033-8-33) 按 [ZX 系列手册第 7 页](https://www.hirose.com/product/download/?distributor=mouser&lang=en&num=ZX62WD1-B-5PC&type=catalogue) 的元件面视图。1 到 5 为 VBUS、D−、D+、ID、GND，ID 悬空。禁布投影按本体宽度保守取 x=±3750、y=0..2750。仅同面原有焊盘豁免。8/9 为封闭区内的机械固持垫，不引线，可能经金属外壳与其他四处屏蔽焊点导通，禁止当作独立电气节点。伸出 1300 µm 由侧视图尺寸推算，板厚、可插拔余量及装配工差待确认。[GCT USB3085](https://gct.co/connector/usb3085) 只作为受限 Micro-AB 对照，底装型倒置使用，物理可误插 A 插头；只允许 B 插头和设备模式，不支持 OTG。
- [ST AN4879](https://www.st.com/content/st_com/en/technical-documents/an4879-introduction-to-usb-hardware-and-pcb-guidelines-using-stm32-mcus-stmicroelectronics_asset/chunk-003-topic-an4879-vbus-sensing-detection.html) 支持分压后用普通 GPIO 感知自供电设备的 VBUS。PA9 为无上下拉输入，禁用 FS/HS 内置检测，PB13 可用于 RMII。DS11189 第 150 页所述内置检测约 200 µA 典型负载不适用普通 GPIO。4.4–5.5 V、4.7 kΩ/10 kΩ、±3 µA 灵敏度给出 2.979–3.757 V。断电输入漏电与瞬态未知，不能由 5 V 单点漏电推出全范围保证。
- [SiT8008](https://www.sitime.com/datasheet/SiT8008) 按 3.3 V、20 ppm、3225 订货规则推导 24 和 50 MHz，两者均须核实采购可得性。RMII 单源两路 33 Ω，负载 15 pF 与频率相关抖动未闭合。早案 33 Ω ±0.1% 违反 [Vishay 28758](https://www.vishay.com/docs/28758/tnpw_e3.pdf) 第 3 页 0402、25 ppm/K 的 47 Ω 下限，改用 ±0.5% D 档。另用 [TI ESD2CAN24-Q1](https://www.ti.com/lit/ds/symlink/esd2can24-q1.pdf) DBZ 封装，两个 IO 与 3 脚地的映射逐项检查，整板抗扰度未验证。

## 离线复核

在仓库根目录运行 `python experiments/ether_parts_040.py`。增加 `--assembly 文件1.json 文件2.json` 对完整组板响应检查。脚本从原理图连接、未连接集合、物料、复用、封装、装配前后板数据独立核对。11 组库变异以及各板 9 组反例须全部拒绝。测试不调用 Rust 内核，不产生外部通信。路由、CAM 和功率支路封装分别由对应流程核验。

开发阶段对 Micro-B 和 Micro-AB 两种接口的 initial、edge、distributed 三种布局共 6 份响应核对。均为 131 件、67 网，前者 551 脚含 148 未接，后者 549 脚含 146 未接。距 VDDCR 的 470 pF 焊盘中心距离为 3.8625–4.2153 mm，并未证明无过孔。早期样本因 33 Ω 不存在该精度档被拒，后续旧样本因未声明 PA9 普通 GPIO 模式被拒。

按 [REF3430](https://www.ti.com/lit/ds/symlink/ref34.pdf) 的初差、全温箱式漂移、线调节率和负载调节率做 1917.5 ppm 保守灵敏度。实际输出总电容标称 5.91 µF，与精度试验条件有差异。3 V 直流满量程、源阻 0–100 Ω、温差 55 K、±1 µA、18 MHz 表征 TUE ±4 LSB 下，64 个有符号角点给出名义分压比反算后 0.533063%，内核分项包络 0.535115%；未反算的原始标称误差 1.964637% 超过 1%。未覆盖建立过程、模拟地、基准起落、参考噪声与频偏下的全温精度。50 MHz 加 20 ppm 且零时钟偏差时 RMII 接收数据保持裕量仅 1 ns。没有实物、协议一致性或制造放行结论。
