# 通过同一工程入口复核精密采集和 USB 接口

[分级规则](acceptance-stages-060.md) · [硬件工程入口](project-062.md) · [采集数据与复核](project-061.md)

## 从公开中文输入开始

在 Windows x64 便携包根目录运行以下命令。每次指定一个未使用的输出目录。编号只在客户端用于提取原题，程序收到中文需求、尺寸、层数和相同的通用约束。换成编号 5 可复算 USB-C 转 UART。运行后保留整个目录以便核验修订。

```powershell
$public = Get-Content -LiteralPath examples/acceptance/public.json -Raw -Encoding utf8 | ConvertFrom-Json
$id = 3
$row = $public.projects | Where-Object { $_.id -eq $id }
$job = [ordered]@{
    op = 'hardware_project'
    brief = [ordered]@{
        op = 'hardware_brief'
        text = $row.requirement
        layers = $row.layers
        size_mm = $row.size_mm
        stage = 'review'
    }
    common = $public.common
}
$utf8 = [System.Text.UTF8Encoding]::new($false)
$req = Join-Path $PWD "project-$id.json"
[System.IO.File]::WriteAllText($req, ($job | ConvertTo-Json -Depth 20 -Compress), $utf8)
dist/aieda.exe hdi $req --out "project-$id"
```

默认回复提供板键、修订、回执摘要和风险。MCP 的 `evidence.read` 可按修订和回执摘要读取完整证据。出现 `evidence_gap_count` 时按 `evidence.register` 读取登记，不能把简报中的空列表解释为没有风险。CLI 详报在请求根部加 `"detail":true`。两种调用的工程文件都包含以下信息。

|需要核实的内容|查阅位置|
|---|---|
|中文需求、通用限制和未入选尝试|`request.json`、`receipt.json` 的 `execution` 与 `earlier_attempts`|
|器件、网表、引脚功能、未连接引脚和投影|`schematic.json`、`page-*.svg`、`assembly.json`、`assembly.svg`|
|最终实铜、孔、探点、板层和物理约束|`design.json`，结合 `source.json` 复查求解过程|
|物料、坐标、铜、阻焊、钢网、钻孔与清单|`cam/`|
|复核状态和绑定|`review.json`、`receipt.json` 中的 `revision`、`entries`、`evidence_gaps`|

`review_only` 和 `written:true` 不代表独立 L3。验收还须在两个进程中冷算、复原电路和制造几何，并执行异常注入。两类新工程现阶段都不支持 M12 要求的完整增量修改和回滚重放。可编辑资料与该项能力分开记录。

## 精密采集板怎样产生

沿用 `analog_capture` 的物理输入、输入误差与参考纹波约束，复用精密转换器、电源与参考电路的器件库和拓扑。先以原 ADC 和参考源的引脚功能及电气记录构造连接，再套用兼容的落地图。按 [APTPCB 叠层表](https://aptpcb.com/en/pcb/multi-layer-laminated-structure)的本地库记录生成铜厚、介质和钻孔窗口。第 2 层为回流平面。第 3 层优先选择具有实际电源端口、逻辑电压相符且连接端子多的供电网络。没有符合条件的电源时使用地参考。

### 本地落地图

`library/precision/lands.json` 使用 `BookLands/1`，单位 µm。与同目录 `parts.json` 及对应的两个 `.sha256` 配合。板级输出 `source.json` 记录 `book_lands` 和 `package_revisions`。SHA-256 用于检测内容漂移，资料真伪还要独立核对。更改本地数据后应产生新的证据，原验收不会自动继承。

- 根记录存储 `schema`、`units`、`base_sha256`、按 MPN 索引的 `parts`。每项保留修订、来源链接和原文件摘要、图号与适用范围。按引脚顺序逐行给出铜中心及尺寸 `pads_um`、钢网尺寸 `paste_um` 和单侧阻焊外扩 `mask_clearance_um`。
- 目前仅支持按序编号的外围矩形焊盘。禁止改变引脚归属、跨边换位、横移脚距或钢网超出铜范围。带热焊盘、复合图形、PTH 或已由 HDI 注册的器件不能借此覆盖。通用封装修订仍走既有库。
- 核对 [TI ADS124S08 第 109 页](https://www.ti.com/lit/ds/symlink/ads124s08.pdf#page=109)与 [TI TVP5150AM1-EP 第 80 页](https://www.ti.com/lit/ds/symlink/tvp5150am1-ep.pdf#page=80)的同一张 PBS32 机械图 4087735/B。只借用后者[第 81 页](https://www.ti.com/lit/ds/symlink/tvp5150am1-ep.pdf#page=81)的落地与钢网示例。电气定义仍取自 ADC。500 µm 脚距、300 µm 铜宽、每侧 50 µm 名义外扩留下 100 µm 阻焊桥，达到本次公制门槛，余量为零。更严格的每边 2 mil 即 50.8 µm 条件未满足。

### 自动布局与局部修复

普通非分组 `arrange` 支持 `placement.escape_um`。以器件标识映射 0 至 5000 µm 的同面预留距离，未知器件、负数、超界和带此要求的分组求解均拒绝。距离从器件本体及焊盘开窗包络计算。它只引导自动布局，不改变任何最终铜间距要求。

精密模块根据相邻引脚中心距和两倍布线节距选择需预留通道的器件。通道宽度取过孔外径加两侧间距。模拟与串行引脚位于相邻边，端口按相邻边求解。按焊盘短边排序，从较窄的引脚尝试引出。若未连通，可按实际开路重新排序并改变布局搜索步长。保留每个尝试的开路、失败原因和扩展量。未提供器件坐标、走线或指定成功候选。

完整连通后仅在未锁定、未设探点且无差分或受控宽度的私有候选上尝试局部移线。保留电源端子、网络和过孔数量，核对铜连接后执行外层修补。再与接口板共用地铜均衡算法，仅在原有接地孔之间追加底层连接。原有孔、非地网络、地铜前缀均应保持。完成后重新求解测试接入、重建原理图和 CAM，并用最终铜执行供电筛查。实际变更见 `source.json` 下的 `trials`、`solution.seams`、`solution.surface`、`solution.ground_bridge` 与 `solution.dft`。中心线长度、热模型及工艺窗口是不同证据。

## USB 接口的边界

复用既有 `usb_uart` 搜索及两种插入方向的差分核验。两种方向必须使用同一组最终实铜，只允许端口映射相应切换。电气角点和条件热筛查独立记录。USB 协议及 ESD 能力仍缺实测证据。

[CP2102N 原厂图](https://www.silabs.com/documents/public/data-sheets/cp2102n-datasheet.pdf#page=35)的裸露焊盘角部需要真实表达。局部坐标的 `chamfer_um` 指定带符号切角，旋转与背面映射随焊盘一起变化。铜和阻焊用 Gerber 区域输出。布线净空采用保守包络，独立回读按实际多边形和开孔复原，不能借切去的角部建立接触。

设计的 800 µm 名义截面使用 35 / 70 / 70 / 35 µm 铜和 77 / 436 / 77 µm 介质。本地材料表没有覆盖该截面与开窗条件的板厂记录。不能把近似板厚、不同内铜或另一个连接器的参数当成同一叠层。M09 保留 `NO_REFERENCED_BUILDUP`。替换连接器、工艺或叠层后需要重新求解和核对两种方向，不能沿用原有阻抗与探点成绩。
