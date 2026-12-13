# 多层 DSL、CLI 和 MCP

原有模块、器件库、封装、约束和事务见 [0.4.0 协议](protocol-040.md)。以下扩展与旧例可以混用。完整设计见 [四层最小系统](../examples/stm32-4.board)、[六层接口板](../examples/f405.board)、[分区测试](../examples/coupon8.board)。

## 层叠与规则

```text
board demo = rect(64mm,56mm) | layers(4)
rules grid=0.125mm width=0.2mm gap=0.2mm edge=0.4mm via=0.6mm drill=0.3mm angles=45 strategy=balanced nodes=30000000 time_ms=5000
layer L1 signal copper=0.035mm dir=x ref=L2
layer L2 ground net=GND
layer L3 power net=V33
layer L4 signal dir=y ref=L3 width=0.22mm gap=0.22mm cost=400
dielectric L1 thickness=0.18mm er=4.2
dielectric L2 thickness=1.10mm er=4.2
dielectric L3 thickness=0.18mm er=4.2
via through
```

片段省略器件和连线。先声明 board。层位从顶到底为 L1…LN，偶数且至少两层。外层必须允许信号。无 layer 声明时全为信号层。每层最多一条 layer，每个间隙最多一条 dielectric，编号指其上侧铜层。默认铜厚 35 µm、介质相对介电常数 4.2，介质按整微米分配至总厚 1.6 mm，每个间隙至少 100 µm。显式覆盖后按实际尺寸重算总厚。默认值只用于软件试算。尺寸写 mm，最多三位小数。

- `signal` 允许走线，`ground` 与 `power` 必填 net，默认整层铺铜。ref 指向另一专用层。dir 为 x、y 或 any。宽度与间距只提高网络规则下限。cost 为额外切换代价，正整数，单位等于直行一步的千分之一。铜厚 1～1000 µm，介质厚 1～10000 µm，er 取 1～30。
- `via through` 可省略。孔径和外径取 rules 的 drill 与 via。未知孔型返回 E_VIA_UNSUPPORTED。via_cost 控制搜索，默认优化双层 32000，其他 20000。`explore` 的 VIA_COST_UM 独立用于候选排名。
- nodes 指整个求解的节点上限，范围 1～500000000。time_ms 是布线阶段墙钟预算，1～3600000，默认无时间限制。每 512 个搜索节点及覆铜后检查，不能视为强实时截止。解析、布局与文件输出另计。耗尽返回 E_BUDGET 或 E_TIMEOUT。heuristic 接受 100～500 的整数百分数。

| strategy | 默认节点预算 | 协商或尝试轮次上限 | 默认启发百分比 | 用途 |
|---|---:|---:|---:|---|
| classic | 200 万 | 3 | 100 | 旧输入默认，换序重试 |
| quick | 400 万 | 16 | 235 | 快速探索，跳过逐网试优 |
| balanced | 3000 万 | 72 | 双层 200，其他 180 | 综合时间与质量 |
| deep | 9000 万 | 160 | 140 | 扩大搜索，仍有可能失败 |

局部求解另有至多三次分级扩围，共用同一节点预算。快速、均衡和深度模式都执行硬检查。不同模式的解没有优劣保证。

## 平面与路径

```text
zone PWR L3 connect=thermal neck=0.2mm priority=2
zone AUX L3 connect=direct neck=0.2mm priority=3 polygon=2mm,2mm;18mm,2mm;16mm,9mm;2mm,10mm
keepout pour L3 4mm,4mm,6mm,6mm
stitch GND 6mm
path DM,DP layers=L1 priority=100 max_vias=0 ref=L2
hard diff DM,DP max=0.5mm spacing=2.75mm
path CLK layers=L1,L4 priority=50 max_vias=2 ref=L2 return=1.2mm
```

- 以上为独立语法片段。所有网必须存在。每个 zone 是一个简单外环，3～128 点，不重复首点。省略 polygon 表示全板。可用于任意铜层。若显式指定专用层主网的区域，其并集取代默认整面。分区可由高优先级局部电源区配合低优先级整面表达。数值大者先裁剪，同级保持声明顺序。保留整格，neck 为偶数 100～2000 µm，默认 200 µm。direct 直接接入，thermal 对焊盘尝试十字连接。禁覆铜矩形另留规则间距。旧式 `pour NET = bottom` 仍可用，不能与同层 zone 混搭。
- stitch 是尝试间距，最低 1 mm，向上取整到布线格点。优先尝试 return 需求，必须有两个实际接触层。单一地层且无第二接触时不能凭空生成有效地孔。
- 每网最多一份 path，允许层列表只写信号层，优先级高者先走。layer 的 ref 生成诊断，path 的 ref 强制中心线参考连续。return 要求每个换层孔附近存在该参考地网的过孔。参考层投影不含本信号通孔启动处的避空区域。差分 spacing 为双向同层中心线最大邻距，最小边距由线宽和净距决定。差分检查包含双向覆盖、长度差及相同接触层的过孔配对。硬错误拒绝，软规则计罚。
- `max_vias=0` 禁止过孔。指定层列表不能免除顶面贴片引脚的物理接入。时钟可组合 hard top、hard length、path priority 和 class 规则。

