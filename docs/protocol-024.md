# 0.24 · 功率板协议

命令在解压目录执行。路径参数可替换为 `-`，从标准输入读 UTF-8 JSON。运行时只需要便携包内的可执行文件和数据库。仅在指定 `--out` 时写制造审查目录，目标目录必须尚不存在。

```powershell
./dist/aieda.exe hdi examples/power24/section.json
./dist/aieda.exe hdi examples/power24/C-summary.json
./dist/aieda.exe hdi examples/power24/B-search.json
./dist/aieda.exe hdi examples/power24/C-search.json
./dist/aieda.exe hdi examples/power24/F.json --out review-F
'{"op":"power_model","mpn":"CSD18540Q5B"}' | ./dist/aieda.exe hdi -
```

## 操作

| op | 输入 | 读取结果 |
|---|---|---|
| conductor | amps、length_mm、temp_c、drop_v、loss_w、available_um、stacks_um、step_um | 各厚度组合的等效截面积、所需宽度、损耗和空间可行性 |
| conductor | amps、bars、可选 h_um 和 temp_c | 并联支路组成的列表。每个支路是串联矩形或孔壁。输出各支路电阻、电流、矩阵及守恒指标 |
| power_model | mpn | 读取一个独立模型并验证校验和 |
| switching | mpn、temp_c、bus_v、gate_v、hz、basis、period、events | 分项瓦数、缺失条件、来源和适用范围 |
| power_board | text 加 plating_um，或 board。可选 conditions 或 cases、loops、reinforce | 统一铜 revision、ir、热点、最差端口、数值残差和硬限制 |
| power_optimize | text、plating_um、conditions、objective，加 candidates、design 或 variants | 逐候选结果、Pareto 集、选中项及变更，详细模式含重放结果 |
| power_open、power_query | 仅 MCP 同一进程 | 打开快照并按版本执行新工况，按需分页读取 |

`ok` 表示本次软件验证满足已有约束。没有提供工况的请求只做几何计算。检查 `error`、`results[].checks`、`numeric.converged` 和 `qualified`。没有数据的硬限制得到 unknown，不能通过验收。数值残差没有覆盖模型误差。

### 物理参数

- `text` 直接传板源全文。自定义焊盘可写为 `footprint DUAL = lands(-1000 0 800 600,1000 0 800 600)`。坐标和尺寸为整数 µm，元件坐标系按封装旋转。网络 class 指定基础宽度和间距。
- `board` 直接使用原 HDI JSON 声明。可选 solver 为 adaptive、guided 或 v22。成对换层在 coupled 项声明 transitions，起止面与交替次数必须相容。适用方向和失败证据见[回归报告](performance-024.md)。
- `reinforce.widths` 以网名为键。每项包含 width_um、max_neck_um，可选 lengths 使用从 0 开始的本网线段编号字符串映射至目标宽度。编号依赖当前布线，修改后须重新核对 tracks 和 revision。
- `reinforce.patches` 每项给出 net、layer、points 和可选 voids。各轮廓不重复末点。孔阵列 arrays 包含 net、origin、pitch、cols、rows、land 和 bore。示例见 [B](../examples/power24/B.json)。
- `conditions` 需要 basis、ambient_c、h_w_m2k、plating_um、thermal_um、h_um、port_diameter_um、seed_um 和 flows 或供电树。几何来源决定实际孔壁。flows 指明同网 from、to 和 amps。contacts 通过 port 指定外部节点代表，pins 列明每脚 id 和正值 ohm。允许多组，不允许同一引脚重复认领。
- 热源由 watts、devices、switching 分配到位号。不要将同一器件的损耗重复写入。limits 使用指标名到 min 或 max 的映射。可参照 [B 的完整搜索参数](../examples/power24/B-search.json)。
- `loops` 包含 kind 和按闭合方向排列的 paths。每段是一对同网引脚，上一段终点与下一段起点必须属于同一器件。objective 为 drop、copper、rise 或 area，area 汇总请求内全部回路，可只传目标回路。variants 需要源中有独立的 `variant = N` 行。搜索上限为 20 项增强和 8 个布局变体，另可声明 design 自动生成线宽候选。
- `detail` 默认关闭。工程文件为审查显式打开。需要电流场时在 conditions 设 flux、flux_net、flux_limit，热场用 field、offset、limit。flux 行依次是网络、层、x、y、电流密度 A/mm²、相对电位 V 和单元损耗 W。field 行给出位置、板温、热源和铜损。端口 paths 最后两列为电流和压降。

### 一次开关周期

```json
{"op":"switching","mpn":"CSD18540Q5B","temp_c":40,"bus_v":24,"gate_v":10,"hz":20000,
 "basis":"assumed external edge and current","period":[[0.5,true,3],[0.5,false,0]],
 "events":{"mode":"exclusive","amps":3,"rise_s":1.8e-8,"fall_s":1.2e-8,"gate_c":4.2e-8}}
```

事件参数单位为秒、库仑、焦耳、伏特和安培。缺失项保留 unknown 信息。板级计算还需要每个开关对应的 driver。若使用 qrr_c，需要唯一 recovery_owner。inclusive 模式必须提供开通、关断能量以及匹配测试条件，详见[能量归属](architecture-024.md)。

### MCP 增量查询

工具沿用 `inspect`。把 C-summary.json 最外层 op 改成 power_open，作为 arguments.query 传入，arguments.topic 取 hdi。保留响应的 revision。随后同一会话可发送以下参数对象，读取前三段 BUS 铜线。

```json
{"topic":"hdi","query":{"op":"power_query","revision":"<上次返回的完整摘要>","view":"tracks","net":"BUS","limit":3}}
```

查询新工况时传完整 conditions，可批量传 cases。指定 view 时只允许单工况。可用 tracks、barrels、sharing、paths、switches、loss_w、loops、flux 和 field。tracks、barrels、flux 支持按网过滤。列表默认取 16 条，上限 512 条，支持 offset，available 表示已生成集合的条数。开关和损耗字典按位号返回。请求 loops 视图也需带上回路声明。几何修改必须再次 power_open，跨版本查询会收到 E_CONFLICT。增量复算不继承被省略的工况，避免把旧负载误用到新设计。
