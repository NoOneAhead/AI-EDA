# v0.21 · 器件 CLI、MCP 和本地资料导入

## 离线运行

在解压目录用 PowerShell 7 执行。传入 `-` 从标准输入读取一份 UTF-8 JSON。`component` 复用旧知识接口，旧操作如 `get` 与 `explain_parameter` 仍然可用。

```powershell
$exe = ".\dist\aieda.exe"
'{"op":"audit"}' | & $exe component -
'{"op":"search","mpn":"LMR54410DBVR","limit":1}' | & $exe component -
'{"op":"inspect","mpn":"LMR54410DBVR","field":"contract"}' | & $exe component -
'{"op":"qualify","mpn":"TPS7A2033PDBVR","field":"synthesis"}' | & $exe component -
'{"op":"evidence","mpn":"LMR54410DBVR","field":"high_ohm"}' | & $exe component -
'{"op":"quantity","text":"220 mΩ at 25°C"}' | & $exe component -
'{"op":"quantity","text":"10 µF ±10%","unit":"F","positive":true}' | & $exe component -
'{"op":"quantity","text":"3.3 V +2%/-1%"}' | & $exe component -
'{"op":"quantity","text":"[2.5 V,3.6 V)"}' | & $exe component -
'{"op":"search","category":"sync","where":[{"key":"rated_a","unit":"A","min":"1 A"}]}' | & $exe component -
'{"op":"search","category":"resistor","where":[{"key":"r_ohm","unit":"Ohm","min":"10 kOhm","max":"10.5 kOhm"}],"pareto":[{"key":"rated_w","unit":"W","direction":"max"},{"key":"height","unit":"m","direction":"min"}],"limit":2}' | & $exe component -
'{"op":"search","mpn":"TLV75533PDBVR","curve":{"name":"dropout","condition":"3.3 V option; Cin=Cout=1 uF; Tj=25 C","x":"250 mA","max":"100 mV"}}' | & $exe component -
'{"op":"curve","mpn":"TLV75533PDBVR","id":"TLV755P-5-13-3","x":"250 mA"}' | & $exe component -
'{"op":"compare","mpn":"C2012X5R1A106K085AB","other":"CL21A106KPFNNNE"}' | & $exe component -
'{"op":"impact","mpn":"C2012X5R1A106K085AB"}' | & $exe component -
Get-Content -Raw examples/component21/buck.json | & $exe field - | ConvertFrom-Json | Select-Object selected,metrics,stress,unknown
```

MCP 保留 `inspect` 工具。完成初始化后，发送一行 JSON-RPC。

```json
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"inspect","arguments":{"topic":"component","query":{"op":"missing","mpn":"IHLP2525CZER100M11"}}}}
```

| 请求 | 返回与边界 |
|---|---|
| search | 精确 maker、mpn、category、family、package、lifecycle、dataset、alias、function、capability 加 status 或 terms 全文检索。大曲线目录优先用 search 或 field |
| inspect | 单个型号或 uid 通过 mpn 键传入。field 取一个顶层字段，detail 读取全部。若带 revision，过期则返回 E_REVISION |
| quantity | 规范化工程单位与数值区间，支持 ppm、dB、温度、continuous、peak、RMS、typical。at 与 under 后的工况或结构化 condition 作为限定信息保留。无隐式 RMS 与峰值换算 |
| where | 每项由 key、规范单位和 gt/lt/min/max/eq、condition、kind、guaranteed 组成。数字用原 SI 单位，字符串可含前缀。无保证值时不把典型值升格。工况是精确匹配 |
| pareto | 指定最多六个目标，缺目标值的候选被排除。在最多 1000 个按 MPN 排序的初筛结果上比较。limit 默认 5，最大 100。留意截断，先缩窄检索范围 |
| curve | 按曲线 ID 返回数据。给 x 在原图坐标内分段插值，拒绝超范围、保证值请求和错工况。用 search 的 curve 子句时应明确 condition，否则只选择该名称的首条曲线 |
| qualify / missing | 各用途状态、约束和缺口。不能用 search 资格推导设计或采购通过 |
| evidence / verify | 前者给出观察量和来源，后者核对已存在的设备、电气投影摘要。verify 不验证模型物理精度 |
| compare / alternatives | 初筛引脚、焊盘、功能、模型及供应变化。电气、热及机械等未确认项为 null，直接替换永不自动批准 |
| impact | 最多 500 个归档引用及失效范围。新工程还应核查自身 report.inputs |
| audit / validate | 读库摘要与 SQLite 完整性。未知、过期、损坏、越界和不支持分别处理 |

