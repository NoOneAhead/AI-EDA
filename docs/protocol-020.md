# 功率、电热与 AI 查询 · 0.20

## 在解压目录执行

使用 PowerShell 7。`field` 处理无板请求，`physics` 绑定实际板源。JSON 参数可以是字符串或 `-`，后者从标准输入读取最多 8 MiB UTF-8。`supply` 在本文指 `field` 内的物理设计操作。同名供应链顶层命令照旧。

```powershell
$exe = ".\dist\aieda.exe"
$dir = "output/v0.20.0/supplies/p06"
$intent = Get-Content -Raw examples/power20/industrial.json
$design = $intent | & $exe field - | ConvertFrom-Json
$design.selected
$design.stress
$design.board
Get-Content -Raw "$dir/request.json" | & $exe physics "$dir/source.board" - |
    ConvertFrom-Json | Select-Object status,metrics,numeric,critical,junction_c

$demo = Get-Content -Raw examples/power20/models.json | ConvertFrom-Json
$demo.cases.gate | ConvertTo-Json -Depth 20 | & $exe field -
$demo.cases.step | ConvertTo-Json -Depth 20 | & $exe field -
```

`industrial.json` 生成基础方案 p00。在 `$intent | ConvertFrom-Json` 所得对象上把 `width_um` 和 `copper_um` 改为 500 和 70 可重新生成 p06。`detail=true` 时 `board` 给出完整 DSL，`tree` 可直接交给电热分析。`field` 生成的板源仍要经过 `eval`、布线、`physics`、`assembly` 和制造回读。批量搜索、拒绝项与非支配排序见 [supply_020.py](../experiments/supply_020.py)。

```powershell
$board = "output/v0.19.0/cluster/A/system.board"
$tree = '{"op":"profile","mode":"scan","modes":{"N0_U2":"transmit"}}' |
    & $exe physics $board - | ConvertFrom-Json
$tree.op = "tree"
$tree.detail = $false
$tree | ConvertTo-Json -Depth 30 -Compress | & $exe field -
$q = Get-Content -Raw "$dir/request.json" | ConvertFrom-Json
$q.tree = $tree
$q.h_um = 2400
$q.thermal_um = 3000
$q.raster_um = 200
$q.port_diameter_um = 160
$q.seed_um = 350
$q.basis = $tree.basis
$q.field = $false
$q.deposits = $false
$q.detail = $false
$q | ConvertTo-Json -Depth 40 -Compress | & $exe physics $board -
```

## 机器协议

MCP 在 `eval` 后调用既有 `inspect`。`topic="physics"` 与 CLI 共用查询和错误码。示例是 `tools/call` 的 arguments。

```json
{"topic":"physics","query":{"op":"loss","kind":"ldo","vin_v":5,"out_v":3.3,"amps":0.1368,"iq_a":0.000031,"basis":"5 V acquisition budget, nominal"}}
```

| op | 输入和输出 |
|---|---|
| `profile` | 采集板适配器。`mode` 支持 standby、scan、transmit、peak。`modes` 以实际稳压器名覆盖节点，`source` 和 `return` 可改供电入口。返回展开的树，作为独立请求重发时把 op 设为 tree。 |
| `tree` | `vin_v, stages, loads, basis`。级的 `id, parent, kind, out_v` 描述电源拓扑。kind 为 ldo、efficiency、sync 或 buck。负载用 `rail, amps`。`external=true` 明确导出外部功率。板载负载可用 `external_fraction` 在布线后分配远端份额。`detail` 展开 items。 |
| `supply` | 见 [5 V 降压](../examples/power20/industrial.json) 及 [3.3 V 稳压](../examples/power20/linear.json)。声明范围、允许料号、工艺、假设与筛选目标。候选状态是设计审查，资格缺失返回 E_QUALIFICATION。 |
| `loss`、`curve`、`stress` | `basis` 必填。RMS、平均值与边沿条件由模型决定。温度表在 `x` 中用 `"temp_c"` 绑定温度，其余坐标由调用方提供。表格禁止外推。`stress` 要求 rating、factor、applied、unit，负余量为 fail。 |
| `converter`、`bode` | 模型边界和示例见 [models.json](../examples/power20/models.json)。`sequence` 的 cycles、amps、duty、vin_v 按周期定义。启动和阶跃输出 wave 是 [s,V,A]。Bode 输出 [Hz,dB,deg,Ω]，交越在频带之外时不臆造裕量。 |
| `heat` | 集中网络。`watts, capacity_j_k, boundary_w_k` 是等长数组。`links` 的每条边为 [i,j,W/K]。`slope_w_k` 给出局部线性反馈，超过环境热导的场景保守拒绝。 |
| `zth` | `model=foster`，只能显式给 fixed_case 或 fixed_board、boundary_c、poles 和 schedule。无封装路径的板上分析返回 `junction_c=null`。 |
| `electrothermal` | 绑定板和 `basis`，按 `tree` 或 `flows` 驱动，可再给独立 `watts`、`devices`、`fixed`、`sinks`。参见 [降压板](../output/v0.20.0/supplies/p06/request.json)、[接触电阻](../output/v0.20.0/coupons/contact/request.json)、[导热垫](../output/v0.20.0/coupons/interface/request.json) 和 [重复脉冲](../output/v0.20.0/coupons/repeat/request.json)。 |

