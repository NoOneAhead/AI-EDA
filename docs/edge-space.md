# 紧凑板的连接器布局与板框冲突

公开十题正式 L3 保持 6/10，定向新增 0。L1 和 L2 各 9/10，L4 和原合同各 0/10，未分级 0。USB、BGA 和综合板的制造证据仍缺。DDR [开发复验](ddr-readback.md)与原有未连通记录分别保留。此处的开发板框扫描不改变公开组或盲题的分母。下一步验证一个信号源驱动多处带载输出时的电气约束。

## 直接试用

[双 RC 缓冲板](../examples/composition/dense-filter.json)把两级滤波接在缓冲器两侧，输入源阻抗 50 Ω，输出负载 100 kΩ。19 × 20 mm 两层，11 个器件、8 个网络。标称输出 0.99009 V，10 kHz 增益 −3.07657 dB，R/C 初始容差范围内为 −3.178 至 −2.977 dB。[RS‑485 中间节点](../examples/composition/dense-node.json)使用 MCU、SWD、稳压器和收发器，省去板上总线终端。23 × 24 mm 四层，22 个器件、13 个网络。两个例子都未指定落位或铜线。用本开发版的可执行文件在仓库根目录运行，输出目录须分开。

```powershell
$exe = "build/edgeroom/fitted.exe"
& $exe hdi examples/composition/dense-filter.json --out build/filter-small
& $exe hdi examples/composition/dense-node.json --out build/node-small
$env:PYTHONPATH = "build/gerberparser;build/em19/independent;experiments"
$env:OPENBLAS_NUM_THREADS = "1"
$env:OMP_NUM_THREADS = "1"
python -B experiments/composition.py --audit build/filter-small
python -B experiments/composition.py --audit build/node-small
```

简报中的 `written` 表明产物可读，`independent_review` 仍为 UNKNOWN。独立命令按同一修订另验可编辑原理图和引脚、BOM、板图和 CAM，判据为 l2、geometry、cam、M09、M10 和 M11 全部通过。两个示例从文件名直接执行，与[滤波板](../output/composition-modules/edge-space/projects/isolated_2_19x20/package)和[接口板](../output/composition-modules/edge-space/projects/transit_4_23x24/package)收据逐字节相同。整机功能、收发器时序、EMC、温升、投产与实物均未在此验证。

## 结果

[原输入](../output/composition-modules/edge-space/freeze.json)和[新增输入](../output/composition-modules/edge-space/transfer/freeze.json)沿用同一个 `hardware_project` 和同一版器件库。开发中用这些输入调试过候选，结果用于开发回归。板框或层数变化按一次输入计，同一拓扑多次出现。

|冻结对象|SHA-256|
|---|---|
|基线 f57f350e|60e254c07f70ea285fa248cb10b41fd589892362de8a04fd1d5b4940bdb0c9df|
|本轮开发程序|c424bbf2838b9d5b92c5e44379cb6e338750b3b28df4fb237dc1aea37bb4a1e1|
|349 个库文件|713fc65a9a01e0439083e6b664a6b7745a3954fc91114039354f008d46e725bf|

|板框组|基线通过|本轮通过|旧通过项收据逐字节相同|
|---|---:|---:|---:|
|原两层|160/160|160/160|160|
|原四层|120/134|127/134|120|
|新增两层|3/8|8/8|3|
|新增四层|3/8|8/8|3|
|合计|286/310|303/310|286|

[详细汇总](../output/composition-modules/edge-space/summary.json)保留全部 7 个拒绝项。每个交付修订都有独立检查结果。完整冷算和编辑回滚限于[代表工程](../output/composition-modules/edge-space/projects)。

## 先排除硬冲突，再找落位

* 对同面器件，按外形、公差、装配禁布和板边退让算面积下界。6 板面积冲突。以 [20 × 18 mm 控制板](../output/composition-modules/edge-space/projects/refused/tight_direct_20x18-direct.json)为例，20 个器件至少占 343.385 mm²，可用 337.560 mm²。固定高度时板宽至少 20.335 mm，固定宽度时板高至少 18.301 mm。下界仅排除此冲突，放宽后需重算。
* 另有一块 [12 × 12 mm 板](../output/composition-modules/edge-space/projects/refused/tight_gain_12x12-direct.json)即使按最有利旋转，J1 和 U1 的短边之和 11.710 mm 也超过两个方向各 11.400 mm 的净空间。7 板在尝试放置之前拒绝，独立检查器由同器件的较大母板复算面积与边长，21 次错误证明逐一被拒绝。
* 负对照 [12 × 13 mm](../output/composition-modules/edge-space/projects/refused/tight_search-direct.json)面积足够，3 轮、9,874 次落位后仍卡在 `reference_V1`。按搜索无解报告，未断言物理不可行。

常规候选耗尽后，在第三轮共享剩余预算。用实际封装、铜边距、焊盘和制造网格计算连接器到板边的允许距离，检查靠边、分散、中距和相邻边等落位。紧邻器件按空间区间找空位，并试换同面同尺寸、互相交叉的双端件。每步重验阻焊、间距和去耦约束。必要时为电源探点尝试折线或换面。未放宽电气路径长度。单板仍最多 120 万个落位、35 万个布线节点和 12 万次接入检查。29 个代表工程的实测最大值分别为 631,772、299,624 和 101,343。

