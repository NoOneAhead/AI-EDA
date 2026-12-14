# 验证、故障注入与重跑

## 强制端点回归

[独立读取器](../experiments/verify_017.py)从历史 board DSL 逐项解出器件、网络和 NC，依据器件库把名称和数字脚号归一，逐一检查制造 pins.json。另一路独立解析旧字典，第三路从升级后的模块端口数组重建网表。每个端子恰好出现一次，验收比较集合及具体端子，不仅比较数量。

|原工程|连接端点|旧记录可还原|旧记录缺失|升级还原|额外 NC|
|---|---:|---:|---:|---:|---:|
|A|233|206|27|233|32|
|B|163|142|21|163|32|
|C|373|334|39|373|32|
|E|200|176|24|200|32|
|合计|969|858|111|969|128|

[迁移清单](../output/v0.17.0/migration.json)列出每个遗漏端子。历史目录无修改。还原依赖归档原始网表和器件资料，损坏或只有旧端口表的记录不能无损恢复。

## 分母和独立性

- release 全目标 Rust 测试 165 项通过，含原有 157 项。fmt 与 Clippy 全目标拒绝警告。旧系统验收 154/154、187 条布线及历史故障注入重跑结果见[历史回归与开发记录](../output/v0.17.0/development.json)。保留未知尺寸 33 项。
- [定向用例](../output/v0.17.0/cases.json)为 198/198。31 个模块各检查直接器件、焊盘、绑定、异常声明与错误锁，另 43 项检查数组、作用域、参数、身份、板级边界、冲突与资源拒绝。模块计数期望取自声明中的独立预期，不能替代数据手册复核。511/512/513 的用例调用 place。2047/2048/2049 同时覆盖实焊盘数和全端子绑定，奇数使用额外测试点。过大活动网格必须报告 E_LIMIT。
- [增量对照](../output/v0.17.0/incremental.json)的 17 组包含指定 15 类编辑、一次电流边界变化和一次非法请求。另有 4 个局部移动与 10 对交替计时。比较版本、几何、器件、网络、过孔、状态和 PI 指标，失败时比较错误码。检查点可重建，篡改被拒绝，预览、失败和撤销均复查原头。临时修改器件包络并更新校验值以测试资料失效。返回值中没有观测到错误的复用。未比较时钟、整个进程内存或所有浮点场逐字节一致性。
- [ECO](../output/v0.17.0/eco.json)直接对照 82 项，下游预检 56 项，结果或拒绝码一致。两类范围分别记录。未把失败变更应用到公共库。分支核验不覆盖所有派生父工程的再次导出。
- 16 个实际设计目录逐件清点 inventory 和 CAM，使用 Rust 回放与独立 Shapely 读取器检查图元、钻孔、焊盘、连接和装配。工程 D 用完整铜板做电气端点比对，另查实际装配子集。1000 件链路也完成独立制造回读。空铜层仍需对应的合法文件和零图元匹配。独立读取只覆盖本项目生成的 CAM 子集，复用了器件事实与制造目标。没有板厂或加工实测证据。
- [冻结输入](../examples/family/freeze.sha256)包含分母和独立接口板需求。独立需求在实现前固定，首次失败和搜索后结果均保留。自首次运行起已知结果，不再视为新的盲测集。原始失败包括坐标保护、测试点空值、MCP 标量崩溃、局部布线不一致、缺少 mux、节点拥塞、C5 落位和两个 PI 网格失败。分散在 development、products、incremental 和 cluster/system 文件中。
- [离线审查页](../output/v0.17.0/index.html)在无网络浏览器中检查 153 个内部链接、全部模块过滤、390 和 1280 像素宽度、PCB 图片及三套三维视角切换。仅作审查，不驱动设计或测量。

## 复现

从仓库根目录运行。Windows x64 上需 Rust、Python 3.11 以上、psutil、Shapely 2.1、Playwright 和 Chromium 或 Edge。独立工具只用于开发验证。设置 AIEDA_BASE 为从旧版 ZIP 单独解出的程序，勿指向本次新程序。输出路径应使用新目录。脚本保留已生成的工程以便诊断，bench 的 chain 和实验文件不可原地覆盖。

```powershell
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo build --release --locked
cargo test --release --locked --all-targets --no-fail-fast
$env:AIEDA_LIBRARY = (Resolve-Path library).Path
$env:AIEDA_EXE = (Resolve-Path target/release/aieda.exe).Path
$env:AIEDA_BASE = (Resolve-Path build/v016-original/dist/aieda.exe).Path
$dest = Join-Path 'build' ([Guid]::NewGuid().ToString('N'))
$env:AIEDA_OUT = Join-Path $dest 'historical'
$env:AIEDA_FAMILY_OUT = Join-Path $dest 'family'
foreach ($name in 'engineer','verify','regression') {
    python "experiments/$($name)_016.py"
    if ($LASTEXITCODE) { throw $name }
}
foreach ($name in 'engineer','verify','cases','bench','paired','increment','eco','propagate','history','report') {
    python "experiments/$($name)_017.py"
    if ($LASTEXITCODE) { throw $name }
}
```

`experiments/package_windows.py` 使用仓库内已审查的 output 证据和 target/release 的程序摘要。重建二进制若不同，应先在隔离目录核对工程和所有回归，不能把旧证据摘要贴给新程序。打包器逐文件核对库存，限制运行 PATH 到 System32，并从解压目录测试历史接口、四套历史工程、产品派生、接口板、三个新版制造包与 MCP 修改。
