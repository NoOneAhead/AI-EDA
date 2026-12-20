# 多个输出接上负载后，电路还能否满足约束

> 历史复验使用提交 `bf748ba77964d67090376d1cf825b2243d2e778c` 的脚本和依赖。在该提交的独立工作树内运行下文命令。现行双层工艺对开窗和元件成品孔有补充要求。见[工艺勘误及重新生成记录](dc-ports.md)。

同一份程序只改声明，交付了 17 份工程，完成 13 次修改与回滚。21 个反例在直接交付和分支预览均未通过。这里的端点是连接器上实际引出的不同信号网。两个负载同时接入时，B 的负载会改变 A 的电压、器件耗散和电源电流。逐次只接一只负载容易漏掉这个影响。

[两层跨接滤波器](../examples/composition/shared-filter.json) · [四层稳压缓冲器](../examples/composition/buffer-fanout.json) · [冻结的输入、程序和库摘要](../output/composition-modules/loads/freeze.json) · [回读汇总](../output/composition-modules/loads/audit.json)

## 如何声明

保留 `hardware_project.brief.instances` 的器件、模块、端口和板框。下面是跨接滤波器的 `brief.electrical` 片段，完整输入还指定了其他频点。

```json
{
  "input": "IN",
  "bias_v": 1,
  "source_ohm": 50,
  "tolerance": "interval",
  "outputs": {
    "A": {"load_ohm": 100000, "dc_v": [0.91, 0.945], "ac": [{"hz": 1000, "gain_db": [-1, -0.7]}]},
    "B": {"load_ohm": 22000, "dc_v": [0.75, 0.79], "ac": [{"hz": 10000, "gain_db": [-15, -13]}]}
  }
}
```

每个负载从对应信号接至 GND，只影响测试条件。板上实装的负载仍在 `instances` 中声明。每个输出必须给正电阻和直流窗口，交流频点可省略，按各自严格递增的正频率排列，所有输出合计最多 16 种频率。禁止把输入、地、供电网、内部节点或没有连到连接器的名称当测量端。可同时给受支持稳压输出指定 `rail_load_ma`。带信号的声明不支持 `rail_screen`。

仍可使用单输出的 `output`、`load_ohm`、`dc_v`、`ac`。两种写法不能混合。用已有 `review_move` 的 `changes` 执行 `constrain`。提供 `electrical.outputs` 会一次替换整张端口表，未列的负载将断开。切回单端时提供 `electrical.output` 和完整的单端负载条件。源、供电和容差条件保留，除非本次显式修改。确认前按简报中的 `more` 核对完整电气差异。

## 一次挂载，多个观察点

|试验|实测结果|
|---|---|
|[单端 A](../output/composition-modules/loads/single/package/design.json) 和[单项映射](../output/composition-modules/loads/first_only/package/design.json)|A 为 0.980369 V。电路模型摘要、直流、频响、端点与连续包络相同。切回原写法后，直接交付收据逐字节恢复。|
|[同时接入 B](../output/composition-modules/loads/bridge/package/design.json)|7 件 5 网，B 接 22 kΩ。A 降至 0.928226 V，B 为 0.766695 V。6 个观察点共用 4 个频率，标称 1 次直流、4 次交流，64 个容差顶点共 16 次直流、256 次交流。|
|[B 改成 1 kΩ](../output/composition-modules/loads/heavy/package/design.json)|A 降至 0.777508 V，B 为 0.135582 V。按原 A 窗口会[拒绝交付](../output/composition-modules/loads/refused/coupled-direct.json)。`heavy` 另有清楚声明的目标窗口，两次结论分开。|
|[拆下 R3](../output/composition-modules/loads/split/edit/session.json)|A 为 0.94909 V，B 为 0.659 V。BOM 去掉 R3，A、B 两个网络、两层铜图和装配输出改变。|
|[三端缓冲器](../output/composition-modules/loads/buffered/independent.json)|14 件 9 网。8 个观察点共 4 个频率，512 个顶点共 8 次直流、2,048 次交流。把 BUFFERED 从 10 kΩ 改为 1 kΩ，模型的运放输出取流从 0.14115 增至 1.04114 mA。|
|[直流与交流混测](../output/composition-modules/loads/taps/input.json)和[共享 16 个频点](../output/composition-modules/loads/sweep/input.json)|一个端口只测直流，其他端口可有不同频率。两个输出各取 16 点时仍只解 16 种频率。加入第 17 种则拒绝。|