[试验记录](../output/composition-modules/edge-space/pilots)包括超预算、缺探点、去耦绕远和同网窄缝导致的 M09 未知。一个原型中，电容和稳压器中心距 2.660 mm 满足 3 mm 半径，实际 VCC 路径 9.041 mm 却超过 4 mm 限值。诊断给出 `supply_CQ.1`、`supply_U2.5` 和要复查的网络。

在[20 × 24 mm 四层板](../output/composition-modules/edge-space/projects/tight_micro_20x24)上，原接地铜连接后两面覆盖率为 25.87% 和 18.15%。对已有接地过孔搜索增补连接，经 66,717 个候选、3 次试加，背面增加 3 条铜带到 22.99%。以较密层为分母，差异从 29.85% 降至 11.13%。探点加入后实际 CAM 回读为 10.55%，相差 2.73 个百分点。增补阶段只处理已有内层平面的四层组合，候选生成上限 120,000，最多试加 32 次。最终几何与工艺由独立回读判定。

## 修改与反例

19 个分支只改 `size_mm`，包括原组的 7 个新解和新增组的 12 个缩板变体。逐一比较预览、提交、独立冷算和回滚。BOM、网络未变，布线均改变。分支的 `physical_revision` 等于直接编译目标的修订号，共 418 份产物相同。分支收据另外绑定父修订、修改清单和库摘要，回滚恢复父修订。29 次直接冷算和 19 次修改冷算分别核对 668 和 437 个文件，均含收据。共 48 × 6 项独立检查通过。

7 个尺寸冲突和 1 个搜索失败在直接运行与修改预览中得到相同诊断，无新包，原分支可读。独立检查器另拒绝 208 次预算记录篡改。[布局证据对照](../output/composition-modules/edge-space/evidence-checks.json)检查 16 个使用新候选的设计，Rust 制造复核和外部校验均接受原件，均拒绝 128 次删改。

## 调用与复现

|调用|次数|输入 / 输出字节|输入 / 输出 Token|累计秒|
|---|---:|---:|---:|---:|
|原扫描基线|294|443,092 / 409,799|159,898 / 143,411|98.778|
|原扫描本轮|294|443,092 / 418,170|159,898 / 146,423|87.520|
|新增扫描基线|16|26,240 / 14,438|9,488 / 4,786|3.171|
|新增扫描本轮|16|26,240 / 25,395|9,488 / 9,105|10.133|
|代表板直接运行|29|49,865 / 43,841|18,208 / 15,185|19.399|
|修改及回滚 MCP|114|61,144 / 227,056|22,502 / 81,939|29.605|
|修改冷算|19|37,489 / 24,043|13,946 / 9,600|22.942|
|反例直接运行|8|12,021 / 4,958|4,298 / 1,316|0.271|
|反例 MCP|32|18,877 / 40,564|6,678 / 14,390|2.380|
|布局证据对照|144|7,893,397 / 34,961|3,144,083 / 9,514|23.384|

原组和新增组的独立扫描复核分别从 321.244 和 8.634 秒变为 298.804 和 21.496 秒。代表工程和分支的独立检查另耗 79.292 秒。代表工程直接运行采样峰值 22.53 MiB，CPU 合计 18.578 秒。部分扫描与编辑、复核同时进行，调用成功与失败比例也有变化，单次计时不宜推算速度。全量扫描的峰值内存、CPU 与模型费用未采集。

沿用现有布局、布线、补铜、制造复核、扫描和事务流程。通用 Rust +1,072/−20，测试 +182/−2，板型专用 Rust 0。实验与检查 Python +736。离线 Rust 864 项通过，历史消融 1 项按原标记忽略，Clippy 严格检查通过。本轮为开发复验。

使用前述环境变量和[开发构建参数](rail-screens.md)。第一行回读归档，第二行在新目录用两个程序重做扫描、冷算和编辑，保留原有试验记录作为历史对照。重编译后重新记录程序摘要。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/edge-space
python -B -c "from pathlib import Path as P; import composition as a, module_edge as m; print(m.study(P('build/edge-repeat'),a,P('build/edgeroom/fitted.exe'),P('build/briefs/session.exe'),P('output/composition-modules/edge-space')))"
```

## Windows 便携预检

在两个隔离目录使用同一开发程序、受版本控制的库和全部 20 个[组合示例](../examples/composition)。运行子进程时移除 Python、Cargo 和 AI-EDA 环境参数，PATH 仅保留 Windows 系统目录。两次各生成 20 个包，含收据的 435 个文件逐字节一致。每遍在包外独立复核 120 项，全部通过。第二遍 20 次 CLI 累计 113.958 秒，输入文件共 43,197 字节、14,067 Token，原始标准输出 26,650 字节、9,233 Token。单列第一遍回读 18.953 秒，另一遍未单列计时。保留[逐项摘要与成本](../output/development/offline-composition.json)。便携包发布门槛现在包含解压后逐个执行组合示例，并从源代码验收环境独立复核交付件。开发预检与正式程序分别记录。

公开项目的开发预检也发现了三处验证流程问题。ADC 配置对象触发了检查器的类型异常，DDR 收据摘要被改动时先报了下一步命令错误，v0.71 两层板的旧热计算记录在改用 Rust 浮点序列化后报 `E_MATRIX_BIND`。分别修正配置比较、收据核对顺序和历史格式的摘要计算，补测伪造归档目标。原失败 ADC 包无需更改，DDR 对照分别拒绝伪造收据与伪造命令。v0.71 复验的完整分级报告与其原归档相等。
