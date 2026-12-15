# 无源器件选型与二端口电路综合

## 用法

在仓库根目录运行，使用带有 `library` 的同版可执行文件。两个操作均支持 `aieda hdi -`，以及 MCP 的 `study_open` 和 `pulse_read` 分页。

```powershell
$exe = ".\target\release\aieda.exe"
$sys = Get-Content output/v0.28.0/F/revised/system.json -Raw | ConvertFrom-Json
$sys.op = "resolve_bom"
$sys | Add-Member update_lands $true
$sys.detail = $false
$sys | ConvertTo-Json -Depth 64 -Compress | & $exe hdi -
```

`resolve_bom` 接受 `boards[{id,text,bom?,expected?,limits?}]`。若提供原 BOM 或引脚连接契约，先逐项与 DSL 校验。只改直接声明的 `part`，不改 `device` 或具名料号。通用名称、未知数字开头的型号和缺失值可能需要消歧。模块展开后的元件没有直接声明时拒绝隐式改写。原有的工业系统 `requirements` 不自动转换成各元件的端电压或功率。

每板的 `limits` 按位号指定 `min_voltage_v`、`min_power_w`、`max_tolerance_pct`、`dielectric`、`continuous_v`。例如 `{"A":{"continuous_v":2},"B":{"min_voltage_v":75,"dielectric":"C0G"}}`。电阻按容差下限检查连续耗散 V²/R，电容标注的电压按最低额定值选料。缺少工作电压时不推定其值。无匹配时保留占位并返回拒绝理由。默认保留原焊盘并报告与参考图形的差异，`update_lands=true` 在副本中生成新焊盘。两种模式均重新解析、校验网表和已声明的硬 ERC 规则。输出 `ok` 仅表示本次名义选型是否完成，`qualified=false`。

设置 `detail=true` 后，`rows` 逐项记录原值、引脚网络、料号和焊盘处理。`devices[mpn]` 与 `profiles[profile]` 给出参数、制造商、来源、封装和假设。`boards` 含原板 SHA-256、可编辑板源和修订 BOM。将副本中的 `text` 与 `bom` 一并回填到原系统副本后再运行 `hardware_system`，不可使用旧布线或旧 CAM 作为修订依据。

## 资料及证据边界

