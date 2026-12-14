# v0.28 · Agent 调用与证据读取

保持 [v0.27 接口](protocol-027.md)。Windows 版在解压根目录运行，无需连接硬件。所有新增操作复用 `hdi` JSON DSL。CLI 读取文件，也可以用 `hdi -` 接收 UTF-8 标准输入。下面先读精简判定，再检查单个失败原因。

```powershell
$exe = ".\dist\aieda.exe"
& $exe -V
$q = Get-Content -Raw examples/repair28/qualify.json | ConvertFrom-Json -AsHashtable
$q.detail = $false
$q | ConvertTo-Json -Compress -Depth 100 | & $exe hdi -
$all = & $exe hdi examples/repair28/qualify.json | ConvertFrom-Json
$all.issues | Where-Object module -eq 'sampling'
& $exe hdi examples/repair28/assembly.json
& $exe hdi examples/repair28/tree.json
& $exe hdi examples/repair28/regen.json
```

PowerShell 示例使用 7.x。完整输出包括失败候选，不能只读进程退出码。`detail:false` 适合常规 Agent 调用，`detail:true` 提供结构化证据。示例选择开启详情方便审查。

## 最小需求输入

```json
{"op":"verify_system","requirements":{"rise_k":55},"evidence":{"heat":{"rise_k":61.251}},"bindings":[{"id":"T1","key":"rise_k","type":"temperature","source":"thermal contract","unit":"K","condition":"declared load","hard":true,"module":"input","parts":["DREV"],"ports":["VIN"],"method":"max","artifact":"heat","pointer":"/rise_k","model":"board temperature","requires":[]}],"detail":true}
```

该例的裕量为 −6.251 K。输入必须来自对应工况。对原工程复算还要核验 `evidence.index` 中的文件摘要。内核仅判断传入证据的内容，不主动访问其外部文件路径。CLI 中读取完整板输入的 `hardware_system` 会重建板和引脚契约。单独执行 `verify_system` 不会重跑电路仿真。

|操作|输入和返回约定|
|---|---|
|`verify_system`、`diagnose`|取 `requirements, bindings, evidence`。可用 `max, min, interval, equal, contains, all, evidence, unsupported`。区间限值有 `min,max`。`requires` 引用先前检查 ID。返回 `checks, issues, unbound, worst_by_unit, summary.modules`。`causes` 可引用额外数值事实。|
|`sample_audit`|`points, expected, accuracy_a`。按工况、角点、时刻及相检查重复项与可观测性，返回 `valid, accurate, rejected, combined, simultaneous` 和反例索引。输入来自 `periodic` 的连续采样输出，参见 [逐点表](../output/v0.28.0/F/revised/points.json)。|
|`repair`|提案输入 `state, verification, rules, dependencies, failed`。规则带 `id, when, operation, estimate, risk, edits`，失败摘要集合可选。返回独立 `branches`、跳过项与冲突。实际提交用 `state, transaction`，操作中 `path` 为 JSON Pointer，`from` 是可选前像，`to` 是新值。旧基线返回冲突。|
|`compare_repairs`|`candidates` 的每项有 `id, verification, metrics`。`minimize` 是目标顺序。查看 `frontier` 与 `summary.all_bound_pass`。`selected` 只在提交的检查集合内选择。示例见 [栅阻分支](../output/v0.28.0/F/voltage/rank.json) 的 `request`。|
|`dynamic_fault`、`fmea`|[故障输入](../examples/repair28/faults.json) 含 `chain.detectors, dynamics, cases, traces, sources`。区分 `expected`、条件结果 `conditional`、资格 `qualification`、共享路径与剩余风险。`traces` 指定保存波形的案例。|
|`rating_audit`|提供 `rating, stresses`。见 [修订板额定记录](../output/v0.28.0/F/revised/rating.json) 的 `request`。按 `summary.worst` 找最小裕量。缺少曲线或适用条件不能自动通过。|
|`power_tree`|[内部电源](../examples/repair28/tree.json) 逐级传递驱动平均和峰值负载、静态、效率及等效电容充电。|
|`regeneration`|[回馈输入](../examples/repair28/regen.json) 传 `initial_v, cap_f, esr, reverse_block, supply_sink_w, step_s, max_v, pulses`，可增加制动边界。反向阻断与正的外部吸收能力冲突会报错。|
|`electrical_record`|[外部电气记录](../examples/repair28/record.json) 计算三相端口、能量、峰值和连续时长。仅在整周期内给出基波值。|
|`power_board`|板源 `text` 可包括 `manufacture` 钻孔与 `keepout`。`mounting.tht_bottom` 是底面装配的通孔位号列表。附 `--out` 导出 CAM 至新目录。|

## 正向修改与原子回滚

```powershell
$proposal = Get-Content -Raw examples/repair28/repair.json | ConvertFrom-Json -AsHashtable
$answer = & $exe hdi examples/repair28/repair.json | ConvertFrom-Json -AsHashtable
$branch = $answer.branches[0]
$edit = @{op="repair"; state=$proposal.state; transaction=$branch.transaction; detail=$true}
$after = $edit | ConvertTo-Json -Compress -Depth 100 | & $exe hdi - | ConvertFrom-Json -AsHashtable
$undo = @{op="repair"; state=$after.state; transaction=$after.rollback; detail=$true}
$undo | ConvertTo-Json -Compress -Depth 100 | & $exe hdi -
```

示例编辑的是模板状态。需通过 `boards_028.py` 等编译器重新生成电路。若输入状态直接是 `hardware_system`，使用 `route:true` 可在同一事务中布板并复核独立端点表，重验失败保留原像。局部预检不替代受影响的物理计算。客户端转换数字时应保留 JSON 类型与双精度，避免改变内容摘要。

## MCP

在同一 `aieda mcp` 会话内，通过 `tools/call` 调用 `inspect`，参数为 `{"topic":"hdi","query":...}`。`study_open` 的 `request` 传入完整分析请求。拿到结果 `key` 后，以下对象可直接用作后续 `query`，将占位值替换成该键。

```json
{"op":"pulse_read","key":"<key>","view":"item","path":"/summary/status"}
```

```json
{"op":"pulse_read","key":"<key>","view":"array","path":"/issues","offset":0,"limit":1}
```

标量或小对象 `item` 上限 1,250 字节。数组 `limit` 最高 1,024，使用 `next` 继续。建议先看摘要再取 `/issues/0`、`/branches/0/reason` 或 `/rows/0/conditional`。更换活动研究后旧键失效。大波形和长故障列表应分页，不保证任意详情响应低于 2 KiB。见[传输实测](performance-028.md)。
