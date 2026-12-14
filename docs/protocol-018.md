# AI 物理设计操作 · 0.18

在解压根目录运行 PowerShell 7。源代码构建可将 `dist` 换为 `target/release`。命令行只做读取与隔离预览。长 JSON 可通过 `pcb FILE -` 读取标准输入。

```powershell
$exe = './dist/aieda.exe'
$a = 'output/v0.17.0/4ch/system.board'
$c = 'output/v0.17.0/cluster/system.board'
& $exe pcb $a '{}'
& $exe pcb $a '{"op":"region","net":"ADC0","layer":1,"box_um":[50000,20000,55000,25000],"pitch_um":250}'
& $exe pcb $a '{"op":"impact","edits":[{"id":"R5","at_um":[85000,61000]}]}'
& $exe pcb $a '{"op":"optimize","seed":"X0_U","steps":4,"lock":["U1"],"objectives":["vias","interruptions","length_um"]}'
& $exe pcb $a '{"op":"compare","candidates":[{"reroute":["ADC0"]},{"edits":[{"id":"J1","at_um":[75750,13750]}]}],"preserve":["TX"]}'
& $exe pcb $c '{"op":"return_path","net":"N1_SWDIO","detail":true}'
& $exe field '{"op":"impedance","width_um":200,"height_um":100,"er":4.1,"cover_um":18,"cover_er":3.5,"copper_um":35,"target_ohm":50,"widths_um":[160,180,200],"corners":[{"cover_um":12}]}'
& $exe physics examples/f405.board '{"op":"signal","net":"DM","driver_ohm":30,"load_ohm":100000,"load_f":5e-12,"rise_s":1e-9,"swing_v":3.3,"ui_s":2e-9,"plating_um":20,"detail":true}'
```

## 布局策略

可在一条已有的 rules 行中加入 `placement=escape`。它只影响 auto 试放，适合有多端干线或禁布区的场景。去掉该项恢复原始策略。比较时保持器件、网络、板框、约束及节点预算不变，用 profile 核实布通和搜索节点，再用 pcb 获取实际线长、过孔与中断数。四通道和八通道证据中的 placement 字段保留了两种策略的原始响应。

## 读取和比较

`summary` 返回线长、过孔、拥塞最重的方格、三个绕行较长的网、ADC 路径极值与极差、旁路焊盘间距及器件占用外框最小间隙。用 `analog` 字符串数组明确列出模拟网络，省略时匹配名称中以 ADC 开头的下划线分段。模拟线长度为该网全部铜线之和，分支需要单独分析。绕行量以线长减引脚包围框半周长，平面供电与多端网需结合层和过孔解释。

`region`、`via`、`distance`、`net` 复用原空间检查，需给出目标网络。`impact` 计算真实位移结果。`power`、`coupled`、`pdn`、`thermal`、`return_path`、`impedance`、`signal`、`pair`、`coupling` 复用物理请求。六层板直流边界取自 [原始工况](../output/v0.17.0/cluster/system.json) 中的 `pi.conditions`，在副本中指定 `adaptive:true`、`pitch_um` 和 `detail:true`。返回 `mesh.raster_um` 和最差负载 `worst_pin`。

`compare` 接收 1 至 24 个候选，每个候选是一组位姿修改或一组指定重布网。`optimize` 使用 `parts` 指定器件组，或给定 `seed` 和 1 至 32 个器件的 `cluster` 上限。自动生成相对网格步长为 1 和 `steps` 的试放。`rotate:true` 增加三种绕第一颗器件的整体旋转。禁止试改输入网络、价值参数、机械域和制造约束。固定列表 `lock` 与保线列表 `preserve` 逐个候选复核。制造工艺通过 `manufacture` 设置，默认 economy，阻断方案禁止择优。

`physics` 为至多 12 个完整的物理分析请求，基线与所有合法候选共用。量化指标按零起始序号加字段名引用，例如 `0.max_drop_v`。物理检查失败或结果未知时不得视作通过。没有提供工况时不会推断负载和工作温度。详见 [完整优化请求与试次](../output/v0.18.0/4ch.json) 中的 plan、optimization、alternative_inputs 和 reroute。

