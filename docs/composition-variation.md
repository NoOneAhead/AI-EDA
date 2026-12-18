# 四层组合板的工艺偏差、温升余量与独立数值复算

[后续局部热复算](composition-contact.md)复验了下文 14 个未知工况。这里保留原始程序的结果和失败记录。

**4.25 V 板的厚铜方案在指定假设下保住了 8 K 余量，余量超出目标仅 0.46 K。** 散热继续变弱，余量降到 6.24 K。带 CAN 的 5 V 板已经采用同一款厚铜叠层，在第一组偏差下仍超过 30 K 上限，搜索拒绝交付。结果只适用于声明的负载和热模型。

## 给 AI 的操作

沿用[叠层选择](composition-stack.md)的 `stack_search` 和内嵌的 `hardware_project`。在[名义输入](../output/composition-modules/variation-study/small_control/input.json)上只增加以下字段，就得到[偏差输入](../output/composition-modules/variation-study/small/input.json)。换成[另一份名义输入](../output/composition-modules/variation-study/combo_control/input.json)即可复用同一组假设。

```json
{
  "stress_cases": [{
    "basis": "Development stress only. Assume h=8 on both faces, all foils 5 um thinner, outer dielectrics 10 um thicker. No measured or supplier tolerances.",
    "h_w_m2k": 8,
    "copper_delta_um": [-5, -5, -5, -5],
    "dielectric_delta_um": [10, 0, 10]
  }]
}
```

- 当前适用于四层混合采集模块。可加 1 至 4 个不同的情景。按层从顶到底给出整数偏差，省略的数组按零处理。双面等效换热系数单位为 W/(m²·K)，要求 0.1 至 500。每组必须写明依据。这里的 8、6、−5 µm、+10 µm 和 8 K 设计余量均为开发假设。库内标称叠层和总板厚公差无法证明分层偏差、同时出现的概率或散热边界。
- 先检查材料、线距与钻孔约束，再按标称叠层布局、布线、加测试点和核对电热结果。每组假设在最终铜图形上改变厚度、层间距和散热条件，重建板和物理求解输入，复用原负载、压降和温升上限。偏差不会写进订板数据。每个候选的名义和偏差峰值共同参与余量与排序。
- 本例的四个工况来自两个通道和两组配对边界。每组偏差依次计算 300、360、500 µm 三个网格，每个网格完成四个工况后判定。提前失败时，只能把记录中的峰值解释成已算工况的最大值。结果不全保留 `UNKNOWN`，超限或余量不足保留 `FAIL`。同一请求共享 1800 s 预算，在求解步骤间检查。
- 日常先看 `artifacts`、`independent_review`、`risks` 和 `next`。成功简报为 `review_only`，独立复核在程序外完成。失败时无文件，可设置 `detail:true` 重跑，检查具体层厚、工况、热点、能量平衡与压降余量。[5 V 简报](../output/composition-modules/variation-study/combo/brief.json)和[详细记录](../output/composition-modules/variation-study/combo/detailed.json)均保留。

## 同一程序的设计选择

[冻结记录](../output/composition-modules/variation-study/freeze.json)绑定 Windows 开发程序 SHA-256 `ffb3739fe8c2ec5f3f22acf7ce00d7829effd8f95b6592257df7aae8eebb1dec` 和 344 份库 JSON 的清单摘要 `4a247bab537cfe48adfbe9043f9459667cbeb4fd717577e450303cda7b8b6a74`。所有候选都由模块声明生成。两板均为 90 × 54 mm，MCU、双通道 ADC、RS-485 和终端，外设声明 80 mA，环境端点 0 和 45 °C。5 V 板增加 CAN 且外设独立供电，本轮只允许上轮入选的 #37。4.25 V 板共用电源，允许两款叠层，优先较少器件、再优先较少铜量。

