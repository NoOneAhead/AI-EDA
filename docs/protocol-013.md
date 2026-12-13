# v0.13 CLI、MCP 与本地协同协议

便携包根目录使用 PowerShell 7。`review` 接收一份 JSON 文件、内联 JSON 或 `-` 标准输入。CLI 的文件与标准输入上限为 4 MiB。大工程传本机路径和修订，使用小补丁。CLI 非零退出表示请求失败。正常返回后还要检查 `blocking`、`status`、`accepted` 或 `validity`。

~~~powershell
$exe = '.\dist\aieda.exe'
& $exe review examples/review/summary.json
& $exe review examples/review/channels.json
& $exe review '{"op":"semantic_diff","base":{"git":"v0.12.0","path":"examples/filter.board"},"candidate":"examples/filter.board"}'
~~~

最后一条需要本地 Git 仓库和标签，仅用 `git cat-file blob`。无 Git 时可直接传两份文件。MCP 沿用 `inspect` 工具，arguments 如下。会话版本与审查账本的 `rev` 分开。

~~~json
{"topic":"review","query":{"op":"impact","base":"output/v0.12.0/jobs/adc-1","candidate":"output/v0.12.0/jobs/adc-2","target":"R1"}}
~~~

## 快照与差异

`base`、`candidate` 分别接受文件、任务或制造目录，也接受对象。工作目录为进程当前目录。

|输入|含义|
|---|---|
|`{"job":"output/v0.12.0/jobs/edge-25","cam":"output/v0.12.0/cam/edge-25"}`|可用 `state` 选状态，关联 CAM 时要求源一致|
|`{"path":"examples/filter.board","namespace":"bench"}`|板源、intent、作业 create 文件、routes 或模型与供应 JSON。可指定 `git` 和 `revision`|
|`{"source":"…","config":{},"contract":{}}`|内联板源与作业设置。完整作业输入用 `{"input":{…}}`|
|`{"data":{…}}` 或 `{"routes":{…}}`|独立数据对象，或内联 routes.json 的完整内容|

`op:"snapshot"` 返回修订和身份索引。`view` 可选 document（可编辑投影）、objects（类型键到内容）、graph、channels。裸板默认不求解，`solve:true` 请求布局布线和图形，`geometry_diff` 对无已有几何的板自动求解。`mapping`、`identities` 的迁移方法见[身份规范](architecture-013.md)。

|操作|默认返回|建议下钻|
|---|---|---|
|review、semantic_diff|L0 摘要|L1 `level:1` 增加前三条问题摘要|
|explain_change|L2 修改分页|`target` 传完整键、ID、位号或网络。`domain` 按领域过滤|
|impact|影响域和复验计划|指定 `target`，`reverse:true` 反向查依赖|
|equivalence|各维等价结果|`behavior` 按 [report.json](../examples/review/report.json) 提供输出、起止频率、点数和绝对误差 V|
|geometry_diff|图层、图元与面积|`layer` 用文件名，`net` 用网络名，`region` 为微米整数 [左,下,右,上]，`pairs` 为网络名二元组数组|
|review_report|摘要及输出目录|在全新 `out` 写离线报告|

`view` 优先于默认层级。`changes`、`issues` 支持 `offset` 和 `limit`（默认 10，最多 4096）。阻断项使用 `view:"issues",blocking:true`。L2 和 L3 默认都有变化分页，L3 可明确请求 geometry、channels、impact、behavior、evidence、match 或单独取快照。`view:"full"` 返回各域，`level:4,view:"full"` 再附两端对象、可编辑声明与作业证据。原始 CAM 文件保留在输入目录。将摘要中的 `cursor` 以 `since` 传回，只有基准、候选和查询选项均未变才返回精简未变响应。

~~~powershell
& $exe review '{"op":"geometry_diff","base":"output/v0.12.0/cam/edge-25","candidate":"output/v0.12.0/cam/edge-100","net":"GND","layer":"B_Cu.gbr","region":[0,0,8000,8000],"step_um":1}'
& $exe review examples/review/report.json
~~~

步距默认 5 µm，范围 0.25 至 100 µm。`areas:true` 也计算图元相同的层。`spans:true` 输出差异条带，最多 150000 条，检查 `truncated`。面积累计仍覆盖全查询区。报告目录内 `index.html` 可断网打开，切层、筛网络、隐藏相同图元、只看面积增删、放大变化和过滤对象。`pcb.svg` 灰色保留、绿色新增、红色删除、橙色移动、紫色待确认。`changes.svg` 看连接与参数，`impact.svg` 看影响、BOM 和有数据的曲线。`review.sha256` 校验 `review.json`。图像不能替代原始证据。

## ECO 与合并

