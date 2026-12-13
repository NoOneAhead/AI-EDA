# Design Intent IR 与 Functional Graph · 格式 1

[最小低通输入](../examples/intent/filter40.intent) · [传感器](../examples/intent/sensor.intent) · [MCU](../examples/intent/stm32.intent) · [数据驱动反例](../examples/intent/holdout.json)

需求源文件使用 UTF-8 JSON。`version` 固定为 1。未知键会拒绝，不能把它们当作已经执行的要求。数值使用 SI，字符串带单位，如 `3.3V`、`100Ω`、`1MOhm`、`100nF`、`5kHz`、`40dB`、`25C`、`200um`。尺寸最终以微米为粒度。区间为闭区间 `[下界,上界]`，标量表示单点。

```json
{
  "version": 1,
  "function": "lowpass",
  "supply": "3.3V",
  "input": {"signal":"sine", "bias":"1.65V", "peak":"200mV", "resistance":"100Ohm"},
  "output": {"load":"1MOhm"},
  "pass":["100Hz","1dB"],
  "stop":["5kHz","40dB"],
  "objectives":["parts","margin","bom"],
  "board":{"size":["32mm","22mm"],"layers":2}
}
```

| 字段 | 含义 |
|---|---|
| `function` | `lowpass`、`divider`、`conditioner`、`amplifier`、`mcu`。拓扑和内部位号由搜索决定。|
| `supply / rail / temp` | 外部输入、工作电源和环境温度。未给 rail 时直供，温度默认 25 °C。当前直供或固定降压模型。|
| `input` | 戴维南电压偏置、正弦峰值、源电阻。峰值必须为正且整个输入包络在电源范围内。|
| `output` | 负载电阻必填。增益 `gain` 带符号。`cutoff` 为幅度峰值下降至 1/√2 处的高频交点，`bias` 为 DC 输出。调理板三项均必需。分压、放大需要增益区间。|
| `pass / stop` | 二元组为频率与正衰减量。前者限制上界，后者限制下界。低通两项必填。点频约束与整段频带掩膜的证据范围不同。|
| `hard` | `parts,bom,vias` 为计数上限。`length` 为总布线长度上限，`current,power,drop,rise` 限定模型供电电流、静态输入功率、指定负载压降、板面温升。`input_r` 为输入阻抗下限，`output_r` 为带载输出阻抗上限。缺指标拒绝完整验收。|
| `objectives` | 顺序表示优先级，支持 `parts,bom,proxy,power,margin,accuracy,area,layers,length,vias,rise,drop,preference`。裕量取大，误差、代价等取小。|
| `variables / series / parts` | 信号阻容可用 `resistance,capacitance` 区间、阻值系列和[器件过滤条件](selection-080.md)限制。|
| `tolerance` | 默认 `report` 报告角点越界，`corners` 要求独立阻容符号组合满足已覆盖的掩膜。|
| `board` | `size` 为宽和高，默认 44 × 32 mm。`layers` 取 2 或 4。`grid,width,gap,edge,via,drill` 默认分别为 0.125、0.2、0.2、0.4、0.6、0.3 mm。`locations` 按语义接口名给定两数中心或四数自动区域。|
| `assumptions / unknown` | 已声明工程条件和未决项的字符串列表。影响决策的未决项存在时返回 unknown。说明文字不直接参与计算，需要把具体数值放入相应字段。|
| `mcu / interfaces` | 见[引脚分配与外围](mux-080.md)。|

## 功能图

`op=decompose` 返回 `nodes,edges,hard,objectives,assumptions`。每个节点有功能 ID、需求字段、契约、代价和检查方法。边形如 `["rail","reference","energy"]`，区分能量、信号和控制。调理板的参考来自供电域，与传感器共享偏置。前级输出通过实际网络加载后才评价下一级。运放通道可合并到同一封装。MCU 节点依赖工作电源，外围节点消耗复用资源。稳压器、旁路和接口采用器件约束补全。

当前功能图代表有限类功能契约。分辨率、噪声、纹波、真实成本、完整响应速度、未建模效率以及导入任意既有模块的要求会得到缺模型或不支持结果。不可用参数和互斥条件请参阅[边界](limits-080.md)。
