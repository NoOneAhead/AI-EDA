# 从双向 USB 到可回读的四层制造数据

[十题验收与成本](validation-067.md) · [上一版](project-066.md) · [原题与公共约束](../examples/acceptance/public.json) · [分级定义](acceptance-stages-060.md)

## 复现

从 Windows x64 便携包根目录运行。第 5 题在 44 × 30 mm 的四层板上实现 USB-C 全速设备到 3.3 V UART。计算只读取公开需求、公共条件和本地库。第 11 题有单独的线距与孔径声明，下面一并处理。两次运行使用不同的新目录。

```powershell
$public = Get-Content -LiteralPath examples/acceptance/public.json -Raw -Encoding utf8 | ConvertFrom-Json
$id = 5
$item = $public.projects | Where-Object { $_.id -eq $id }
$common = $public.common.PSObject.Copy()
if ($item.PSObject.Properties['process']) {
    foreach ($p in $item.process.PSObject.Properties) {
        $common.($p.Name) = $p.Value
    }
}
$brief = @{ op='hardware_brief'; text=$item.requirement; layers=$item.layers; size_mm=$item.size_mm; stage='review' }
$job = @{ op='hardware_project'; brief=$brief; common=$common }
foreach ($kind in 'compact','detail') {
    if ($kind -eq 'detail') { $job.detail = $true }
    $out = "local-$id-$kind"
    if (Test-Path -LiteralPath $out) { throw "Choose a fresh output path" }
    $file = "$out.json"
    if (Test-Path -LiteralPath $file) { throw "Choose a fresh request path" }
    [IO.File]::WriteAllText((Join-Path $PWD $file), ($job | ConvertTo-Json -Depth 12 -Compress), [Text.UTF8Encoding]::new($false))
    & ./dist/aieda.exe hdi $file --out $out
    if ($LASTEXITCODE -ne 0) { throw "CLI failed" }
}
```

先读 `ok`、`written`、`risk` 与 `holds`。退出码只反映命令执行情况。存在交付文件时，按 `receipt.json` 逐项核对修订与文件摘要。完整字段证据见 `source.json`、`review.json` 和 `design.json`。审查包有上游阻断时，应保留图纸上的 HOLD 和制造放行禁令。直接重开带功耗工况的设计还要重新计算压降与温升。

## 自动选型和物理约束

[器件与端口映射](../library/usb_parts/parts.json)沿用 UsbParts/1。完整工程启用顶装贴片候选，先检查插座引脚顺序、壳脚、定位孔、板边、额定条件及阻焊。旧版直连求解与既有工程保留各自的器件选择。几何筛查中，原 BBJ 插座的阻焊桥不足，USB4110 定位孔距铜不足。原 CP2102N 两个封装未通过当前阻焊窗口。

