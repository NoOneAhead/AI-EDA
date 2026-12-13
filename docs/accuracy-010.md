# v0.10 正确性与复现

## 复现顺序

在仓库根目录使用 PowerShell 7 和一个尚不存在的输出目录。构建使用锁定的 Rust 依赖。Python 3.11+ 独立工程复核需 NumPy、Gerbonara、Shapely，性能记录需 psutil，XLSX 需 openpyxl。运行 CLI 不需要这些依赖。保留 Python 断言，不用 `-O`。

```powershell
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --release --locked
cargo build --release --locked
$exe = 'target/release/aieda.exe'
$out = 'build/review010'
python -X utf8 experiments/reference_010.py $exe $out
python -X utf8 experiments/engineering_010.py $exe $out
python -X utf8 experiments/oracle_010.py $exe $out
python -X utf8 experiments/verify_010.py $exe $out
python -I -S -X utf8 experiments/package_windows.py
```

原始试验程序不会覆写候选工程目录。`verify_010.py` 可直接针对 `output/v0.10.0` 复核，如附加第三个参数须为[锁定版本](coverage-010.md)的本地镜像。使用自建的新目录复核时无需大库。性能脚本另需 v0.9 基线程序。`package_windows.py` 针对仓库中已固定的发布样本。

## 结果

- 99 项 Rust 发布配置测试全部通过，含原 94 项。新增覆盖缺省报价策略、未知交期、摘要、时间、型号、数量、重复库存池和最大预算。旧 v0.9 证据回放保留 STM32F405VGT6、TLV75533PDBVR 供电使用范围与资料范围的差异，没有擅自扩大旧模型。
- [独立检查器](../experiments/oracle_010.py) 在固定种子 10009 下对 100 份小订单枚举全部数量向量。含 2 型号、每种 2 家供应商，变动 MOQ、倍数、价格阶梯、库存、运费和最低订单额。63 份有解、37 份不可行，全部与 Rust 一致。[记录](../output/v0.10.0/oracle.json) 同时保留窄增益带、过孔硬限和布局空间不足的拒绝证据。无可行输出不等于穷尽拓扑。
- 定向对照覆盖 279、280、300、399、400、401 的跨档行为，拆单对运费的敏感性，以及 EUR 以 1.5 换算、包装费 0.30、关税 5%、税 10% 的 3 件样例，最终为 1.014750。另有报价过期或部分未知、共享库存、无来源、错封装、冲突 SKU、重复批次、负数、错精度、币种、DNP、日志摘要和离线重放检查。事务故障不留下半个目标目录。
- [独立 Decimal 结算](../experiments/verify_010.py) 对 23 个主案例及人工场景检查订单阶梯、库存池、需求、余料、供应商和整单金额。未齐套时验证没有完整现金数。真实目录重读 25 条已审核商品，快照 SHA 一致。导入库存 CSV、历史价记录、XLSX 三表导出和重放另经本机检查。
- [原始压力复算](../experiments/reference_010.py) 比对旧压缩位图与最差点。[新工程](../experiments/engineering_010.py) 从落盘网表独立解码实际阻容，检查 32 角、241 频点及制造图元。推荐 B2 候选的复数响应最大绝对差约 8.88 × 10⁻¹⁶，只衡量相同假设下算法一致性。
- 空目录复跑时采购、独立基准、合并实验结果一致。设计搜索记录含实际运行耗时，重复运行的文件摘要可能不同。移除重放封印后，六个故障和四个经济候选的选择与数值相同。逐份原始封印各自校验。
- Windows 便携包测试在隔离目录移除库及 Python 路径覆盖，逐项读回 30 个基础器件、21 个基础电气记录，复跑原数值与 MCP 案例。17 组旧板的 430 个导出文件在清单版本归一后逐字节匹配。另重放 9 组历史设计和 10 组本版搜索，包括没有合格候选的记录。重放成功只说明保存的判断可复验。
