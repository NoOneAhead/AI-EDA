# 0.19 电磁分析接口

命令使用 PowerShell 7。`field JSON` 计算独立模型，`physics FILE JSON` 在板上求解，`pcb FILE JSON` 生成受约束分支。`field` 和 `physics` 的最后一个参数可传 `-` 从标准输入读取一份 UTF-8 JSON，最多 8 MiB。MCP 在 `eval` 载入板源后调用 `inspect`，设 `topic=physics` 或 `topic=pcb`，`query` 与命令行 JSON 相同。所有示例频率以 Hz、时间以秒、阻抗以 Ω、厚度以 µm 输入。

```powershell
$exe = './dist/aieda.exe'
$cluster = 'output/v0.19.0/cluster/A/system.board'
$f405 = 'examples/f405.board'
& $exe physics $cluster '{"op":"emc","ground":"GND","budget_ohm":1,"hz":[1000000,10000000,100000000],"pitch_um":100,"net":"N1_ADC7","detail":true}'
& $exe physics $f405 '{"op":"path","from":"U1.PA11","to":"J1.3","pair":{"from":"U1.PA12","to":"J1.4"},"plating_um":20,"detail":true}'
& $exe physics $f405 '{"op":"path","from":"U1.PA5","to":"J4.3","series":["R2"],"plating_um":20}'
& $exe physics $cluster '{"op":"stackup","height_um":1600,"width_um":200,"target_ohm":50,"symmetric":true,"schedules":[[180,250,500,250,180],[180,250,530,250,180]],"detail":true}'
& $exe field '{"op":"section_matrix","width_um":1000,"height_um":400,"pitch_um":10,"er":3.8,"top_ground":true,"traces":[{"x_um":200,"y_um":200,"width_um":140},{"x_um":660,"y_um":200,"width_um":140}],"detail":true}'
& $exe field '{"op":"sparam","chain":[{"kind":"line","z_ohm":55,"delay_s":2e-10},{"kind":"series","r_ohm":22}],"z0":50,"hz":[1e6,1e7,1e8],"detail":true,"format":"RI"}'
& $exe field '{"op":"multiport","r_ohm":[[0.02,0],[0,0.03]],"l_h":[[1e-9,0],[0,2e-9]],"source_r_ohm":0.01,"source_l_h":1e-9,"amps":[0.02,0.01],"hz":[1e5,1e6,1e7,1e8],"refine":4,"detail":true}'
```

### 复算板上端口

```powershell
$q = (Get-Content -Raw output/v0.19.0/cluster/A/pi.json | ConvertFrom-Json).request
$q.field = $false
$q.all = $false
$q.detail = $false
$q | ConvertTo-Json -Depth 20 -Compress | & $exe physics $cluster -
```

- `fem` 要求 `h_um`。`converge` 需要 3–8 个递减的 `pitches_um`，`target` 默认 0.01，两次逐端口都低于门限且守恒通过才可停止。`rails` 目前每次限一个供电与回流域。`source`、`return`、`volts` 和 `loads` 的 `pin`、`return`、`amps` 均绑定真实焊盘。板上有孔时提供 `plating_um`。偶数 `port_diameter_um` 必须小于焊盘窄边。`transfer:true` 对不超过 32 个端口返回直流转移电阻矩阵。`matrix:true` 输出原始算子，建议仅在本地导出。
- `section_matrix` 可以定义 `layers:[{to_um,er}]`，剩余空间采用显式 `er`。默认底部接地，`ground_x_um` 和 `ground_width_um` 界定地电极。导体可选 `y_um,copper_um,etch_um,ground`。`field:true` 输出单位激励的场强。`impedance` 保留单截面、宽度间距扫描、工艺角与命中统计。`stackup` 枚举显式介质厚度表，在给定层、线宽和可选间距上比较目标。改变实际制造板必须重建板源。
- `path` 接收起止物理脚、可选 `series` 电阻序列、`mate` 邻网或 `pair` 的另一组端口，指定 `rise_s,swing_v` 估算耦合。`detail` 提供区间坐标、端口、残支和各段 RLGC。未绑定支路负载的波形须显式设置 `allow_unloaded:true`。用 `hz,z0` 请求频域响应，`time:true` 要求 5–2049 个等间隔频点、DC 起点和 `rise_s`，可指定纯电阻 `source_ohm,load_ohm` 与 `ui_s`。`response.curve` 每行为频率、回波损耗、插入损耗、弧度相位、群延迟、输入阻抗实虚对。共模项标为估计。
- `multiport` 使用互易半正定 R、L 矩阵。`caps` 为 `port,farads,esr_ohm,esl_h,mount_h`，端口从 0 编号。`refine` 控制加点轮数。只有 `extend:true` 且 `valid_to_hz` 明确更高时才向上延伸。`edge_limited` 表示最大值仍在端点。`decouple` 增加 1–10 项 `choices`，各有 `site,cost,area_mm2` 及电容字段。相同安装位互斥，支持 `space_mm2,budget,max_caps`。现有 `pdn` 继续提供外部 RL 电源的单端口瞬态。
- `emc` 需要 `ground,budget_ohm,hz`，可选 `bypass` 模型及 `net` 过滤。`impedance` 每行为频率、R、X、幅值。`dc_same_net_path` 仅代表栅格同网路径，`ac_model_available` 表示局部模型可计算。未分辨网格和无转换路径保留空读数。
- `pcb compare` 的 `candidates` 新增 `avoid:[[net,layer,x,y,diameter],…]`。仅适用于末行有 `partition` 声明的分区板。指定 `preserve`、`lock`、`objectives` 与 `physics` 可做硬检查和 Pareto 比较。参见[完整增量输入](../output/v0.19.0/incremental.json)。CLI 为预览，MCP 提交需要基准修订号。

### 模型交换

```powershell
@{op='touchstone';ports=2;text=(Get-Content -Raw output/v0.19.0/coupons/microstrip/expected.s2p);hz=@(1e8,2e8);format='MA';detail=$true} | ConvertTo-Json -Compress | & $exe field -
```

`touchstone` 接受显式 `# Hz S RI R 50` 一类选项的完整矩阵文本，端口数为 1、2、4，支持 kHz、MHz、GHz 与 RI、MA、DB。`map` 是从零编号的排列。S2P 按 S11、S21、S12、S22，S4P 全矩阵按行。`mixed_ddcc` 的输入顺序为正入、负入、正出、负出，输出为差入、差出、共入、共出。`convert:true` 在非奇异时返回 Z、Y。`format` 与 `detail:true` 输出可回读文本。`sparam` 的 `chain` 依次支持 `line,rlgc,series,shunt,stub,s2p`。限制见[数值报告](validation-019.md)。

`ibis` 接受 `text,component,pin,model,corner`，工况选 `typ,min,max`，`bias_v` 按表原生坐标插值。`detail` 提取表与夹具数据，输入文本以摘要替代。只在有权使用模型的环境中运行。没有驱动模型时可显式使用线性端接和激励。

### 查询成本和证据

`status=computed` 表示已得数值。是否满足设计目标另查 `limits`、`checks`、`constraints`。`unconverged` 会保留网格差异并返回非零 CLI 退出码。`review` 和 `review_required` 均需读原因。失败命令也可能含有可用诊断。`detail`、`field`、`matrix` 默认关闭，`batch` 最多 32 项。完整场数据可在本地按层、网或范围筛选，服务端统一分页尚未实现。大查询建议经 stdin 传入，结果保存到本地 JSON，避免把全部矩阵送入 AI 上下文。
