# 自由板框与接线布局样板

从[完整声明](short-input.json)在现有 `hardware_project` 上选板。以下四层控制板按 5 V 输入，含 MCU、两路模拟采集、CAN 和 RS485。**没有 48 V、10 A 功率级。** 所有图像是工程几何与 CAM 的装配预览，未验证实物、外壳与配套线束。正式验收分数不变。

|[104 × 52 mm · 短输入](control-front/)|[96 × 48 mm · 紧凑版](control-split/)|
|---|---|
|![104 mm 双表](front.jpg)|![96 mm 三表](split.jpg)|
|自由搜索入选的定尺寸复建，90 个过孔|另行定尺寸试验，面积少 14.79%，101 个过孔|
|[装配图](control-front/assembly.svg) · [四页电路的首页](control-front/page-001.svg) · [可编辑原理图](control-front/schematic.json) · [PCB 与网表](control-front/design.json)|[装配图](control-split/assembly.svg) · [四页电路的首页](control-split/page-001.svg) · [可编辑原理图](control-split/schematic.json) · [PCB 与网表](control-split/design.json)|
|[板端 BOM](control-front/cam/BOM.csv) · [线束](control-front/BOM-harness.csv) · [制造文件](control-front/cam/) · [收据](control-front/receipt.json)|[板端 BOM](control-split/cam/BOM.csv) · [线束](control-split/BOM-harness.csv) · [制造文件](control-split/cam/) · [收据](control-split/receipt.json)|

两块板都保留 3 个侧面压线端子、4 个带护墙插座和一个调试排针。J2 试排为单排 4 针、节距 2.54 mm。1 脚采样目标板的 VCC，后三脚依次为 GND、SWDIO、SWCLK。ADC 基准 VREF 与对外电源 VEXT 各为独立网络。请先核实下载器供电方向和线序，NRST 另有测试点。

## 对照实验

|要检查的变化|同一组的资料|
|---|---|
|原始器件重新靠边、对齐|[原排针](original.jpg) · [保持 90 × 54 mm 重排](realigned.jpg)|
|调整同一板框的模拟区|[常规分区](control-1x4/) · [两路输入均为 3.175 mm](control-front/)|
|只调 SWD 接线表分组|[两张表，斜视 7 行无遮挡](control-gap/) · [三张表，8 行无遮挡](control-split/)|
|局部移动 RS485 终端电阻|[移动前](control-front/) · [移动后](control-front-eco/) · [顶层铜差异](terminal-L1.svg)|
|线束与温升余量|[88 × 56 mm 接线表](control-guide/) · [90 × 54 mm 温升超限反例](control-return/)|
|两层双路 RS485|[紧凑、重复通道对齐](serial-matched/) · [侧边接线、全表可见](serial-service/)|
|两层 MCU 与 RS485|[35 × 51 mm](controller-swd/) · [39 × 43 mm](controller-spaced/)|

## 如何复核

[工程说明和运行命令](../../../docs/layout-quality.md)列出尺寸约束、接线、来源、批量复验、修改和反例。每个工程的 `receipt.json` 内有完整 `execution`、修订号和各文件摘要。请选择同一目录内的图纸、物料和制造资料。单独的 `request.json` 只有内层需求。

* [自由选板与定尺寸比较](selection.json)、[同程序复跑](recheck.json)、[最终程序的独立回读和成本](replay.json)。
* [制造和装配负例](mutations.json)、[未解决及被拒绝的设计](counterexamples.json)、[早期失败和筛选记录](history.json)、[早期程序对照](study.json)。
* [参考板文件和修订](references.json)、[从开源工程提取的量测](measurements.json)。商业样本只作外观参考，见工程说明。

电路、几何、制造、装配和夹具的回读有各自边界。热复算共享内核电损耗和边界条件。控制板还有应用条件未关闭，两层板热条件未知。所有样板仅供开发复核。
