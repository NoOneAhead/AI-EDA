# 公开四板的独立复验

[v0.73 正式复验](validation-073.md)已确认第 5 题 L3 通过，合计 7/10。以下实验保留各自的程序、旧基线与结论。该阶段的同网窄缝和空腔检查只覆盖外层。后续复核在第 11 题的正式铜版内层发现 7 条窄缝记录和 2 处空腔。

## 八层板制造窗口和独立回读

以 v0.73 的 7/10 为正式起点，新增 3 板定向通过。此处记录研发过程，不改写原分。按上版外层范围，三板有 7 项阻断。把同网窄缝和小空腔的检测扩到所有正片布线层后，第 11 题多两项，合计 9 项。本轮在指定制造条件下为 0 项。第 5 题保留原题、线束、孔配合与测试接入证据。

[同一可执行程序](../output/development/public-l3/l8/signed23/summary.json)的 SHA-256 为 `87255c59b8c2f784fb4548594d4064dad1c03a986f90e055795a8cafc86ebb57`。开发构建沿用 v0.73 包版本，使用下一轮的验收计划，未使用正式发布程序。对每道原题，先用 `hardware_project` 详细冷算两次，再分别执行默认 CLI 和 MCP。按收据核对网表、可编辑原理图、BOM、贴装、布线、制造文件和测试接入。保留 1,800 秒、8 个逻辑 CPU、8,192 MiB、零手工修改限制。脚本复验不计为大模型自主设计。

|独立制造报告|修订前缀|原理图页 / 器件 / 引脚|连通网络|测试接点|CAM / 孔|M09、10、11、14|L4|
|---|---|---|---|---|---|---|---|
|[9 BGA](../output/development/public-l3/l8/signed23/9/manufacturing.json)|`fd28724761b8`|4 / 38 / 246|38 / 38|5|18 / 162|通过|UNKNOWN|
|[11 DDR3L](../output/development/public-l3/l8/signed23/11/manufacturing.json)|`3b14ae652d71`|13 / 173 / 825|110 / 110|18|18 / 487|通过|UNKNOWN|
|[15 综合板](../output/development/public-l3/l8/signed23/15/manufacturing.json)|`7e7ecb79a2de`|10 / 139 / 581|77 / 77|11|18 / 346|通过|FAIL|

### 工厂数据和订单边界

三板的 `cam/process.json` 都要求先确认图纸并检验。L3 只判定已声明制造和测试条件下的设计数据。**厂商批准、批次符合性和联合工艺能力均未知，不允许投产。** 各厂分别筛选本厂叠层与工艺。两套资料中的八层第 16 项均列出 1.00 mm ±10% 成板、35 µm 铜和外侧介质 70.5 µm，保留原值，整微米几何按 71 计算。材料牌号、逐层压合偏差和最终阻抗未据此验收。

