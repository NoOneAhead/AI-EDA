# 0.6.0 电路 DSL、CLI 和 MCP

Windows PowerShell 7 示例从便携包根目录执行。源码构建可直接用 `target/release/aieda.exe`。旧 `analyze FILE` 继续报告物理拥塞，电气语义由 `sim` 或 `simulate` 的 `op` 选择。源文件位置可为 `-`，从 stdin 读 UTF-8。最大 128 KiB。

```powershell
$exe = '.\dist\aieda.exe'
& $exe sim examples/divider.circuit
& $exe sim examples/rc.circuit '{"op":"ac","start":"1Hz","stop":"10kHz","points":501,"out":"out","in":"in","current":"Vin","zout":true}'
& $exe sim examples/conditioner.board '{"op":"dc","select":["v:ADC","v:REF","w:U1"]}'
& $exe sim examples/stm32.board '{"op":"review","conditions":{"loads":{"V33":0.04},"bus_f":"100pF","rise_max_s":"300ns"}}'
& $exe sim examples/conditioner.board '{"op":"ir"}'
& $exe sim examples/filter.board '{"op":"ac","ground":"GND","scope":{"ids":["R1","C1"],"boundary":[["V","V","IN1","GND",0,{"ac":1}]]},"in":"IN1","out":"OUT1","start":1,"stop":100000}'
& $exe simout examples/rc.circuit '{"op":"tran","stop":"8ms","step":"2us","out":"out","method":"trap","final_v":1}' run-rc
& $exe simcheck run-rc
```

这组命令包含两个边界示例。STM32 的 300 ns 请求会返回退出码 1 和两条上升时间失败，可据此反解上拉阻值。旧 filter 板的局部滤波器可计算高端截止频率约 1591 Hz，但整板 ERC 仍是 unmodeled，因此顶层返回 unknown。后文铜路径示例返回 warning，表示结果属于几何近似。

无查询时，电路取文件 `analysis` 或 DC，板取 review。显式查询替代默认请求。`dc / measure / analyze` 使用工作点，`select` 限制指标，`checks` 对未选出的指标也执行。`v:节点`、`i:支路`、`w:支路`、`drop_v:支路`、`supply_a:支路`、`headroom_v:支路` 单位由字段指定。`detail=true` 返回逐项依据、目标、范围、余量和修改建议。`matrix=true` 请求最后一个方程系统，每个稀疏项为列号、实部、虚部。`waveform=true` 获取数值样本。默认只附越界检查。

`tran` 需要 `out, step, stop`，可选 `current, method=be|trap, lte, threshold_v, final_v, low_v, high_v, settle_fraction`。源的 `wave` 支持 step 的 high、pulse 的 high/width/period、sine 的 amplitude/frequency、pwl 的 points 数组。`delay` 默认 0，低值或直流偏置默认取 value。`ac` 需要 out/start/stop，points 默认 101。`phase_deg` 指定交流激励相位。`ir / explain` 用于查看绑定，`scope` 用于子图，见 [IR](ir-060.md)。

```powershell
& $exe sim examples/divider.circuit '{"op":"corner","metric":"v:out","vary":{"R1":[14850,15150],"R2":[9900,10100]},"bounds":[1.95,2.05]}'
& $exe sim examples/divider.circuit '{"op":"monte_carlo","metric":"v:out","vary":{"R1":{"nominal":15000,"tolerance":0.01},"Vin":[4.9,5.1]},"samples":200,"seed":42,"workers":2,"analysis":{"op":"dc","checks":[{"metric":"v:out","min":1.95,"max":2.05}]}}'
& $exe synthesize '{"goal":"divider","vin":5,"target":2,"max_a":"200uA","prefer":"power"}'
& $exe synthesize '{"goal":"rc","target":"1kHz","series":"E24","capacitors":["10nF","100nF"],"relative":0.05}'
& $exe synthesize '{"goal":"i2c","vin":3.3,"bus_f":"100pF","vol_v":0.4,"iol_a":"3mA","rise_max_s":"300ns","prefer":"margin"}'
& $exe optimize '{"goal":"ldo","candidates":["TLV75533PDBVR"],"vin_min":4.75,"vin_max":5.25,"load":0.05,"max_w":0.2,"target":3.3}'
& $exe sim examples/coupon8.board '{"op":"pcb","material":"Cu","temp_c":25,"rho20":1.724e-8,"alpha":0.00393,"plating_um":20,"net":"V","from":"B1.1","loads":{"B2.1":0.01},"detail":true}'
```