## CLI

```powershell
$exe = '.\dist\aieda.exe'
& $exe stack examples/stm32-4.board
& $exe quality examples/f405.board
& $exe space examples/coupon8.board '{"op":"net","net":"V"}'
& $exe space examples/coupon6.board '{"op":"via","net":"H","at_um":[4000,6000]}'
& $exe space examples/stm32-4.board '{"op":"hotspots","limit":3,"objective":"changed_nets","trials":6}'
& $exe repair examples/stm32-4.board
& $exe explore examples/stm32.board 8
& $exe export examples/f405.board --out build/run-f405 --views
& $exe verify build/run-f405
```

以上 JSON 参数使用 PowerShell 7.3 以后的标准原生命令参数处理。stack 做解析和布局，quality 和 space 先求解，重复查询宜改用 MCP。repair 在首次求解失败时固定其他位置，尝试平移、旋转和同类器件换位，返回经检查的修改或失败原因。已有合法解时返回 already_routed。命令行评估不会修改输入文件。

## 常驻会话

保留 6 个 MCP 工具，以下表格和代码均指 tools/call 的 arguments。先 eval 一次 code，从结果中读取 rev。inspect 支持 topic=stack、quality、space。space 使用 query 对象，坐标都是整数 µm，层号为整数。输出包含 rev、us、status，失败含 code、error、hint 和可定位时的 location。规定预算内失败时查询 cost；near_frontier 从最靠近目标的已访问格点附近统计至多八个物体，属于启发提示。conflicts 列出未消除冲突网。

| query.op | 其他字段 | 输出和边界 |
|---|---|---|
| net | net | 平面与走线层、镀孔跨度、孔数、长度和参考连续性 |
| via | net, at_um | 固定铜形上的净空、板边、孔禁区和配额检查。最终仍需接通、重铺和全板检查 |
| region | net, box_um=[x0,y0,x1,y1], layer, pitch_um | 可布线中心采样比例、相交网、最长水平通道。最多 50000 个采样点，未保证端到端布通 |
| distance | net, other | 有公共铜层时的最小边缘净距向下取整，无公共层返回 null |
| near | part, radius_um | 占位框周边器件和铜网，默认 3000 µm |
| impact | edits | 预演批量语义修改，返回差异、实际工作量和约束 |
| compare | code | 当前摘要和备选完整设计的独立求解摘要、成本或失败 |
| hotspots, optimize | limit, trials, freeze, objective | 最拥挤的 5 mm 网格、相关器件、移动方案与 Pareto 集。默认给前三，最多五项摘要，试算默认六次，最多 64 次 |
| repair | code, trials, source | 无需已有设计。首解失败后最多 32 次重定位重求，source=true 取可重放代码 |

```json
{"topic":"space","query":{"op":"optimize","objective":"vias","limit":3,"freeze":["J1","J2"],"trials":12}}
```

inspect 试算只读。调整仅考虑 auto 器件，避开 HDR、带孔连接器和 freeze 列表。若引起提案外器件移动则淘汰。可按 vias、length_um、penalty_um、max_tile_nets、critical_um、diff_um、interruptions、changed_nets、nodes、us 中一个指标排序，再用软罚和带过孔代价的总长度打破并列。无合法候选时返回 failures。实际运行时间含噪声，按 us 排序会随系统负载变化。Pareto 集在本次成功试算内计算，涵盖所有最小化维度。explore 的 Pareto 集用变体编号返回，只用确定性指标。硬约束不参与折价。

```json
{"base":1,"optimize":{"objective":"vias","limit":3,"trials":12,"freeze":["J1"]},"delta":true}
```

以上作为 eval 参数时，仅在出现更优合法候选后才应用。支持 preview 或 branch。无改善则 unchanged、版本不变。原位置的变更网数、增量节点和时间成本均为零，选这些目标时可只读比较。需要在优化后继续迭代时始终读取响应最外层 rev。optimization.commit 表示内层试算本身没有写入。失败不会更新 revision。回滚、分支和并发基线沿用[原协议](protocol-040.md)。
