# 0.25 · 可复验发行物

## 便携包只读检查

在 Windows x64 解压后进入根目录。引擎不需要 Python。用 PowerShell 7 运行原生示例或直接打开 [review.html](../output/v0.25.0/review.html)。请保留报告旁边的相对目录。复验脚本使用 Python 3.11 以上、NumPy 2，保留 assert。完整开发验证另用 SciPy、Shapely 2、psutil，原厂 PDF 数据再提取使用 PyMuPDF。

```powershell
$env:PYTHONUTF8='1'
$env:AIEDA_EXE=(Resolve-Path ./dist/aieda.exe).Path
$env:AIEDA_LIBRARY=(Resolve-Path ./library).Path
& $env:AIEDA_EXE --version
& $env:AIEDA_EXE hdi examples/pulse25/B.json
python experiments/replay_025.py
python experiments/replay_025.py --all --jobs 4
```

[只读复验](../experiments/replay_025.py)先核对发行引擎与证据摘要、6 个器件记录。默认回放 6 个输入，含一次预期失败。--all 重新求解 48 个输入并逐样本对比 47 份原波形、事件、数值状态及失败。flagged 和 solver_errors 是保留下来的工程结果。为避免比较不同编译器或浮点库，本脚本锁定发行版 exe。重新编译的程序用下面的定向、工程和误差测试。

## 从源码复算

在仓库根目录执行，保留历史 output。链接 Windows exe 前先退出正在使用同一路径的进程。使用新的输出目录，不覆盖发行证据。

```powershell
cargo fmt --all --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked --all-targets
cargo test --locked --release --all-targets
cargo build --locked --release
$env:AIEDA_EXE=(Resolve-Path ./target/release/aieda.exe).Path
$env:AIEDA_LIBRARY=(Resolve-Path ./library).Path
$env:POWER25_OUT='build/recheck25'
$env:POWER24_OUT='build/recheck24'
$env:PULSE_JOBS='4'
python experiments/cases_025.py
python experiments/evidence_025.py
python experiments/engineering_025.py optimization convergence studies thermal transfer
python experiments/boards_025.py buck three
python experiments/risk_025.py
python experiments/review_025.py
python experiments/cases_024.py
python experiments/route_024.py paired stress
$env:CONTACT24='90'
python experiments/thermal_024.py cross independent fixed
$env:CONTACT24='100'
python experiments/thermal_024.py boundary
```

复算 D 三相工程直接用已选定的 D.json。重做 8 个布局搜索用 `python experiments/kelvin_025.py`，它会把最优声明写回 examples/pulse25/D.json 并输出 D/search.json，宜在独立副本执行。每个双脉冲目录的 request.json 可传给 hdi。result.json 中 columns 对应 trace.npz 的 si 数组，单位用列名标注。check.json 包含原生运行状态与独立波形积分。E 采用 pulse_mna，使用本身的输出列。优化与工程批处理可能运行数分钟。

## 开发对照和历史门槛

1. 校验使用发行目录的 freeze-before.json 和 freeze-after.json，二者逐字节相等。不要再运行 before 覆盖历史。重建曲线需要 [models.json](../output/v0.25.0/models.json) 所列原厂资料，文件名小写、版本及 SHA-256 与独立库一致。独立开发副本中执行 `python experiments/curves_025.py <PDF目录>` 生成前四款，再由 `python experiments/transfer_025.py <PDF目录>` 读取声明式横轴标定生成留出器件。核对图线、坐标范围、测试条件和数据摘要。无需向运行包添加 PDF。
2. 独立数值核对只用于开发。先生成三档容限，再用 `python experiments/oracle_025.py <ngspice_con.exe路径> B C`。C 默认式失败有记录。分别令 ORACLE_SCALE 为 10、100、1000，逐次仅运行 C。另清空 ORACLE_SCALE，令 ORACLE_SHUNT 为 1e12、1e13、1e14，逐次运行 C。两种变换不得同时启用，相关失败见[工程报告](validation-025.md)。便携包不调用外部仿真器。
3. 基准将 AIEDA_024 指向 v0.24 便携包中的 dist/aieda.exe，运行 `python experiments/bench_025.py`。原始程序 SHA-256 由历史清单校验。早期回归依赖旧标签、历史输入、相应依赖和 knowledge 模块路径。按[旧版规程](replay-024.md)复跑 16 至 18，保留历史冻结库与当前库两套 ECO 状态。history_025.py 在 POWER24_OUT 下收集 19 至 23，需保留旧测试程序。validate_025.py 是发布现场汇总，核验 build/s25 中的原始测试日志、两套 ECO、历史程序输出、压力与热场回放、制造文件及外部对照。只读便携复验无需这些编译现场资料。
4. 重打包前令 AIEDA_PACKAGE_EXE 指向经过验证的原始 exe，保留本仓库全部原始证据。执行 `python experiments/pack_025.py` 与 `python experiments/package_windows.py`。前者检查双构建、器件和动态库，后者验证 x64 PE、历史与本版清单、隔离重放和 CAM 输出。SHA-256 在 GitHub Release 中公布。
