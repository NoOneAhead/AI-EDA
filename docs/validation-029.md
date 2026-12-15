# 0.29 工程证据及复现

仅评估离线软件。历史版本 [e688a1f](https://github.com/NoOneAhead/AI-EDA/tree/e688a1f4ca2a7b82a748e2addc3ef84ec8b31627) 的 Windows x64 程序 SHA-256 为 `81452166325bf9f010babbf0465a18b341932aeef301993deea6c7aad2fcd1b0`。本版程序为 `995fa570fa8ddbbe2827455232c06b203ddff64ed259c1ac2819b6cfda95d534`。软件及各项证据摘要见 [清单](../output/v0.29.0/inventory.json)。更换编译器或硬件后以本机实测为准。

## 阵列布线

从历史生成器重建 35 板、两档共 70 份输入，逐份比对 SHA-256 和板键。逐网从原焊盘坐标、层、过孔及走线重新建图，独立使用 Shapely 的空间树和几何距离核验异网间距、板边、非金属化孔、探点、连通及孤铜。注入断路、短路及重复网均被拒绝。该检查只处理本组圆形焊盘和全孔环，不能替代完整制造 DRC。

|每网预算|整板|连通网|联合搜索展开|线长 mm|过孔|采样峰值 MiB|
|---|---:|---:|---:|---:|---:|---:|
|旧 1200|26/35|5902/6220|1,759,627|35586.982|6892|15.97|
|新 1200|35/35|6220/6220|1,851,716|39773.102|6236|27.02|
|旧 20000|28/35|6021/6220|10,015,516|35736.444|7015|16.38|
|新 20000|35/35|6220/6220|2,665,069|39516.822|6248|27.01|

旧版失败板的线长只计已完成的网络。比较高预算下两版均通过的 28 板，铜长 24196.816 → 24264.416 mm，增加 0.28%，过孔 4777 → 4310，减少 9.78%。本版的联合图以网络数乘原预算作为板级上限，展开单位与单网迷宫搜索不同。两档内存均有增加。另见[门限消融和 guided](routing-029.md)、[基线](../output/v0.29.0/base.json)、[候选](../output/v0.29.0/new.json)。

新增[八组变形](../output/v0.29.0/transfer.json)改变器件标识、球距、插入顺序、缺球、方向、板面和位置，旧版 0/8 板、1917/2179 网，新版 8/8 板、2179/2179 网。首次开发版本仍有一个错位阵列仅 118/144，分轴聚类估计节距后复验全通。该组已经用于调试，禁止计入独立盲测。

## 电路到 PCB

`hdi` 新增 `passive_design`。输入见[最小示例](../examples/acceptance/passive.json)。`max_parts` 限制无源元件数量，`budget` 限制枚举次数，`keep` 指定参与物理复验的拓扑个数。候选先经过直流或单频点增益检查、端点公差组合、器件损耗、角色 ERC 及 Electrical IR 复算。每种拓扑再比较默认和图引导布局，依据 `pcb.max_vias` 和 `pcb.max_length_um` 淘汰不合要求的解。对生成的铜及钻孔做内存回读，按过孔、总长度、电气排名依次择优。可通过 `detail=true` 获取 `design.text`、`design.eir`、候选得分及逐项失败原因。CLI 的 `--out` 只接受新目录。

[试验结果](../output/v0.29.0/design.json)中 416 个组合有 9 个通过，分属 6 种拓扑。12 个布局候选均满足示例上限，选中两件 RC、3 网、7 焊盘、9000 µm 和零过孔。原理图与板源由同一连接模型输出。独立回读确认声明的制造子集满足规则。破坏 Gerber 后回读失败，限定总长仅 1 µm 时无解且不写目录。三处端口为板上测试焊盘。源与负载为板外边界。离散频点及公差端点不足以证明连续频带、所有器差、直流偏压、老化、温升和实物表现。

[布局对照](placement-029.md)保留失利项。原始 [G26 输入](../output/v0.28.0/G/trials/bank4/system.json) 在旧程序中触发 CBUS4 无合法位置。局部重排后双板通过几何及连接契约，独立解析 34 份导出文件中的铜、钻孔、阻焊、钢网及贴装，检查 635 个必连端点、17 个 NC 和 20 对板间映射，见[回读记录](../output/v0.29.0/bank4.json)。

[选型对照](catalog-029.md)保留旧 77 行口径，另有 6 颗含电压后缀的电容。F 修订板 83 项有名义候选，采用更新焊盘后[重新布线和回读](../output/v0.29.0/remapped.json)覆盖 629 必连、17 NC、20 对接。其中直接从 Component IR 索引读到 42 项布局或综合资格受限。逐一反查补充库料号后又发现 4 项，共 46 项受限、16 项在原索引中查无记录，见[完整交叉核对](../output/v0.29.0/selection.json)。94 项仅保留原值。**实物封装复核失败**。其中 OREG 在原板沿用 5 mm 孔距，[Panasonic EEUFR1E470](https://na.industrial.panasonic.com/products/capacitors/aluminum-electrolytic-capacitors/lineup/aluminum-electrolytic-capacitors-radial-lead-type/series/83367/model/83711) 标称脚距 2 mm。制造图与板源一致仍会复制设计错误。暂不批准生产。未采购、送厂、上电或认证。

## 会话和验证成本

对每份只读摘要从保留的几何快照直接投影，版本摘要编码保持不变。两次索引比较实际走线，保留位移、过孔、探点及层变化。测试覆盖过期版本、非法移动、锁定、预览、局部修复、冷算连通和撤销后的原始路线。64 网、256 网分别复用 63、255。每板 52 次摘要查询，保持请求 126 B，响应最大 1024 B。完整 JSON-RPC 往返 P50 在 64 网为 702.55 → 45.30 µs，在 256 网为 5044.45 → 60.75 µs。旧版及新版的 P95、最大值和全部事务见[旧版](../output/v0.29.0/mcp-base.json)、[新版](../output/v0.29.0/mcp-new.json)。常规设计示例 JSON 为 1011 B，不含 MCP 包装。PE 体积由 12,956,672 增至 13,283,328 B。

16 逻辑 CPU、31.8 GiB 内存，同机、同一脚本顺序复跑。计时期间另有编译任务，单轮 CPU 和内存采样可能遗漏短进程，不作普遍速度保证。未计量完整硬件项目所需模型 Token 或 AI 调用，不以 JSON 字节代替。历史 1,486 文件逐项校验，1,585 个断言复跑。厚铜原始 1080 个采样仅 266 个联合通过，F、F 修订、F 追加与 G 各保留 513 个动态故障结果。硬件验收失败和未知条件见[历史复验](../output/v0.29.0/history.json)。独立工程评分另按[验收批次](holdout-029.md)管理。

## 开发复验

在源码根目录使用 PowerShell 7、Rust stable、Python 3.11+、NumPy、SciPy、Shapely 2 和 psutil。便携包只需 Windows x64。旧程序取自私库 v0.28.0，放在 `build/s29/base.exe`。每条命令失败即停。所有中间结果留在 build 下。

```powershell
$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true
New-Item -ItemType Directory -Force build/s29 | Out-Null
$env:AIEDA_LIBRARY = Join-Path $PWD "library"
$env:AIEDA_028 = Join-Path $PWD "build/s29/base.exe"
$env:AIEDA_EXE = Join-Path $PWD "build/s29/prod/release/aieda.exe"
$env:AIEDA_PACKAGE_EXE = $env:AIEDA_EXE
$env:PYTHONUTF8 = "1"
cargo fmt --all --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked -j 4 *> build/s29/debug-final.log
cargo build --release --locked -j 5 --target-dir build/s29/prod
cargo test --release --locked -j 4 --target-dir build/s29/prod *> build/s29/release.log
python experiments/routing_029.py prepare
cargo test --release --locked --target-dir build/s29/prod --bin aieda legacy_gate_ablation -- --ignored *> build/s29/ablation.log
python experiments/verify_029.py
python -B experiments/holdout_v1.py check
python -B experiments/holdout_v1.py self-test
python experiments/portable.py
```

`verify_029.py` 依次执行 bench、engineering、gate，允许指定一个或多个阶段。最终检查核对可执行文件摘要、历史输入、基准分母、集成测试计数和输出证据摘要。便携包两次压缩必须逐字节相同，随后在移除开发环境变量的临时目录重放。
