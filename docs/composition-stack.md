# 四层组合板的供电、铜厚和介质选择

后续的[工艺偏差与热复算实验](composition-variation.md)沿用本页交付的三个修订，检查铜厚、介质与散热偏差怎样改变选型，并从 CAM 重建热网络。

[上次的固定铜层对照和重布线](composition-thermal.md) 确认了两个问题。同样是加厚铜箔，介质和接入平面不同，温升方向可能不同。共用稳压器还会把功耗集中在同一封装。现在可用已有的 `stack_search` 传入原生 `hardware_project`，让程序逐项重建所允许的方案。旧的 `review_package` 搜索仍用于固定走线的对照。

## 给 AI 的最短调用

[完整声明](../output/composition-modules/portfolio-study/combo/input.json) 内含层级实例、端口、参数和预算。下面的 Python 片段从上次的输入生成同一个搜索请求。

```python
import json
from pathlib import Path

base = Path("output/composition-modules/thermal-study/separate/input.json")
q = dict(op="stack_search", package=json.loads(base.read_bytes()), choices=[
    dict(copper_um=[70, 35, 35, 70], external_rail="independent"),
    dict(copper_um=[70, 35, 35, 70], external_rail="shared"),
    dict(copper_um=[35, 35, 35, 35], external_rail="independent"),
    dict(copper_um=[70, 70, 70, 70], external_rail="independent"),
], priority="fewer_parts")
```

- 只比较显式给出的 1 至 8 个组合。每项完整指定供电方式和四层铜厚。可加 `laminate_entry` 指定与该铜厚相符的材料库条目。省略条目表示允许使用该铜厚的库内默认项，普通铜优先最薄外侧介质。未列出的原始方案不参与排名。
- 适用范围是四层混合采集组合，要求有且仅有一个版本化的 `external_rail` 参数提供者。这里显式使用 `spi_host =1.1.0`。程序不升级旧实例。独立输出共地，J1.3 由 VCC 换成 VEXT，不能将两路稳压输出并联。接口电流、引脚复用和其它连接沿用原声明。
- `min_drill_margin_um` 和 `min_rise_margin_k` 均默认 0，可按项目要求提高。前者是考虑钻头、成孔、双轴偏移、边缘损失和保留环宽后的径向余量。它与标称孔环余量、实际板厂承诺有不同的定义。先做材料匹配和孔环筛选，再按工艺线宽、间距、过孔和边距重新布局布线。测试点加入后检查同网开口和两面铜量估计值。
- 运行原有电源、工况和 CAM 复核。默认网格最热工况先用两种较细网格，发现越限可提前拒绝。候选须检查完每个通道和输入角点，所有工况的默认及两种细网格温升共同取最大值。提前拒绝行列出的峰值仅覆盖已算样本。供电压降及模拟误差沿用原电气筛查范围。细网格用于温升敏感性，不能证明网格收敛。
- 只有 `screened` 行能入选。默认 `fewer_parts` 依次最少器件、最少铜厚总和、最低峰值温升。`lower_rise` 把温升排在首位，再比较器件数和铜厚总和。最后以较大孔环余量和修订号稳定消除并列。铜厚总和仅在板面积相同的候选中用作材料比较，不能折算为报价。
- 未知材料、未完成的工况或几何疑点保留 `UNKNOWN`，实算越限保留 `FAIL`。达到搜索总时间预算时不交付已算的局部最优解。预算在候选和求解步骤间检查，正在运行的计算可能跨过时限。CPU、内存为实验监测值，未实现操作系统强制配额。
- 默认简报分列产物、独立复核、风险和下一个命令。材料摘要与工程缺口保存在收据、源和 `stack.json`，可用 `detail:true` 获取完整搜索过程。可另取收据的 `execution` 单独重建选中的项目。主修订仍由声明、PCB、原理图和 CAM 清单决定，搜索历史单独纳入收据文件摘要。

## 固定程序和设计变化

本轮 Windows 开发程序 SHA-256 为 `6f3b11c3d5d47d6e68360e6f80de4f1a0fc7f6ffeea600d651f9a6e68886369f`，344 份库 JSON 的[组合摘要](../output/composition-modules/portfolio-study/freeze.json)为 `4a247bab537cfe48adfbe9043f9459667cbeb4fd717577e450303cda7b8b6a74`。没有修改库。全部沿用上次 90 × 54 mm、四层、0 至 45 °C、外接 80 mA、压降 3%、温升 30 K 的约束。供电偏差 ±5%，每个板有低温低压、高温高压两个配对角点，每个角点两个 ADC 通道，共四个工况。未遍历所有温度电压的交叉组合。

