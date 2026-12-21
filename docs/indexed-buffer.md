# 从真实参考重组双通道调理板

私有开发实验。由模型自行选定低压台架用途，检查同一个信号在两档比例和 100 kΩ 负载下的响应。沿用 [双 MCP 协作](dual-mcp.md) 与 [无源对照](retained-choice.md)。正式 L3 仍为 6/10，未改变冻结题、历史失败、盲题、成本预算或实物门槛。

## 取得和复核交付包

[目录](../output/composition-modules/indexed-buffer)下每份 `package` 或 `edit/cold` 含 `request.json`、可编辑的 `schematic.json`、`design.json` 中的 `schematic.nets`、`board`、`routes`，以及 `cam` 内 BOM、贴装、光绘、孔表和工艺文件。`receipt.json` 绑定文件和修订。直接生成和局部修改各有自己的回执。[摘要](../output/composition-modules/indexed-buffer/packages.json)覆盖 12 次完整传输的 252 个文件，保留 9 份独立审计包。重复读取的初版、两份回滚包以逐文件摘要复核。

|包|器件 / 端子 / 网络|走线段 / 过孔|页 / CAM|独立制造反例拒绝数|
|---|---:|---:|---:|---:|
|`driveA/package`、`driveB/package`、`driveB/edit/cold`|13 / 38 / 9|93 / 10|1 / 12|各 31|
|`reopenA/package`、`reopenB/package`、`reopenB/edit/cold`|4 / 10 / 3|14 / 0|1 / 12|各 25|
|`p0603/package`|4 / 10 / 3|15 / 0|1 / 12|25|
|`p1206/package`|4 / 10 / 3|14 / 0|1 / 12|25|
|`p1210/package`|4 / 10 / 3|12 / 0|1 / 12|25|

九份包均无开路，独立复核的 M09、M10、M11、L2、几何和 CAM 在同一修订通过。服务返回的 `independent_review=UNKNOWN` 保留。独立回读由包外程序完成，未回写服务状态。

```powershell
$root = "output/composition-modules/indexed-buffer"
foreach ($id in "driveA","driveB","reopenA","reopenB","p0603","p1206","p1210") {
  python -B experiments/composition.py --audit "$root/$id/package"
}
foreach ($id in "driveB","reopenB") {
  python -B experiments/composition.py --audit-edit "$root/$id"
}
python -B experiments/module_orders.py "$root/driveB/package" "$root/driveB/edit/cold" "$root/p0603/package" "$root/p1206/package" "$root/p1210/package"
```

## 模型选择和证据

模型通过本地 stdio MCP 的 `tools/call` 检索、比较、构造声明、检查响应和修订。调用记录器传递模型指定的参数、计量和保存响应。连续分片由客户端读取，独立回读和变异测试离线执行。未让脚本挑选电路、器件或坐标。没有用设计 CLI 代替 `hardware_project`。两个服务无互相调用或模型依赖。

- [K5](../output/composition-modules/indexed-buffer/calls/K5.json) 是探索记录。启动时未另存 Atlas 代码散列，仅保留事后重建摘要。[K6](../output/composition-modules/indexed-buffer/calls/K6.json) 在 Atlas `e884bcaf` 和同一数据库重新检索，两次连接查询与四张模块卡逐项一致。K6 第 4 次检索有 22 组运放与 ADC 连接，显示前 5 组。
- `alpauna/TritonECU` 修订 `46fa52c6c10b208eabab152bd9d8fe3002cfe040`，U803 是 OPA2376AQDRQ1。1 与 2、6 与 7 分别同网，3、5 是两路独立输入，4 接 GND，8 接 +5V_SW。K6 第 6 次显式选取 C815、C816、C818，保留 `partial=true`。17 条直连候选仅核选 3 条，外围 8 条里的 R821、R825 均标为不装。图板共同端子证据限于对应网络。原项目许可识别为 unknown。
- `MechatronixLab/STM32XP` 修订 `8af16a3f57dc74b5af0e23895c80067b744cda2d`，U6 为 LM324。最初回读假定有唯一原理图位置，在 `schematic` 键上失败。独立原图复查找到同一子图五个单元，单一符号定位保留 UNKNOWN。K5 第 7、8 次的 TLV9002SIRUGR 含关断端且为十脚封装，不能直接代用。
- 分压滤波沿用 `radioelf/OpenPlc` 的局部结构，K6 第 8、9 次对照两种输入网络。[来源复核](../output/composition-modules/indexed-buffer/source-checks.json)记录四个源项目的独立引脚、原图、走线和过孔核对。U803 原板 8335 个走线段与 1580 个过孔仅作观察。没有取得完整板厂约束。

