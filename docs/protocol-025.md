# 0.25 · 离线物理请求

## 一次性请求

便携包根目录运行 `./dist/aieda.exe hdi <文件.json>`，或通过 `hdi -` 输入一个 UTF-8 JSON 对象。源码构建替换为 target/release/aieda.exe。板的 text 字段使用[既有板级 DSL](protocol-024.md)，物理量默认 SI，摄氏温度、µm 和表格单位见字段名。完整声明在 [examples/pulse25](../examples/pulse25)。A 和 F 是验证清单，D 是功率板复算输入，B 和 C 可直接执行 dpt。

```powershell
'{"op":"dynamic_curve","mpn":"CSD18540Q5B","curve":"coss","x":30}' | .\dist\aieda.exe hdi -
'{"op":"peec","radius_m":0.0001,"panel_m":0.00005,"basis_m":[[[0,0,0],[0.01,0,0]],[[0.01,0.002,0],[0,0.002,0]]]}' | .\dist\aieda.exe hdi -
'{"op":"switch_thermal","mpn":"CSD18540Q5B","case_c":65,"periodic":true,"dwell_s_w":[[0.000001,5],[0.000049,0]],"detail":true}' | .\dist\aieda.exe hdi -
.\dist\aieda.exe hdi examples/pulse25/B.json
```

| op | 关键输入 | 结果与限制 |
|---|---|---|
| dynamic_model | mpn、temp_c、vds、vgs、r_scale | 摘要、典型值、导数、端电容、Qoss/Eoss、摘要哈希与缺项。detail 返回整条记录 |
| dynamic_curve | mpn、curve、x | 原曲线坐标单位。越界 inside=false、y=null。用 detail 获取条件和原始点 |
| peec | C 的 text、loops、switch_net、reference 或独立 basis_m | radius_m、panel_m 控制积分，skin_hz 控制筛查。独立平板输入 area_m2、gap_m、er，同轴输入 radius_m、outer_m、er。板模式 detail 返回分段及交叠 |
| pulse_deck | 同 dpt | 电路元件、模型摘要及线路参数。用于追踪物理映射 |
| pulse_mna | parts、step_s、stop_s、method | 通用瞬态。detail 启用时间序列 |
| dpt | [B 夹具](../examples/pulse25/B.json)或 [C 板](../examples/pulse25/C.json) | 默认摘要，detail=true 输出电路、事件、频谱和完整波形。C 文件显式打开 detail |
| switch_thermal | mpn、case_c、dwell_s_w | 每行持续秒数和功率 W。periodic 求固定周期，详情给分段端点。缺少壳温返回 null |
| power_optimize | dynamic=true、candidates、limits、minimize | [完整声明](../examples/pulse25/optimization.json)保留 trials、违反项和热迭代。最多 64 个候选，workers 默认 3、最多 8。索引从 0 开始，先取非支配解再最小化第一目标 |

## 直接组装电路

```json
{
  "op":"pulse_mna","method":"trbdf2","step_s":0.00001,"stop_s":0.0005,
  "rtol":0.001,"atol":0.00001,"detail":true,
  "parts":[
    {"id":"in","type":"V","p":"a","n":"0","pwl":[[0,0],[1e-6,1]]},
    {"id":"r","type":"R","p":"a","n":"b","value":1000},
    {"id":"c","type":"C","p":"b","n":"0","value":1e-7}
  ]
}
```

元件 id 唯一。R、C、L 用正 value，V、I 用 value 或从零时刻开始的 pwl。G 和 E 用 cp、cn 和增益 value。S 用 cp、cn、ron、roff、threshold、slope_v。D 用 is、vt。CQ 用 cv 数组，每行电压和正微分电容。K 用 a、b 指向两个 L 的 id，value 为带符号耦合系数，不能再给两个线圈重复加同一互感。channel、body 和 drive 的使用见 pulse_deck。method 可取 be、trap、trbdf2，默认 trap。step_s 是上界，min_s 是拒步下界。max_steps 默认 50000，受 250000 步和状态存储上限双重约束。

## 会话查询

MCP 经现有 tools/call 调用 inspect，arguments 为 `{"topic":"hdi","query":{...}}`。把 B 或 C 的完整输入复制到 query，将 op 改为 pulse_open。保存响应 key，随后在同一进程中用如下 query 读取。

```json
{"op":"pulse_read","key":"替换成响应键","view":"wave","from":1.3e-6,"to":1.46e-6,"stride":5,"limit":3}
```

wave 用秒，spectrum 用 Hz，两端均包含。offset 相对过滤后的首行，下一次传回 next，保留窗口和 stride。parts 和 sections 分页读取等效电路及铜分段。limit 默认 8、上限 1024。events、metrics、numeric 直接取对象。错键返回 E_CONFLICT，缺快照为 E_SNAPSHOT。小上下文优先按指标查异常，再读 1 至 3 行窗口。波形抽点用于预览，计算极值、微分和积分需使用全分辨率数据。

numeric.converged 反映积分，outside_rating 记录本批器件 60 V 漏源及 ±20 V 栅压筛查。完整边沿与额定检查共同决定 dpt 的 ok。即使 ok=false 也可能有可复核波形。qualified 始终为 false。E_STEP、奇异矩阵、预算耗尽应保留原请求并核查拓扑和时尺度。不要把缺失指标当作零。
