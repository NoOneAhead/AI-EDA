# 0.34 制造复核与测试点修复

从私库 v0.33.0 的 f87eaf3 开始。差分改动 89bfb89，制造改动 731c735。沿用[冻结验收](acceptance-v1.md)，结果为离线软件与工程证据。未生产、未连接设备、未测量、未认证。

## 从详细设计复核

操作 `fabrication_review` 接收 `design`，内容为 `usb_uart` 或 `can485_design` 的完整响应。核对原理图的 BOM、所有端子、每个网络和 NC 分组，重新编译板，复核走线与原差分约束。默认要求电源测试点已齐。指定 `repair=true` 时从原走线追加实铜支路，保留原有几何，候选在 `detail=true` 时返回。传入 `fixture` 或 `budget` 可限制[二维工装](dft-034.md)与搜索。对已声明的电热工况，使用新增铜在内的板重新求解。原失败状态保留。

~~~python
import json, subprocess
from pathlib import Path

def hdi(q, *args):
    return json.loads(subprocess.check_output(
        ["dist/aieda.exe", "hdi", "-", *args], input=json.dumps(q).encode()))

spec = json.loads(Path("examples/acceptance/usb-return.json").read_bytes())
design = hdi(dict(spec, detail=True))
query = dict(op="fabrication_review", design=design, repair=True)
result = hdi(query, "--out", "usb-review")
assert result["ok"] and not result["production"]
files = {p.name: p.read_bytes().decode() for p in Path("usb-review").iterdir()}
assert hdi(dict(query, files=files))["artifact"]["status"] == "exact"
~~~

导出目录须为新目录。提供 `files` 时键为相对文件名，值为未转换换行的 UTF-8 原文，不会读取指定路径，不能同时导出。Rust 直接再生成预期字节，逐文件比较，拒绝遗漏、额外文件及篡改后重新计算摘要的变体。相同渲染器的字节一致性只能证明该次导出可重复。另用 [Gerbonara 和 Shapely](readback-034.md) 独立重建铜岛、孔环、层间连通、装配与接触。设计输入来自调用方，无法证明其没有同时改写需求或原理图。缺少电源条件会显示 not_supplied，禁止将此当成电气通过。

## 结果与保留的失败

|分支|网络|新增探针 / 铜长|孔数|最小铜距 / 阻焊桥|精简核验响应|
|---|---:|---:|---:|---:|---:|
|USB 原始 4 mm|13/15|0|未导出|未评|上游开路|
|USB 条件变体 8 mm|15/15|3 / 3.00 mm|39|150 / 80 µm|832 B|
|USB 换层 4 mm|15/15|3 / 2.25 mm|42|150 / 80 µm|832 B|
|CAN 与 RS-485 几何复核|14/14|3 / 4.00 mm|29|150 / 135 µm|767 B|

- [绑定报告](../output/v0.34.0/access/binding.json)中每个闭合分支通过 11 项拒绝测试，包括引脚互换、NC 遗漏、料号变化、重复端子、四种文件改写并重算清单、文件增减和上游失败。字节数为紧凑 JSON，不含完整设计请求。请求成本、Token、人工操作和峰值资源没有全程采集。
- [独立复核](../output/v0.34.0/access/usblaunch/verification/independent.json)使用实际钻后铜。三份无测试点历史文件各注入 20 项，三份补点文件各 23 项，新读回器拒绝全部 129 项。旧版在这两组中分别接受 36 和 42 项，含旧接口未覆盖的工装项。仅代表本组样本。
- [补接对照](../output/v0.34.0/access/summary.json)保留 60/50 mA 双总线场景。补接后温升 61.028 K，依然超限。只对完全相同走线的独立几何分支出具标识为 review_only 的文件。USB 原分支仍开路，换层分支保留 82.217–97.924 Ω 截面范围。阻焊桥名义余量为零，J1 文件原点和本体中心相差 3325 µm，吸取点、极性丝印、夹具高度、过孔模型和 90 mA 约束仍未获确认。
- [差分试片](corridor-034.md)在原预算下 3/8 提升至 8/8。32 个额外变体 32/32，另有 6 个拒绝测试。[逐案记录](../output/v0.34.0/corridor/evidence.json)保留基线失败、代价和输入摘要。测试只使用公开参数，未揭盲。

## 复验

在仓库根目录按 [0.32 命令](validation-032.md)准备环境，把 s32 的工作目录改为 s34。编译和门限消融后设定 `AIEDA_033` 指向 0.33 的 Windows 可执行文件，运行 `python -B experiments/verify_034.py all`。可将 `previous`、`current` 两组分别运行，完成后执行 `gate`。验收脚本需启用断言，NumPy、SciPy、Gerbonara、Shapely 仅为开发验证依赖。最后以相同程序运行 `python experiments/portable.py`，在无项目路径环境对隔离解压包重新合成、补点、回读和篡改测试。

[验证清单](../output/v0.34.0/validation.json)绑定同一个 Windows x64 程序，包含不同版本回归的证据摘要。大体积历史中间结果由脚本重建。Debug 与 Release 各 271 项通过，另有一项隔离消融。35 板两种预算均 6220/6220，旧端点 344/345。历史 1585 项断言、4 组各 513 个故障结果、1080 个条件中 266 个联合通过的结果均保留。

冻结压力组两档累计搜索分别为 0.976 和 1.751 s，采样峰值分别为 28,348,416 和 28,401,664 B，过孔 6236 和 6248 个。并发回归下单次观测，未用于宣称提速。