求解器把全部负载写入同一电路，每个频率只解一次网络。容差枚举中电容初始偏差不改变直流方程。逐个输出保存增益及直流极值、对应顶点、连续包络和标称相位。独立 Python 复核从器件和端口重建节点方程，用等效电流源建模，保留其他所有负载，逐输出、逐顶点、逐频点重新求解。多端缓冲器的三个输出分别复算 2,048、2,048、1,536 次，含直流。没有直接采用内核的频率合并或直流复用结果。

## 失败和工程边界

- [直流端点](../output/composition-modules/loads/refused/dc_corner-direct.json)在 44 号组合得到 0.927432 V，低于 0.928 V。标称仍在窗口内。切换 R1 端点能回到 0.928250 V，便于选择下一次修改。
- [10 kHz 增益](../output/composition-modules/loads/refused/ac_corner-direct.json)低至 −13.9937 dB，越过 −13.82 dB。另一个[数值边界](../output/composition-modules/loads/refused/guard-direct.json)覆盖全部顶点，但余量不足以约束连续区间，返回 `E_MODULE_UNRESOLVED`，不生成超限见证。
- [电源叠加](../output/composition-modules/loads/refused/low_supply-direct.json)在外载 499 mA 下达到 500.161 mA，高于 500 mA。[旁路加载](../output/composition-modules/loads/refused/overload-direct.json)让馈电电阻从 122.946 mW 增至 126.947 mW，高于库中采用的 125 mW 标准功耗限值。
- 共 14 次模型或声明拒绝，6 次有数值见证的超限，1 次区间未决。21 处报告篡改均被识别，包含删端口、移频、改相位、错误极值与组合编号、热耗散、电源电流和求解次数。
- 电气适用范围限于 25 °C 下已有 R/C 与静态有源模型及指定源负载。连续包络只覆盖声明的初始无源容差，交流增益以理想源电压为基准。未计 PCB 寄生、主动器件容差、环路稳定性、温漂、结温和实物。CLI 交付时仍标 `independent_review=UNKNOWN`，独立检查的结果另存。实验不计入公开十题或盲题。

## 同一修订与成本

只改变外部测量条件时，保留父修订的探点处理前板图。必须重新解析依赖、重算电气、绑定新输入、检查接入、重建制造数据和收据。器件、连接、工艺、板框、板边规则或库变化不能命中。带散热铜面计算的工况仍保留完整热约束。确认只用同一会话里与修改步骤和目标修订一致的预览。冷回放走完整求解。

17 份直接交付冷算复现了 363 个文件。13 份修改的 264 个交付文件逐项匹配直接生成的目标，分支收据另核对父修订、修改步骤、器件库摘要和物理修订。直接交付和修改各自经过 L2、几何、CAM、M09、M10、M11 六项回读，共 180 项。两种程序在相同的五步 MCP 调用上交换先后顺序，各跑两轮，实际请求字节逐条相同。12 处负载或测量条件修改命中父版布局，拆下 R3 必须重布。