`sweep / worst` 穷举给定离散列表的笛卡尔积，`corner` 仅取每轴两端，`sensitivity` 在基准点逐轴比较端点，`monte_carlo` 使用固定种子 64 位线性同余序列，独立均匀抽样。最多 16 轴、4096 点、8 个工作线程。`failed` 为 analysis 检查或 bounds 越界的样本数，`invalid` 为无法求解数，`bounds` 另算整组极值余量。分位数取排序后最接近的样本点。`set`、`vary` 可按 ID 或 ID.字段指定，例如 `C6.esr`、`C6.bias_factor` 和 `temp_c`。扫描不会自动读取标称容差。

反解 `synthesize / optimize` 用 `resistors` 离散列表或 E12/E24 与 `min_r/max_r`，`capacitors` 显式列出。`stock` 为 MPN 数组，`cost` 按 MPN 指定自定义代价，默认匹配库存 0、无匹配 1。`prefer` 可为 error/cost/power/margin，先取非支配集再排序。`relative` 控制目标相对误差。分压目标是无负载值，RC 目标是单级极点，开漏目标校核下拉和上升，LDO 只筛选有输入范围及行为模型的明确候选。

## 常驻 MCP

继续用 `aieda mcp`，一行一个 JSON-RPC 请求。在原有六个工具中增加 `inspect` 的 `topic=electrical`，其 `query` 与 CLI 共用分析字段。以下三行是连续调用的 `arguments`。PCB 版本 `rev` 与电气实验室 `lab_rev` 相互独立。

```json
{"topic":"electrical","query":{"circuit":{"parts":[["V","V","p","0",5],["A","R","p","o",10000],["B","R","o","0",10000]]},"base":0,"commit":true,"select":["v:o"]}}
{"topic":"electrical","query":{"base":1,"synthesize":{"goal":"divider","vin":5,"target":2,"resistors":[10000,15000]},"map":{"R1":"A","R2":"B"},"checks":[{"metric":"v:o","min":1.95,"max":2.05}],"select":["v:o"],"compare":true,"commit":true}}
{"topic":"electrical","query":{"base":2,"op":"rollback"}}
```

`set` 也可直接提交参数。`compare=true` 对已提交基准返回数值变化。`commit` 默认 false，写入要求当前 `base`，未通过不更改已提交状态。LDO 换型涉及引脚重映射，使用板级器件补丁。`board=true` 请求当前物理设计，`op=pcb` 直接使用当前已求解的几何。板级 `eval` 可附 `electrical:{"op":"dc","checks":[...]}`，在候选完成物理检查后执行电气门禁。条件不符则 `committed=false`。若用 `preview` 或 `branch`，原先的预检或分支语义仍生效。`inspect topic=space` 新增 `query={"op":"alternatives","part":"R1","at_um":[14500,17500],"trials":12}`。只报告经过编辑验证的替代位置。

## 状态约定

求解状态包含 pass、warning、fail、unknown、unsupported、unconverged。`ir` 表示已提取，`restored` 表示已回滚。命令参数错误仍使用原有 `error` 协议。MCP 每次附 `rev` 和 `us`。必须读取 `status`，不能仅以进程返回码或 JSON-RPC 传输成功判断。`simcheck` 的 pass 指同版重算文件相同，实际分析状态在 `analysis_status`。条件提交只接受分析 pass。
