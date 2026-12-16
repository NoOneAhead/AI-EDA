# 从中文需求生成八层 BGA 板和六层三相板

[统一入口](project-062.md) · [供电和探点](project-064.md) · [独立结果](validation-065.md) · [分级标准](acceptance-stages-060.md)

## 重建同一修订

在 Windows x64 便携包的根目录运行。选 9 或 12，使用新的输出目录。客户端用题号找到需求，交给内核的请求只带文本、层数、板框、工艺和通用约束。高密度题有单列工艺，保持原记录指定的线宽、间距、成品孔下限。没有单列的题仍用原公共约束。

```powershell
$public = Get-Content -LiteralPath examples/acceptance/public.json -Raw -Encoding utf8 | ConvertFrom-Json
$id = 9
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

`structure_only` 表明上游条件仍有阻断。进程会以非零码退出。先核对实际状态、`holds`、板键和修订，再决定是否读取工程包。异常退出或缺回执时不可使用残留文件。默认回复仅提供摘要。为请求根增加 `"detail":true` 可查看求解细节。MCP 继续使用既有 `hardware_project` 操作，按修订和摘要用 `evidence.read` 定位证据。读取申明的缺口须查 `evidence.register`。

|复核对象|工程包内的依据|
|---|---|
|需求和未解决项|`request.json`、`receipt.json` 中的执行条件、尝试及文件摘要|
|原理图和装配|`schematic.json`、分页面图纸、`assembly.svg` 和 `assembly.json`，并与 BOM、坐标逐位号对应|
|端子和网络|`source.json` 的器件与引脚证据、`design.json` 的最终几何、实铜和探点|
|制造与放行|`cam` 目录内各层和钻孔、`review.json` 的上游阻断及制造复核记录|

## 共用几何与证据

原始求解和制成文件之间保留已尝试的候选。探点插入先搜索直连，必要时搜索折线路径，再按原约束检查间距、钻孔、连通和端点。生成的工程只绑定最后一版铜。单独的制图和加工检查不能解除上游阻断。

- [八层板](../output/v0.65.0/project65/peers/9/cold/initial/package)在球阵逃线之前选择叠层和孔盘，逐一核对阻焊、球间走线和异网铜间距。材料记录在 [eight_layer.json](../library/laminate/eight_layer.json)。内层线隙、压合残铜、阻焊盖孔、钻镀及位置公差、异网孔盘规则的适用性仍有缺项。实测前也不能用名义铜距证明最坏压降或 20 MHz 总线性能。
- [三相板](../output/v0.65.0/project65/peers/12/cold/initial/package)复用电源路径、电容到供电脚的实际铜连接和回流铜几何。重新打开工程时，按逆序拆出探点、修补和旁路，逐段校验到原始路径。钢网按[带来源的器件和工艺数据](../library/process/stencil.json)重建，开口、腹板、面积比和覆盖率分开检查。六层板本轮仍缺对应的叠层证据。
- 兼容旧格式时保留原始问题和修订。旧报告的时间字段不参与几何标识。冷启动预算、峰值内存与接口用量另行实测。缺文件、串换板键、冒用其它修订、物理声明与实物料出入都会触发拒绝或保留未知。

## 从源码复核

在已配置独立回读依赖的仓库根目录执行。第一条读取验收记录，第二条展开证据，第三条对三相工程生成临时副本，篡改后重写文件摘要并要求复核拒绝。全量重算还须提供相应的锁定编译环境、历史程序及 Windows 冷启动预算。

```powershell
python -B experiments/acceptance_stages.py output/v0.65.0/project65
python -B experiments/acceptance_stages.py output/v0.65.0/project65 --detail
python -B experiments/test_phase_package.py output/v0.65.0/project65/peers/12/cold/initial
```

上述工程全部限于离线开发。三相板的测量区间与保护动作区间重叠，欠压恢复角点、开关瞬态和热边界没有合格结论。禁止据此推导生产、上电或认证结论。
