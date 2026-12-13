# 0.6.0 性能、验证和复现

[原始 155 次电气请求及 45 次 PCB 求解](../output/v0.6.0/benchmark.json) · [测量程序](../experiments/bench_060.py) · [数值精度](accuracy-060.md) · [八候选回归](routing-060.md)

环境为 Windows 11 x64 build 26300、Core i5-12600KF、rustc 1.100.1 x86_64-pc-windows-msvc、release 薄 LTO、单 codegen unit、Python 3.13.3。普通共享桌面，未固定核心或频率。保留全部请求，无预热剔除。P50 为中位数，P95 取排序后向上取整的第 95 百分位。每次测试都在实际程序的接口上进行。

## 常驻 MCP

每项 31 次。耗时单位为 ms，三列数字依次是 P50、P95 和最差。门限按服务时间 P50 比较。服务时间从 JSON-RPC 已解析且进入工具调用后开始，含电路处理、求解、检查、必要的冷对照及构造结果对象，截止于最终 JSON 序列化前。往返时间从 Python 写入已编码的请求到读完整行，含管道和服务端协议处理，不含启动、客户端编解码或模型推理。内存为服务进程的 Windows 峰值工作集，含运行环境。字节取换行在内的实际 JSON-RPC 包。

| 工作 | 服务 | 往返 | 峰值 MiB | 请求中位 / 回复中位 / 最大回复 B | 服务目标 ms |
|---|---:|---:|---:|---:|---|
| 100 节点 DC | 0.850 / 1.431 / 1.772 | 1.202 / 1.947 / 2.423 | 4.38 | 2867 / 833 / 834 | <1，达到 |
| 1000 节点 DC | 6.878 / 14.360 / 15.994 | 8.571 / 16.626 / 18.262 | 7.15 | 29871 / 840 / 841 | <10，达到 |
| 改单个电阻 | 1.038 / 1.466 / 1.487 | 1.141 / 1.631 / 1.645 | 5.12 | 227 / 869 / 871 | <5，达到 |
| RC 瞬态 | 2.066 / 2.425 / 2.593 | 2.301 / 2.644 / 2.831 | 4.36 | 628 / 1451 / 1454 | <10，达到 |
| RC 扫频 | 3.798 / 4.223 / 4.287 | 4.024 / 4.441 / 4.581 | 4.25 | 622 / 1151 / 1152 | <50，达到 |

五项服务 P50 都达到目标。100 节点与 1000 节点 DC 的 P95 为 1.431 和 14.360 ms，分别超过各自的中位耗时目标，不能承诺每次请求都在目标内完成。全部 155 次求解完成，失败 0 次。表中五种测量请求的摘要回复均小于 2048 字节。上传整份 1000 节点输入、详细检查、全波形和完整板级证据不受此上限约束。

- 两个 DC 试验使用 1 V 电源和 N 个 1 kΩ 等值串联电阻。逐次重启 MCP，测无缓存调用。真值为 1/N V。该结构稀疏且填充少，不能代表稠密或强非线性系统。
- 预检已提交 100 节点基准，逐次将 R50 改为 1001–1031 Ω，不提交。每次 100/101 支路参数不变，拓扑复用率 100%，电导变化引起数值重新分解，并另做完整冷求解。指标为末节点对 1000/(99000+R50) V 的绝对误差。这里没有测得局部 LU 更新带来的加速。
- RC 每轮改变幅值防止直接答复缓存。瞬态从 0 到 999 µs，1 µs 步长，含初值共 1000 点。扫频从 1 Hz 到 1 MHz，1000 点加偏置。分别比较指数终点和理论 1 Hz 幅值。两者每项有 30 次在相同拓扑下复核冷结果。冷对照耗时在上表内，重复对照的矩阵工作量未累加到主解统计。

| 工作 | 节点 / 阶数 / 非零 | 迭代 / 求解次数 | 最大 KCL A / KVL V | 最大归一化残差 | 最大误差 V | 结构复用 / 冷核对次数 | LU 命中率 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 100 节点 DC | 100 / 101 / 300 | 1 / 1 | 3.25e-19 / 0 | 1.1e-16 | 1.16e-16 | 0 / 0 | 0.00% |
| 1000 节点 DC | 1000 / 1001 / 3000 | 1 / 1 | 3.25e-19 / 0 | 1.11e-16 | 3.07e-16 | 0 / 0 | 0.00% |
| 改单个电阻 | 100 / 101 / 300 | 1 / 1 | 4.34e-19 / 0 | 1.12e-16 | 2.81e-16 | 31 / 31 | 0.00% |
| RC 瞬态 | 2 / 3 / 6 | 1000 / 1000 | 2.22e-16 / 0 | 1.08e-16 | 1.58e-07 | 30 / 30 | 98.60% |
| RC 扫频 | 2 / 3 / 6 | 1001 / 1001 | 4.35e-19 / 0 | 2.16e-16 | 2.22e-16 | 30 / 30 | 0.00% |

LU 命中率按复用已有分解的次数除以主要求解次数。瞬态在起动、切换积分法或浮点步长微变时可发生重分解，交流逐频重建系数。计数、残差与测试电路有关，不构成通用误差界。

## 优化前后

保留了[供电检查收尾前](../output/v0.6.0/experiments/benchmark-preseal.json)和[去除重复展开前](../output/v0.6.0/experiments/benchmark-before-fold.json)两组完整记录。第二轮 DC 两项未达到目标。此后将电气实验室和直接求解改为共用一次展开与寄生支路装配，移除整份对象的重复复制和序列化，保留原有校验、结构失效和冷对照。以下为各轮全部 31 项的服务 P50，单位 ms。机器负载随时间变化，跨轮差异不能全部归于代码修改。