* **BGA** 使用 [APTPCB 叠层](https://aptpcb.com/en/pcb/multi-layer-laminated-structure)、[刚性板能力](https://aptpcb.com/en/capabilities/rigid-pcb)和[压合对位](https://aptpcb.com/en/pcb/multilayer-pcb-lamination-services)。[本地记录](../library/laminate/foil.json)保留厂家标注、典型值和图纸要求的区别。要求 X 射线对准、精密治具和绿色 LDI。按[阻焊](https://aptpcb.com/en/blog/soldermask-exposure-tutorial)与[孔径](https://aptpcb.com/en/blog/dimensional-inspection-guide)资料提出验收限值。钻刀、成孔和盘径为 320 / 280 / 682 µm。680 µm 盘的孔环余量为 −0.847 µm，选用 682 µm 后仅 +0.153 µm，成孔余量 4 µm。684、688、690 µm 候选在该布局搜索中未获解。最低内层残铜约 66.87%。保留贴近边界的制造风险。
* **DDR 与综合板** 复用 [PCBWay 叠层表](https://www.pcbway.com/multi-layer-laminated-structure.html)、[基本规则](https://www.pcbway.com/capabilities.html)和[高级工艺](https://www.pcbway.com/advanced-pcb-capabilities.html)。[选材表](../library/laminate/fine.json)中按成孔下限、镀层、孔环、厚径比和布线能力先排除不合格候选。按[可选订单等级](https://www.pcbway.com/HighQualityOrderOnline.aspx)、[检验能力](https://www.pcbway.com/oem/quality-control.html)和[阻焊说明](https://www.pcbway.com/blog/Engineering_Technical/Specifying_Solder_Mask.html)选择 IPC 6012 Class 3，另要求 [IPC-6012F](https://www.ipc.org/TOC/IPC-6012F-TOC.pdf) 指定版本、H 级阻焊、细间距书面约定、交付尺寸及联合检验。这些附加要求尚未获厂商接受。普通公差下两板均有四项冲突，见各报告 `profile.inspection.ordinary_tolerances` 和 `additional_pressure_margins`。

两板使用 300 / 250 / 460 µm 通孔。综合板另有 9 个 350 / 300 / 520 µm [树脂填孔盖铜](https://www.pcbway.com/pcb_prototype/PCB_Via_in_Pad.html)孔，要求填孔前验证成孔与镀层。[孔环设计余量](https://www.pcbway.com/blog/PCB_Design_Layout/PCB_Annular_Ring_Design_Sizing_IPC_Standards_DFM_Rules_and_Failure_Preventio_76fedbc1.html)中的 30 µm 是给钻偏、层偏和蚀刻合用的预算，不能当作已承诺的对位精度。

|检验项目|DDR|综合板|
|---|---:|---:|
|普通窗口下钻孔到盘的孔环余量，尚未扣层偏，µm|−40.71|−40.71|
|普通线宽余量，µm|−12.00|−12.00|
|普通阻焊对焊盘 / 邻铜余量，µm|−10.80 / −39.87|−15.80 / −20.07|
|附加图纸下孔到邻铜余量，µm|1.60|1.60|
|附加图纸下蚀刻后线距余量，µm|0.40|0.40|
|阻焊边过渡量外另余，µm|4.600|2.683|
|逐孔逐层验收点数|3,896|2,768|
|对称铜层最大占比差，百分点 / 相对较大侧百分数|13.993 / 14.447|10.603 / 10.832|

[独立复算](../experiments/fine_stock.py)按实际钻孔表、成孔两端与标称值、孔壁至少 25 µm、铜边和阻焊逐项检查。成孔下限和孔环在最坏允许值仅到门槛。取半径预算扣除成孔与钻刀差异和蚀刻量，剩余部分分配给孔壁增量和两组独立的 XY 偏移，向下取整。一个充分条件给出的每轴余地在标称孔时为 6,006 nm，成孔两端均仅为 828 nm。数学上存在满足图纸的组合，尚无供应商能稳定实现该组合的证据。正常公差、额外压力和特订图纸分开报告。若无法签核，须扩大焊盘间距、改孔或重新扇出，重做全部回读。

### 设计变更与拒绝记录

* **内层铜。** [撤回记录](../output/development/public-l3/attempts/inner/comparison.json)保留最初仅查外层时通过的两个完整开发工程和重新检查的失败报告。DDR 增加 7 条窄缝记录和 2 处封闭小空腔，综合板增加 1 条窄缝记录。历史 USB 和六层板分数不变。[更早的接点实验](../output/development/public-l3/attempts/inner/contact-additions.json)另有三个不同铜版，扩检后各 25 条、10 处。存储各自的浮点几何量，不跨修订复用近似结果。
* **铜修补。** 把原有外层检查延伸到所有正片布线层，负片电源平面仍按平面规则检查。以实际同网相交和过孔接触为依据，把重复支线改为显式连接。对计时且不成对的短台阶试探 45° 切角，每步都计费并核对原连通、短路和配长。DDR 在 1,500,000 次展开额度中用 707,225 次。90 条长度检查通过。飞行时间、时序与阻抗仍未据此放行。内层地网要求至少两个真实接点，保留全部信号层与平面层的残铜检查。
* **封装。** 根据 [TI RSL](https://www.ti.com/lit/ds/symlink/tps65217.pdf#page=93)、[Microchip QFN](https://ww1.microchip.com/downloads/aemDocuments/documents/OTH/ProductDocuments/DataSheets/DS_LAN8742_00001989A.pdf#page=118) 和 [TDK C 系列回流焊盘范围](https://product.tdk.com/en/system/files/dam/doc/product/capacitor/ceramic/mlcc/specification/mlccspec_commercial_general_midvoltage_en.pdf#page=19)重算焊盘、阻焊与钢网。TPS65217 外围盘由 200×850 改为 196×850 µm，LAN8742 改为 294×810 µm。六类片容保留中心，长宽各减 20 µm。均为项目派生尺寸，焊接良率和贴装能力待复核。
* **综合板接口。** 旧一体化接口的混装孔配合证据不足。改用 [Kycon 立式 SMT 8P8C](https://cloud.kycon.com/Pub_Eng_Draw/GTVX-SMT-N-88.pdf) 与 [Pulse HX1198NL](https://productfinder.pulseeng.com/products/datasheets/HX1198NL.pdf)，按 [LAN8742A 原理图检查表](https://ww1.microchip.com/downloads/en/DeviceDoc/LAN8742A%20QFN%20Rev%20A%20Schematic%20Checklist.pdf)和[布局检查表](https://ww1.microchip.com/downloads/en/DeviceDoc/LAN8742_QFN_Rev_A_Placement_Checklist.pdf)复核绕组极性、端接、中心抽头、位置和间距。保留两组 1 nF 机壳交流回流，JCH 需外接机壳，不支持 PoE。[PHY 数据表](https://ww1.microchip.com/downloads/aemDocuments/documents/OTH/ProductDocuments/DataSheets/DS_LAN8742_00001989A.pdf#page=24)给出交叉线序的适用条件。更改旁路接点和扇出后，核对实际 CORE12 供电端点及装配后探测。整板的未缩放模拟满量程误差仍高于 1% 限值。
* **反例。** 工程来源回读拒绝 110 / 54 / 89 项，制造回读拒绝 43 / 109 / 141 项，顺序为 9 / 11 / 15。分别覆盖错误的铜交点、移除屏蔽条件、篡改钻表再签名、放宽孔径、错误绕组和去耦回路。不同入口可能复查同一缺陷，故分开报告。制造方未签核的联合工艺、额定缺项和实际检验状态不得从几何结果推断。

### 定向成本与复现

|三板合计|次数|输入 / 输出字节|输入 / 输出 Token|客户端累计秒|
|---|---:|---:|---:|---:|
|默认 MCP 工程|3|3057 / 7863|997 / 2540|46.919|
|默认 CLI 工程|3|2721 / 6007|898 / 1918|45.189|
|详细 CLI 冷算|6|5526 / 58872|1820 / 23222|90.819|
|按需 MCP 读回|17|5888 / 495023|2273 / 195359|0.004|

Token 以 o200k_base 计，未测大模型推理。各板另拒绝一次越界读取。[额外全量读取](../output/development/public-l3/l8/mcp-contents.json)重新开工程，独立对照 109 个文件、9,321,774 字节。355 次分块读取输出 5,196,190 Token，仅用于完整性检查。综合板 4,158,741 字节超过会话原始容量，`source.json` 与 `design.json` 的相同字节只存一次。重建时核对整份文件摘要，保留 4,000,000 字节存储上限。三板不新增 M12 计分。

在 Windows 仓库根目录、同一离线验证环境运行下列命令。第一项只读回已保存的三板，第二项重新计算撤回报告、上版控制板和接点实验。历史分级使用对应版本的原始验收程序。

```powershell
$env:PYTHONPATH = (Resolve-Path experiments).Path + ";" + $env:PYTHONPATH
python -B -c "from peer_061 import read, Path, review_subset; p=Path('output/development/public-l3/l8/signed23'); a=read(p/'summary.json'); assert review_subset(p,[9,11,15],a['engine'],generation=74)==a"
python -B experiments/test_inner_mesh.py
```

## 早期实验基线

[实验基线 v0.72](validation-072.md) 为 L1、L2 各 10/10，L3 6/10，L4 0/10。按[分级验收](acceptance-stages-060.md)区分定向研究和正式复验。下列工程沿用公开原题及其 CPU、时间、内存、零手工修改预算。没有打开盲题，没有实物、认证或量产结论。

## 首轮定向结果

[同一程序的独立回读和成本](../output/development/public-l3/a3/summary.json)覆盖 11、15。两板各自的 L1、L2 通过，L3 均为 UNKNOWN。没有定向 L3 通过。以四板 M09 至 M11 的不同缺项代码和明确违反额定值的器件为单位，13 项降为 9 项。几何缺陷个数另列，未除去相互依赖的项目。

|原题|之前 → 此次|剩余 L3 阻断项|
|---|---|---|
|5 USB|2 → 2|定位柱与安装孔的全公差配合，装配后测试接入|
|9 BGA|3 → 3|同一工艺的内层残铜适用条件、孔铜与位置、阻焊对位|
|11 DDR3L|5 → 1|八层结构仍缺制造来源|
|15 综合板|3 → 3|八层结构、混装配合、装配后测试接入|

5、9 沿用正式归档，只在此登记进度。11、15 分别有 13、9 页图，173、131 个器件，110、67 条网络，18、11 个探点，18、19 份 CAM。15 的铜线摘要与正式基线相同。其模拟满量程原始误差仍超限，M06 保留 FAIL。11 的 173 个器件仍有应用额定未证项。电源、温升、时序、阻抗、器件寿命及供货未据此放行。

### 时钟和铜面

* [TI SPRS717L 表 6-4](https://www.ti.com/lit/ds/symlink/am3358.pdf#page=109)给出 OSC0 外部参考范围。[SiT8008 订货规则](https://www.sitime.com/datasheet/SiT8008)允许指定到 Hz。记录新订货组合的推导，不推断现货。原 24 MHz ±20 ppm 在频率同比变化假设下使上端超过 400 MHz 约 8 kHz，CL6/CWL5 周期短约 0.050 ps。按引脚、封装、额定和参考输入上下界筛选后，X1 采用 23.999400 MHz ±20 ppm。仍按标称 800 MT/s 配置，计算时钟 399982000.2 至 399997999.8 Hz，最小周期裕量约 0.0125 ps。这个数只覆盖频率误差，不能证明含抖动的时序。保留原订货代码和失败样本。独立校验从实际 BOM 的 X1 反查，核对频点、两端、MPU 及存储器限制。
* 复用总线、表面修复、独立 CAM 和原有探点检查。按几何邻近关系分区搜索大网，尝试移转支线接点、消除冗余三角回路、把已接触的孔环接到支线上。全板复核连通、短路和规则，保留受保护信号，仍受总板和逐网预算约束。11 使用 698063/1500000 次展开，90 条长度检查通过。137 个候选接受 23 次，净缩短 6520 µm。独立反演验证修改前后的铜线摘要。回读可疑狭缝 18 → 0、封闭空腔 8 → 0。局部几何反演没有替代 M12 工程修改和回滚。
* [未通过的尝试](../output/development/public-l3/attempts)只留原报告、冷算记录和错误证据，不据此评分。a1 只改时钟，铜缺陷仍在。a2 已无上述狭缝和空腔，但两个沿保留支线移动的端点误报为转角，独立反演拒绝。修正生产端动作分类后，a3 首次复核又因把仅在首轮执行的反例写入设计事实导致 M13 FAIL。现将这些诊断与其他拒绝证据一起存入 `origin.rejected`，未动比较条件和原工程字节。第二次复核通过 M13。
* 通用 Rust 表面处理和分册读取 +298/−15 行，DDR 选择与接入含测试 +180/−21 行。独立复核、反例和子集重放沿用 `peer_061`、`ddr_*`、`surface_review` 等，无按题号选择的求解分支。Rust 832 项通过，单独在隔离目录运行的旧门禁消融也通过，去除计时字段后两组结果相同。

### 拆分器件数据后的复验

最初将可编程振荡器直接加入共享 DDR 库，导致旧十题第 12 题电气回放拒绝。该板只借用 4 个无源器件，但独立报告核对整本库的摘要。唯一的差异是 `books.ddr` 从 `ed91af30…e3538b5d` 变为 `d22c16b1…136c633`。恢复原始共享文件，将可编程型号及 TI 参考时钟范围移到单独校验的 [oscillators.json](../library/ddr/oscillators.json)。v0.72 十题重新回放得到原成绩。

[拆分后的第二次复验](../output/development/public-l3/a4/summary.json)使用 `946d4256bd50d072e2b4297d4dbd748851e2d14b16b7a7c51c888ba7d5a3b203`。两板初次和重复工程与 a3 的收据及清单逐字节相同。电气、制造报告也相同。两轮冷算合计各 28.350、18.189 秒。默认 MCP 的输入、输出字节和 Token 与 a3 相同，实测耗时各 14.246、9.088 秒。下方重放命令中的目录及程序摘要换为 a4 即可核对第二次复验。

### 可复验的成本

开发程序 SHA-256 为 `db6a9a74af76e18fd2cd0c793c580274438816b9b2b751c8321fcc128981fb7a`。下表是相同公开请求，分别记录每题一次默认 `hardware_project` MCP，前值取 v0.72 归档。冷算、读取和故障注入另计。计时仅为本机观测，构建配置和并发负载可能不同。这里使用脚本重放，未计为大模型自主设计。

|题|请求字节 / Token|回复字节|回复 Token|秒|
|---|---|---|---|---|
|11|1031 / 331|2757 → 2713|935 → 908|12.435 → 14.246|
|15|1035 / 343|2071 → 2069|723 → 723|10.500 → 9.189|

11、15 两轮详细 CLI 冷算分别耗时 28.391、18.791 秒，合计输入 / 输出分别为 604 / 8834、628 / 7980 Token。每题另有 2 次成功的 MCP 文件读取及 1 次路径拒绝。各自的独立反例分为工程 23、22 项，重开 5、5 项，制造 26、37 项。汇总和逐帧证据保存在子集目录。

### 回放

在仓库根目录使用现有验收环境。子集重放重算独立证据、制造反例、冷算一致性和 MCP 记录，需保留归档字节及路径后缀。完整复跑可向全新目录依次调用 `peer_061.generate_peer(path, n, exe, generation=72)` 和 `peer_061.measure_project(path, exe)`，随后用对应二进制摘要及 `write=True` 建立新的子集报告。不得覆盖原档。

```powershell
$env:PYTHONPATH = "build/gerberparser;build/em19/independent;experiments"
python -B -c "from pathlib import Path; import peer_061 as p; r=p.review_subset(Path('output/development/public-l3/a3'), [11,15], 'db6a9a74af76e18fd2cd0c793c580274438816b9b2b751c8321fcc128981fb7a', generation=72); print(r['projects'])"
```

## USB 定向 L3 通过

[第二轮工程与成本](../output/development/public-l3/u20/summary.json)和[首轮工程](../output/development/public-l3/u19/summary.json)在同一原题分别做两次冷算。四份包各 24 个文件逐字节相同，修订 `87ba489b74f9ada4c45aa00ea7ae96f32e56cf6bfee63404f1d25cc4fbe50bea`。M01、M09、M10、M11、M13、M14、结构性 M02、独立连通与 CAM 回读通过。L1 至 L3 定向通过，L4 失败。四板阻断项按上次口径从 9 降至 7，9、11、15 分别剩 3、1、3 项。旧 v0.72 十题重放仍为 6/10。

* [可编辑设计和网络](../output/development/public-l3/u20/5/cold/initial/package/design.json)、[原理图](../output/development/public-l3/u20/5/cold/initial/package/schematic.json)、[装配图](../output/development/public-l3/u20/5/cold/initial/package/assembly.svg)、[板上 BOM](../output/development/public-l3/u20/5/cold/initial/package/cam/BOM.csv)、[必需线束](../output/development/public-l3/u20/5/cold/initial/package/BOM-accessories.csv)、[制造清单](../output/development/public-l3/u20/5/cold/initial/package/cam/manifest.json)。板为 44 × 30 mm 四层，13 → 11 个贴装器件，10 → 8 条网络，3 个测试接入点，14 个 CAM 文件。线束 W1 必须随板采购和装配，不占贴装位。
* 采用面板式 USB-C，假设允许面板开孔和线束。[Adafruit 6153](https://www.adafruit.com/product/6153)在插座端将 CC1、CC2 分别经 5.1 kΩ 接地，去掉板上两颗重复下拉。按[接线图](https://cdn-shop.adafruit.com/product-files/6153/6153+datasheet.png)的压接窗口视向与 [JST PH 图册第 2 至 4 页](https://www.jst.com/wp-content/uploads/2025/06/ePH.pdf#page=2)交叉核对。用 S6B-PH-SM4-TB(LF)(SN) 侧插座。板端 1 至 6 为 GND、D+、D−、CC2、CC1、VBUS，两个 CC 在板上悬空。A、B 两组插入触点在线束汇合，独立检查两组映射后才允许共享板内差分对。图纸和网表不能证明来料线序、连续性或实物极性。
* [APTPCB 四层第 20 项](https://aptpcb.com/en/pcb/multi-layer-laminated-structure)为 1.24 mm ±10%，包含公差后落在插座允许的 0.8 至 1.6 mm 内。按[外层 2 oz、内层 1 oz 工艺](https://aptpcb.com/en/capabilities/rigid-pcb)预筛间隙。求解时在零换层、零支线约束下先落差分对，再求电源地。用孔环半径加间距为 TVS 留出返回路径。第一次成板曾有 3 个同网狭缝，调整后为 0，外层铜相对差 94.34% → 0.31%。[独立制造复核](../output/development/public-l3/u20/5/manufacturing.json)按配合后外伸 3.6 mm 的刚性空间检查干涉和探针。线束弯曲、机箱和插拔受力仍待确认。
* [电气证据](../output/development/public-l3/u20/5/electrical.json)逐一列出 11 个板件及 W1 的额定缺证。无明确额定冲突。M02 整项仍为 UNKNOWN。板内差分线宽 230 µm、中心距 650 µm，给定 3 个模型角下全路径 83.83 至 96.32 Ω、相对偏斜 0 ps、最大延迟 44.60 ps。材料表面介质 Dk 4.45 未被 3.95 至 4.25 覆盖，整条 175 mm 线束的阻抗和时延、5.25 V 上限、90 mA 总电流、整机 ESD 均无完整结论。桥片典型条件升温 5.44 K，输入功率全部发热的压力条件为 73.39 K，高出限值 43.39 K。M05 保留 FAIL，M12 未做，制造放行仍被阻止。
* [历史尝试](../output/development/public-l3/attempts/port/index.json)保留几何失败、差分对失败、受阻和方向判读错误。u10、u11 按错误视向理解上插座，作废，禁止打样。u19 单删线束会被拒绝，同时删去目录标记时仍可得到受限的重开结果。u20 根据两个独立悬空 CC、差分功能和目录型号再次识别，原理图和制造入口都返回 `E_USB cable missing`。常规[反例档案](../output/development/public-l3/u20/5/negative.json)含 21 项工程、57 项制造挑战，另有 5 种线束篡改各走两个入口。MCP 独立核对收据、板件和附件 BOM。以上为脚本驱动的公开题验收。

### 程序与复验

u20 程序 SHA256 为 `f4e98ce52427411ccd6fa3534f7ed1eb0ff01d2a7309c76af2483d19eed5d871`，以本机 release、opt-level 2、64 个代码生成单元、增量编译、关闭 LTO 生成。相同请求和调用方式下，v0.72 → u20 的 `hardware_project` 默认 MCP 均仅调用 1 次，请求 958 字节、316 Token，回复 1496 → 2033 字节、512 → 689 Token，耗时 13.966 → 8.940 秒。新简报增加附件、证据、风险和复核动作。额外 3 次成功 `project_read` 共输入 416、输出 6883 Token，另 1 次拒绝。两次详细 CLI 冷算 8.619 和 8.557 秒，峰值 36,536,320 字节，输入与输出合计分别 574、10038 Token。单轮样本只用于复验。通用 Rust 路由、布置、数据选择、封装与重开接口 +151/−19 行，USB 适配 +486/−61 行，测试 +93/−1 行。未新增按题号、坐标或走线匹配的分支。

```powershell
$env:PYTHONPATH = "build/gerberparser;build/em19/independent;experiments"
python -B -c "from pathlib import Path; import peer_061 as p; r=p.review_subset(Path('output/development/public-l3/u20'), [5], 'f4e98ce52427411ccd6fa3534f7ed1eb0ff01d2a7309c76af2483d19eed5d871', generation=72); print(r['projects'])"
```