- [Vishay 20035](https://www.vishay.com/docs/20035/dcrcwe3.pdf) 第 1、2、3、11 页给出 D/CRCW e3 的额定值、标准耗散、订货编码与回流焊盘。0805 采用标准 P70 的 0.125 W 与 150 V 上限，2512 为 1 W 与 500 V，均须同时满足功耗、基板与温度条件。CRCW2512 4.7 kΩ 另有[独立订货记录](https://www.digikey.com/en/products/detail/vishay-dale/CRCW25124K70FKEG/1199238)。
- 0805 电阻按值检索 Component IR，校验记录摘要、制造商、封装、引脚、图形和型号编码。重新构造两端无极性图形时保留旧投影状态。本例有 42 行涉及旧索引标为 blocked 的投影。名义复核不改变原索引的布局及综合资格。
- [KEMET 22 pF](https://search.kemet.com/component-documentation/download/specsheet/C0805C220J5GACTU)、[100 pF](https://search.kemet.com/component-documentation/download/specsheet/C0805C101J5GACTU)、[1 nF](https://search.kemet.com/download/specsheet/C0805C102J5GACTU)、[100 nF](https://search.kemet.com/component-documentation/download/specsheet/C0805C104K5RACTU) 用各自规格书核对标称参数。[C0G 焊盘表](https://content.kemet.com/datasheets/kem_c1003_c0g_smd.pdf#page=12) 作为工程参考，X7R 的适用性另待复核。
- TDK 的 [470 pF](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012C0G2W471J060AA)、[1 nF](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012C0G2A102J060AA)、[470 nF](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R1E474K125AA)、[1 µF](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R1E105K125AB) 采用产品页额定条件及回流焊盘范围。标称电容不能代替直流偏置、温度、老化和纹波下的有效容量。高额定电压也不意味着板上间距允许该电压。
- [补充库](../library/selection/passives.json) 记录单项依据，按 SI 单位储存。加载时验证相邻 SHA-256。库存、寿命、供应替代、脉冲降额、实物和制造批准均未验证。

## 图生成与正向求解

原有 [拓扑规则](../library/topologies/grammar.json) 组合低通、分压、调理和放大模块，[意图搜索](../src/design/search.rs) 做小信号预筛，[板级绑定](../src/design/board.rs) 负责连接与追溯。新入口从无源器件池枚举连接图，覆盖原来固定结构反解不能表达的带源阻抗、带负载和中间节点的二端口方案。MCU、放大器、功率级仍使用各自已有的设计流程。

```json
{
  "op":"passive_synthesize","width":"28mm","height":"19mm","layers":2,
  "source_peak_v":3.3,"source_ohm":50,"load_ohm":1000000,
  "pool":[{"package":"R0805","value":"1k"},{"package":"R0805","value":"10k"},
          {"package":"C0805","value":"100n"},{"package":"C0805","value":"1n"}],
  "targets":[{"hz":100,"min_gain":0.90,"max_gain":1.03},
             {"hz":100000,"min_gain":0,"max_gain":0.05}],
  "max_parts":3,"budget":5000,"keep":3,"detail":true
}
```

`pool` 每项可附 `limits`，按容差再按料号取满足条件的第一项，可重复使用。搜索对象为 IN、OUT、GND 与最多一个内部节点组成的简单无向图。输入输出须有不经过地的连接，地必须接入，内部节点须有直流通路。无并联重边，2 至 4 个器件，最多 16 个料值、16 个频点。预算按图与器件组合计，`truncated=true` 表示未穷尽，搜索失败不证明物理不可行。

源与负载均为外部测试条件。输入测试点接外部驱动，输出测试点接被动电阻负载。程序以 1 V 归一化源求解 G+jωC，校验矩阵残差。每个频点检查标称与全部容差端点组合。电压按输入峰值缩放，电阻按正弦平均功率检查。`hz=0` 使用直流功率。未叠加各频点激励，不能推导任意多音、全频带或连续容差区间保证。

每类连接与元件类型保留最优参数。优先最大化所有条件下至上下界的最小距离除以该区间宽度，再最小化件数和最坏总电阻损耗。返回前用 Electrical IR 独立装配源和负载后复算标称增益，绝对差超过 1e-8 时拒绝。候选 `text` 包含明确引脚角色和 `auto()`，`eir` 含测试激励。完整板级筛选可使用 [passive_design 示例](../examples/acceptance/passive.json)。

## 复现

```powershell
cargo test --locked --bin aieda pulse::catalog::
$env:AIEDA_EXE = (Resolve-Path target/release/aieda.exe).Path
python experiments/catalog_029.py --system --out build/s29/check-catalog
```

- 历史 F 修订板 177 行。旧检查发现 77 行，独立解析 [原 BOM](../output/v0.28.0/F/revised/bom.csv) 另发现附带 25 V 的 CB0 至 CB2 与 CD0 至 CD2 共 6 行。共 83 行均有名义候选、20 种料号，余下 94 行仅原样保留，未认定合格。原引擎换焊盘后 CA.1 在 MC.15 的 9 mm 限制内放置失败，八个历史变体均复现。本次局部重排后两板重跑 629 个必连、17 个 NC、20 对板间连接。原工程缺少完整角色，ERC 仍可能为 unmodeled。
- 上述二端口示例共 416 项。334 项标称增益失败，72 项中间节点直流悬空，1 项容差角点增益失败。9 项通过，属于 6 种拓扑。前三个候选通过角色 ERC 与布线硬检查。Python 独立消去中间节点并用二阶行列式求解，标称增益最大绝对差约 5.2e-18，各角点均满足指定离散频点约束。该数字仅反映相同理想模型的数值一致性。
- 生成 `summary.json`、`selection.json`、`candidate.json`、`bom.csv`、`hardware.json`、`intent.json`、`alternatives.json` 和可编辑的前三个候选。默认不写入历史工程。不含实物测量或投产结论。