- [GCT USB4216-03-A 图纸](https://gct.co/files/drawings/usb4216.pdf)与[规格](https://gct.co/files/specs/usb4216-spec.pdf)提供贴片引脚、壳脚与非镀孔。两种插向分别追踪，均检查至桥接芯片的铜路径，保留两只 CC 下拉。
- [FT232RN 数据手册](https://ftdichip.com/wp-content/uploads/2026/11/DS_FT232RN.pdf)与[勘误](https://ftdichip.com/wp-content/uploads/2026/12/TN_183_FT232RN_FT245RN-Errata-Technical-Note.pdf)用于 FT232RNL 的 SSOP28 引脚、内部稳压输出、I/O 电源、偏置及必需外接网络。版本和出厂默认状态属于应用条件。未验证实际供货批次。
- D+、D−、VBUS 各接独立保护支路。按 [TI 器件手册](https://www.ti.com/lit/ds/symlink/tpd1e10b06.pdf#page=5)记录电容的测试偏压与频率，结合[接口选型说明](https://www.ti.com/lit/an/slvaf82b/slvaf82b.pdf#page=3)作初筛。典型值不能替代通道负载上界、ESD 测试与协议认证。

求解器按焊盘、孔盘和出线方向选取位置。过孔压力预算与走线净距独立。局部修补只对允许的网尝试换角和缩短至已有孔，保留受保护网与孔位。满足条件的外层地网可增加铜桥。重新检查两种插向、差分通道避让、加工余量、探点和回读图形。独立回读还要对上一次布线、加铜前后及探点操作逐项核对，避免拿另一份设计的审查结果填补当前证据。

## 调试与失败记录

[逐次试验与浮点反例](../output/v0.67.0/independent/development.json)记录同一请求的 17 次程序输出和一次编译错误。各次可执行程序、库数据及算法有变化，不能据此估计单次修改带来的提速。

|开发试验|过孔压力余量 µm|外层铜缝|同网空腔|工艺复核|
|---|---:|---:|---:|---|
|13|−136.421|4|1|FAIL|
|14|274.239|4|1|UNKNOWN|
|15|274.239|2|1|UNKNOWN|
|16|274.239|0|0|UNKNOWN|
|18|274.239|0|0|PASS|

试验 16 到 18 的外层残铜差按较大覆盖率归一，从 84.985% 降到 0.045%。只去掉铜缝无法解决两面铜量差异。两条背面地桥约增加 80.96 mm²。保留主方向和反向路径的复核，独立计算只校验几何、记录与已存速度积分，截面阻抗没有第二套场解。

首次优化构建的温升重开差约为 1.87 × 10⁻⁸ K，足以使严格比对失败。逐位检查发现由总输入减铜损得到的反馈功率在十进制回读时变化一个浮点间隔。全局启用另一种解析方式可复现该温升，却使 v0.13 历史快照校验失败。现仅在二次及后续注入前，寻找可原样序列化并读回的最近正有限值，搜索上限为四个浮点间隔。找不到就返回错误。残差以实际注入值重算，保留原始电源、负载、温升上限和历史摘要。

## 同一修订的复算

**折返转向位置可明确声明。** 差分对存在 `fold_reserve_um` 时，可在 `board.coupled` 的该对上写入 `fold_exit_at_edge: true`，让走线经过引脚中心，再从远边转向。缺省沿用中心转向。没有预留参数时拒绝附加转向选项。新叠层工程明确启用远边，旧输入保持原有行为。强制所有焊盘使用远边时，[历史回归](../output/v0.67.0/independent/usb-compatibility.json)未能生成可做热复核的链路。修复后原组合第三次尝试连通，热压力仍为 46.036 K。[双份篡改](../output/v0.67.0/independent/usb-exit.json)同时改变来源与交付板的转向选项，逐项拒绝。历史板和当前工程分别计量。

[隔离构建](../output/v0.67.0/independent/isolated-replay.json)和正式 Windows 验收各做两次从零重建。以下 USB 数据对应同一个修订 `4fea554a5c7d76677adeaab55c1260c4ca143e81f96a60af68883da03073f3a4`。详见[来源](../output/v0.67.0/project67/peers/5/origin.json)、[制造复核](../output/v0.67.0/project67/peers/5/manufacturing.json)、[电气复核](../output/v0.67.0/project67/peers/5/electrical.json)和[原始求解记录](../output/v0.67.0/project67/peers/5/cold/initial/package/source.json)。

首次搜索连接 8/10，CC1 和 CC2 仍开路。把 VDD 走线需求纳入布局后，第二轮连通全部 10 网。13 件、67 个端子、17 个未连接声明，32 个镀孔、2 个非镀孔。15 份制造文件全部回读。USB 插座的 CC、差分触点及屏蔽壳单独复核。

|检查|结果|适用边界|
|---|---|---|
|叠层|[APTPCB 结构表](https://aptpcb.com/en/pcb/multi-layer-laminated-structure)第 35 项，铜 4 × 35 µm，介质按 93/230/93 µm 建模|外介质 92.5 µm 舍入，几何总厚 556 µm，未计阻焊|
|钻孔|工具 390 µm，成孔 350 µm，孔盘从 650 增到 740 µm|每轴偏移 50 µm、工具增大 75 µm、边缘损失 15 µm 等假设下，最小保留环余量从 −43.211 到 +1.789 µm|
|走线|最窄 188 µm，最小异网铜隙 152 µm|相对公共限值分别多 38、2 µm，按自身线宽和板边要求余量最低为零|
|阻焊和探测|最窄阻焊桥 100 µm，GND、VBUS、VDD 具备探点|实际接触位置的最小钻孔压力余量 293.909 µm。此前开发试验的几何筛选余量另列|
|主干截面|15 段的声明角点估算为 83.68 至 96.06 Ω|仅对应这套截面和速度模型。典型介电常数、等阻抗和对称时延不能证明整个通道|
|热压力|典型值筛查 5.874 K，压力 79.226 K，限值 30 K|假定所有输入功率分给铜损和桥接芯片，以一对供电和回流端子注入。未建模封装扩散、供电线缆、输出做功或瞬态|

**装配和测试接入仍为 UNKNOWN。** [插座图](https://gct.co/files/drawings/usb4216.pdf)的正视定位柱横宽为 490 ± 50 µm，柱距 6000 ± 100 µm。推荐孔径 650 ± 50 µm，孔距 6000 ± 50 µm。在两孔等径、极限独立、允许插座横向平移的投影下，最小可用孔隙 600 − 540 = 60 µm，小于节距偏差和 150 µm，差 90 µm。实际定位件的全深度包络、两轴公差及板厚适用范围仍缺依据，不能据此断定所有样件都会干涉，也不能放行。M10 和依赖装配的 M11 继续阻断 L3。

**热压力失败。** [重新打开独立工程](../output/v0.67.0/project67/peers/5/recheck.json)必须得到完全相同的功耗工况和阻断标志。缺失、篡改或替换结果时由[反例](../output/v0.67.0/project67/peers/5/negative.json)检查。90 mA 的电流预算不能作为已证明的实际工作电流，典型器件热筛查也不能覆盖压力失败。

## 如何读取被拒绝的高速存储设计

第 11 题没有正式制造修订号。用[简报](../output/v0.67.0/project67/peers/11/compact/stdout.json)中 `route_screen.copper` 的候选摘要定位[原始详细输出](../output/v0.67.0/project67/peers/11/cold/initial/stdout.json)。`issues` 包含严格未通过数、物理开路数、首个问题网、最差配长规则的零基索引和差值。独立程序按原顺序核对完整开路表、物理开路表和配长失败对的索引与浮点位模式摘要。修改顺序或隐藏条目都会改变摘要。

物理连通 85/110，严格满足 76/110。90 对规则已测 72，对中 32 项超差，18 对未测，最大差值 15,030 µm。开路和配长失败有重叠关系，不能用失败对数直接减连通网数。逐网错误文字可能只显示最后一个配长失败，影响 9 网，按完整列表和简报最差项复核。最高时钟角点约 400.008 MHz，超过 400 MHz 上界。没有制造文件、板级时序或协议验收。
