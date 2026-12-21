# 在已有板上修改拓扑

在 `review_move` 的 `step.changes` 旁传 `"keep_placement": true`，可以要求这一步保留全部存续器件的位号、MPN、焊盘几何、位置、旋转和装配面。坐标只从已核对的父板读取。该选项不会变成下次重建的永久锁定。预览失败时仍停在父修订。对换型或板框容不下原器件的情况，先查看拒绝原因，再决定是否允许自由布局。

- 无参数时继续从声明自由生成。`shifts` 仍是专用的位置编辑，和 `changes` 互斥。局部编辑后要先撤销位移才能改声明。
- 同材料同板框的双层板先布必要旁路，再试放不改端子、无探针、非时钟且无特殊线宽的旧信号线。每个网络都对新焊盘与新铜重新检查。必要时释放旧线，重试只能用剩余搜索预算。四层板本次仅保留位置。明确换材料或板框时禁用试放旧线。
- `impact.retained_parts` 表示保留器件数。`rerouted` 是两次按网络读取的布线对象有差异的集合，含新增和删除。`same_terminals_rerouted` 只列端子集合相同而布线对象有差异的网络。默认简报给数量，详情给名称。相同线段按网络、层、有向端点和实际线宽取多重集交集，没有用覆铜面积或过孔充数。铜厚变动仍按新工艺验证全部 CAM。
- 自由布局与保留布局可得到不同物理修订。独立回读比较两者的本地器件、原理图、引脚角色、网络、工艺和约束，再将保留布局对照父板、冷放收据与实际制造文件。MCU 的复用脚可以由未使用变为收发引脚，前提是新角色与自由重建的声明一致。

## 复验

使用 [Windows 构建及 Atlas 环境](atlas-link.md) 中的 `$exe`，固定同一程序、本地器件库、Atlas 快照以及两边 Python 源文件。复制三组声明并只打开保留选项，不引入新板型或输入坐标。

```powershell
@'
from pathlib import Path
import json
import shutil
for name in ("twopole", "sensing", "atlas"):
    src = Path("examples/composition") / name
    dst = Path("build/retain-inputs") / name
    dst.mkdir(parents=True)
    spec = json.loads((src / "selection.json").read_text(encoding="utf-8"))
    for edit in ([spec["edit"]] if "edit" in spec else []) + list(spec["derived"].values()):
        edit["keep_placement"] = True
    (dst / "selection.json").write_text(
        json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    shutil.copyfile(src / "platform.json", dst / "platform.json")
'@ | python -B -
python -B experiments/composition.py --exe $exe --out build/retain-new --atlas ../OpenHardwareAtlas --atlas-python ../OpenHardwareAtlas/.venv/Scripts/python.exe --atlas-input build/retain-inputs/twopole --atlas-input build/retain-inputs/sensing --atlas-input build/retain-inputs/atlas
python -B experiments/composition.py --audit-edit build/retain-new/atlas/gateway
```

## 结果

[同次冻结记录](../output/atlas-link/retention/session.json)对应独立测试程序 `8e4e3ceb51b4848dbbdc8f48193210cd8189652403971f63bca92dd7f4995131`、353 个库文件、839 个实验脚本和 74 个 Atlas 代码文件。程序哈希只标识这次构建。三组数据来自[接口与采集](../output/atlas-link/retention/atlas/report.json)、[传感与缓冲](../output/atlas-link/retention/sensing/report.json)、[二级滤波](../output/atlas-link/retention/twopole/report.json)。Atlas 端为 `85083878`。完整会话 242.66 秒。

14 个设计各做直接生成和独立进程冷算。11 个修改均预览、提交、回滚、冷放并独立读回，含三个单器件位移。39 份包共复核 820 个清单文件和 39 份收据。直接包、冷算及位移与上轮相同。八个新增保留修改与修正纯无源旁路判据前的独立试算相同。[逐组比对](../output/atlas-link/retention/package-checks.json)同时列父修订、保留修订、实际板修订和自由重建修订。独立脚本逐包核对网表、可编辑声明与图页、BOM、布局、走线、CAM 及制造回读。每个保留修改额外篡改位置、引脚角色、焊盘坐标、工艺、保留数量、改线列表、同端子列表和复用模式，64 次均拒绝。另有三组原有的 55 项反例执行，含重复控制。

