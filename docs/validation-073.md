# v0.73.0　公开组与 Windows 验收

**公开十题正式 L3 从 6/10 增至 7/10。** 第 5 题 USB 在同一修订上完成线束映射、装配、探测和制造复核。L1、L2 各 10/10，L4 与原合同各 0/10，未分级 0，分级退化 0。原合同 2 项 FAIL、8 项 UNKNOWN。第 1、2、3 题已有 M12 修改、冷算、回滚证据。本版之外的开发候选不计分，盲题保持封存。

## 四板复核

[分级判据](acceptance-stages-060.md)以[冻结输入](../examples/acceptance/public.json)和同一程序为准。每题上限 1,800 秒、8 个逻辑 CPU、8,192 MiB 及零人工修改。[总表](../output/v0.73.0/validation.json)中 `development_acceptance` 绑定各题修订和铜版，[原合同](../output/v0.73.0/current_public.json)单列。下表按不同的 M09 至 M11 缺证代码和明确超额定的器件计数，四板合计由 13 项减至 7 项。单处几何缺陷另计。

本版的同网窄缝和封闭空腔判据只覆盖外层。随后对同版铜图扩大检查范围，第 11 题内层信号铜另有 7 条同网窄缝记录和 2 处小空腔，涉及两类新增阻断。按扩大后的范围四板有 9 项待解。第 9、12、15 题未发现同类漏项。第 11 题本来就未通过 L3，总分不变。

|板与独立验收|修订前缀|L3|阻断项变化|本次结果|
|---|---|---|---|---|
|[5　USB](../output/v0.73.0/project73/peers/5/contract.json)|`87ba489b74f9`|PASS|2 → 0|改用面板线束，板端全部贴装。M09、M10、M11、M14 通过。|
|[9　BGA](../output/v0.73.0/project73/peers/9/manufacturing.json)|`8e4de00d9d0d`|UNKNOWN|3 → 3|内层残铜适用条件、孔镀及定位、阻焊套准缺证。|
|[11　DDR3L](../output/v0.73.0/project73/peers/11/manufacturing.json)|`d1ef76943d6c`|UNKNOWN|5 → 1|110 网连通，原外层 18 处同网开缝及 8 处封闭空腔在新铜版未检出。两项明确额定冲突消除。仍缺对应叠层。|
|[15　综合板](../output/v0.73.0/project73/peers/15/manufacturing.json)|`7997de8a9210`|UNKNOWN|3 → 3|缺叠层、混合接触件配合和装配后的探测条件。|

### USB 交付条件

