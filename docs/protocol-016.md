# system/1 接口

推荐 PowerShell 7.3 及以上版本，工作目录为仓库或便携包根目录。发布包无需安装 Rust。研发版可先运行 `cargo build --release --locked`，把下列可执行路径替换成 `target/release/aieda.exe`。

```powershell
$exe = 'dist/aieda.exe'
$p = Get-Content -Raw examples/system/controller.json | ConvertFrom-Json
& $exe system budget examples/system/controller.json
@{product=$p; op='allocate'; field='/fw'} | ConvertTo-Json -Depth 30 -Compress | & $exe system -
@{product=$p; op='export'; out='build/new-controller'} | ConvertTo-Json -Depth 30 -Compress | & $exe system -
@{product=$p; op='verify'; dir='build/new-controller'} | ConvertTo-Json -Depth 30 -Compress | & $exe system -
```

CLI 接受 `system OP FILE`、`system JSON` 和 `system -`。MCP 沿用 inspect 工具，topic 设为 system，query 是同一请求对象。product 必须是完整的 product/1 对象，不自动访问网络。下列操作共享同一编译流程，默认只返回摘要。view=full 返回完整证据，field 使用 JSON Pointer 精确读取，compare 接受上一轮摘要，只保留变化项、状态及产品摘要。status=blocked 与进程异常是不同的状态。

|操作|常用读取范围与副作用|
|---|---|
|create、inspect|/product、/ir/owner 或默认摘要。无输出目录|
|decompose、connect|/ir/modules、/ir/edges、/net/nets、/net/source|
|synthesize|/architecture，包含入选和未覆盖方案|
|allocate|/fw。reserve 可声明资源占用，例如 `[{"unit":"SPI2"},{"dma1":[6]}]`。可选 config 指向库中明确的复用方式|
|budget|/analysis/adc、/analysis/link、/analysis/power/modes/peak。按最大分项定位限制|
|solve|实际布局、布线、制造初检、回流、PI 与 Electrical IR。MCP 会话内可传 incremental=true|
|optimize|/trials 列出候选。trial 从 0 至 31，trials 为 1 至 32，默认 8。多次求解不会写回原工程|
|verify|冷启动重算。指定 dir 时另查文件清单、固件和 PCB 映射、CAM 原样回放及测试点，结果在 /delivery/evidence|
|diagnose、repair|/analysis/violations、/repair 或 /lab。修复返回分支状态及影响范围，未承担制造或实物复验|
|export|指定新的 out 目录，optimize=true 可先做多次试算。成功生成返回 review_required，工厂评审和实物验收均独立|

一次查询一套产品。要比较四路与八路，把 product 换成 expand.json，compare 填入四路摘要。量纲以字段后缀为准。显式改变工艺、参考拓扑和额定范围可能得到阻断项。顶层 reserve 只表示固件资源占用。可选 timing.min_track_us 限定最小采样窗口，timing.expected_v 为逐路稳态输入先验，用于循环顺序搜索。

## 场景与故障

```powershell
@{op='repair'; product=$p; state=@{cycles=1.5; driver_ohm=5000}; field='/repair'} | ConvertTo-Json -Depth 30 -Compress | & $exe system -
$log = Get-Content -Raw output/v0.16.0/A/scanner.json | ConvertFrom-Json
@{op='diagnose'; product=$p; capture=$log.frames; field='/lab'} | ConvertTo-Json -Depth 30 -Compress | & $exe system -
```

state 用于隔离情景分析。允许按完整状态字段覆盖物理输入、时序、引脚、DMA 表和外部观察。不能通过覆盖状态导出不一致 PCB。原始产品与现场观察不被修复器改写。repair 在恢复设计默认值后逐项尝试保留用户改动，得出包含关系下的最小回退集合，不证明全局最低货币成本。布尔字段 decoupling、return_path、coupling_clear、probe_access、case_clear 表示上游观察注入。实际检测仍须读取 ERC、物理审查、三维和夹具输出，注入通过不能证明自动检测器的灵敏度。

capture 为有序离线帧。逐帧给 seq、time_s、samples，逐样本给 channel、pad、vin、code，可附 first_code 比较首读和重读。按帧号检测缺帧，按修正序号后的时差检测时钟异常，按焊盘和标签区分顺序与交换，按各路拟合增益、共享偏移评估故障症状。至少两帧，最多 4096 帧。样本必须在稳态且电压可辨识。仅有恒定输入时 missing_fit 会增加。合成码表时间戳是逻辑扫描序号，独立稳态电平间的物理等待时间另计。原始波形仍用 [实验室接口](protocol-015.md) 读取，禁止任何实机控制。

## 复跑

```powershell
$env:AIEDA_EXE = (Resolve-Path 'dist/aieda.exe').Path
$env:AIEDA_OUT = 'build/system-replay'
python experiments/engineer_016.py
python experiments/verify_016.py
python experiments/regression_016.py
python experiments/bench_016.py
python experiments/report_016.py
```

开发脚本使用 Python、NumPy、psutil、Shapely 和 Playwright，审查页检查需要本地 Chromium 或 Edge。目录必须全新。先生成、再验证、最后出报告。遇到故障保留原目录和日志。归档包含生成时的相对目录，复验入口用 dir 重新定位 CAM。不要直接编辑证据文件或覆盖历史报告。
