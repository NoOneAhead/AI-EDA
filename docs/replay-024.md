# 0.24 · 本地复核

## 已发布包

解压后在根目录执行。内核运行无需 Python。独立回读使用 Python、Shapely 2 和 psutil，测试时不要关闭断言。所有输入均为离线硬件数据。

```powershell
$env:AIEDA_EXE=(Resolve-Path ./dist/aieda.exe).Path
$env:AIEDA_LIBRARY=(Resolve-Path ./library).Path
$env:POWER24_OUT="build/validation-024"
python experiments/replay_024.py
python experiments/cases_024.py
python experiments/route_024.py paired stress
$env:CONTACT24="90"
python experiments/thermal_024.py cross independent fixed
$env:CONTACT24="100"
python experiments/thermal_024.py boundary
```

replay 只读已发布输入与证据，用临时目录重建 A 至 F 和 B、C 选优。定向断言、压力组和网格试验使用 POWER24_OUT 保存新记录。三路热计算可用 POWER24_JOBS 限制并发。运行[性能基准](../experiments/bench_024.py)前将 AIEDA_023 设为 v0.23 便携包中 exe 的绝对路径，工作输出目录需有对应的 A 至 F 报告。脚本会校验旧二进制摘要。

## 源码与证据

```powershell
cargo fmt --all --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked --all-targets
cargo test --locked --release --all-targets
cargo build --locked --release
$env:AIEDA_EXE=(Resolve-Path ./target/release/aieda.exe).Path
$env:AIEDA_LIBRARY=(Resolve-Path ./library).Path
python experiments/replay_024.py
```

Windows 下请串行执行链接和运行测试，链接正在使用的 exe 会触发共享冲突。新编译的程序可能因编译器版本、时间戳或调试标识导致哈希不同。重打已发布包使用本次冻结的程序，在源码根目录将 AIEDA_PACKAGE_EXE 指向已验证的便携包中 dist/aieda.exe，再运行 `python experiments/package_windows.py` 和 `python experiments/pack_024.py`。脚本核对输入清单并在隔离目录检查。新版本的工程证据必须按新二进制重新生成。

实验生成器会更新例板声明，复现原有结果优先用 replay。需要重新生成时在独立的源码副本内按以下顺序运行，POWER24_OUT 指向新的目录。保留旧版 output 数据作为固定输入。

1. `envelope_024.py` 从原 p06 生成 A 和完整工况，`industry_024.py B E`、`legs_024.py 1 3` 生成初始 B 至 E，`optimization_024.py` 生成 B、C 搜索输入并保存胜者。
2. F 的原始冻结摘要不可覆盖。对已发布版本直接使用 F.json。开发时先生成 freeze-before 清单，再接入新型号并运行 holdout，验证 freeze-after。冻结包含原生程序、Rust 测试、通用模型与生成器。
3. `review_024.py` 产生各板报告、铜与场图，`engineering_024.py` 复核移植、故障、端口额定和网格，`index_024.py` 生成本地索引。使用新的制造子目录，已有目录只接受与重算几何相同的数据。
4. `history_024.py` 回放 v0.19 至 v0.23，需历史 Git 标签、旧数据目录、历史验证依赖及 knowledge 的 Python 模块路径。v0.16 至 v0.18 运行对应版本的工程、验证及定向脚本。冻结库和当前库的电容预期分开记录。原始门槛和例外见[工程报告](validation-024.md)。
5. `validate_024.py` 用于发布维护，读取 build/s24 下的 Rust 测试日志、历史回归和 output 中的数值记录，重新核验所有审查文件和源码冻结信息后生成清单。它依赖发布现场原件，不能用空目录替代。已发布包只需前述只读复核命令。