| 工作 | 早期 | 合并展开前 | 发布程序 |
|---|---:|---:|---:|
| 100 节点 DC | 0.959 | 1.373 | 0.850 |
| 1000 节点 DC | 7.281 | 14.116 | 6.878 |
| 改单个电阻 | 1.110 | 2.033 | 1.038 |
| RC 瞬态 | 1.336 | 2.115 | 2.066 |
| RC 扫频 | 2.255 | 4.190 | 3.798 |

## 原物理路径

使用相同输入、默认策略、同一器件目录和两版实际二进制的 `profile`，按轮次交替新旧版先后顺序，分别执行五次，包含解析至 DRC，排除进程启动、图纸、CAM 和电气仿真。总时长依次为 P50 / P95 / 最差，五次试验的 P95 即最大值。分阶段数据为本版各项中位数，不能直接相加还原总中位数。单位 ms。

| 工程 | 0.5.0 | 0.6.0 | P50 变化 | 解析 / ERC / 布局 / 布线 / 覆铜 / DRC |
|---|---:|---:|---:|---:|
| mcu | 8.628 / 9.736 / 9.736 | 7.977 / 10.400 / 10.400 | -7.54% | 0.53 / 0.12 / 0.24 / 6.23 / 0.54 / 0.27 |
| stm32 | 962.489 / 989.487 / 989.487 | 955.435 / 1002.813 / 1002.813 | -0.73% | 3.68 / 0.56 / 18.83 / 905.28 / 22.07 / 3.23 |
| stm32-4 | 595.438 / 600.997 / 600.997 | 599.124 / 639.190 / 639.190 | +0.62% | 4.10 / 0.61 / 20.79 / 563.54 / 1.06 / 2.79 |
| f405 | 1649.446 / 1665.691 / 1665.691 | 1676.506 / 1737.000 / 1737.000 | +1.64% | 3.63 / 1.02 / 63.73 / 1592.04 / 2.30 / 11.63 |
| conditioner | — | 56.442 / 80.938 / 80.938 | 新增 | 2.31 / 0.17 / 3.48 / 48.84 / 1.30 / 0.40 |

两层 F103 下降 0.73%，四层增加 0.62%，六层 F405 增加 1.64%，ATtiny412 下降 7.54%。每组仅五次，不能据此推断统计显著性。正值表示本轮耗时增加。比较未计入八候选并行试探，完整搜索的成功率和失败成本见[回归报告](routing-060.md)。

| Windows x64 | 程序字节 | SHA-256 |
|---|---:|---|
| 0.5.0 | 1,870,336 | `b014662a25ae2cba8c96cfbf69fab8a62609dcb7e8dbc06388f87f728de55bfd` |
| 0.6.0 | 2,469,376 | `e98d488c804ba2b3bcd4bcf6384ddd987950ec6d1849661859fdb067741f7863` |

体积增幅为 32.03%。Rust 仍仅直接依赖 serde_json 和 sha2。外部参考程序和 Python 仅用于开发验证。

## 复测

以下在源码根目录执行。PowerShell 7，Rust MSVC、Windows SDK 和 Python 3.13，开发环境使用 psutil 7.2.2、mpmath 1.3.0、NumPy 2.4.4、Gerbonara 1.6.3、Shapely 2.1.2。将 v0.5.0 便携包的可执行文件单独放入 build/v060/baseline.exe，Ngspice 41 的可执行文件按本机环境设置。输出位置选空目录，避免复用已有导出。独立 CAM 和仿真器对照可分开执行。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
cargo test --locked --release
cargo build --locked --release
$exe = 'target/release/aieda.exe'
$old = 'build/v060/baseline.exe'
$ng = 'build/v060/ng/Library/bin/ngspice_con.exe'
$dir = 'build/confirm060'
$env:AIEDA_LIBRARY = (Resolve-Path library).Path
$env:PYTHONUTF8 = '1'
python experiments/validate_060.py $exe $dir
python experiments/verify_050.py "$dir/conditioner" "$dir/stm32" "$dir/stm32-4" "$dir/f405" "$dir/f405-clock" "$dir/coupon6" "$dir/coupon8"
python experiments/check_exports.py $dir
python experiments/accuracy_060.py $exe "$dir/analytic.json"
python experiments/reference_060.py $exe $ng "$dir/ngspice.json"
python experiments/routing_060.py $exe "$dir/routing.json" --baseline $old
python experiments/bench_060.py $exe "$dir/benchmark.json" --baseline $old
Get-ChildItem output -Recurse -File -Filter manifest.json | ForEach-Object {
    $result = & $exe verify $_.Directory.FullName | ConvertFrom-Json
    if ($result.status -ne 'pass') { throw $_.FullName }
}
Remove-Item -LiteralPath Env:AIEDA_LIBRARY
python -I -S experiments/package_windows.py
```

本次 debug 与 release 各 64 项，包含原有 43 项。35 份历史清单和本版 13 份清单以当前程序逐一重验。独立读回包括[七个工程](../output/v0.6.0/external.json)、[六个旧例](../output/v0.6.0/small-cam.json)及通过的四种 F405 候选。脚本还复核纯移动后缓存与冷分析一致、失败事务不写入、选值回填、比较与回滚。[事务记录](../output/v0.6.0/transaction.json) 保存实际请求与返回。打包脚本以受限 PATH 在另一个目录重验器件与电气校验、独立运行、两组波形重放及 13 项逐字节重新导出。实物与工艺验证仍未进行。
