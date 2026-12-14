# 0.26　复现与发行检查

## 直接使用

在 Windows x64 解压便携包，保留相对路径。运行原生程序无需 Python。浏览器直接打开 [review.html](../output/v0.26.0/review.html)。下列命令在解压根目录执行，最后两条需要 Python 3.11+ 标准库，保留断言。

```powershell
& ./dist/aieda.exe --version
& ./dist/aieda.exe hdi examples/field26/A.json
& ./dist/aieda.exe hdi examples/field26/C.json > screen.json
python experiments/replay_026.py
python experiments/replay_026.py --all
```

[只读回放](../experiments/replay_026.py)核验 EXE 与证据清单，默认重算 A、E、F，加 `--all` 后也重算 B、C、D。发行程序固定摘要，独立编译可用下列定向脚本。B 和 D 原板保留越限，求解器正常返回不代表硬件合格。独立器件 ZIP 包含组件索引、HDI、功率、动态和封装库。使用独立路径时设置 `AIEDA_LIBRARY` 和 `AIEDA_COMPONENTS`。要继续求解老工程需保留便携包内其他库文件。

## 从源码复算

仓库根目录使用 PowerShell 7，Rust 1.88 或兼容版本，Python 需 NumPy 2、SciPy、Shapely、psutil、scikit-rf 等开发依赖。先确认没有程序占用待链接文件。输出到新目录，保留历史证据。

```powershell
cargo fmt --all --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked --all-targets
cargo test --locked --release --all-targets
cargo build --locked --release
$env:PYTHONUTF8='1'
$env:PYTHONPATH=(Resolve-Path experiments).Path+';'+(Resolve-Path knowledge).Path
$env:AIEDA_LIBRARY=(Resolve-Path library).Path
$env:AIEDA_EXE=(Resolve-Path target/release/aieda.exe).Path
$env:POWER26_OUT='build/recheck26'
$env:OPENBLAS_NUM_THREADS='1'
python experiments/field_026.py specimen field model time_error
python experiments/touch_026.py
python experiments/robust_026.py screen fine engineering
python experiments/joint_026.py scan base 30 28 32 pcb0 pcb4 all
python experiments/joint_026.py evidence
python experiments/mixed_026.py
python experiments/cases_026.py
python experiments/validate_026.py diagnostics legacy
```

F 的 `examples/field26/F.json` 可直接传给 `hdi`。`holdout_026.py` 则要求发行构建与封存现场一致。使用相同发布程序及源码时，将原始 freeze-before.json、baseline.json 复制到新证据目录，并令 `AIEDA_EXE` 指向对应发行 exe，再运行 `python experiments/holdout_026.py`。不要重新生成冻结前记录。对其他构建，可直接把 F 目录内 trap.json、trbdf2.json、be.json 的 request 对象交给 `hdi -`，比较开关与斜坡结果。

### 独立工具与原厂资料

- 采用本地开发版 ngspice 批处理独立方程，发行程序不调用。`python experiments/external_026.py <ngspice_con.exe>` 读取新筛查最坏点。旧 C 用 `python experiments/oracle_026.py <ngspice_con.exe>`，该脚本的旧对照输出路径固定在 output/v0.26.0/oracle，重建时在副本中执行。数值积分环境不同可能改变收敛与拒绝步，须同时保存失败。
- 使用 PyMuPDF 和 SciPy 执行 `python experiments/models_026.py <PDF目录>` 可重建器件记录。使用小写料号 PDF 文件名，并比对原厂版本与 SHA-256，保留已有 0.25 曲线父记录。该步骤写库文件，仅在开发副本执行。未分发原厂 PDF 或原厂仿真子电路。
- `A/map.npz` 的 current_a_m2 和 probe_t_per_a 含坐标与矢量。`D/*/0/trace.npz` 的 power 对应 result.json 的 columns，f0_p0 等对应该滤波器和相号，列见 sampling.columns。各激励均保留请求与数值结果，未收录全波形的工况可直接重算请求。B 的 npz 数组名为 wave，顺序见 B/models.json。审查页显示原板与重布板的错峰记录和三份热反馈双脉冲记录。
- `bench_026.py` 需要 `AIEDA_025` 指向上版发行程序。`history_026.py` 的 archived 读取 `git archive -o build/s26/frozen.zip v0.17.0 library`，current 复跑当前库 ECO，modern 承接 [上版规程](replay-025.md) 的环境与历史程序，令 POWER24_OUT、POWER25_OUT 分别指向 build/s26/reg24、build/s26/reg25。`REPLAY26` 可改历史工作根。历史目录有写保护检查，重新运行请选全新的工作目录。
- `route_024.py paired stress` 使用 POWER24_OUT 指向新版 routing。`thermal_024.py cross independent fixed` 的 CONTACT24 为 90，boundary 为 100，输出至 history32。`engineering_025.py thermal` 由 POWER25_OUT 指向新版工程目录。现场汇总 `validate_026.py acceptance inventory` 依赖 build/s26 下原始 Rust 测试日志和以上证据。`review_026.py` 先于 inventory 执行。
- 设置 AIEDA_PACKAGE_EXE 后执行 `pack_026.py` 和 `package_windows.py`。便携包检查历史摘要、PE x64、归档完整性，清除外部库路径并限制 PATH 后隔离回放 A–F 和重新导出三份 CAM。组件包使用两次字节一致的归档并解压查询六款器件的两组模型。下载摘要以私有 Release 记录为准。
