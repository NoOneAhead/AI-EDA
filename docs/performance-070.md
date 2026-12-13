# 性能与复测

[逐次原始数据](../output/v0.7.0/benchmark.json) · [精简摘要之前的首轮测量](../output/v0.7.0/experiments/before-summary-trim.json) · [运行脚本](../experiments/bench_070.py)

Windows 11 10.0.26300，Intel64 Family 6 Model 151 Stepping 2。Release 构建，CPU 本地单进程，使用同机 v0.6.0 已发布程序作对照。样本保留全部请求。原始文件包含版本、CPU、哈希、逐次计时、收发字节数、工作集、迭代和残差。峰值为进程运行期工作集高水位，含 MCP 与已加载的板。单次测量不包含语言模型推理时间。

## 物理求解

每组启动独立 MCP 会话。计时为服务端请求处理时间，不含初始化和首次载板。物理分析均保留模型摘要与追溯信息。P95 取最近秩，小样本下与最大值相同。节点、非零项和迭代取首轮，截面展示首个真空场，热反馈展示末轮热系统，SI 为选中端接方案。字节数取完整 JSON-RPC 响应中位数。

|操作|样本|节点 / 非零项|迭代|P50 ms|P95 ms|最慢 ms|峰值 MiB|输出 B|
|---|---:|---|---:|---:|---:|---:|---:|---:|
|解析微带|15|—|—|0.139|0.390|0.390|4.25|837|
|二维截面|15|1599 / 7483|64|3.373|5.774|5.774|4.74|1066|
|精细截面|15|20440 / 99148|225|132.808|155.946|155.946|10.62|1062|
|同截面重复查询|15|1599 / 7483|64|0.116|3.397|3.397|4.63|1061|
|1 万格 V 循环|15|10000 / 49600|11|3.426|5.478|5.478|5.24|930|
|1 万格 IC(0)|5|10000 / 49600|152|22.477|29.032|29.032|6.28|926|
|10 万格 V 循环|15|100000 / 498700|8|27.481|40.715|40.715|14.65|933|
|10 万格 IC(0)|5|100000 / 498700|478|835.417|865.674|865.674|24.80|931|
|1 万格点供电|5|10000 / 49592|144|20.200|26.704|26.704|6.32|925|
|配电板 PI|15|18875 / 93155|534|129.395|174.114|174.114|24.72|1434|
|配电板稳态热|15|2240 / 14176|59|5.657|8.600|8.600|7.94|1250|
|配电板电热反馈|5|2240 / 14176|47|510.582|558.099|558.099|22.07|1816|
|F405 DM 三种端接|5|28 / 123|2707|71.207|81.425|81.425|49.88|1878|

- 缓存组第一个请求冷算，随后命中 14/15，单独命中 P50 为 0.114 ms。冷算组逐次改变线宽。相同输入反解入选项仍须独立正向验证。
- 标准微带 400 µm 宽、40 µm 厚、介质 200 µm、εr=4.2。默认采样满足 100 ms 目标。1.25 µm 采样耗时超过目标，适合少数设计点复核。
- 规则平面为整边均匀给流和对边等势，100×100 与 400×250，35 µm 铜厚。10 万格首轮从 0.004 A 初始残差降至 6.51×10⁻¹¹ A，用了八次 V 循环。点接触、过孔、窄颈和真实 PCB 不适用这一时延承诺。实际板的电热测量包含冷算复核。
- 全部 145 个物理请求中最大常规输出 1879 B。首轮信号与反馈中位分别为 2791 和 2064 B，精简后端接明细或较长器件温度列表使用 `detail:true` 获取。全波形、矩阵、批量和候选不受此样本上限约束。
- 改值重用并不等价于端到端提速。负载改变时有预条件器复用，但当前版本还会用空缓存重新求解作独立检查，不能据此宣称整板迭代加速十倍。

## 历史任务

先测旧程序，再测新程序。每类电气任务 15 次，几何任务各 5 次。几何计时沿用 profile 的 total_ms，电气计时使用服务端毫秒。顺序执行可能受处理器频率及系统调度干扰，未做统计显著性检验。

| 任务 | 0.6.0 P50 ms | 0.7.0 P50 ms | 变化 | 0.7.0 P95 ms |
|---|---:|---:|---:|---:|
|dc100|0.375|0.422|+12.5%|1.667|
|dc1000|2.786|2.829|+1.5%|4.333|
|preflight|0.534|0.578|+8.2%|1.795|
|tran1000|1.161|1.228|+5.8%|3.003|
|ac1000|2.160|2.309|+6.9%|6.297|
|mcu|6.088|5.897|-3.1%|5.999|
|stm32|656.865|674.031|+2.6%|678.525|
|stm32-4|410.746|402.048|-2.1%|441.217|
|f405|1055.616|1123.835|+6.5%|1165.830|
|conditioner|39.534|34.821|-11.9%|47.277|

F405 和部分电气请求变慢。保留全部对照值，未采用首轮较快的数字替换发布程序实测值。程序由 2469376 B 增至 3125248 B，增加 26.6%。没有增加 Cargo 直接依赖。可执行文件 SHA-256 为 `9b0a17d8381d1a88559aaab587df84634da3d8be20044130cf2a921acc6ce8d2`。

## 从干净的源码检出复测

使用 Rust 1.88+、Windows x64 MSVC 和 Python 3.13。独立验证需 psutil、SciPy 1.17.1、NumPy、mpmath 1.3.0、Gerbonara 1.6.3、Shapely 2.1.2。便携程序运行不需要这些开发库。将旧包中的程序复制为 `build/base.exe` 后，在 PowerShell 运行。新导出目录需为空，旧目录保持只读。历史目录回归依赖完整 Git 检出。

```powershell
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --release --locked
cargo build --release --locked
$exe = 'target/release/aieda.exe'
$env:AIEDA_LIBRARY = (Resolve-Path library).Path
$out = 'build/recheck070'
python -X utf8 experiments/validate_060.py $exe $out
python -X utf8 experiments/oracle_070.py $exe "$out/oracle.json"
python -X utf8 experiments/validate_070.py $exe $out
python -X utf8 experiments/routing_060.py $exe "$out/routing.json" --baseline build/base.exe
python -X utf8 experiments/compare_070.py $exe $out
python -X utf8 experiments/regression_070.py $exe $out --baseline build/base.exe
python -I -S -X utf8 experiments/views_070.py $exe $out "$out/views"
python -X utf8 experiments/check_exports.py $out
$cases = 'stm32','stm32-4','f405','coupon6','coupon8','conditioner','f405-clock','distribution','distribution-best','f405-sync','stm32-pullups'
$folders = $cases | ForEach-Object { Join-Path $out $_ }
python -X utf8 experiments/verify_050.py @folders
python -X utf8 experiments/bench_070.py $exe "$out/benchmark.json" --baseline build/base.exe
python -I -S -X utf8 experiments/package_windows.py
```

包脚本使用已提交的本版证据目录。在清除库路径、限制 PATH 且工作目录不同的环境解压，核对 PE x64、型号与电气档、MCP、仿真回放、PI、PDN、热反馈、候选、截面和 SVG，再从源码逐个重新导出 17 套共 430 个文件并逐字节比较。ZIP 的内容顺序与时间戳固定，二进制或计时报告变化会改变归档摘要。