默认允许面板开孔、用线束引出 USB-C。板端使用 JST 侧插座，W1 必须随板采购并按图装配。线束含两颗下拉，板端不再重复安装。要求板边直接插入 USB-C 时需另行设计。参见[器件来源、压接窗口视向和旧失败](public-l3.md#usb-定向-l3-通过)。[可编辑原理图](../output/v0.73.0/project73/peers/5/cold/initial/package/schematic.json)、[网表和板图](../output/v0.73.0/project73/peers/5/cold/initial/package/design.json)、[板件 BOM](../output/v0.73.0/project73/peers/5/cold/initial/package/cam/BOM.csv)、[附件 BOM](../output/v0.73.0/project73/peers/5/cold/initial/package/BOM-accessories.csv)、[装配图](../output/v0.73.0/project73/peers/5/cold/initial/package/assembly.svg)和 [CAM 索引](../output/v0.73.0/project73/peers/5/cold/initial/package/cam/manifest.json)属于同一份[收据](../output/v0.73.0/project73/peers/5/cold/initial/package/receipt.json)。

[两次冷算](../output/v0.73.0/project73/peers/5/cold/cold.json)用时 9.066、9.401 秒。[独立制造报告](../output/v0.73.0/project73/peers/5/manufacturing.json)检查 11 个贴装器件、8 网和 3 个测试接触点。[拒绝反例](../output/v0.73.0/project73/peers/5/negative.json)包含附件或接线信息被替换的检查。原安装柱配合和历史定位偏差仍属旧设计的缺证。

[电气压力筛查](../output/v0.73.0/project73/peers/5/electrical.json)中 USB 温升 73.386 K，超限 43.386 K，M05 为 FAIL。线规、触点电流、压降、下拉容差和整条 USB 链路仍待验证。第 9 题[场景温升](../output/v0.73.0/project73/peers/9/electrical.json) 38.245 K，缺实际负载上界。第 11 题选择 23.999400 MHz ±20 ppm 振荡器，[比例时钟模型](../output/v0.73.0/project73/peers/11/electrical.json)下最快 399997999.8 Hz，未计抖动、训练和实测波形。第 15 题[未缩放满量程误差](../output/v0.73.0/project73/peers/15/electrical.json)约 1.965%，M06 为 FAIL。没有实物、认证或投产放行结论。

## 调用与成本

使用相同公开请求和调用方式。费用取自 [v0.72](../output/v0.72.0/validation.json) 与 [v0.73](../output/v0.73.0/validation.json) 的 `interface_cost`。脚本重放，Token 按 o200k_base 计，模型推理消耗未测。时间是客户端累计值，运行时负载不同。

|十题合计，前版 → 本版|调用|输入 / 输出字节|输入 / 输出 Token|秒|
|---|---|---|---|---|
|MCP 默认工程|10 → 10|9997 / 16974 → 9997 / 17467|3277 / 5721 → 3277 / 5871|549.228 → 218.826|
|CLI 默认工程|10 → 10|8877 / 12192 → 8877 / 12625|2947 / 4163 → 2947 / 4268|389.026 → 247.470|
|CLI 详细冷算|20 → 20|18034 / 597805 → 18034 / 607316|5974 / 227920 → 5974 / 231544|651.158 → 686.701|
|按需 MCP 读证据|26 → 27|8910 / 400566 → 9259 / 406621|3520 / 167753 → 3666 / 170344|0.008 → 0.006|

第 5 题[默认 MCP](../output/v0.73.0/project73/peers/5/compact/mcp.json)调用 1 次，输入 958 字节、316 Token。增加线束和风险信息后，回复由 1,496 增至 2,033 字节，512 增至 689 Token，用时 13.966 → 8.843 秒。另 3 次读收据和两张 BOM，共 416 / 6883 Token。越界读取单列，十题各拒绝一次。修改回放另计 79 次 MCP、3 次 CLI。

## 构建、回归和已知失败

Windows x64 程序 28,309,504 字节，SHA-256 为 `88ad3d228abed48ca93cb3b9b6cdeed42ddb2105851faf5c51157fbd1bbf6b7a`。[独立空目录重建](../output/v0.73.0/rebuild.json)差 20 个字节，限于 COFF 时间、调试时间和 PDB GUID。Debug 与 Release 各通过 918 项。各忽略的历史消融用 Release 单独复跑。[补充检查](../output/v0.73.0/independent/checkers.json)覆盖 15 组，共 120 项。保留盲题完整性检查，固定回归 1,585 例无失败。

[35 个输入的两档预算交错对照](../output/v0.73.0/paired.json)每档每程序三轮。搜索中位时间在 1,200 档由 904.426 变为 908.138 ms，在 20,000 档由 1467.627 变为 1450.135 ms。[电热三组交错复核](../output/v0.73.0/independent/rail-crossover.json)每组响应摘要一致。圆焊盘和敏感度[对照](../output/v0.73.0/independent/coupons/072.json)与[本轮](../output/v0.73.0/independent/coupons/073.json)仅程序摘要不同。没有据此认定整体提速。

* 首轮全局浮点读回选项改变了既有布局修订，并引起部分电热结果约 1.12 × 10⁻⁸ K 的差异。保留失败。只对核过原始摘要的阻值字段精确解码，核对索引与临界值，恢复旧修订身份。
* 下一轮旧 USB 压力实例漏传折线余量，在布局后丢失候选。现在复用原先的发射端约束。历史实例恢复 10 µm 余量、原有 46.036 K 温升超限及 16 个拒绝结果。最终程序从新目录跑完全部门槛。
* 首次打包的解压复跑被 USB 简报的复核路径拦截。同一修订的 CLI 收据摘要一致，差异为计时和输出目录。现在对附件包先按记录校验原命令，再按解压位置逐项核对新命令，保留收据摘要和其余全部字段检查。打包脚本进入封存范围，修复后在新目录完整复验。
* 旧分流模块的库输入已漂移。按原冻结提交 `9f8734a633913c38a2b57763aafe74275adba515` 隔离 353 份数据，检查摘要后重放，未改动旧输入。并发的 Windows 补充检查遇到过临时日志被占用，保留该次清理失败。整组重跑通过。

[变更范围](../output/v0.73.0/independent/change-scope.json)按文件统计，含内嵌测试。复用 `hardware_project`、元件库、布置、差分对、总线、原理图、CAM 和独立回读。通用及共享内核 +3234/−276 行，模拟和混合模块 +344/−39，USB +579/−60，DDR +180/−21，独立验证 +3608/−183。统计覆盖 v0.72 之后已并入的全部源码。板型分组只用于定位维护范围。

## Windows 复跑

沿用 [v0.72 的隔离环境和完整命令](validation-072.md#复跑)，使用[本轮依赖取证](../output/v0.73.0/independent/python.json)。把运行目录前缀 `s72` 改为 `s73`，工程目录 `project72` 改为 `project73`，归档目标改为 `output/v0.73.0`。性能和配对命令的基线程序改用 `AIEDA_072`。历史 DDR 见证的 `project68`、`project71` 以及电热的 `project67` 保持不变。隔离运行历史消融前把 `AIEDA_LIBRARY` 设为当前仓库 `library` 的绝对路径，离开消融目录后恢复环境。旧分流模块只在原库下复验。

使用全新的后缀，正式验收用 `python -B experiments/deliver.py verify`。标签已存在时用 `python -B experiments/release_058.py --current all` 做回归。归档后可独立复核下列结果。

```powershell
python -B experiments/acceptance_stages.py output/v0.73.0/project73 --detail
python -B experiments/contract_051.py --results output/v0.73.0 --out "$run/contract-archive.json"
python -B experiments/test_phase_package.py output/v0.73.0/project73/peers/12/cold/initial
```

[旧验收合同回放](../output/v0.73.0/contract.json)仍为 FAIL，保留原修订和全部失败。发布前复核主干、私有远端、索引树、源码、证据及 Windows 便携包。发布使用 `deliver.py package` 和 `deliver.py publish`，固定审查过的树和本次封存摘要。
