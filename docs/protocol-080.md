# 设计协议 · CLI 与 MCP

```powershell
$exe = '.\dist\aieda.exe'
$src = 'examples/intent/filter40.intent'
& $exe design $src '{"op":"intent"}'
& $exe design $src '{"op":"decompose"}'
& $exe design $src '{"budget":{"candidates":1}}'
& $exe design $src '{"op":"diagnose","level":"B"}'
& $exe design $src '{"op":"explain","target":"R1"}'
& $exe generate $src '{"budget":{"candidates":1}}' --out build/first-filter
& $exe designcheck build/first-filter
```

CLI 支持 `-` 读标准输入，输出单个 JSON。`generate` 要求新目录，为每个保留项生成 `ID/source.board`。如达到 D/E，还会附上制造清单、BOM、装配坐标、原理图、PCB 与 CAM。`designcheck` 返回的 `verified` 只表示复算一致，另读 `search_status`。业务状态以 JSON 为准。

MCP 保持六个工具。在 `inspect` 传入 `topic=design`，`query.intent` 为需求对象。缺省动作 `synthesize` 返回摘要。`calls` 依次统计显式电气求解、PCB 求解和物理请求。单次扫频、瞬态和组合物理请求各计一次，不等同于内部线性方程次数。求解后省略 intent 可按 ID 读取最近一次保留结果。

| `query.op` | 返回 |
|---|---|
| `intent / decompose` | 完整性检查、假设或功能图 |
| `library / select_parts` | 拓扑校验或按 `role,filter` 的目录查询 |
| `diagnose` | 搜索分母、淘汰原因和失败试验 |
| `rank / compare` | 有序指标和非支配集 |
| `solve_parameters / explain` | 参数与来源。`target` 可指向位号、网络或接口 |
| `generate_board / evidence` | 板源或单个候选的完整证据 |
| `refine` | 将 `change` 对象递归合并到需求，数组整体替换。新计算默认不提交 |

`detail=true` 请求全报告，可能超过 1 MiB。CLI 的查询文件始终提供完整 intent。`level=A/B/C/D/E` 依次为分解、筛选、整板电气、几何制造、物理复算。`seed` 控制确定性 PCB 策略起始编号，模 8。`prune=false` 关闭部分提前退出，`dedup=false` 保留电气等价生产规则。

## 预算与事务

默认 `budget` 为 `{"ms":60000,"parameters":300000,"beam":3,"candidates":2,"simulations":500,"pcb":6,"physics":24,"variants":3}`。时间为协作式检查，单次核心求解可以超出时限。内存硬上限 `memory_mib` 当前返回 unsupported，须由宿主管理。`candidates` 是希望保留数，`beam` 是每类结构排队上限。冻结依赖当前会话已有 PCB，`freeze` 接受 `parts`、`nets` 和单位 µm 的矩形数组 `regions`，区域检查采用保守包围盒。冻结违规会拒绝候选。

下列片段为 MCP 的工具参数，分别传给 inspect、eval、tx。`base` 必须使用真实会话修订号，design 填入上一步返回的 best。eval 会冷启动核对来源和制造摘要。省略 branch 会直接切换当前版本。`preview=true` 只预检。分支检查失败保留原设计。

```json
{"topic":"design","query":{"op":"refine","change":{"hard":{"parts":6}},"budget":{"candidates":1}}}
{"design":"<best>","base":1,"branch":"less_parts"}
{"action":"checkout","tag":"less_parts","base":1}
```

`feasible` 仅限声明模型和已验证指标，`partial` 为中间结果，`infeasible` 为需求矛盾或当前规则内下界证明，`unknown` 表示缺项或搜索未决，`budget` 表示预算受限。`unsupported,invalid,unconverged` 等均不得提交为成功。没有完整功能证据的 MCU 可以导出作审查，受保护提交仅接受成功的 E 级设计。参考[原事务协议](protocol-040.md)。