| 修改 | 保留件数 | 移动件数 自由→保留 | 改线网数 自由→保留 | 原线段数 | 相同段 自由→保留 |
|---|---:|---:|---:|---:|---:|
| 接口加偏置 | 21 | 19→0 | 14→4 | 247 | 0→207 |
| 采集加 CAN | 50 | 5→0 | 34→8 | 368 | 54→349 |
| 增加跟随级 | 10 | 8→0 | 8→5 | 72 | 1→52 |
| 线性分压加缓冲 | 9 | 9→0 | 8→5 | 56 | 0→38 |
| 增加二级低通 | 9 | 7→0 | 7→3 | 56 | 1→46 |
| 双层改铜厚，三种板 | 20 / 21 / 23 | 均为 0 | 各自仍 12 / 14 / 14 | 216 / 247 / 253 | 均为 0 |

四种双层拓扑修改仅改变端子发生变化的网络。四层加 CAN 的差异额外涉及 `DEBUG_SWCLK` 和 `NRST`。四个模型工况中的最大温升由父板 16.817 K 变为 23.624 K，自由重建为 23.929 K。30 K 预算下保留布局余量 6.376 K。负载假设和模型局限见[供电比较](atlas-stack.md)。未做实物、EMC 或温升认证。保留位置没有抹去这些缺证。冻结十题分数不变。

## 恢复与成本

最初只固定位置时，二级低通和加偏置仍分别改线 4 / 7 网。加入同端子信号试放后变为 3 / 4 网。四层加 CAN 初次因把引脚角色当作物理几何而拒绝，核对新声明修复。首轮全量单测还发现无源梯形网络加 C2 时错误要求存在供电旁路，报 `E_HDI review not ready`。仅对旁路约束为空的集合跳过该专用检测，保留布线、连通及制造检查。[回放](../output/atlas-link/retention/passive.json)保留原有 5 件，3 网改线，含 1 个同端子网。`cargo test --locked --offline --bin aieda` 复跑 815 项通过，1 项忽略。

[七次拒绝](../output/atlas-link/retention/rejections.json)逐次复读父修订、深度与收据。板框收至 35 × 35 mm 时 `inlet_J1` 无可行位置。把 R14 改为 10 kΩ 时模型直流输出 0.935745 V 超出 [0.21, 0.218] V。给 R1 换料、伪造坐标或走线、以字符串代替布尔值、混用位移与声明更改均无法提交。

[日常 MCP 记录](../output/atlas-link/retention/daily.json)按相同的父请求与修改序列串行比较八组，唯一新增的输入为 `keep_placement`。每组五次调用依次为 `review_open`、`review_move` 预览、使用返回的 `next` 提交、使用下一次 `next` 撤销和 `review_close`。独立验收使用已有六次调用详细序列，表内不含其另起进程冷放与外部脚本开销。费用为实测载荷和调用时间，未推算模型金额。

| 工作 | 调用 | 输入 / 输出字节 | 输入 / 输出 Token | 秒 |
|---|---:|---:|---:|---:|
| 日常，自由布局 | 40 | 23231 / 38555 | 8444 / 13188 | 45.55 |
| 日常，保留布局 | 40 | 23407 / 39271 | 8506 / 13450 | 35.89 |
| 详细，保留布局 | 48 | 28511 / 90977 | 10608 / 32505 | 34.73 |

只测一轮。主要耗时来自四层加 CAN，37.97 → 28.74 秒。加偏置从 1.50 变成 1.80 秒。详细与日常分别测量，不能据此断定详细调用更快。原有 `review_open`、`review_move`、`review_undo`、`review_replay` 及布线优化、工艺检查和验收接口复用。本轮 Rust 通用内核增加 275 行、删除 31 行，Rust 测试增加 88 行。两个实验脚本增加 173 行、删除 18 行。没有新增板型专用分支。
