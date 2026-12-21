# 按声明取证与完整展开对照

同一份设计可只取要放上板或需要比对的直连器件。日常使用 `experiments/composition.py --atlas` 会在原有 `find_components` 检索后，对 `circuit_context` 的模块视图传入 `choices` 内的 `branch` 和 `verify` 位号并集，并用 `catalog_summary` 的 `identity` 视图核对快照。设置 `selection.json` 顶层 `"evidence": "full"` 可复现原取证方式。两种方式都执行同一 `hardware_project` 和独立验收。前者要求 Atlas `d0436c8` 或兼容版本。

- 选择只作用于直连 R/C。`direct_refs: []` 只省去这些支路。外部网络、指定引脚、原件摘要、图页定位、物料状态和实际几何依据仍要核验。保留总数和截断标志。不能把筛选后的局部视图当作完整电路。
- UniProg 电源位置有 16 条候选，原方式受限于 `max_peers=12`。本实验只采信稳压器及其端口，周边由本地供电模块重建。WICI 的 7 条直连支路选 R15 和 C5，外接 R14 必须另行追踪。THVD 的 9 条选 C12、R7、R8、R9 和 R10，同时核对本地旁路和控制。无直连支路的器件新增筛选字段可能使单条输出略长。
- 若返回位号、支路数、部分标记相互矛盾，或漏项、重复，调用停止。在 55 次原控制之外，精简组额外拒绝 30 次此类篡改。此前关于封装、NC、跨图纸层级和电气复核的保留条件不变。

## 成本与结果

[会话及两套报告](../output/atlas-link/selection/session.json)记录冻结的程序、库、实验脚本、来源快照和每份声明。三组来自[保留布局实验](atlas-retention.md)。按当次窗口中的两种方式各生成 14 个设计、11 个修改，端到端 401.71 秒。每组的 39 个包连同冷算与回放，与另一组、上轮归档逐字节相同。每份包核对收据和实际文件，合计 820 个清单项加 39 份收据。参见[逐组比对](../output/atlas-link/selection/comparison.json)。

| 来源取证 | 每组调用 | 原方式输入 / 输出 Token | 按需输入 / 输出 Token |
|---|---:|---:|---:|
| 双级滤波 | 3 | 124 / 9599 | 140 / 3433 |
| 钳位、分压、缓冲 | 4 | 177 / 7739 | 197 / 3968 |
| 采集、串行及总线接口 | 4 | 185 / 7806 | 214 / 5297 |
| 合计 | 11 | 486 / 25144 | 551 / 12698 |

按标准工具请求和结构化内容计，取证输出减少 49.5%。输入 / 输出从 1376 / 67994 字节变为 1609 / 33456 字节，SDK 结果序列化量从 179964 降至 88732 字节。工具耗时 2.109 → 3.179 秒，精简先执行，缓存和页序影响耗时。另计候选检索各 6 次、1152 / 6614 字节、379 / 2595 Token，未合并重复来源。反例、出板和复核另列报告。这里只缩小取证载荷，不主张耗时或总体费用同比下降。未修改 Rust 或增加板型分支。两个通用联调脚本增 62 行、删 1 行。

## 复现

按[保留布局步骤](atlas-retention.md)准备 `build/retain-inputs` 的三组声明，在同一会话加入三份对照。需要原本地快照、已缓存的真实文件及 Windows 实验环境。比较范围包括电路、网表、物料、板图和 CAM，未对实物做推断。

```powershell
@'
from pathlib import Path
import json
import shutil
for name in ("twopole", "sensing", "atlas"):
    path = Path("build/retain-inputs") / name
    other = path.with_name(name + "_full")
    shutil.copytree(path, other)
    spec = json.loads((path / "selection.json").read_text(encoding="utf-8"))
    spec["evidence"] = "full"
    (other / "selection.json").write_text(
        json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
'@ | python -B -
$groups = foreach ($n in 'twopole','twopole_full','sensing','sensing_full','atlas','atlas_full') {
  '--atlas-input'
  "build/retain-inputs/$n"
}
python -B experiments/composition.py --exe $exe --out build/retain-selection --atlas ../OpenHardwareAtlas --atlas-python ../OpenHardwareAtlas/.venv/Scripts/python.exe @groups
@'
from pathlib import Path
import json
from hashlib import sha256
root = Path("build/retain-selection")
session = json.loads((root / "session.json").read_text(encoding="utf-8"))
assert session["same_freeze"]
for family in ("twopole", "sensing", "atlas"):
    def files(folder):
        hits = {}
        for p in folder.rglob("receipt.json"):
            data = json.loads(p.read_text(encoding="utf-8"))
            for name, expected in data["entries"].items():
                assert sha256((p.parent / name).read_bytes()).hexdigest() == expected
            for f in p.parent.rglob("*"):
                if f.is_file():
                    hits[f.relative_to(folder)] = sha256(f.read_bytes()).hexdigest()
        assert hits
        return hits
    assert files(root / family) == files(root / (family + "_full"))
'@ | python -B -
```
