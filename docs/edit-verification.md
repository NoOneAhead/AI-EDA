# 三块板的局部修改和回滚

开发验证沿用 [v0.71 原始公开输入](../examples/acceptance/public.json)及 [分级规则](acceptance-stages-060.md)。正式 L3 仍为 6/10，新增待提升到 L3 为 0。本轮增加第 3 题的 M12 证据。USB、BGA、综合板仍缺制造或装配证明，DDR 仍有开路。L4、实物和认证未通过。没有开启盲题或调整时间、内存与布线预算。

## 可重复的修改

[程序与库摘要](../output/development/transactions/freeze.json)固定同一个 Windows 可执行文件 `53b14e22651f0555771dec09e60daacd9ea5b9a4bf4e34d81bc628d08f8b83bd` 和 347 份库 JSON。只在实验调度中引用题号。先经 `hardware_project` 生成两遍，再经 MCP 打开工作副本。现有 `branch_048` 按器件的真实引脚数和位号排序，逐个尝试四个方向移动 100 µm。提交后在另一进程执行 `review_replay`，核对设计、原理图、CAM、收据和部件位移范围，最后在原会话撤销。保留失败尝试和错误调用。

| 原始输入 | 两次冷算相同的收据内文件 | 选中的移动 | 重布网络 | 保留网络 | 保留原线段 |
|---|---:|---|---|---:|---:|
| [两层采集](../output/development/transactions/1/edit.json) | 21 | C1 向右 | F1、GND | 11/13 | 150/153 |
| [四层 MCU](../output/development/transactions/2/edit.json) | 24 | C10 向右 | VCC、GND | 18/20 | 294/297 |
| [四层精密采集](../output/development/transactions/3/edit.json) | 23 | C1 向右 | AIN1、GND | 20/22 | 218/221 |

[开发验证汇总](../output/development/transactions/summary.json)中，三块板都重新计算 M12。第 1、3 题另行重放独立分级，均维持 L3 通过、L4 未知。第 2 题只复验本轮的修改、交付和回滚，没有重新执行 MCU 的全套六组判据。旧程序在第 3 题的 [打开请求](../output/development/transactions/guards/old.json)就拒绝修改，历史记录保持 UNSUPPORTED。分级调度从第 72 轮起要求可编辑精密工程必须交付修改证据，工程拦截仍计 UNKNOWN。

## 精度与证据范围

`review_open` 和每个候选都从器件库重新生成电气模型、封装、叠层、旁路和负载约束。子包 `design.json` 中的 `precision` 摘要把模型和复算结果纳入物理修订。`source.json` 保留 `edited_accuracy`，含两组网格、端口电压、电阻矩阵和各通道误差。MCP 默认答复只列最坏误差、约束、余量、网格差和参考偏移。编辑期间独立验收保持 UNKNOWN。

- C1 移动后，AIN1 总长增加 82 µm，GND 减少 100 µm。第一路高温铜阻从 0.127356 Ω 变为 0.127687 Ω。两组网格取最坏值，父板 2.483991729 mV，子板 2.483991757 mV，限值 2.5 mV。子板网格间相差 0.1227 µV，大于本次移动带来的变化，无法据此判断实际精度优劣。
- 在 `rail_audit` 设置 `detail:true` 和 `electric_nets:["GND","VREF"]`。全体电源轨与温度保持耦合，按需返回选中网络的电导、节点和注流。限 1 至 8 个不重复的已加载网络，共 150,000 条边以内。完整矩阵仍限 60,000 个温度单元。第 3 题有 64,896 个单元。
- [独立复核](../experiments/precision_edit.py)从交付的 Gerber、钻孔和物料表复查铜连通、器件、旁路和工艺，再从实际走线、过孔和高温条件重算串联电阻。从负载重建电流，固定每个网络最后一个节点，用 SciPy 稀疏直接法重算 DC 和三端口等效电阻。按输入端点和独立误差符号组合复算四路误差。四份图的最大 KCL 残差低于 1.8×10⁻¹⁴ A，端口电压差低于 4.7×10⁻¹³ V。网格构造和温度场仍来自 Rust。
- [26 个反例](../output/development/transactions/3/negative.json)含替换网格、删除电流、篡改压降或电阻、伪造器件依据和回滚。另用父子最坏值中点生成[收紧上限的输入](../output/development/transactions/guards/bound.json)，子板超限时拒绝提交且父板保持原状。该边界反例只检验判定逻辑。
- 还需确认近地输入偏置电流、动态采样电荷、全温误差、实际参考纹波、主机电平和时序。[额定负载压力测试](../output/development/transactions/3/electrical.json)假定 10 mA 时，误差超限约 0.346 mV。应用额定和工况证据不足，不能用于投产放行。

## 成本

归档中的 `historical_cost` 与 `cost` 使用相同三份原始请求。两次测量间有编译与验证并行负载，耗时为本机观测。第 2 题单次默认 CLI 用时 256.22 秒，约占本轮三次合计的 97%。Token 使用 `o200k_base` 对实际请求和响应计数。