### 5 V 双通道 ADC、RS-485 和 CAN

[简报](../output/composition-modules/portfolio-study/combo/brief.json) · [逐项记录](../output/composition-modules/portfolio-study/combo/package/stack.json) · [交付收据](../output/composition-modules/portfolio-study/combo/package/receipt.json) · [独立回读](../output/composition-modules/portfolio-study/combo/independent.json)

| 供电 | 材料条目 | 外 / 内铜 µm | 介质 µm | 器件数 | 默认峰值 K | 细网格已见峰值 K | 决定 |
| --- | ---: | ---: | --- | ---: | ---: | ---: | --- |
| 独立 | 37 | 70 / 35 | 93 / 130 / 93 | 58 | 24.066 | 27.947 | 入选，余量 2.053 K |
| 共用 | 37 | 70 / 35 | 93 / 130 / 93 | 54 | 29.618 | 38.080 | 超温，CTX 同网开口 |
| 独立 | 35 | 35 / 35 | 93 / 230 / 93 | 58 | 26.692 | 30.376 | 超温 |
| 独立 | 46 | 70 / 70 | 305 / 630 / 305 | 58 | 29.016 | 31.205 | 超温 |

四个方案默认网格都在 30 K 以内。选中方案 `a51d44545140` 与上轮手工试出的外层厚铜修订相同，有 37 个网络、212 个端子。相对共用供电增加了稳压器、两颗电容和预载电阻。共用方案的独立 M09 保持 UNKNOWN。加厚内层时材料条目和介质同时变化，不能用此对照断言内层厚铜导致温升升高。该因果问题可参看[上轮固定铜层试验](composition-thermal.md)。

### 4.25 V 双通道 ADC 和 RS-485

从原 [acquisition 声明](../output/composition-modules/thermal-study/acquisition/input.json) 显式选择 `spi_host =1.1.0`，保持 PA1 方向控制、共用稳压器、50 个器件、32 个网络、185 个端子。三项都完成了四个工况的 500、300、360 µm 网格计算。

| 材料条目 | 外 / 内铜 µm | 介质 µm | 孔环压力余量 µm | 默认峰值 K | 三种网格峰值 K |
| ---: | ---: | --- | ---: | ---: | ---: |
| 35 | 35 / 35 | 93 / 230 / 93 | 1.789 | 17.164 | 20.064 |
| 11 | 35 / 35 | 120 / 1530 / 120 | 1.789 | 19.236 | 22.649 |
| 37 | 70 / 35 | 93 / 130 / 93 | 6.789 | 15.045 | 18.790 |

- [默认偏好](../output/composition-modules/portfolio-study/small/package/stack.json)选 35 号，修订 `4e8e2a87d2e9`。前两项器件数和铜厚相同，温升决定次序。两项的外侧介质和芯板都变化。
- [只将压力余量下限提高到 5 µm](../output/composition-modules/portfolio-study/reserve/package/stack.json) 后，前两项在布线前出局，入选 37 号 `abd8dbbafe84`。这是主动设置的工程偏好，未作为默认要求。厚铜方案标称孔环余量仍仅 2 µm，不能用压力余量 6.789 µm 替代。
- [只将偏好改成 `lower_rise`](../output/composition-modules/portfolio-study/cool/package/stack.json) 后，三项候选的全部计算记录与默认组完全相同，赢家切换为温升最低的 37 号。它与提高孔环余量后选中的修订一致，两组选择原因保留在各自收据里。

四组入选搜索的六项独立检查全部通过。另做 32 次细网格冷算，所有热点位置和限值判断与搜索一致，最大温差 2.87 × 10⁻⁹ K 以内。这里的 32 次含同一赢家在两种选择依据下的重复复验。

## 交付、复验和修改

