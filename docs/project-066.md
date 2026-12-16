# 同一入口重建三相板、综合控制板和高速存储候选

[逐题验收](validation-066.md) · [分级定义](acceptance-stages-060.md) · [历史结果](project-065.md) · [原题与公共约束](../examples/acceptance/public.json)

在 Windows x64 便携包根目录运行。将 `$id` 设为 12、15 或 11，使用全新的输出目录。编号只用来读取公开数据。Rust 收到原始中文需求、板框、层数和约束，在内核里选择器件和几何方案。每次重建均包含搜索。请勿把示例目录当作缓存输入。

```powershell
$public = Get-Content -LiteralPath examples/acceptance/public.json -Raw -Encoding utf8 | ConvertFrom-Json
$id = 12
$row = $public.projects | Where-Object { $_.id -eq $id }
$common = $public.common.PSObject.Copy()
if ($row.PSObject.Properties['process']) {
    foreach ($item in $row.process.PSObject.Properties) {
        $common.PSObject.Properties[$item.Name].Value = $item.Value
    }
}
$job = [ordered]@{
    op = 'hardware_project'
    brief = [ordered]@{
        op = 'hardware_brief'
        text = $row.requirement
        layers = $row.layers
        size_mm = $row.size_mm
        stage = 'review'
    }
    common = $common
}
$req = Join-Path $PWD "project-$id.json"
$utf8 = [System.Text.UTF8Encoding]::new($false)
[System.IO.File]::WriteAllText($req, ($job | ConvertTo-Json -Depth 20 -Compress), $utf8)
dist/aieda.exe hdi $req --out "project-$id"
```

`structure_only` 表明上游条件仍有阻断。进程会以非零码退出。先核对实际状态、`holds`、板键和修订，再决定是否读取工程包。异常退出或缺回执时不可使用残留文件。默认回复仅提供摘要。为请求根增加 `"detail":true` 可查看求解细节。MCP 继续使用既有 `hardware_project` 操作，按修订和摘要用 `evidence.read` 定位证据。读取声明的缺口须查 `evidence.register`。

|复核对象|工程包内的依据|
|---|---|
|需求和未解决项|`request.json`、`receipt.json` 中的执行条件、尝试及文件摘要|
|原理图和装配|`schematic.json`、分页面图纸、`assembly.svg` 和 `assembly.json`，并与 BOM、坐标逐位号对应|
|端子和网络|`source.json` 的器件与引脚证据、`design.json` 的最终几何、实铜和探点|
|制造与放行|`cam` 目录内各层和钻孔、`review.json` 的上游阻断及制造复核记录|

## 12 · 六层三相板

[原需求重建包](../output/v0.66.0/project66/peers/12/cold/initial/package) · [工艺检查](../output/v0.66.0/project66/peers/12/manufacturing.json) · [电气检查](../output/v0.66.0/project66/peers/12/electrical.json)

重铜候选由[材料记录](../library/laminate/heavy.json)绑定 [APTPCB 的六层压合表](https://aptpcb.com/en/pcb/multi-layer-laminated-structure)及适用范围。外层成铜 70 µm，五层介质依次为 239、206、218、206、239 µm。初次选材后，两层稀疏信号层的铜占比约为 1.87% 和 1.53%。直接换叠层仍不能满足压合约束。

求解器沿已有接地孔搜索接地网格，避开信号、异网铜、钻孔和受保护的通路，按连通分量去除没有回流连接的片段。外层按实际铜量决定补铜位置。铜缝复核会区分开口和封闭空腔。高密度接点允许连同相接的线段一起调整，然后重查每条网络、几何和探点。[开发记录](../output/v0.66.0/independent/development.json)保留了铺铜后仍有缝、空腔和失衡的候选。

最终设计含 96 件、58 网。最窄线宽和名义最小异网间距均为 154 µm，部分边距与线距没有额外裕量。三组对称层的最大残铜差为 2.5723 个百分点。独立复核覆盖钻孔、焊盘、钢网、装配极性、探点、过孔和 Gerber 的实际几何。温度、动态故障、启停、测量与保护区间重叠仍需解决。工程保留上游阻断。不得把制造数据复核当作整机运行许可。

## 15 · 八层双面综合控制板

[同版工程包](../output/v0.66.0/project66/peers/15/cold/initial/package) · [逐件核对](../output/v0.66.0/project66/peers/15/electrical.json) · [混合孔回读](../output/v0.66.0/project66/peers/15/manufacturing.json)

搜索器允许在主干上接入支路并调整旁路连接。对局部修改逐次重验，检查受保护信号的实际走线、支路顺序、端点、普通孔、盘中孔、连接器引脚孔和固定孔。实装 131 件，正面 98 件、背面 33 件。67 网连通，探点与去耦逐端复核。芯片裸露焊盘上的填孔和镀铜要求不能用普通过孔替代。

八层实装叠层缺证，混合引脚的配合及装配仍未证实。尤其不能用 [HALO 图纸](https://www.haloelectronics.com/pdf/fastjack-100baset.pdf)的标称位置替代所有配合公差。第 4 与 5 层残铜相差约 96.63 个百分点，需要重做压合和铜平衡评估。未校正的 ADC 满量程误差约 1.965%，超过 1% 上限。保留 M06 失败。

## 11 · 高速存储板

[两次拒绝记录](../output/v0.66.0/project66/peers/11/contract.json) · [开发期换层对照](../output/v0.66.0/independent/layer-comparison.json)

本题应看到 `geometry_blocked`，不能取用制造包。物理连通、严格连通和长度检查是三组独立指标。在同输入的开发对照中，背面信号选择从内层转到外层后，物理连通由 90 降至 85，严格连通由 72 增至 76，总数仍为 110。长度检查由 73 组中的 68 组失败变为 72 组中的 32 组失败，还有 18 组未测。不能拼接两个方案的最好数值。原始时钟角点、阻抗、飞行时间、供电、探点和 CAM 等未闭合条件继续阻断。
