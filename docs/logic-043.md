# FPGA 外围硬件生成与证据

[输入示例](../examples/acceptance/fpga-brief.json) · [结构化输入](../examples/acceptance/fpga.json) · [器件来源](fpga-parts-043.md) · [发布复算](validation-043.md)

## 调用

CLI 的 `hdi` 与原 MCP 共享 JSON。用中文 `hardware_brief` 的 compile 查看解释结果，design 生成板，review 执行接点和制造审查，只有 review 可以传入输出目录。结构化 `fpga_carrier` 用 schematic 或 design。详细设计可交给 `fabrication_review`，需要新增探点时显式传入 repair。成功只代表请求的计算阶段成功。qualified 和 measured 保留 false。

- 受控中文要求声明 FPGA 载板或外围板、含公差供电、外部时钟、JTAG 速率、普通或重负载去耦及 GPIO 组。尺寸单位 mm，四层，长宽各 30 至 150 mm。重复、未知和矛盾条件报错。
- 结构化输入使用 µm、V、Hz 和比例公差。ports 为 1 至 16 个 name、bits、可选 bank 字符串组成的列表。名称限 20 个 ASCII 字母、数字或下划线，忽略大小写去重。每组 1 至 32 位，另受可用管脚及连接器容量限制。显式 clock_pin 须为合格时钟脚。budget 控制端口搜索，attempts 控制物理尝试次数，默认 3，范围 1 至 8。
- 一组只使用同一 Bank。按封装顺序从合格 GPIO 形成窗口，排除固定引脚、重复用脚和其他保留功能。按组跨度及剩余选择剪枝，最多保留八个组合。搜索预算耗尽不能证明不可行。
- 每个布局从实际分配的信号中心、接口引脚顺序及封装旋转推导板边和方向，利用背面放置去耦。供电、地分别指定内层，外层 150 µm 线宽与间距。后续候选可从实际焊盘起步接平面，复用已有通孔和同网铜，再尝试保留不同已布部分与重接真实端点。每个布局累计最多 550000 次搜索展开，失败也计入。
- 复检器分别对照原理连接、实铜、夹具接点增量和 CAM。以原例为例，供电 3.3 V ±2% 时另余上下各 99 mV，5 MHz TCK 在 50% 占空比时半周期余 80 ns。未验证外部时钟质量、真实负载下的网络压降、时序、供电斜率、实际电容、热、EMC、倒灌及生产工艺。无可编程逻辑或固件产物。

## 同一入口中的存储板

[DDR3L 请求](../examples/acceptance/ddr-recover.json)中的 portfolio 给出布局策略、端接方向、尝试次数、扇出方式和差分截面假设。整板电路保持原输入。每次独立搜索最多 150 万步，每网最多 3 万步。branch 给出推荐候选的摘要和总成本，详细输出中的 design.optimization 提供逐案结果。禁止扩大 CK 阻抗范围，完整干线检查必须开启。候选不会自动替换原方案，局部配长通过也不会移除原来的工程阻断。见[布局](ddr-cluster-043.md)、[扇出](ddr-access-043.md)和[末端重连](ddr-recover-043.md)。
