# v0.28 · 复验、完整重建与发布

## 下载后只读复核

按 [Release](https://github.com/NoOneAhead/AI-EDA/releases/tag/v0.28.0) 给出的 SHA-256 核对下载。完整版与精简版分别解压，均从包根目录运行。精简版保留程序、库、当版和上一版示例，不带历史大样本，旧链接需要完整包或源码。独立器件包可单独更新模型文件。独立波形包包含全部采集及列定义，保持 ZIP 形式即可验证。

```powershell
.\dist\aieda.exe -V
.\dist\aieda.exe hdi examples/repair28/assembly.json
.\dist\aieda.exe hdi examples/repair28/qualify.json
python experiments/audit_028.py
python experiments/audit_028.py --waves ..\AI-EDA-traces-v0.28.0.zip
python experiments/audit_028.py --all --jobs 3
```

前三项不依赖 Python。后三项需要完整版及 Python 3.11+ 标准库，不能使用 `-O`。默认核对证据清单、两组旧采样计数、系统判定、四套双板、动态故障和事务回滚。`--all` 追加 36 份电路和 11 份热输入复算。若编译器和浮点库不同，严格数值比较失败时应保留差异。`--source target/release/aieda.exe` 可指定本地重建程序并跳过原始 PE 的逐字节身份要求。硬件状态 FAIL 是应当如实复现的结果。

## 完整研发路径

开发脚本会写入试验数据。使用单独检出，保留原始结果和失败记录。项目使用 PowerShell 7、Rust stable、Python 3.11+、NumPy、SciPy、Shapely、psutil 和历史独立解析器。历史求解还需要原版本 EXE 与对应标签，参见 [0.27 规程](replay-027.md)。运行时不需要这些开发库。下面使用同机编译输出，原始发行版使用隔离 target 目录构建。完整重建需要保留原始错误样本、输入和 `output/v0.27.0`，前版发行程序放在 `build/s28/base.exe`。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
New-Item -Force -ItemType Directory build/s28 | Out-Null
$env:PYTHONUTF8 = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$env:AIEDA_LIBRARY = Join-Path $PWD 'library'
$env:AIEDA_027 = Join-Path $PWD 'build/s28/base.exe'
cargo fmt --all --check
cargo clippy --locked --all-targets -- -D warnings *>build/s28/clippy.log
cargo test --locked --jobs 5 *>build/s28/debug.log
cargo build --locked --release --target-dir build/s28/prod
cargo test --locked --release --target-dir build/s28/prod --jobs 5 *>build/s28/shiptests.log
$env:AIEDA_EXE = Join-Path $PWD 'build/s28/prod/release/aieda.exe'
$env:AIEDA_PACKAGE_EXE = $env:AIEDA_EXE
python experiments/baseline_028.py freeze audit replay
python experiments/boards_028.py low dual bus inline hall
python experiments/boards_028.py fast
python experiments/loop_028.py protection
python experiments/search_028.py screen
python experiments/complete_028.py full
python experiments/voltage_028.py
python experiments/improved_028.py
python experiments/evidence_028.py control_input
python experiments/cam_028.py F F/revised
python experiments/refine_028.py
python experiments/fault_028.py
python experiments/boundaries_028.py regen aux long package
python experiments/transfer_028.py lock top
python experiments/sensitivity_028.py ablate follow
python experiments/evidence_028.py classify layouts closure
python experiments/qualification_028.py
python experiments/sensitivity_028.py confirm
python experiments/cases_028.py
python experiments/replay_028.py fields search extra
python experiments/validate_028.py panel boards
python experiments/bench_028.py
```

完整重放会重复昂贵求解。若沿用已提交结果，部分相同输入可从磁盘复用。`baseline_028.py` 以原版二进制重演，`replay_028.py` 用新版独立复算。原实验先锁定 208 个文件才引入 `new.json`。发布后重放使用已提交的冻结清单，不能把已知输入的重跑称作新盲测。重新开展未知挑战时先在尚无挑战输入和清单的新实验环境执行 `lock`，之后写入新约束再运行 `top`。首次从零生成时，可将 `fast` 对照留到 `inline` 结果可用后再运行。`control_input` 独立准备控制板热边界，避免旧版导出器的场输出容量限制。实际导出沿用 `cam_028.py` 的显式场输出上限。

## 历史隔离回归与打包

```powershell
$env:WORK28 = 'build/s28/finalcheck'
$env:POWER28_OUT = 'build/s28/finalcheck/results'
$env:POWER24_OUT = 'build/s28/finalcheck/reg24'
$env:POWER25_OUT = 'build/s28/finalcheck/reg25'
$env:POWER26_OUT = 'build/s28/finalcheck/reg26'
$env:POWER27_OUT = 'build/s28/finalcheck/reg27'
$env:POWER24_JOBS = '4'
python experiments/history_028.py older modern
python experiments/history_028.py routing heat
python experiments/history_028.py recent legacy
Remove-Item Env:POWER28_OUT
python experiments/validate_028.py history
python experiments/traces_028.py
python experiments/validate_028.py traces acceptance
python experiments/review_028.py
python experiments/validate_028.py inventory
python experiments/pack_028.py
python experiments/slim_028.py
python experiments/package_windows.py
```

历史脚本使用 `git archive v0.17.0`，必须有本地历史标签。历史环境变量如 `AIEDA_PREVIOUS`、`AIEDA22`、`AIEDA_022`、`AIEDA_024`、`AIEDA_025`、`AIEDA_026` 和独立解析库目录需按原版环境设置。冻结库和当前库的 ECO 结果分别比较。并发回归时各代结果写入独立目录，避免覆盖历史。

`traces_028.py` 在确认 ZIP 内容和摘要后将本次中间 NPZ 移入 `build/s28/evidence`，仅保留八个关键样本。对已经分包的源码目录，单独重建全部波形需要完整原始采集，可先将已核验的波形包单独解压以补齐缺少的 NPZ。不要对只剩八个样本的目录重新签发完整波形清单。`validate_028.py` 校核所有已归档数组及峰值，`inventory` 在报告和其余结果生成后最后运行。

发布流程按项目 AGENTS.md 检查差异、Git 跟踪项、四个 ZIP 和 Windows x64 程序一致性。隔离解压后检查组件索引、模型摘要、旧工程复算、新接口、CAM 清单及波形。核对私有 origin，正常推送 main 和注释标签，上传草稿资产并验证 SHA-256 后发布。回下载再次核对，不替换旧版。