| 输入与候选 | 名义峰值 K | 偏差已算峰值 K | 剩余 K | 结果 |
| --- | ---: | ---: | ---: | --- |
| [4.25 V 名义](../output/composition-modules/variation-study/small_control/brief.json) #35 | 20.064 | | 9.936 | 两个候选均满足 8 K，选 #35 |
| [4.25 V 联合偏差](../output/composition-modules/variation-study/small/package/stack.json) #35 | 20.064 | 22.418 | 7.582 | 300 µm 首次不足，停止 |
| 同一搜索 #37 | 18.790 | 21.544 | 8.456 | 12 个偏差样本全部满足，改选 #37 |
| [4.25 V 再加 h=6](../output/composition-modules/variation-study/cooling/input.json) 仅 #37 | 18.790 | 23.757 | 6.243 | 第二个情景余量不足 |
| [5 V 名义](../output/composition-modules/variation-study/combo_control/brief.json) #37 | 27.947 | | 2.053 | 未要求额外余量，可复核 |
| [5 V 联合偏差](../output/composition-modules/variation-study/combo/input.json) #37 | 27.947 | 32.621 | −2.621 | 300 µm 超限，未交付 |

4.25 V 板从[全层 35 µm](../output/composition-modules/variation-study/small_control/package/receipt.json)改为[外层 70、内层 35 µm](../output/composition-modules/variation-study/small/package/receipt.json)。介质从 93/230/93 变为 93/130/93 µm，过孔焊盘从 740 增至 750 µm，钻孔压力检查的径向余量由 1.79 增至 6.79 µm。两版均为 50 个器件、32 个网络，BOM 和贴装表相同。26 个收据条目中 19 个改变，含四层铜、钻孔及工艺文件。实际收益包含叠层、过孔与重布线的共同影响。

交付的三个设计修订分别与[上轮](../output/composition-modules/portfolio-study)的 `small`、`reserve`、`combo` 相同，各有 25 份文件逐字节一致，搜索日志随请求改变。5 V 板为 58 个器件、37 个网络。三份包的独立 L2、几何、CAM 和 M09/M10/M11 均通过，制造反例分别拒绝 24、29、29 项。旧程序 `6f3b11c3…` 与新程序在两份名义输入上的收据逐字节相同。旧程序明确拒绝新增字段。[输入反例](../output/composition-modules/variation-study/controls.json)另含新程序 9 项拒绝。[厚铜版记录反例](../output/composition-modules/variation-study/small/rejected.json)共拒绝 17 项，包括缺少网格、重复工况、改铜厚、丢失压降余量、放宽限值和伪造淘汰原因。

## 从制造图形重建热网络

[独立实现](../experiments/module_heat.py)先核对收据、Gerber 正负图形、钻孔和连通性，按图形次序采样并扣除成孔。用每层薄片、层间介质、并联孔壁与双面散热边界重建有限体积网络，按焊盘覆盖面积分配器件功耗。复用已有 Python 稀疏直接解法，单独组装关联矩阵并求解，不读取 Rust 的温度场或热矩阵。用负载电流乘往返压降核对总铜耗，电阻损耗的空间分布由 Rust 的 `rail_audit` 在显式 `joule_map:true` 时输出。仅固定负载、`slices` 模型可用。

两种计算共享薄片假设、材料系数、器件热源、铜耗分布和网格定义。下表针对各板名义最热的第 3 号工况（从 0 编号），其余工况由 Rust 扫描和冷算。每格为名义 / 联合偏差下的独立复算温升，单位 K。补算列不写回提前停止的搜索日志。

