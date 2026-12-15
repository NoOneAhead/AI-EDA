# 0.30 · 可复现的电路与 PCB 复核

Windows x64 程序 SHA-256 为 `061cd060c1e099d8909b45e1f0aa5dbb88d2f95141633a7963813d5fe9c6e3d4`。对照版为 [v0.29.0](https://github.com/NoOneAhead/AI-EDA/tree/8b6e966673aed82343b316f953242a9fe07dc939)。[汇总](../output/v0.30.0/validation.json)保留试验文件摘要、设备状态、会话统计和布局结果。机器时延随环境变化。详细运行文件在本地生成，不随便携包分发。

## 电路约束输入

`hdi` 接受 `{"op":"passive_brief","text":"…"}`，示例见 [brief.json](../examples/acceptance/brief.json)。以中文逗号、句号、分号、英文逗号、分号或换行分句。所有分句都必须被识别。未知约束、缺量、量纲不合或相互矛盾分别报告错误。同一频点取交集。可用 `detail=true` 取回标准化约束、物料证据、EIR、板源和尝试记录。输入摘要绑定请求，池摘要绑定解析后的搜索空间。显式传入 `pool` 可代替[默认八个搜索值](../library/selection/brief.json)。额定数据取自器件库。

- 板框如“板框28mm×19mm”，层数如“双层板”。每个尺寸都须带单位。
- 电气工况如“输入峰值3.3V，源阻抗50Ω，负载1兆欧”。信号源和负载在测试夹具侧，板上有三个测试端口。
- 目标如“在100Hz时增益0.90至1.03，100千赫兹增益0到0.05”或“直流增益0.47至0.53”。增益是负载电压相对理想驱动电压的幅值比，可在每个端点分别使用 dB。
- 限制如“最多3个元件，最多2个过孔，走线总长不超过80毫米”。元件数只计网络中的 R、C。JSON 的 `budget` 和 `keep` 控制电路枚举上限和送往实际布线的方案数。

先搜索至多一个内部节点的简单图，逐频计算标称和全部容差端点。按拓扑保留电气裕量高的参数组合，按实际过孔、线长和电气排序选出通过布线和回读的候选。未穷尽器件目录、所有同构图的物理布局或连续容差区间。预算内无解不能证明物理不可行。当前仅覆盖理想线性 RC、离散频点与所列应力。未包含实际铜阻、偏压曲线、温漂或联合频谱。使用 [独立脚本](../experiments/brief_030.py) 从板源重建节点和元件，用 NumPy 求解导纳矩阵。检查增益、容差、额定、归一化裕量和回读，另拒绝 4 项反例。

|需求|枚举组合|电气通过|可行拓扑|标称与端点复算数|板上线长 mm|请求 / 摘要字节|
|---|---:|---:|---:|---:|---:|---:|
|低通|3200|108|18|18|10.4|232 / 1176|
|高通|128|10|4|10|7.2|211 / 1131|
|直流分压|128|4|1|5|8.8|170 / 1088|

三块板的原理图、可编辑板源及制造资料均生成，零过孔，未输入坐标或走线。增益最大绝对差 1.11×10⁻¹⁶，反映相同模型的数值一致性。三个例子均为公开开发用例，不参与独立工程计分。

## 路由、布局和实物证据缺口

35 块固定阵列每档 6220/6220。与前版逐项比对 70 份输入和求出的走线摘要，完全相同。两档分别共展开 1,851,716 和 2,665,069 个节点，线长 39,773,102 和 39,516,822 µm，过孔 6236 和 6248。独立几何检查包含断路、短路和重复路由注入。额外 8 项共 2179 网全通。新增[固定引脚](endpoints-030.md)组保留 1 条未通，5 组历史 C 板由独立 CAM 解析器复查。

[反馈式布局](feedback-030.md)两次冷启动核对 10 个输入，全部可布，8 个目标改善，2 个保留原解。G26 功率板参考投影中断从 91 降至 58，控制板 38 段未改善。候选重布消耗完整预算。保留网络的检查单独执行。

[器件复核](device-030.md)的 177 项中，173 项有身份依据，115 项有映射，83 项核实指定参数，152 项通过支持范围内的封装几何。每一轴剩余项目均未知。全数缺工作应力证据。27 个封装修订后双板 CAM、629 必连、17 NC 及 20 组板间连接软件检查通过。跨版本故障结果保持，四组各 513 条、历史断言 1585 项。1080 工况中仅 266 联合满足，原失效未消除。本轮没有采购、送厂、实测或认证。独立保留题未揭盲。

## 成本和复验

同机同时进行编译和工程复核，以下仅记录观察值，不作版本加速结论。两档独立进程耗时求和 2.673 / 3.359 秒，采样 CPU 1.813 / 2.734 秒，折合单核约 68% / 81%，峰值工作集 28.77 / 29.12 MiB。短进程可能漏采。64、256 网 MCP 修改各保留 63、255 网，单次内核修改对比完整重算为 8.003 / 7.901 ms 和 54.325 / 297.128 ms。小板增量更慢。局部查询内核中位数均为 8 µs，126 B 请求，响应中位数分别 870、1023 B。详情读取另计。CLI 无模型调用，未统计外层 Agent Token 或完整工程交互轮数。

按 [0.29 环境](validation-029.md) 设置开发依赖及 `AIEDA_028`。在仓库根目录运行以下命令，正式复验对同一源树执行，保留前版程序。Windows 便携使用无需开发依赖。

```powershell
cargo fmt --all -- --check
cargo clippy --locked --all-targets -- -D warnings
cargo build --locked --release --target-dir build/s29/prod
$env:AIEDA_LIBRARY = (Resolve-Path library).Path
$env:AIEDA_EXE = (Resolve-Path build/s29/prod/release/aieda.exe).Path
$env:CHECK29 = 'build/s30/replay'
$env:ENDPOINTS30_OUT = 'build/s30/results'
$env:PYTHONPATH = (Resolve-Path experiments).Path + ';' + $env:PYTHONPATH
New-Item -ItemType Directory -Force build/s30/results,build/s30/replay,build/s29 | Out-Null
cargo test --locked *>build/s30/debug.log
cargo test --locked --release --target-dir build/s29/prod *>build/s30/release.log
python experiments/brief_030.py
python -c "from verify_029 import design; design()"
python experiments/endpoints_030.py
python experiments/feedback_030.py --exe $env:AIEDA_EXE --baseline build/s29/ship.exe --out build/s30/results/feedback.json
python experiments/device_030.py --system --out build/s30/results/parts
python experiments/catalog_029.py --system --out build/s30/selection
python experiments/cam_029.py build/s30/selection/candidate.json
python experiments/acceptance_029.py inject new
python experiments/transfer_029.py
python experiments/session_029.py new
python experiments/history_029.py
python experiments/holdout_v1.py check
python experiments/holdout_v1.py self-test
python experiments/verify_030.py
```

历史拆线门限实验默认忽略。另执行 `python experiments/routing_029.py prepare` 后运行 `cargo test --release --locked --bin aieda legacy_gate_ablation -- --ignored`。打包前设 `AIEDA_PACKAGE_EXE` 指向已测 PE，运行 `python experiments/portable.py`。
