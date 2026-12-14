# v0.27 复算与发布

## 在便携包中只读复验

下载后按私有 Release 核对摘要，解压后保留相对目录。`dist/aieda.exe` 不需要 Python、网络、设备或外部 EDA。全包包含 [离线审查](../output/v0.27.0/review.html) 和证据目录。精简包保留当版示例和运行库，历史链接、实验代码和报告原始文件需全包或源码。独立组件包提供 SQLite 索引、HDI、材料、器件及功率模型，不能单独执行。全波形 ZIP 使用相同相对路径，建议单独展开并以 `output/v0.27.0/traces.json` 校验。

```powershell
.\dist\aieda.exe --version
.\dist\aieda.exe hdi examples/system27/assembly.json
.\dist\aieda.exe hdi examples/system27/A-buck.json
python experiments/replay_027.py
python experiments/replay_027.py --power
```

前两种 CLI 示例在精简包也可用。最后两行需要完整包与 Python 3.11+ 标准库，不能加 `-O`。默认只读核对清单、案例、保护和多板，CAM 写临时目录。`--power` 追加六个全状态重算，`--all` 追加发布核对集和迁移、细化末轮，耗时较长。`JOBS27` 调整并发。`--source` 允许本地编译的不同 EXE 摘要，数值仍按原精度比较。结果不同要调查编译器和浮点差异。

## 源码与完整重建

在仓库根目录用 PowerShell 7 和 Rust stable。保留原证据，用独立干净检出运行会写入证据的开发脚本。拟复现的版本用自己的 Cargo.lock。分析脚本另需 NumPy 2、SciPy、Shapely、psutil 及历史回归依赖，产品运行时均不使用。

```powershell
cargo fmt --all --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked --all-targets
cargo test --release --locked --all-targets
cargo build --release --locked
$env:AIEDA_LIBRARY=(Resolve-Path library).Path
$env:AIEDA_EXE=(Resolve-Path target/release/aieda.exe).Path
$env:AIEDA_PACKAGE_EXE=$env:AIEDA_EXE
$env:PYTHONPATH=(Resolve-Path experiments).Path+';'+(Resolve-Path knowledge).Path
$env:PYTHONUTF8='1'
$env:OPENBLAS_NUM_THREADS='1'
python experiments/replay_027.py --source
```

- A 的独立长积分用 `reference_027.py`。`fields_027.grid()` 和 `axes()` 重建端电荷和截面。`vendor(path,fetch=True)` 开发阶段可选，从原厂提取摘要，复核原文件哈希，禁止用未授权宏模型替代运行内核。
- B 和 C 的网表、容差、激励、热负载分别见 `cycles_027.py`、`half_027.py`、`engineering_027.py`。以 `cycles_027.sweep("B")` 和 `sweep("C")` 生成原始记录，`execute` 接受任意保存的 `request.json`。三相调理重算用各 `C/conditioned/*/request.json`。`monitor_027.py` 保留原始 54 个区间。`ledger_027.py` 积分关键波形并审计两套吸收支路制造输出。
- D/E 板源由 `boards_027.py`、`system_027.py` 生成。`engineering_027.feedback` 接受 `0/request.json` 的完整对象和输出目录，按温度更新电路，`deliver` 输出合板 BOM、单板 CAM、场图和回读。`optimize_027.py` 对比同边界历史。`mono_027.py` 回放一体板及早版积分失败。`limits_027.py` 执行补充角点。`robust_027.screen()`、`close()` 和 `refine()` 依次搜索双模型、负载和电热边界。margin_027.py 比较旧网格，stack_027.py 复算厚铜候选，contact_027.py 和 contact_027.compare() 在相同功耗下计算焊盘邻域。`recheck_027.py` 并行复跑 76 个结果，`cases_027.py` 校验独立预期。
- F 在开发冻结时固定 `freeze-before.json`。`freeze_027.lock()` 包含生成器、内核、关键输入和二进制。原始迁移失败及 8 策略证据见 `F/first-failure.json` 和 `variants.json`。用 `F/additional.json` 的 `request` 验证附加叠层，再用 `migration_027.py` 在相同冻结环境执行反馈。重新编译的文件哈希不同不能声称通过原冻结。
- 历史库用 `git archive -o build/s27/frozen.zip v0.17.0 library`。`history_027.py archived current` 跑封存库与现库 ECO，v0.19 至 v0.26 逐版定向回归继续沿用[既有规程](replay-026.md)，输出分别置于 `build/s27/reg24`、`reg25`、`reg26`。`route_024.py paired stress` 用 `POWER24_OUT` 指向当版 routing。`thermal_024.py cross independent fixed` 在 CONTACT24=90 下运行，boundary 为 100，输出到 history32。`engineering_025.py thermal` 用 POWER25_OUT 指向本版目录。`bench_027.py` 的 AIEDA_026 须匹配上一版 PE 摘要。
- `validate_027.py legacy screen` 建立旧例复核。`traces_027.py` 在发布工作区把中间采集移入 build/s27/evidence，逐项校验 ZIP。`validate_027.py acceptance` 依赖 build/s27 中的原始测试日志和历史证据。`review_027.py` 生成 HTML，`validate_027.py inventory` 最后固定版本清单。`pack_027.py`、`slim_027.py`、`package_windows.py` 分别验证组件、精简和完整包，精简包按 Git 文件清单取库。全包须隔离回放及二次打包比对。只向既有私有仓库更新标签和 Release。

NPZ 中 `power` 的半桥列为秒及 `cycle.names`，三相列用 `columns`。`f0_p0` 等数组的列为 `sampling.columns`。HTML 保留各时间桶各通道极值，精确积分必须回到 NPZ 或原始求解结果。
