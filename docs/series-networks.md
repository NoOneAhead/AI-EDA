# 在采集板上声明独立电阻支路

在 [双通道样例](../examples/composition/request.json)的 `brief.instances` 中加两条声明，即可建立一条中间节点为 `half` 的支路。

```json
[
  {"id":"top","mpn":"CRCW08051K00FKEA","bind":{"1":"VCC","2":"half"}},
  {"id":"bottom","mpn":"CRCW08051K00FKEA","bind":{"1":"half","2":"GND"}}
]
```

[完整输入](../output/composition-modules/series/pair/input.json)可从 CLI 或 MCP 传给 `hardware_project`。下面的 `changes` 可用在已有 `review_move` 的 `step` 中，`from` 取当前修订。它断开下臂的原端子并插入 4.7 kΩ。确认预览、获取差异和撤销沿用原有接口。

```json
[
  {"op":"bind","id":"bottom","port":"1","net":"third"},
  {"op":"add","instance":{"id":"section","mpn":"CRCW08054K70FKEA","bind":{"1":"third","2":"half"}}}
]
```

## 物理端子与工况

内核沿展开后的端子从 VCC 走到 GND。可以混用模块内的元件和顶层元件，可以并列多条独立路径。内部网限两个端子，不得与主控、总线或另一条路径共享。这里不允许把采样端或外部负载接上来再沿用空载结论。跨电源旁路仍按独立锚点校验。

支路电流上界使用最高电源电压 3.399 V 除以所有电阻初始下限之和。各电阻独立检查额定电压和标准 P70 功耗。在其他电阻都取下限时，令其余电阻之和为 S，单件功率为 V²R/(R+S)²。取 R 为 S 在该件允许阻值区间内的最近点，覆盖区间内峰值。各件的独立峰值分给两端焊盘，可能不同时出现。简报给出的支路功率是总负载上界。膜温、漂移、脉冲和板上实测仍未知。

在每个中间网络的一对引脚施加等量反向电流。压降检查将各段同向压降与外侧供电、回流压降相加。独立检查器从原理图、料号和额定资料重新找支路，从各段铜网络的矩阵另做稀疏求解。24 个工况共 40 个内部网样本，最大节点电流残差 4.12×10⁻¹⁸ A，最大端电压差 1.70×10⁻¹⁶ V。全板一次导出曾超过 15 万边，复核按需要导出内部网，原上限保留。制造回读仍覆盖整板。

## 冻结后的设计变化

[原程序拒绝记录](../output/composition-modules/series/before/unsupported.json)保留六个输入的结果。加入串联支路后，[中间程序](../output/composition-modules/series/before/freeze.json)可交付全部输入，其中 `second` 的直接版和修改版 M09 仍为 UNKNOWN。[本次程序](../output/composition-modules/series/freeze.json)的摘要为 `042c48b00729f7d16541c183b79179c8de7ef483927887c072056bd225784ad5`，库为 353 份 JSON。以下声明只改输入。六个交付和三个编辑包分别通过 L2、几何、CAM、M09、M10、M11，六次冷算的 152 个文件逐字节一致，撤销均恢复父修订。

|声明|器件 / 网络|过孔|支路 mA|支路 mW|
|---|---:|---:|---:|---:|
|[两个 1 kΩ](../output/composition-modules/series/pair/input.json)|48 / 30|77|1.7167|5.8350|
|[插入 4.7 kΩ](../output/composition-modules/series/three/input.json)|49 / 31|84|0.5124|1.7418|
|[复用 boot 模块的两只电阻](../output/composition-modules/series/group/input.json)|50 / 31|80|0.5457|1.8548|
|[上臂换成 330 Ω](../output/composition-modules/series/revalue/input.json)|50 / 31|80|0.6445|2.1906|
|[CAN 和 RS-485 加一条支路](../output/composition-modules/series/interface/input.json)|56 / 37|93|1.7167|5.8350|
|[接口板再加一条支路](../output/composition-modules/series/second/input.json)|58 / 38|102|2.3190|7.8823|

[五组拒绝](../output/composition-modules/series/refused)包含断路、第三个端子、缺少匹配额定数据、33 Ω 过功率及返回 VCC 的环路。CLI 不写包，MCP 拒绝预览并保留原状态。另有 14 种篡改，包含电流符号、热源归属、阻值、功率、证据摘要和全路径压降。

### 间隙修复的实际范围

[旧回读](../output/composition-modules/series/before/second/independent.json)报告第一层 RX 同网间隙 130 µm。[新回读](../output/composition-modules/series/second/independent.json)无此项。通用开口搜索尝试移动靠近同网焊盘的过孔。若仅有一条邻线阻挡，可组合一段避让再复验全板。保护网和已有限额不变，候选试验从 61 次增到 70 次，上限仍为 384。实测 RX 过孔在两轴各移动 20 µm，邻线为 DEBUG_SWCLK。重新平衡背面铜面积后，GND 铜桥和测试点也变化。新旧各有 5 座铜桥共 15 段，按锚点与线宽回退后恢复各自布线摘要，原 43 段地线和 41 个地过孔相同。原理图电气关系、元件位置和工况相同，原理图文件中的复核信息更新。

其余五块板的交付文件不变。[回归清单](../output/composition-modules/series/comparison.json)另记 23 个组合样例、7 个热设计和 4 个四层电源样例。交付时对照 767 个文件，零变化，204 项独立检查均通过。清单保留摘要和计时，读取清单不重新布线。这些开发工程不加入冻结十题。

## 成本

[中间程序](../output/composition-modules/series/before/summary.json)和[修复程序](../output/composition-modules/series/summary.json)用同样的入口、输入和 o200k_base 计数。下表统计请求和应答。两批均有并行回归，耗时反映本次运行环境。

|操作|调用|字节|Token，旧 → 新|秒，旧 → 新|
|---|---:|---:|---:|---:|
|日常 CLI|6|18280|6154 → 6158|173.495 → 262.833|
|MCP 修改与撤销|18|44170|14804 → 14792|201.238 → 254.129|
|详细冷算|6|183874|70500 → 70489|189.720 → 207.372|
|修改重放|3|9054|3306 → 3301|198.127 → 253.158|

另计独立复核，直接版 18.350 → 25.283 秒，编辑版 9.651 → 14.911 秒。交错顺序旧、新、新、旧，单次简报均值如下。每种程序各两次的包文件与该程序归档逐件吻合。未触发修复的对照样例 `three` 也变慢，现有结果不足以把差值完全归因于过孔修复。

|输入|字节|Token，旧 → 新|墙钟秒，旧 → 新|采样 CPU 秒，旧 → 新|
|---|---:|---:|---:|---:|
|second|3787|1285.5 → 1290|54.512 → 69.592|144.055 → 168.766|
|three|2717|917 → 916|43.057 → 57.421|91.820 → 136.344|

复用原电源注入、热源、器件额定、铜图和编辑回滚流程。Rust 通用逻辑 +582/−114 行，测试 +155 行，题名专用 0 行，Python 复验 +742/−58 行。以下命令从仓库根目录复核已有交付。重做开发实验可调用 [module_series.study](../experiments/module_series.py)，需保留三个阶段的程序，使用新目录。

```powershell
$env:PYTHONPATH = "build/gerberparser;build/em19/independent;experiments"
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/series
```