| 入口 | 调用次数 | 输入 / 输出字节 | 输入 / 输出 Token | 秒 |
|---|---:|---:|---:|---:|
| v0.71 默认 CLI | 3 | 2,665 / 3,152 | 893 / 1,081 | 147.56 |
| 开发版默认 CLI | 3 | 2,665 / 3,152 | 893 / 1,081 | 264.64 |
| v0.71 默认 MCP | 3 | 3,001 / 4,534 | 992 / 1,521 | 145.02 |
| 开发版默认 MCP | 3 | 3,001 / 4,534 | 992 / 1,521 | 238.04 |
| 详细冷算 | 6 | 5,414 / 454,436 | 1,810 / 171,322 | 454.28 |
| 修改验收含读文件、反例和撤销 | 79 | 23,533 / 2,040,942 | 8,452 / 815,662 | 313.02 |
| 独立进程回放修改 | 3 | 3,467 / 2,859 | 1,244 / 1,138 | 312.25 |
| 供独立求解的矩阵导出 | 4 | 199,984 / 7,445,156 | 77,396 / 3,656,909 | 11.27 |

矩阵只在本地审查进程间传输，表中列出等价 Token 数。SciPy、几何回读和计数器运行耗时不计入生成耗时。早期试跑的第 3 题冷回放约 12.35 秒，最终归档的一次为 19.03 秒。带故意错误目标修订的[精简操作](../output/development/transactions/guards/guard.json)另用 7 次调用，2,609 / 9,888 字节，946 / 3,459 Token，37.75 秒。

相对 `edb869a1`，通用 Rust 接口、修订绑定与矩阵导出含测试 +164/−11 行，精密模型与测试 +118/−1 行。没有为题号、组合或器件位置增加生产分支。Python 验收 +831/−67 行，复用既有端口求解、ERC、制造检查、冷算与 MCP 编排。Rust 全量回归 802 项通过，保留原有 1 项忽略。Python 定向测试 64 项通过。

## 复验

在项目根目录使用已有验证环境。离线回放读取已存档的程序输出，不调用可执行文件。

```powershell
$env:PYTHONPATH = 'build/gerberparser;build/em19/independent;experiments'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
python -B -c "from pathlib import Path as P; import peer_061 as p; print(p.edit_study(P('output/development/transactions'))['projects'])"
```

重新生成需提供新目录、当前阶段的程序和修改前的程序。型号库须与归档对应。在另一次构建上复验时应单独标记程序摘要。

```powershell
python -B -c "from pathlib import Path as P; import peer_061 as p; print(p.capture_edit_study(P('build/adc/repeat'),P('build/adc/matrix2.exe').resolve(),P('build/transfer/bias.exe').resolve())['projects'])"
```

## 精密板预览后的确认成本

[同输入对照](../output/development/confirmation/summary.json)以本页第 3 题为基础。新程序 SHA-256 为 `98aaeb3198cb8a65c0e2701266dfd5e6cd1f7545b378bc3de4b8b8d6c1b508d3`。复用现有 `review_move` 的单次确认机制。先重新构建模型、试走线、验证全板与固定测试接入，再检查完整模型输入和铜图的摘要。只有 `expected`、原修订、移动、预算和新输入全部一致时，才复用这次预览的温度与精度结果。每次提交都生成新的子包并核对目标修订。撤销后的第二次相同提交全量求解。没有给冷算或独立检查提供复用入口。

每个样本打开一次，做两轮预览、确认、撤销、无预览提交、再撤销，最后关闭。两次提交命令完全相同。开启 `profile:true` 单独检查 `precision_solved` 与 `precision_reused` 阶段。表内耗时按每个样本 12 次 MCP 调用统计，包括两次确认。

| 顺序 | 确认合计 s | 无预览合计 s | 全程 s | 输入 / 输出字节 | 输入 / 输出 Token |
|---|---:|---:|---:|---:|---:|
| [旧版并发测量](../output/development/confirmation/concurrent.json) | 20.361 | 19.299 | 71.670 | 4,106 / 22,211 | 1,523 / 7,764 |
| [新版第一次](../output/development/confirmation/first.json) | 1.646 | 11.072 | 31.404 | 4,106 / 22,337 | 1,523 / 7,786 |
| [旧版对照](../output/development/confirmation/control.json) | 11.290 | 11.321 | 40.562 | 4,106 / 22,189 | 1,523 / 7,754 |
| [新版第二次](../output/development/confirmation/repeat.json) | 1.648 | 11.798 | 32.074 | 4,106 / 22,337 | 1,523 / 7,786 |

两次新版确认耗时的均值相对夹在中间的旧版对照降低约 85.4%。并发样本保留，不用于估算降幅。小样本不能外推整板速度。两次从原始输入冷算和一次子修订回放的 [72 个文件摘要](../output/development/confirmation/identity.json)与前一节的交付包逐字节匹配，含全部收据。复用旧档案中的同一份字节。Rust 通用事务 +24/−12 行，精度逻辑及反例 +80/−3 行，Python 复验 +123 行。全量测试通过 803 项，保留 1 项原有忽略。

```powershell
python -B -c "from pathlib import Path as P; import branch_048 as b; print(b.compare_confirmation(P('output/development/confirmation'),P('output/development/transactions/3')))"
```