模型选用本地 TLV9002IDR 及两组独立跟随器、`inlet` 与 `header`，重新声明两路分压和 1 kΩ 输出串阻。3.3 V 供电，输入是 50 Ω 源的 5 V 偏置，先经 10 kΩ 与下臂分压，各并 100 nF。双层 35 µm，50 × 34 mm。E16 第 14 次缺少给 U1.8 指定的旁路，返回 `E_MODULE_BYPASS`。第 15 次给 C3 增加 `bypass` 声明后通过。供电口的真实位号为 `Power_J1`，误查 `Power_J` 在 E18 第 5 次返回候选位号。

## 冻结后只改声明

[冻结记录](../output/composition-modules/indexed-buffer/freeze.json)中的开发程序 SHA-256 为 `8529a77211262947405dc4c963c1d165329e13291aa6811c18c358d8ab2d3764`。E18 至 E24、R5 与 R6 使用同一程序、354 份 JSON 和同一索引。每次声明沿用 1800 秒、8192 MiB、8 逻辑核、0 人工编辑预算。没有运行自动发布。

|R5|A 标称输出|B 标称输出|B 直流区间|B 在 50 Hz / 5 kHz 增益|
|---|---:|---:|---:|---:|
|3.30 kΩ|1.571542 V|1.219573 V|1.201188 至 1.238146 V|−12.282 / −30.187 dB|
|3.40 kΩ|1.571586 V|1.247187 V|1.228523 至 1.266039 V|−12.088 / −30.183 dB|

独立节点方程复查两路同时加载、512 个 R/C 容差顶点及连续区间。A 的要求为 1.52 至 1.66 V，B 为 1.15 至 1.28 V。A 路也会受共用源阻抗影响。以上均为条件计算。运放模型缺带宽、压摆率、负载稳定性和完整输入输出范围，未验证噪声、温漂、整板供电电流、温升、实物和认证。

1. E16 第 46 次换用 3.4 kΩ 时缺封装尺寸。新增通用索引回查后，`module_catalog.parts` 在布板前给出尺寸、脚位、旁路和来源状态。E18 第 4 次和 E19 第 3 次直接生成只差 R5 料号。[初次独立失败](../output/composition-modules/indexed-buffer/initial-readback.json)源于制造回读仅查旧库。补齐独立订单表校验，未改交付包即通过。
2. [E20](../output/composition-modules/indexed-buffer/calls/E20.json) 第 5、6 次分别拒绝库中缺少的 3.48 kΩ 和使 B 达 1.5721 V 的 4.7 kΩ，父版不变。第 7 次重放 E16 的原换料请求，第 9 次确认。13 个位置均未变，9 个网络无重布，光绘、钻孔、贴装无差异。R5 独立冷算绑定相同 21 个文件，第 32 次回滚逐字节恢复父版。
3. [E21](../output/composition-modules/indexed-buffer/calls/E21.json) 第 5 次与 E17 第 8 次使用相同 R2 换料预览。原版移动 50 µm、重布 2 网、改变 15 份条目。修正后不移动、不重布，改变 11 份条目。两焊盘的上层阻焊开窗由 1010 × 1510 变为 1050 × 1550 µm。R6 冷算一致，第 30 次回滚恢复 21 个文件。回执自身另计。
4. [E24](../output/composition-modules/indexed-buffer/calls/E24.json) 保持 36 × 24 mm 无源板的 3.3 kΩ 下臂值、接口、目标和工艺，分别用 0603、1206、1210 与 E23 的 0805 比较。实际引脚几何、位置及布线随声明变化。重新验算均通过。