物理树根指定 `source` 与 `return`，转换级另给 `pin, out, return`，负载给 `pin, return`。`site` 可将热源归到器件，`share=[另一器件,比例]` 拆分损耗，`through` 添加中间导体端点对。`allocate` 将转换级损耗项分给电感、电容等。`flows` 直接指定 [from,to,amps,contact_ohm] 对应的对象数组，不可与 tree 同时使用。直接驱动时压降读取 `paths`，`max_drop_v` 只统计树中的命名支路。

## 精度、增量与数据量

- `level` 表示规则、解析、集总、空间离散等层级。`trace` 绑定版本、条件、材料、板源和布线。`model_error_bound=null` 表示没有独立物理误差上限。诊断应同时读 `status`、`numeric.converged`、`scope` 和缺失项。
- `h_um`、`seed_um`、`port_diameter_um` 与 `plating_um` 控制导体建模。`thermal_um` 与 `raster_um` 分别指定热格和几何采样。`ambient_c` 与 `h_w_m2k` 定义环境。`spread=pads` 按焊盘面积分权后在各中心格注热。`fixed_rho=true` 在 `temp_c` 固定铜电阻率。`one_way=true` 单次计算不代表迭代收敛。
- 默认最多 16 轮，可调整 `rounds, damping, tol_k, tol_a, tol_w, initial_c`。`cold=true` 清除会话导体初值及网格。`numeric.reuse` 统计网格命中次数，包含同一请求的多轮复用。
- `detail=true` 获取器件热量 `loss_w`、温度、迭代历史、路径和孔段数组 [net,x_um,y_um,L1,L2,A,W]。`field=true` 返回 [位置,板温°C,注热W,导体热W]，位置为 [x_um,y_um,铜层]。`region_um`、`layer`、`offset`、`limit` 限定空间和分页。`matrix=true` 导出热网络和热容。孔段、LC 边沿与矩阵当前按整个请求返回，长任务请限制工况和周期数。
- `schedule` 的 seconds 和 scale 对固定热源分段缩放，导体热按 `current_scale` 平方变化，未给时采用 scale。`deposits=true` 输出快照，多节点可把同板同格快照各加 seconds 后作为 `mission` 数组传入。`step_s` 指定步长上限，`cycles` 指定循环数，`cycle_tol_k` 要求周期首末状态差收敛。`probe_index` 指定观测点。`samples` 为 [s,瞬时最高温°C,观测点°C]，支持 offset 和 limit。时间与场同时请求时共用分页参数，建议分别取数。
- 多目标比较沿用 `topic="pcb"`，`query.op="compare"`。下例在 p06 上执行分支重布、连接、制造和电热复算，目标均为最小化。原快照不变。供应方案的具体审查、机械、CAM、成本和敏感度由工程脚本另行核对。

```powershell
$q = Get-Content -Raw "$dir/request.json" | ConvertFrom-Json
$q.detail = $false
$q.deposits = $false
$q.field = $false
$compare = @{op="compare";candidates=@(@{reroute=@("SW")},@{reroute=@("FB")})
    objectives=@("0.rise_k","0.max_drop_v","length_um");physics=@($q)}
$compare | ConvertTo-Json -Depth 50 -Compress | & $exe pcb "$dir/source.board" -
```