搜索记录随 `stack.json` 纳入收据。独立脚本从声明、材料表、最终铜层和收据重建选项、入选请求、压力余量、排序和工况覆盖，分别检查 L2、几何、CAM、M09、M10、M11。独立脚本对非入选项的排名使用所记录的数值。另用相同程序逐项直接生成 [4 个双接口候选](../output/composition-modules/portfolio-study/combo/direct.json)和 [3 个单接口候选](../output/composition-modules/portfolio-study/small/direct.json)，核对板标识、工况和材料，再独立回读制造图形文件。三个不同入选修订的 25 个原交付文件均与各自的直接生成结果逐字节相同。收据另含搜索记录的索引和摘要。

[命令级拒绝记录](../output/composition-modules/portfolio-study/controls.json)含非法供电、注入坐标、旧模块版本、等价重复项、无兼容材料、孔环压力余量要求 7 µm 和总时限 1 s。均未交付。时限反例约 1.36 s 返回，所有候选为 UNKNOWN。每个入选搜索包另做 [8 类记录篡改](../output/composition-modules/portfolio-study/combo/rejected.json)，包括重复细网格、漏工况、旧铜层、伪造余量、错介质、改峰值、改限制和错索引。普通铜包的独立制造负例 24 项，厚铜包 29 项。

[局部修改事务](../output/composition-modules/portfolio-study/local/transaction.json)从 5 V 入选修订的独立 `hardware_project` 声明打开。按 CAN 发送网络搜索可移动的双端元件，得到 `line_R` 右移 100 µm。仅 CTX 和 VCC 变化，35 个网络不变，原 465 段中保留 462 段，新增 5 段，过孔未移动。局部计算 14.285 ms，完整冷算 224.57 s，冷算与提交修订同为 `16806b88932b`。[独立复核](../output/composition-modules/portfolio-study/local/edited-independent.json)六项通过。撤销后重新核对原收据和文件，恢复 `a51d44545140`。修改后父板温升记录失效，仅复用网格尺寸，[另算 8 次](../output/composition-modules/portfolio-study/local/edit/meshes.json)得到最高 27.9471 K。

## 成本

同一 Windows 主机、`aieda hdi - --out`，标准输入和回复按 UTF-8 实测，Token 用 `o200k_base`。单板前后对照使用同一份项目输入和等长输出目录。[旧程序](../output/composition-modules/portfolio-study/combo/before.json) SHA-256 为 `49d05805728b9a0374a8d8e3e9acbc616d86e12aa9c96ef3c85b5e2a2e58f1f4`。两组单板的前后收据都完全相同。[4.25 V 旧程序数据](../output/composition-modules/portfolio-study/small/before.json)亦可复查。以下逐项生成与批量搜索使用相同候选集合，逐项路径较长且回复含路径。逐项只细算默认峰值工况，批量给每个入围方案增加其余工况。并行运行时有资源竞争，单次墙钟时间仅描述本次运行。

| 调用 | 次数 | 输入 / 输出 B | 输入 / 输出 Token | 秒 |
| --- | ---: | ---: | ---: | ---: |
| 5 V 单项旧程序 | 1 | 1775 / 2023 | 629 / 657 | 77.48 |
| 5 V 单项新程序 | 1 | 1775 / 2024 | 629 / 657 | 100.39 |
| 4.25 V 单项旧程序 | 1 | 1475 / 1611 | 514 / 531 | 41.78 |
| 4.25 V 单项新程序 | 1 | 1475 / 1611 | 514 / 531 | 57.90 |
| 5 V 逐项 | 4 | 7095 / 7784 | 2515 / 2512 | 566.62 |
| [5 V 搜索](../output/composition-modules/portfolio-study/combo/cost.json) | 1 | 2045 / 2272 | 709 / 696 | 593.01 |
| 4.25 V 逐项 | 3 | 4445 / 4839 | 1547 / 1574 | 142.99 |
| [4.25 V 默认搜索](../output/composition-modules/portfolio-study/small/cost.json) | 1 | 1672 / 1691 | 572 / 523 | 485.16 |
| [4.25 V 提高余量](../output/composition-modules/portfolio-study/reserve/cost.json) | 1 | 1698 / 1662 | 582 / 499 | 242.33 |
| [4.25 V 温升优先](../output/composition-modules/portfolio-study/cool/cost.json) | 1 | 1671 / 1695 | 572 / 519 | 263.78 |