复用仅适用于双层模块的可验证父版。换料需显式释放位号，器件库封装、引脚、铜、钢网、板材和规则须兼容。重新编译并检查阻焊间距、连通与去耦，再生成探针。条件不满足时走已有布局布线流程。独立回读核查探针前铜图、替换器件及最终制造文件。

## 成本与边界

[计量](../output/composition-modules/indexed-buffer/cost.json)按 `o200k_base` 计紧凑参数和结构化结果。完整 JSON-RPC 和启动协商另列。统计包含早期程序、失败、重复查询和诊断，非单次最优。各请求往返时间求和，可能重叠，不含模型思考、编译、计量或包外复核。没有账单。Atlas 子进程的 CPU 与内存缺测。

|用途|调用|输入 / 输出字节|输入 / 输出 Token|秒|
|---|---:|---:|---:|---:|
|检索、设计与诊断|74|34584 / 171513|12569 / 58971|150.128|
|详细报告|10|2360 / 26321|1035 / 10423|0.002|
|拒绝测试|4|1163 / 4153|439 / 1472|0.115|
|新进程冷算|2|4041 / 3605|1551 / 1423|0.446|
|客户端整包传输|264|64470 / 2122374|25943 / 779547|0.071|
|合计|354|106618 / 2327966|41537 / 851836|150.761|

K6 第 4、5 次请求耗时 43.747、90.713 秒。进程内再次调用 0.004、0.005 秒，另起 K7 为 0.223、0.459 秒。不能从中区分操作系统缓存、磁盘和编译竞争。E16 第 7、8 次与 E17 第 4、5 次使用相同电阻、电容筛选条件，开启 `brief` 后合计输出从 841 降至 732 Token，因新增四项适用性，输出字节由 1979 增至 2448。E16 第 15 次与 E18 第 4 次的原始设计调用各为 842 / 982 Token，0.194、0.208 秒，包逐字节相同。不能据单次时间认定提速。

[订单复查](../output/composition-modules/indexed-buffer/orders.json)覆盖 963 份记录的型号、订货代码、器件、电气、来源与尺寸，5 处实际安装各拒绝 14 个篡改样本。尺寸依据 [Vishay 20035 第 11 页](https://www.vishay.com/docs/20035/dcrcwe3.pdf#page=11)。`order_match` 的布局和制造均为条件适用，缺实时库存。旧库已登记的料号仍按具体装配资料解析，组件搜索中的通用阻断状态未升级。

本次冻结程序仍有两个可复现缺口。索引名义值有 6 条换算尾差，E24 第 7 次精查 4020 Ω 返回空，第 8 次按料号命中。另有索引电阻的额定值未进入 `dc_p70` 汇总，`driveB` 仅计 5/6，三种变封装无源板仅计 1/2。应在后续程序补足精确检索与功耗来源，再用同样的声明复查。功耗口径参见 [厂商工作模式表](https://www.vishay.com/docs/20035/dcrcwe3.pdf#page=2)。

相对 `0658b466`，通用 Rust 与测试增加 581 行、删除 38 行，独立 Python 增加 325 行、删除 9 行，按题型新增的分支 0 行。827 项常规测试通过。默认跳过的历史布线对照以隔离目录另跑通过，两组结果除耗时外与旧记录相同。没有改变 USB、BGA、综合板制造缺证或 DDR 未连通记录。

继续阅读[反馈网络、精准标称值检索与二阶调理板](active-filter.md)。