|范围|调用|输入 / 回复 B|输入 / 回复 Token|合计 s|
|---|---:|---:|---:|---:|
|全会话 · 完整重布|130|83,848 / 164,982|32,104 / 56,270|19.801|
|全会话 · 复用布局|130|83,848 / 166,088|32,104 / 56,648|16.448|
|其中的预览 · 完整重布|26|13,736 / 53,730|5,540 / 19,100|8.297|
|其中的预览 · 复用布局|26|13,736 / 54,282|5,540 / 19,264|4.896|
|直接交付|17|26,827 / 42,039|10,201 / 15,637|7.668|
|直接详细冷算|17|27,065 / 555,544|10,269 / 214,628|4.564|
|详细 MCP 修改|78|45,902 / 296,689|17,594 / 113,519|7.703|
|分支冷算|13|26,476 / 31,611|10,432 / 12,807|8.165|
|直接拒绝|21|31,766 / 6,231|12,107 / 1,583|0.738|
|MCP 拒绝与父版核对|84|55,262 / 176,405|20,750 / 67,554|7.381|
|单端原程序|6|8,038 / 9,618|2,950 / 3,392|1.117|
|单端本程序|6|8,038 / 9,618|2,950 / 3,389|1.220|
|多端本程序|6|8,760 / 12,694|3,278 / 4,618|1.298|
|旧声明归档|186|228,640 / 311,347|81,150 / 111,009|26.637|
|旧声明复跑|186|228,640 / 311,416|81,150 / 111,200|44.502|

[日常调用](../output/composition-modules/loads/daily)按打开、预览、确认、撤销、关闭五步复算原始 JSON-RPC 字节和 o200k_base Token。预览合计减少 40.99%，全会话合计减少 16.93%。复用状态字段也计入回复。详细修改另拉取差异，不与日常五步相加。[直接交付与分支修改](../output/composition-modules/loads/summary.json)的独立回读另计 9.984 和 4.982 秒。[单端对照](../output/composition-modules/loads/cost.json)比较三份原输入各两轮，新程序的多端组改变了输入，另列。

[历史尺寸组](../output/composition-modules/edge-space)筛出 186 份含电气声明的原始输入。183 份通过并复现相同收据，3 份保留放置拒绝。原批和当前的独立回读分别为 92.842 和 89.933 秒。两批机器负载不同，本次还在同时运行正式回归。时间只记本机开销。

[首次临时路径试跑](../output/composition-modules/loads/pilot.json)的 26 次预览合计 6.020 → 3.283 秒，全会话 14.340 → 11.563 秒。复制到归档目录后简报里 `next` 仍指向原来的临时目录。现已在最终路径重跑全组，按上表记录成本。17 份直接交付、13 个分支目标的修订摘要和 21 份反例输入均与临时运行相同。归档逐条核对直接交付的复核命令路径。换位置复验时，可直接给 `composition.py --audit` 传入新的工程目录。

本轮复用层级设计、稳压器和运放支路、节点求解、容差分析、制造回读、编辑交易和拒绝验证。新增能力集中在共用的信号观察、供电记账和编辑路径。按 `src` 差异统计，共用实现 +374/−146 行，内嵌测试 +112/−7 行，按板型或题目分支 0 行。6 个实验与独立复核脚本 +658/−25 行，两份输入示例 +382 行。未增加库内料号。

## 复验

使用仓库根目录及已配好独立依赖的环境。`$exe` 指向支持多端负载的开发程序。选择尚不存在的输出目录。

```powershell
& $exe hdi examples/composition/shared-filter.json --out build/shared-filter
python -B experiments/composition.py --audit build/shared-filter
& $exe hdi examples/composition/buffer-fanout.json --out build/buffer-fanout
python -B experiments/composition.py --audit build/buffer-fanout
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/loads
```

重做测量使用 `module_loads.study`。三个程序共用一份器件库。`$before` 为原单端程序，`$reroute` 已支持多端但未改变布局复用条件，`$exe` 为本次冻结程序。对照构建只需在独立工作树中使用改动前的 `src/hdi/carrier/mixed/previous.rs`，其余源码相同。两个开发构建均使用 release、`lto=false`、`opt-level=2`、64 个代码生成单元和增量构建。正式基线的构建参数沿用仓库设置。所有输入、条件和摘要留在 [freeze.json](../output/composition-modules/loads/freeze.json)。

```powershell
$env:PYTHONPATH = 'build/gerberparser;build/em19/independent;experiments'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
python -B -c 'from pathlib import Path; import sys,composition,module_loads; a,b,c=map(Path,sys.argv[1:]); print(module_loads.study(Path("build/redo-loads"),composition,a,b,c))' $exe $before $reroute
```