| 修订 | 500 µm | 360 µm | 300 µm |
| --- | ---: | ---: | ---: |
| [4.25 V #35](../output/composition-modules/variation-study/references/small) | 17.164 / 20.038 | 20.064 / 23.172 | 19.245 / 22.418 |
| [4.25 V #37](../output/composition-modules/variation-study/references/reserve) | 15.045 / 17.501 | 18.790 / 21.544 | 16.887 / 19.515 |
| [5 V #37](../output/composition-modules/variation-study/references/combo) | 24.066 / 28.325 | 27.553 / 32.207 | 27.947 / 32.621 |

只算 500 µm 会漏掉 #35 余量不足和 5 V 超限。#35 补算到 360 µm 后，余量从提前停止处的 7.58 K 进一步降至 6.83 K。#37 在[更弱散热下的复算](../output/composition-modules/variation-study/cooling/crosscheck.json)为 23.757 K，只剩 6.243 K 余量，低于 8 K 目标。

保持 5 V 板走线和 300 µm 网格不变，名义 27.947 K。单改铜厚为 [29.640 K](../output/composition-modules/variation-study/references/combo/foil.json)，单改介质为 [28.236 K](../output/composition-modules/variation-study/references/combo/dielectric.json)，两项同时改变为 [29.953 K](../output/composition-modules/variation-study/references/combo/stack.json)。仅减弱散热到 h=8 即达到 [30.576 K](../output/composition-modules/variation-study/references/combo/air.json)。

- 23 次 8×8 子采样的热点单元及层号均相同，峰值最大绝对差 2.33×10⁻⁷ K 以内。独立计算共 51 次，最大能量残差小于 10⁻¹¹ W。
- 其中 14 组另做 16×16 和 32×32 铜面采样，固定电损耗和热网格。相比 8×8，峰值最大改变 0.2263 K，28 次中有 9 次热点移动。改变热网格还可带来数 K 的差异。没有网格收敛证明，不能将差值作为实物误差上界。
- 原生局部细化对照共尝试 16 组。5 V 板的 [500/250 和 400/200 µm](../output/composition-modules/variation-study/references/combo/contacts.json) 在名义工况下分别为 27.627 和 27.104 K。其余 14 组保留 `UNKNOWN`。两种 4.25 V 叠层的部分焊盘强制分割线间距仅 5 µm，低于现有 8 µm 下限。改用 [720/180 和 720/120 µm](../output/composition-modules/variation-study/references/reserve/contacts.json) 后，同一单元仍混入多个孔壁。5 V 最细尝试触发计算预算。未移动焊盘或放宽判据。[先导记录](../output/composition-modules/variation-study/pilot.json)保留冻结前的无效网格和失败。

## 冷算、局部修改与撤销

[整次搜索冷算](../output/composition-modules/variation-study/small/cold.json)复现厚铜方案的全部 26 个文件及收据。首组偏差的 20 个记录样本另起进程复算，覆盖入选的 12 个样本和两个淘汰候选各 4 个样本。热点单元一致，最大温升差 1.01×10⁻⁸ K 以内，最小压降余量差均小于 10⁻⁶ mV。附加的[双情景搜索](../output/composition-modules/variation-study/cooling/brief.json)对 #37 先复现 h=8 全部 12 个结果，再于 h=6 的第二个网格因余量不足停止，未交付。其 `detail:true` 回包依照实验脚本文件名保存在 `brief.json`。

[局部事务](../output/composition-modules/variation-study/local/transaction.json)单独打开入选的 `hardware_project`，执行前核对修订和 25 份文件。现有预览从 RS-485 的方向控制网络搜索可行微移，在本次运行中将 `phy_R6` 沿 X 正向移动 100 µm。只有 DIR、GND 改变，30 条网络保持原样。冷算得到 `44729761…`，独立回读、几何、CAM 与 M09/M10/M11 通过。撤销后 `abd8dbba…` 设计和收据均恢复。

编辑事务只处理入选项目，偏差判据保存在搜索日志。验证脚本对[编辑后的修订](../output/composition-modules/variation-study/local/edit/cold/receipt.json)重新计算两档名义细网格和 h=8 联合偏差的三档网格，同时核对该修订的名义粗网格结果。[实际余量](../output/composition-modules/variation-study/local/edit/reserve.json)为 8.45576 K。编辑后未重做 h=6 或独立矩阵复算，未自动重新选择叠层。

## 成本

同一命令行调用形式，表中每行一次。Token 用 `o200k_base` 计数，时间为单次墙钟，任务间有并行竞争。两次名义对照使用逐字节相同的输入，输出路径影响简报长度。不据此认定程序有加速。主搜索采样峰值内存低于 474 MiB。

| 调用 | 输入 / 输出 B | 输入 / 输出 Token | 秒 |
| --- | ---: | ---: | ---: |
| 4.25 V 名义，旧程序 | 1621 / 1559 | 556 / 476 | 290.09 |
| 4.25 V 名义，本轮 | 1621 / 1558 | 556 / 476 | 344.93 |
| 4.25 V 联合偏差 | 1870 / 1726 | 632 / 521 | 453.65 |
| 同一请求整次冷算 | 1870 / 1723 | 632 / 521 | 365.06 |
| 4.25 V 仅 #37 两组偏差，详细 | 2040 / 11482 | 677 / 4253 | 301.39 |
| 5 V 名义，旧程序 | 1876 / 1790 | 653 / 541 | 229.18 |
| 5 V 名义，本轮 | 1876 / 1789 | 653 / 541 | 153.35 |
| 5 V 联合偏差，简报拒绝 | 2125 / 713 | 729 / 194 | 295.29 |
| 5 V 联合偏差，详细拒绝 | 2139 / 7242 | 733 / 2615 | 221.40 |

详细验收单独记账。下表为各组调用时间之和，部分重复复算用于验证不同入口。独立几何回读耗时 2.35、2.45、3.03 s。Python 的 51 次热组装和求解另计 365.71 s。热图由脚本本地消费，归档只存摘要、参数、哈希与成本。映射的 Token 当量不代表日常 AI 简报或计费量。

| 项目 | 次数 | 输入 / 输出 B | 输入 / 输出 Token | 秒 |
| --- | ---: | ---: | ---: | ---: |
| 首组偏差所有已算候选冷算 | 20 | 1656236 / 83964 | 657464 / 32089 | 487.43 |
| 入选包 `--audit --exe` 名义细网格 | 8 | 637864 / 32129 | 253360 / 12341 | 93.27 |
| 同一入口入选偏差复算 | 12 | 956784 / 48175 | 380016 / 18477 | 87.00 |
| 含 h=6 的独立复算所需电损耗图 | 23 | 1985231 / 47710396 | 787608 / 28111113 | 396.56 |
| 局部细化原生对照 | 16 | 1339836 / 14625 | 531666 / 4899 | 21.05 |
| 入选声明单独构建 | 1 | 1486 / 1587 | 516 / 519 | 35.13 |
| 编辑 MCP 交互 | 21 | 7809 / 133959 | 2802 / 53214 | 72.04 |
| 编辑命令行冷算 | 1 | 1743 / 888 | 629 / 351 | 73.99 |
| 编辑后名义细网格 | 8 | 638120 / 32093 | 253480 / 12341 | 181.97 |
| 编辑后偏差 | 12 | 957168 / 48181 | 380196 / 18473 | 226.60 |

## 本地复验

沿用[开发编译和验证环境](composition-thermal.md#本地复验)，另需 NumPy、SciPy。下例在仓库根目录运行，写入目录需为新路径。归档的 `next` 保留实测时路径。

```powershell
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = 'build/gerberparser;build/em19/independent;experiments'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$exe = 'target/composition/release/aieda.exe'
$lab = 'output/composition-modules/variation-study'
python -B -m unittest -v test_module_heat
python -B experiments/composition.py --audit "$lab/small/package"
python -B experiments/composition.py --audit-edit "$lab/local"
& $exe hdi "$lab/small/input.json" --out build/repeat-variation
python -B experiments/composition.py --audit build/repeat-variation --exe $exe
python -B -c "from pathlib import Path; import composition as api, module_trials as t; t.variation_study(Path('target/composition/release/aieda.exe').resolve(), Path('build/repeat-variation-study'), api)"
```

末行耗时较长，重做五份声明、回读、反例、局部修改和热对照。可选 `before` 传入上轮程序路径，增加两份名义输入和两个新增字段拒绝对照。默认只核对当前程序。独立热求解使用上轮同修订的制造文件，记录其收据摘要。检查当前交付时先验证这 25 份文件一致。编译环境变化可能改变程序文件摘要。

复用已有模块库、混合采集编译、工艺筛查、确定性布局布线、电热调度、CAM 回读、稀疏解法和局部事务。通用 Rust 实现及测试 4 个文件增加 278 行、删除 2 行。实验、独立判据及测试 6 个文件增加 990 行、删除 21 行。按板名增加的 Rust 分支为 0 行。本轮覆盖两种既有组合在不同工艺和散热条件下的选择，未增加板型。Rust 格式、全目标 Clippy、锁定离线测试完成，735 通过、0 失败、1 忽略。另有 4 个 Python 小算例通过。

## 边界与后续

本轮给出了同一热模型的独立组装和数值复算。负载上界、器件功耗分配、板与环境的换热、封装接触和结温仍缺独立依据。建议下一步先解决强制焊盘边界与多孔壁的局部细化，保留能量守恒和计算上限，再引入带来源的层厚范围、器件满载和散热边界，对同一声明重算余量。5 V 超限仍需在供电损耗、散热和负载间权衡。

本页全为开发试验。冻结十题 L3 仍为 6/10，完整修改回滚证据仍为 2 块。USB、BGA、综合板制造缺证和 DDR 未连通记录保留。盲题封存，未增加 L4、实物或认证结论。未执行正式 Windows 发布门槛。
