# 从外部支路取证到两级滤波板

## 运行一次

使用[上一轮 Windows 构建环境](atlas-link.md)中的 `$exe`。已有器件库和两份[标准请求](../output/atlas-link/twopole/requests)即可生成两张板，无需数据库。输出目录须为空。原理图可通过 `hardware_project` 声明、`review_step` 和 `review_replay` 修改，导出的 SVG 用于查看。

```powershell
& $exe hdi output/atlas-link/twopole/requests/twopole.json --out build/twopole-new
python -B experiments/composition.py --audit build/twopole-new
```

## 从原件得到电路

从[UniProg 的 U2](https://github.com/bartkepl/UniProg/blob/43d0b51ec08c083807a5202963372e3a106f5028/pcb/usb.kicad_sch)选择 TLV75533PDBVR 的供电接法，沿用本地已验证声明中的旁路和输入输出器件。模块入口验证顶层图、展开树、子图、实例路径、符号 UUID、PCB 与项目规则的来源。归档的 [Atlas 复查](https://github.com/NoOneAhead/OpenHardwareAtlas/blob/850838783a21cc2bc12e4b427f564c56afa6dc24/docs/boundary-replay.json) 核过 7 份原理图原件和实际用到的 4 张图内的 13 个符号。未独立重建整棵原理图的电气连通性。

[WICI 检测网络](https://github.com/tmierzwa/WICI/blob/2da1363be892e240268d4bb1f2b278261882e94b/hardware/dev-bench/cad/plytka-nosna.kicad_sch) 用 D3 定位，选择无钳位的线性子电路。输入端从 3 脚经过一只电阻离开器件网络。`boundary` 规则只指定源脚、元件种类和目标端口，自动找到 R14 的 100 kΩ 及 /VTEST_IN。位号、距离、坐标均不参与命中判据。R15 的 20 kΩ 用两只本地 10 kΩ 串联实现，中点禁止加载。C5 取 100 nF。R14 是保留的目标位号。第二级是本地设计，在已有输出串入 10 kΩ 的 R16，加入 100 nF 的 C6，对外输出改接 OUT。实际映射见[声明](../examples/composition/twopole/selection.json)及[端子对照](../output/atlas-link/twopole/joint/projection.json)。

四层供电参考只提取连线，目标板重新做成 48 × 35 mm 双层。没有复制源板布局或假定具有保护能力。[上一轮稳压与钳位边界](atlas-sensing.md)仍适用。上电、温漂、直流偏压下的实际电容、器件离散、额定值余量、脉冲保护和实体测量待证。

## 差异和失败

输入取 1.5 V、50 Ω，输出负载为 100 kΩ。静态电源另加 5 mA 假设。增益相对源电压，以 dB 表示。区间仅覆盖声明中的初始容差。两级计算扫描 256 个端点组合，独立复核进行 1,024 次线性求解。

| 结果 | 一级 | 两级 |
|---|---:|---:|
|器件 / 网络 / 板端子|9 / 6 / 25|11 / 7 / 29|
|线段 / 过孔|56 / 0|72 / 0|
|直流 V|0.214194|0.197284|
|直流端点 V|0.213858 至 0.214531|0.196957 至 0.197611|
|1 kHz 增益|−36.022|−52.525|
|原理图页 / CAM 文件|1 / 12|1 / 12|
|构建耗时 s|0.255|0.423|
|简报输入 / 输出 Token|548 / 699|614 / 697|

[原始冻结](../output/atlas-link/twopole/initial/session.json)沿用[上轮会话](../output/atlas-link/joint/session.json)的可执行程序、库、AI-EDA 和 Atlas 脚本，仅换声明。首次移动 C5 正向 100 µm 被拒。改为反向 100 µm 成功，BOM 和网表未变，仅 GND 与 SENSE 改线，保留 53 / 56 段。最初错误合并了高度、重名与器件间碰撞。新版诊断显示 C5 与 ldo_CQ 在第一层 Y 向交叠 50 µm，给出的位移相对冲突位置，仅用于重试。二级拓扑修改可冷算与撤销，但导致 7 个原件移动和全部 7 个网络改线。

[失败记录](../output/atlas-link/twopole/rejected.json)另保留换算值被篡改的回归。原理图与板图都写 100k，单将换算结果改为 10000，旧消费端会选到 10 kΩ。现在从两份原始标注重算，与结构化值及本地物料的单位和数值交叉验证。截断、多解、缺图板对照、指向内部网、疑似电源、符号值有异或换算不符均拒绝。真实记录未被篡改。

## 冷算、回滚和调用成本

新一轮[冻结记录](../output/atlas-link/twopole/joint/session.json)包含可执行程序 `590a587bbb103c5a28a4b1849164e82b2b32782c3384e65607f0a1d2223c8369`、353 份库数据、839 份实验脚本与 74 份中间件脚本的集合摘要。四组声明一次运行，包含一次显式 R14 查询的重复对照。16 次构建和 13 次修改对应 14 个不同的生成修订、11 个不同的修改修订。45 个包经过 M09、M10、M11、L2、几何及 CAM 独立复查，940 个清单文件及 45 份回执与旧程序归档逐字节一致。73 次拒绝覆盖 31 个不同名称。新增用例不进入冻结十题。

自动找到外接支路与显式查询 R14 的结果一致，含回执共 126 份文件。以同一次会话的[显式查询](../output/atlas-link/twopole/joint/anchored/report.json)为基线，详细取证从 4 次降至 3 次，输入从 493 降至 363 字节，输出从 27,332 降至 25,077 字节，Token 从 174 / 10,500 降至 124 / 9,599。两次分别用时 0.910 和 1.885 秒，先做自动提取，不能由此推断耗时下降。

下表为[自动提取组](../output/atlas-link/twopole/joint/twopole/report.json)。[全组费用](../output/atlas-link/twopole/joint/verification.json)另列。初始 MCP 会话启动用时 32.878 秒，整次 358.316 秒。与独立工艺求解有并发，时间只计本机样本。Token 以 o200k_base 计，Atlas 计请求与结构化结果，编辑计 JSON-RPC 报文，均未调用计费模型。

|用途|次|输入 / 输出字节|输入 / 输出 Token|秒|
|---|---:|---:|---:|---:|
|同料号候选|2|375 / 2,356|123 / 923|0.892|
|详细取证|3|363 / 25,077|124 / 9,599|1.885|
|选择反例|1|113 / 5,502|40 / 2,101|0.116|
|直接构建|2|3,040 / 3,850|1,162 / 1,396|0.678|
|冷算详报|2|3,068 / 63,523|1,170 / 24,355|0.647|
|修改与撤销|12|6,872 / 31,949|2,623 / 11,540|1.386|
|修改冷算|2|3,889 / 3,494|1,515 / 1,380|1.118|
|求解反例及本地拒绝检查|3|4,426 / 732|1,677 / 187|0.256|

独立读图单算，构建 1.177 秒、修改 1.302 秒。程序只需把选择、约束和关键差异给 AI，详细原件和验收记录可在本机按需读取。工艺选择另见[供电和叠层实验](atlas-stack.md)。

## 复现完整会话

按照 [Atlas 联调说明](atlas-link.md)准备私有快照、缓存与 Python 环境。下面仅还原显式 R14 对照，自动取证的实际设计声明已入库。旧程序最初使用相同的显式对照，尚无 `supply.locator`、`files_sha256.hierarchy` 和 `files_sha256.anchor_sheet` 三项，当前校验要求子图出处。

```powershell
@'
from pathlib import Path
import json
def load(folder, name):
    return json.loads(Path("examples/composition", folder, name+".json").read_bytes())
dest = Path("build/atlas-control/anchored")
dest.mkdir(parents=True)
sels = load("twopole", "selection")
base = load("sensing", "selection")
sels["sources"]["series"] = base["sources"]["series"]
sels["choices"]["attenuate"] = base["choices"]["attenuate"]
for name, obj in (("selection", sels), ("platform", load("twopole", "platform"))):
    (dest / (name+".json")).write_bytes((json.dumps(obj, ensure_ascii=False, indent=2)+"\n").encode())
'@ | python -B -
python -B experiments/composition.py --exe $exe --out build/atlas-joint-extra --atlas ../OpenHardwareAtlas --atlas-python ../OpenHardwareAtlas/.venv/Scripts/python.exe --atlas-input examples/composition/twopole --atlas-input build/atlas-control/anchored --atlas-input examples/composition/sensing --atlas-input examples/composition/atlas
```
