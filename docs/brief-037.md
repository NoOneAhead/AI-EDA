# 从中文需求编译可重放的板源

`hardware_brief` 在已有 `hdi` 接口下解析受控中文。提交 `text`、矩形 `size_mm` 和 `layers` 即可。引擎不读取题号，不接收初始器件坐标、走线或外部模型指令。词法、量纲和拓扑能力都有边界。没有解析到的硬要求应返回错误。

```powershell
dist/aieda.exe hdi examples/acceptance/hardware.json --out build/precision-review
```

```json
{
  "op": "hardware_brief",
  "text": "参考纹波峰峰值≤0.5mV，四路0至2.5V，源阻抗≤200Ω，每路≥100S/s。16位以上。输出SPI 3.3V，全温输入折算总误差≤2.5mV。5V±5%输入。",
  "size_mm": [78,52],
  "layers": 4,
  "stage": "compile"
}
```

MCP 沿用 `inspect`，传入 `{"topic":"hdi","query":请求对象}`。MCP 只做内存复核。CLI 显式指定新输出目录时才写出审查文件。两者在同一请求下应给出相同的目标、检查状态和铜版本或文件清单摘要，输出动作不同。

## 三个阶段

1. `compile` 输出可修改的 `spec`、语义解释、假设与来源摘要。按功能和约束选择已有综合器。该阶段不保证选型、布局或物理可行。
2. `design` 为默认阶段。调用对应内核并返回短结果。指定 `detail:true` 查询原理图、网表、器件、布局、走线、试算以及未覆盖条件。重放 `spec` 时可将其中一个约束改为另一工程目标，数值和求解限制以各综合器为准。
3. `review` 复算交付候选。HDI 板执行 `fabrication_review`，检查接线、补充可达测点，复验几何、原生电气和声明的功耗条件。USB 复验 link。当前过热或开路不导出。详细结果中的 `design` 为上游设计，`review.candidate` 是补点后的制造审查候选。普通 MCU 走既有 .board 导出和 ERC、DRC 流程，标明缺少 HDI 夹具审查。此时 `design.design.text` 为板源。

`ok` 表示请求所选阶段的局部结果，`acceptance`、`qualified`、`production` 和 `measured` 分别表明整体资格与证据边界。软件能导出几何资料的工程仍可能缺少电气条件。脚本将硬条件失败计 FAIL，几何成功但缺证据计 UNKNOWN，超出语法和架构范围计 UNSUPPORTED。

## 解析范围

|功能|必须明确的主要条件|重放接口|
|---|---|---|
|模拟双路|单端范围、源阻、供电、位数、每通道速率、通阻带目标、直流误差、SPI 电平|analog_capture|
|多路精密 ADC|量程、源阻上限、每路最低速率、位数下限、SPI、全温误差和基准纹波|analog_capture|
|控制器|MCU 位数、存储、晶体、接口、供电和 I²C 边沿|mcu_brief|
|USB 转串口|USB-C 全速、正反插、保护、逻辑电平、电流、电压、差分目标和偏斜|usb_uart|
|双总线|独立经典 CAN 和半双工 RS-485、各自速率、默认状态、端接方案|can485_design|
|球栅控制器|球数、间距、存储、同步接口、独立去耦和压降|bga_controller|

支持中文分隔符、部分英文标点、≤、≥、± 及其指定写法。SI 词头区分大小写。单位可在区间两端各写一次，或只在末尾给出。重复相同约束可合并，不一致会报告 E_CONFLICT。普通 MCU 复用原有语法，其余方案按分句给出来源序号。E_UNIT 需要明确单位，E_MISSING 需要补齐条件，E_UNSUPPORTED 需要拆解或扩展综合器。只有语义适用时可给出 `core_ma`、`baud`、`can_ma`、`rs485_ma` 和 `portfolio`。

[筛查假设](../library/brief/screen.json)编译进程序。更改该表需重新构建。MCU 10 mA、USB 串口 115200、双总线 60/50 mA 等是开发期工况，均不构成用户确认或真实上界。各引擎另有自己的叠层、工作温度、驱动和器件条件。输入只包含需求正文、尺寸及层数，冻结合同中的公共条款仍须外部验收。当前不支持开放域语言理解和任意组合。
