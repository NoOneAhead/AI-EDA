# 从原始需求生成独立 CAN 与 RS-485 工程

[分级规则](acceptance-stages-060.md) · [本轮独立复核](validation-062.md) · [双层采集板和本地库](project-061.md)

## 用同一个入口生成

在解压后的 Windows 便携包根目录执行。以下 PowerShell 示例只抽取公开输入和通用约束。编号只用于从清单读取文本。请求里没有料号、坐标、端子分配、走线或候选编号。运行前使用新的输出目录。

```powershell
$public = Get-Content -LiteralPath examples/acceptance/public.json -Raw -Encoding utf8 | ConvertFrom-Json
$row = $public.projects | Where-Object { $_.id -eq 6 }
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
[System.IO.File]::WriteAllText((Join-Path $PWD 'can485-request.json'), ($job | ConvertTo-Json -Depth 20 -Compress), $utf8)
dist/aieda.exe hdi can485-request.json --out can485-review
```

同一请求可通过已有 MCP 接口提交。默认响应含修订、风险、证据入口和未覆盖条件。按返回的 `evidence.read` 读取回执，用同一修订和回执摘要分块读取其他文件。CLI 通过 `--out` 将完整结果留在本地。运行时间、回执摘要、物理修订号和板键各有用途。即使板键相同，走线也可能不同。

本例返回 `structure_only`、`ok:false` 和 `holds:["upstream"]`。保留工程文件供独立检查。重开设计时仍应显示阻断。禁止凭文件存在、几何连通、单次温升或低级别通过批准生产。

## 决策与复核位置

|证据 |能回答的问题 |
|---|---|
|`request.json`、`receipt.json` 的 `execution` 与 `earlier_attempts` |原始需求、通用约束、原电源失败原因和替代方案还有哪些条件 |
|`source.json` 的 `library_evidence`、`hdi_revisions_sha256`、`stock_provenance` |选型、热参数、辅助封装和层叠使用了哪批数据 |
|`source.json` 的 `solution.outer_fill`、`before_surface`、`surface` |哪些铜被追加，哪些网络受保护，哪些布线可以逐段比对 |
|`design.json`、`schematic.json`、`page-*.svg` |最终探点铜版、网络、器件与原理图连接 |
|`assembly.json`、`assembly.svg`、`cam/` |贴装、物料、坐标、铜层、阻焊、钢网和钻孔 |
|`review.json`、`receipt.json` 的 `engineering_hold` |最终复核、条件工况和仍然生效的阻断 |
|验收归档的 `electrical.json`、`transfer.json`、`manufacturing.json` |独立引脚与工况核算、不同效率假设、CAM 重建及制造判据 |

## 可复用范围

共用需求编译、板级设计执行、交付回执、原理图、探点、制造输出、独立 CAM 和分级流程。接口模块负责两路独立收发、可拆终端、方向控制、偏置与电源负载映射。工作温度上界、允许温升或供电压降范围超出该模块支持的组合时拒绝套用现有结果。

先核对本地器件库和封装修订。由层叠库选择四层材料，按外侧介质厚度和库项顺序枚举。按孔径、位置及蚀刻余量确定焊环，随后执行布线。更换电源后重新检查反馈取样。外层铜缝修补仅用于符合条件的焊盘与平行走线。保护供电、地、开关节点、平面和锁定对象，受控线对不进入此修复。地桥搜索只允许在背面追加连接。两次修改均不代替最终板的独立 DRC、CAM 和电热复核。

每个热工况单独核对端子电流、变换器及铜损和外部功率。把负载损耗全部留在器件，或将终端和外部负载单独分配，是两种不同的压力假设。效率扫描不能推出实际变换器的最低效率。真实收发器同时工作上界、外部线缆、终端状态、瞬态稳压和散热边界仍需证据。