以 [edge-eco.json](../examples/review/edge-eco.json) 为可执行格式。`eco.base` 为快照摘要。`id/reason/goal` 必填，工程验收由结构化条件控制。`preconditions` 与 `expected` 为修改前后 JSON Pointer 到预期值的映射。`allow` 逐项授权路径及子路径，`deny` 优先并阻止覆盖其父路径。`ranges` 使用闭区间，DSL 尺寸按整数 µm 校验。`keep_parts` 添加冻结器件。`acceptance` 追加硬指标，`verify` 指定必须实际为 pass 的检查 ID。检查目标由 `/goals_by_metric/<指标>` 授权。

`edits` 或分支的 `patch` 最多 512 项。单项含 `path` 和 `set` 或 `remove:true`，可用 `was` 要求原值。指针内斜线编码为 `~1`，波浪号为 `~0`。例 `/board/part~1R5/device`。数组可改已有元素，删除对象字段用 remove。整份可编辑版本也可代替补丁。输出从文档重建并再次编译。

~~~powershell
& $exe review examples/review/edge-conflict.json
& $exe review examples/review/edge-resolve.json
& $exe review examples/review/edge-merge.json
& $exe review examples/review/edge-eco.json
~~~

`merge` 与 `resolve` 接受 base、a、b。缺少 out 时仅预检。写入时要求 revision 精确匹配且 out 不存在。`revalidate` 只需 base、revision 和 out。ECO 用嵌套基线。`steps` 取 1 至 64，resolve 默认 8，其余默认 1。`choices` 可按器件字段指针显式选择 A 或 B。请求 `view:"full"` 取完整决策。`decision.json` 记录原提案、来源、冲突、实际和重新生成的修改、冷重算、制造回放及回滚基线。`merge.svg` 展示取舍。通过的目录还含 job、cam 与 receipt.json。审核拒绝时读取 error、diagnostics、conflicts 和 solver。

工程描述可附 `contract`，示例为 `{"limits":{"rail_uA":500},"loads":{"analog":{"rail_uA":180}},"allocations":{"control":["PA3"]},"reservations":{"analog":["lotA:1"]}}`。容量以固定整数单位累加，外设与库存条目按排他资源比较。`tests/no_stub/freeze` 分别映射到必测、保护和器件冻结。基准锁、未知外部契约及资源缺证不会直接接受。

## 跨任务复验

~~~powershell
$base = 'output/v0.12.0/jobs/tiny-economy'
$rev = (& $exe review (@{op='snapshot';base=$base} | ConvertTo-Json -Compress) | ConvertFrom-Json).revision
$r = & $exe review (@{op='revalidate';base=$base;revision=$rev;out='build/review/fresh'} | ConvertTo-Json -Compress) | ConvertFrom-Json
if (!$r.accepted) { throw 'no verified candidate' }
& $exe review (@{op='evidence';base=$base;dir=$r.out;trusted_digest=$r.record;cold=$true} | ConvertTo-Json -Compress)
~~~

可信摘要从已知来源单独保存。不能把现场重新计算的收据哈希当成独立锚点。使用同一输入与收据验证。标称依赖相同但铜、工艺或条件不同的工程需要按实际范围重建。

## 本地协同

`record` 用 dir、整数 revision（初始 0）、base、candidate、comment、conditions 写审查记录。`assumption` 要求 conditions 对象和 reason，记录来源为调用方声明。`review_status` 可带 `at`、`anchor`、`since`（整数）、`view:"full"`。`workspace` 与 record 共享同一修订序列。分配示例如下，修订对应随包的历史任务。

~~~json
{"op":"workspace","dir":"build/team","revision":0,"action":"assign","id":"fab1","base":"output/v0.12.0/jobs/edge-25","task":{"role":"工艺","base":"7206efdc1f2859e8ffeb7d34ddb2abe90822fe377eae137b1978562edc8932bb","read":["/board/rules"],"allow":["/board/rules/edge"],"deny":["/board/pose~1J1"],"locks":["/board/rules/edge"],"contract":{"/board/rules/edge":"0.550mm"},"tests":["dfm","required_probes"]}}
~~~

用 `review_status` 加 dir、id、base 获取限定上下文。审核客户端通过 `workspace` 提交下列补丁。任务还可 handoff（带 role）或 cancel。变更须满足输出契约、其他任务的锁与本任务允许范围。队列只保存待审提案和证据引用，独立执行 ECO 或合并复算才有候选结论。

~~~json
{"op":"workspace","dir":"build/team","revision":1,"action":"submit","id":"fab1","base":"output/v0.12.0/jobs/edge-25","patch":[{"path":"/board/rules/edge","was":"0.525mm","set":"0.550mm"}],"evidence":{"status":"pending"}}
~~~

需要支持硬链接与原子重命名的本地文件系统。账本每次为追加快照，最多 99999 次写入。请独立保存可信头摘要。同账号文件访问权限取决于操作系统。任务范围是协作协议，不能给不可信进程提供安全隔离。
