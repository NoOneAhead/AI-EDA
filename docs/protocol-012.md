# Design Job 接口与复验

在便携包根目录从 PowerShell 7 运行。每次 create 选择一个不存在的目录，示例板源、器件与供需数据均在本机。CLI 接受直接 JSON、文件名或 `-` 标准输入。任务输入文件上限 4 MiB，单块板源仍为 128 KiB。

```powershell
$eda = '.\dist\aieda.exe'
$dir = 'build\adc'
& $eda design_job $dir examples/jobs/adc-1.json
& $eda design_job $dir '{"op":"inspect"}'
& $eda design_job $dir '{"op":"diagnose","limit":3}'
& $eda design_job $dir '{"op":"explain","target":"R3"}'
& $eda design_job $dir '{"op":"explain","target":"cost","reverse":true}'
& $eda design_job $dir '{"op":"inspect","view":"constraints"}'
& $eda design_job $dir '{"op":"verify"}'
& $eda design_job $dir '{"op":"export","out":"build/adc-review"}'
& $eda manufacturing_verify build/adc-review
```

### 单次请求

```json
{
  "op": "create",
  "run": true,
  "first": true,
  "steps": 12,
  "input": {
    "source_file": "examples/mcu.board",
    "freeze": {"parts":["J1","J2","J3"]},
    "protect":["UPDI"],
    "requirements":{"required_probes":["GND","VCC"]},
    "manufacturing":{"profile":"economy"},
    "objectives":["vias","length_um"],
    "budget":{"ms":30000,"pcb":12,"depth":5,"actions":12}
  }
}
```

MCP 的 `tools/call` 复用已有 inspect 工具。只需在 query 增加 dir。CLI 和 MCP 共用解析、持久化和错误模型。示例中已有任务名为 build/adc。

```json
{"name":"inspect","arguments":{"topic":"design_job","query":{"dir":"build/adc","op":"inspect","view":"summary"}}}
```

### 请求字段

|键|作用|
|---|---|
|source / source_file|内嵌板源或以进程工作目录为基准的文件。文件方式会重读内容校验|
|intent / intent_file|[结构化需求](protocol-080.md)。同时给板源时核对综合绑定，不能拿其他料号的仿真给当前板背书|
|synthesis / channels|原综合预算与配置。channels 允许 1、2、4，复制有双通道资源记录的有源信号级，复用供电和参考|
|manufacturing / mechanical|[工艺查询](protocol-011.md)，包括 profile、supply、quantity 等。mechanical 用于新综合板，老板沿用 manufacture 声明|
|freeze|parts、nets 和 regions，区域坐标单位 µm。在首个能建板的状态建立保护基准，显式 at 仍锁定|
|protect / priority_nets|禁止自动增加支路的网络与探针优先序。实际选出的网络以 probe_policy 和 plan 为准|
|requirements|required_probes 逐项必测。bindings 为位号到指定料号。known 把列出的工艺未知项升为硬项。allow_rebind 允许纯意图综合替换缺料。supply_v 给出两端点，stress 可用 reference_box|
|substitutions|板源级受控替代，例如 `[{"part":"R3","allow":["ERA6AEB473V","ERA6AEB104V"]}]`。通过工程资格与配置分析后才能保留|
|simulations / physical|请求数组，每个包含唯一 id、原生 query、可选 hard。例如 `{"id":"dc","query":{"op":"dc","select":["v:OUT"]}}`。指标名前缀为 dc.|
|goals|区间列表，例如 `[{"metric":"dc.v:OUT","min":1.6,"max":1.7,"unit":"V"}]`。默认 hard，缺值保留 unknown。软约束写 hard=false|
|objectives / variants|按序最小化的指标名，或 `{"metric":"edge_um","direction":"max"}`。variants 为项目明确允许的拼板配置数组|
|strategy / experience|默认 best_first，可用 fifo 对照。experience=false 禁止使用本任务的排序经验|

常用指标包括 dfm、dfa、assembly_um、edge_um、accessible、coverage_ppm、vias、length_um、cash、conversion_usd、total_usd、current、drop、rise、bias_v、gain、cutoff_hz、corner_misses。场景总价取采购现金每板与工艺估算每投产板之和，税费、运费、量产良率和物流条件见底层证据。

### 生命周期

|操作|含义|
|---|---|
|create|保存初始输入并排入基准节点，run=true 同时执行|
|run / resume / repair / optimize / evaluate|按相同规划器推进。steps 限定本次步数，first=true 在首个有效候选后保留队列|
|pause / cancel|在单独 CLI 进程请求停止。pause 可继续，cancel 终止当前任务的搜索。保留已提交的历史|
|inspect|默认精简摘要。view 可取 manifest、states、state、queue、pareto、experience、archive、action、spec、evidence、constraints、metrics、analysis、manufacturing、probe_policy、diagnostics、graph 等。archive 用 index，其余按 state 选择|
|plan / propose|按优先级读取待执行动作，limit 控制数量。需要先推进基准状态才能生成针对性建议|
|diagnose / explain|按根因族读取有限样本，或对器件及图节点反向追踪。view=diagnostics 读取全部证据引用|
|preflight|用 query 传入原生电气请求，如 `{"op":"dc","set":{"R3":"47.1kOhm"},"select":["v:OUT"]}`。不提交替代料|
|compare|使用 a 和 b 两个状态 ID 比较。inspect 携带 since 可只读变化|
|branch / rollback / design_goal|从 state 开启新世代，覆盖可选 objectives。父版本不可变。预算沿用，必要时 extend 增大预算|
|experience|enabled 开关。clear 指定动作类别或 * 清除当前索引，审计历史保留|
|verify / export|校验完整记录并重新求值。导出要求所有适用硬约束均通过及全新 out 路径。独立回读由验证脚本另行执行|

默认摘要中 best_observed 可能是失败状态。只有 candidate 才是本次已满足硬门槛的状态 ID。paused 表示还有待考察的分支。not_found_in_scope 不证明全局无解。预算耗尽、主动停止和未建模条件须检查 reason、quality 和余量。stale 应用当前输入创建新任务，旧记录留作审计。base 可指定预期修订号拒绝过期操作。例子中按动作分支比较如下。

```powershell
$h = & $eda design_job $dir '{"view":"manifest"}' | ConvertFrom-Json
$q = @{op='branch';state=$h.best;base=$h.rev;objectives=@('vias','cash');run=$true;steps=1} | ConvertTo-Json -Compress
& $eda design_job $dir $q
& $eda design_job $dir '{"op":"resume","steps":3,"extend":{"actions":80,"pcb":96}}'
```

### 预算默认值及边界

ms 60000，work 10000000，actions 48，branches 64，depth 6，pcb 48，simulations 5000，physics 128，memory_mib 256，output_bytes 2048。工作量按实际检查点计数，覆盖布线、自动放置、数值迭代和解析压力扫描等路径。动作计时不含所有文件系统和发布开销，按动作检查的开销可能超出最后一个时间片。内存限制是估算准入，未安装操作系统级限额。输出限制针对常规任务摘要，完整证据、用户指定的大视图和 MCP 封装字节另计。历史分支和去重对象会占用磁盘空间。