单位与条件示例及期望值见 [定向用例](../examples/component21/oracles.json)。运行时不会执行工程文件中包含的文档命令。

## 导入层

Python 3.11+ 为可选工具。PDF 使用 PyMuPDF。OCR 需要本地 Tesseract 数据。查阅资料前确认使用权限。只读本地文件，明确选择页码、区域和要提取的字段。示例路径中的原始资料须另行提供。可核对 [导入表](../knowledge/data21/intake.json) 的 URL、文件名、修订和摘要。

```powershell
$env:AIEDA_LIBRARY = (Resolve-Path library).Path
$env:AIEDA_EXE = (Resolve-Path dist/aieda.exe).Path
$pdf = "build/k21/raw/lmr54410.pdf"
python knowledge/doc21.py $pdf '{"op":"inspect","pages":[3,4],"geometry":true,"image":true}'
python knowledge/doc21.py $pdf '{"op":"inspect","pages":[4,5],"text":"VIN"}'
python knowledge/doc21.py $pdf '{"op":"tables","pages":[3,4]}'
$recipe = (Get-Content -Raw knowledge/data21/intake.json | ConvertFrom-Json)[0]
@{op="conditions";recipe=$recipe;field="high_ohm";pages=@(5)} | ConvertTo-Json -Depth 30 | python knowledge/doc21.py $pdf -
@{op="extract";recipe=$recipe} | ConvertTo-Json -Depth 30 | python knowledge/doc21.py $pdf -
python knowledge/views21.py LMR54410DBVR --out build/review-lmr --level 2 --overlay knowledge/data21/oracles_holdout.json
python knowledge/component21.py migrate
python knowledge/component21.py build --index build/sandbox/index.sqlite
python knowledge/component21.py validate --index build/sandbox/index.sqlite
```

- Document IR 包括内容摘要、页码与行、表格、可选文字坐标、图像和向量信息、链接。`pages` 从 1 开始，`bbox` 为 PDF 左上原点的点坐标。`detail:true` 请求细节。复制带表头的跨页表会尝试拼接，仍需审查。扫描页无可靠文字时保留未知。文件上限 80 MB。
- `section` 与 `text` 限定原文。`op:"compare"` 加 `other` 比较两个文件的文本。`pins` 读取 `table` 的列映射，物理重复端点保留，重复行需显式允许合并。底视图需先做独立变换。`package`、`conditions`、`missing` 和 `conflicts` 以可信 recipe 查几何、证据、缺失与多重匹配。它们不自动裁决不同厂商的语义矛盾。
- `draft` 提交 field、origin、confidence、document、page、text 及补充值。origin 区分 manufacturer 和 inferred，片段须唯一定位，返回 eligible=false。`batch` 的文件为本地受信任 JSON 任务数组，每项带 file 和查询。每项单独写入 build/drafts21，保留失败原因并复用内容缓存。文档不能充当任务配置。
- `curves` 接受坐标框、页、轴、图例及路径规则。`python knowledge/plots21.py` 重放三份本地原版文件和像素叠加，仅在 build 目录写入含原图的局部审查图。CSV、HTML、TXT 与 JSON 可用于事实和表格，IBIS 与 Touchstone 提取绑定信息。原生曲线优先，栅格需要人工标定。
- 将草稿与独立预期分开复核。`python knowledge/component21.py update --index build/sandbox/index.sqlite --record record.json --review review.json --previous 旧修订摘要` 写入单条已复核数据。新条目省略 previous。批量时可将经审查的 parts*.json、review.json 等放入独立目录，使用 `build --source 路径 --index 新文件`。严禁把未复核草稿直接写入发行库。
- 应用新库时先解压到独立目录，校验发布摘要，设置 `$env:AIEDA_COMPONENTS = (Resolve-Path 目录/library/components/index.sqlite).Path`，运行 `audit` 和目标工程回归。清除该变量可恢复便携包默认数据。历史库仍由 AIEDA_LIBRARY 或便携目录提供。

参阅 [架构](architecture-021.md)、[工程结论](boards-021.md) 和 [复现实验](validation-021.md)。