5 V 搜索的交互 Token 合计从 5027 降至 1405，4.25 V 默认从 3121 降至 1095。节省的是交互和手动组织候选的工作量，计算耗时仍较高。每次搜索的所有候选共享 1800 s 预算，采样峰值均低于 316 MiB。详细验收开销另列，每次温升冷算都重新发送完整铜层。单独使用 `--audit` 可省去这些求解。

| 复验对象 | 独立回读 s | 细网格调用 | 输入 / 输出 B | 输入 / 输出 Token | 冷算合计 s |
| --- | ---: | ---: | ---: | ---: | ---: |
| [5 V 入选](../output/composition-modules/portfolio-study/combo/meshes.json) | 8.80 | 8 | 754976 / 39490 | 299224 / 14917 | 160.25 |
| [4.25 V 默认](../output/composition-modules/portfolio-study/small/meshes.json) | 4.03 | 8 | 643944 / 32079 | 255704 / 12333 | 206.88 |
| [4.25 V 提高余量](../output/composition-modules/portfolio-study/reserve/meshes.json) | 3.07 | 8 | 637864 / 32129 | 253360 / 12341 | 92.20 |
| [4.25 V 温升优先](../output/composition-modules/portfolio-study/cool/meshes.json) | 2.38 | 8 | 637864 / 32129 | 253360 / 12341 | 64.69 |
| 5 V 局部修改 | | 8 | 755488 / 39491 | 299464 / 14939 | 128.30 |

局部修改 MCP 测试含预览、提交、失败对照、读取和撤销，21 次共 8387 / 138366 B，3030 / 55648 Token，201.50 s。命令行冷算另一次 2032 / 888 B，740 / 357 Token。上述 8 次温升重算单列。详细记录保留在[编辑摘要](../output/composition-modules/portfolio-study/local/edit/summary.json)。

## 复现

沿用[本地编译和验收依赖](composition-thermal.md#本地复验)。下例在项目根目录执行，输出目录须为新路径。将 `combo` 改为 `small`、`reserve` 或 `cool` 可复验其它组。简报中的 `next` 使用当时的本机输出路径。

```powershell
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = 'build/gerberparser;build/em19/independent;experiments'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$exe = 'target/composition/release/aieda.exe'
$lab = 'output/composition-modules/portfolio-study'
& $exe hdi "$lab/combo/input.json" --out build/repeat-module-stack
python -B experiments/composition.py --audit build/repeat-module-stack --exe $exe
python -B experiments/composition.py --audit-edit "$lab/local"
python -B -c "from pathlib import Path; import composition as api, module_trials as m; m.stack_study(Path('target/composition/release/aieda.exe').resolve(), Path('build/repeat-module-study'), api)"
```

末行重算所有搜索输入，运行直接对照、拒绝、冷算和局部修改，耗时较长。可选 `before` 传入上轮程序路径做相同输入的单板对照。原始固定走线搜索[新旧程序对照](../output/composition-modules/portfolio-study/legacy.json)使用 `examples/acceptance/stack-search.json`，两次修订和收据完全相同。[模块回归](../output/composition-modules/portfolio-study/regression.json)覆盖 12 个设计、7 次编辑、26 个拒绝反例。10 个引脚组合中 6 个交付并通过，其余保留失败。

复用了层级编译、库内材料和孔径规划、测试点、热恢复、表面检查、制图、CAM、回读和编辑事务。通用 Rust 实现和测试 9 个文件增加 571 行、删除 73 行，实验与独立回读 3 个文件增加 499 行、删除 12 行。按板名新增分支 0 行。fmt、全目标 Clippy 和锁定离线测试完成，733 通过、0 失败、1 忽略。

## 尚未验证

工艺和温升均为设计筛查。RS-485 的 70 mA 仍是情景输入，负载上限、热接触、热源分配、稳压精度和启动瞬态需要补证。板厚与阻抗、剩铜、实际蚀刻和电镀能力需板厂确认。独立检查针对交付一致性和制造几何，冷算用同一个 Rust 求解器。未获得独立热模型、实测或供应商放行。应优先补实际器件工况和工艺偏差数据，再比较不同约束下能否保持余量。

本页全为开发试验。冻结十题 L3 仍为 6/10，完整修改回滚证据仍为 2 块。USB、BGA 和综合板的制造证据缺口及 DDR 未连通记录保留。盲题未开启，没有新增 L4、实物或认证结论。