`objectives` 按指定顺序逐项最小化，首个有差异的指标决定优劣。数值越大越好的量请通过物理条件设置下限。返回 `front` 非支配候选编号，0 为原方案，平局保留原方案。通过 `detail:true` 获取所有逐项变化、物理计算摘要、铜层哈希、搜索工作量和拒绝原因。未指定的维度可能出现退化。

## MCP 会话

复用现有工具。首次用 eval 提交 `code` 后取得 rev。以下是 tools/call 的 params 例子，假定当前修订为 1。先预览，再显式提交，最后可撤销。

```json
{"name":"inspect","arguments":{"topic":"pcb","query":{"op":"optimize","seed":"X0_U","objectives":["vias","length_um"]}}}
{"name":"inspect","arguments":{"topic":"pcb","query":{"op":"optimize","seed":"X0_U","objectives":["vias","length_um"],"base":1,"commit":true}}}
{"name":"tx","arguments":{"action":"undo","base":2}}
```

只在有合格改善且 base 与会话一致时替换当前快照。提交重算候选，返回 preview 为 false 和新 rev。多步试验先 tx checkpoint。普通位姿修改也可直接用 eval 加 edits、base、preview 或 branch。family 的 build 另支持 `equivalence:"legal"`，仅允许带 base 的位姿差量预览，独立于 PCB 会话修订号。需要历史规范解时保持默认，显式 local 仍会比较规范几何。

## 硬件交接

采集器工程输出 `interfaces.json`，采用 hardware-interface/1。各域保存 MCU 料号及器件摘要、引脚名、实际封装焊盘、网络、ADC 逻辑编号、物理通道、采样顺序、时钟、DMA 占用、电平和吞吐预算。沿用 `firmware.json` 作为历史数据投影。互斥引脚、停装输入、SWD、UART 及 DMA 一致性检查针对当前 F103 采集器。外部 Agent 仍需核实器件、复用选项与实际工况。

## 从物理接口条件到差分规则

[换层试样](../examples/pcb18/pair.board)为可执行的最小输入。硬规则 `hard diff P,N max=0.25mm spacing=2mm` 限制总长差及双向邻近覆盖和配对孔距离。`path P,N escape=sync max_vias=2` 要求同步逃逸，每线最多两孔。这些尺寸仅适用于该试样。线宽与最小间隙由 rules 或 class 提供。spacing 是邻近上限，不是整段恒定边缘间隙。均匀平行走线的截面 gap_um 由中心距减去两条线的半宽之和得到，需与实际层叠一起传入。分支与焊盘附近不能这样外推。

|接口|配对边界|另外需要的工程条件|
|---|---|---|
|USB|控制器到串联器件、保护器件或连接器的成对两端段|线缆与保护电容、实际驱动和边沿、参考层及切换过孔|
|CAN|收发器到总线接入点的两端段|端接角色、支路长度、共模和外部线束|
|RS485|收发器到 A、B 总线节点的两端段|端接、偏置、支路和保护器件|
|以太网|PHY 到磁性器件的每个独立差分对|磁性器件模型、隔离、对间时延与串扰|

同一拓扑上多于两个端子的总线不能直接套用同步双线求解。明确区分电气节点和实际串联器件，不能为通过此限制虚构分段。不同差分对还可用 hard match 限制线长差，但跨介质和换层时应直接比较传播延迟。所有目标都需要根据用户选定的收发器、板厂工艺及接口要求输入。

## 复算替代布局

解压后在 PowerShell 7 中运行。只在内存中变更输入，保留原板文件。先运行基线，再对同一试次启用预留出线空间。旧试次预计返回 E_CONGESTION，第二次调用预期能够布通。

```powershell
$source = Get-Content -Raw -Encoding UTF8 output/v0.17.0/8ch/system.board
$trial = $source.Replace('variant = 1', 'variant = 0')
$trial | ./dist/aieda.exe eval -
$trial.Replace('rules ', 'rules placement=escape ') | ./dist/aieda.exe eval -
```

[八通道记录](../output/v0.18.0/8ch.json)的 placement 数组给出各次硬约束、实际回流和制造复核结果。[F405 记录](../output/v0.18.0/f405.json)的 suite 为完整批量物理输入，response 的 cases 顺序与之匹配。
