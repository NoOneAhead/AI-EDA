# 从信号测试要求到实际探点

公开十题正式 L3 保持 6/10，定向新增 0。L1、L2 各 9/10，L4 和原合同各 0/10，未分级 0。保留 USB 定位配合、BGA 与综合板叠层工艺缺证、DDR 历史未连通和[当前开发复验](ddr-readback.md)。本次扩展采集、接口板的装配测试约束。所有新增结果仅用于开发。下一步优先解决同类板跨工程修改成本与器件额定依据。

## 如何声明

[双支路实例](../examples/composition/signal-access.json)在原来的 `hardware_project.brief` 内与 `instances`、`electrical` 并列写入以下字段。相同声明适用于 CLI、MCP 和修改分支。采用现有模块装配与直接料号路径。

```json
"access": {"face":"bottom","nets":["IN","MID","OUT","SLOW"]}
```

- `face` 允许 `top`、`bottom` 和默认的 `both`。每个指定网需有至少两个已绑定的引脚，最多 128 个不重复的名字。供电、地和模块要求探测的网始终保留。
- `no_access` 为最多 256 个 `[外层号,[中心横坐标,中心纵坐标],[宽,高]]`，单位 µm。外层号从 1 开始，两层板底面为 2，四层板底面为 4。尺寸 2 至 30,000 的偶数。例 `[[1,[4000,14000],[8000,28000]]]` 排除一段顶面区域。禁止用探测声明替换夹具参数、孔位或钻径公差。
- 修改沿用 `review_move` 的 `step.changes`。例如 `[{"op":"constrain","access":{"face":"top"}}]` 只改面，`nets: []` 只清空附加网，`no_access: []` 清空禁入区。必须显式提供非空的修改对象。修改后可用预览返回的 `next` 确认，再按确认回执撤销。
- 简报的 `written`、`artifacts` 和 `access` 表示实际产物和求解器几何检查。独立复核仍为 `UNKNOWN`，用 `next` 命令回读。工程风险、未证的器件额定和功能与几何结果分开。实物接触、夹紧变形、上电及认证均未测。

## 同程序的结果

[程序和输入索引](../output/composition-modules/signal-access/freeze.json) · [50 份声明](../output/composition-modules/signal-access/projects/freeze.json) · [复核与用量](../output/composition-modules/signal-access/summary.json) · [验证器](../experiments/module_access.py)

|记录|SHA-256|
|---|---|
|[原版](route-recovery.md) `725ef14f`|b3d249b1dfd7f0f0ad4c05de3c06543734f66c4f8ab0e49e313f321a5ffda27a|
|本次 Windows 优化版|5e032884b58b6c6ca0c9da54f0f984d6aaf6ee9c540cd6ebe109ec7f6bb52fc1|
|共同的 348 个库文件|11269aaf1c3b0be30a5095074f7aab03b49ca258cfeeaba04eccfcce1de89260|

十份未显式加探测条件的父设计全部复现原版收据。40 份派生声明覆盖分压、滤波、运放、多级 RC、双路无源、直供和稳压供电的 RS-485 接口、四层混合模块、另含强制探点的电路和分支输出等。声明包含共用拓扑的多种条件。50 次直接出图和 41 次修改分别对同修订做 L2、几何、CAM、M09、M10、M11，546 项通过。直接冷算 1,076 个文件一致，分支冷算 882 个文件一致。全部撤销恢复父修订。

[原始探索记录](../output/composition-modules/signal-access/history.json)单列调试程序摘要和失败。第一轮 21 份中通过 14 份。允许折线和贯穿孔接出后，复跑 7 个失败恢复了 4 个。其余 3 个因 TX 附近空间不足而失败。仅在失败触发时重新给小封装周围留一个孔盘加两侧净距，三例恢复。新增夹具后另有两个滤波板达到 120,000 次探测上限。按可用边为连接器排序后，两例分别用 21,033 和 1,510 次。连接器位置、孔和线均通过搜索生成。

- 40 次仅改接入的操作共得到 183 个触点，33 次复用探测前的布局与布线。4 次边约束变化，3 次因实测探测失败重新布局。37 次生成不同的走线和 CAM。三份原铜已满足新条件。独立程序检查 8 个新增贯穿孔的钻径、孔盘、原同网接点、跨面路径和增量长度，并拒绝 276 个篡改。
- [RS-485 板底面](../output/composition-modules/signal-access/projects/direct_bottom/package/source.json)在原有 3 次布局、1,200,000 个位置、350,000 次布线展开、120,000 次接入检查的总预算内重试。两轮用 397,465 + 198,752 个位置、38,076 + 145,101 次展开、4,543 + 2,225 次探测。重试的余量来自库存孔盘与间距，未改单板预算。
- [加支路](../output/composition-modules/signal-access/projects/tap/edit/session.json)沿用旧元件和连接，在 MID 并接 RC 和排针，网数 4 → 5、器件 5 → 8。再将四个信号和地引至[底面](../output/composition-modules/signal-access/projects/tap_bottom/package/receipt.json)，修订 `a67909fea8fe`。50 Ω 信号源、1 V 偏置、100 kΩ 负载下，另用支路导纳闭式解核对标称值和 64 个初始容差角点。直流 0.288887 V，角点范围 0.284896 至 0.292910 V。100 Hz、1 kHz、10 kHz 标称增益依次为 −10.806、−12.114、−19.259 dB。R3 的模型 0.25 W 和装配记录 0.125 W 有冲突，未放行。
- [八组拒绝](../output/composition-modules/signal-access/projects/refused)包括不存在或重复的网、非法面、内层、超限或奇数尺寸、替换工装参数、多个矩形合起来封死可测区域。另一次[几何失败](../output/composition-modules/signal-access/strip/session.json)保留 4 mm 中间空带，布线已通，99,022 次检查后 IN 仍缺探点。CLI 和 MCP 的诊断均指向 R1.1 和 io_J.1。错误摘要、修订和越权文件读取均拒绝，保留原分支，不生成制造包。

## 成本与复验

[同输入比较](../output/composition-modules/signal-access/projects/cost.json)按旧、新、新加底面、新加底面、新、旧的次序运行，每次 10 份输入。Token 使用 o200k_base，包含协议输出和临时目录名。涉及不同请求的行分列计算。原输入耗时差异不足以证明提速。

|批次|调用|输入字节 / Token|输出字节 / Token|秒|
|---|---:|---:|---:|---:|
|原版原输入|20|31,418 / 11,594|26,121 / 9,086|5.487|
|本版原输入|20|31,418 / 11,594|26,121 / 9,106|5.467|
|本版加底面|20|32,496 / 11,908|28,091 / 9,617|6.401|
|默认 CLI|50|81,901 / 30,227|74,376 / 25,173|14.925|
|详细冷算|50|82,601 / 30,427|1,523,796 / 586,256|15.038|
|MCP 六步事务|246|129,614 / 48,067|491,360 / 173,646|19.038|
|分支独立冷算|41|77,901 / 29,306|54,535 / 21,125|23.124|
|无效声明 CLI|8|12,141 / 4,542|2,240 / 508|0.200|
|无效声明 MCP|32|18,894 / 6,896|40,164 / 14,546|0.946|
|几何失败含详情和诊断 CLI|3|4,087 / 1,504|26,290 / 9,406|0.310|
|几何失败含负例 MCP|8|3,565 / 1,286|7,396 / 2,550|0.166|

41 次预览共 6.016 秒、确认 2.140 秒、回滚 0.039 秒。默认、详细与分支冷算采样 CPU 共 13.422、13.703、21.813 秒，峰值常驻内存各 17.64、17.80、21.82 MiB。直接工程和修改独立复核各 40.562 和 34.372 秒。复用原组合编译、受约束布局布线、工艺与钻孔压力、分支校验、冷算、容差和制造回读。相对 `725ef14f`，通用 Rust +649/−47，测试 +189/−1，专用板型 Rust 0。验证与实验 Python +725/−28。Rust 离线测试通过 854 项，按原设置忽略历史消融 1 项，Clippy 严格检查通过。尚未执行正式 Windows 门槛。

使用[相同构建设置](rail-screens.md)。前四行回读档案，最后一行在新目录生成全套当前实验。探索历史只在档案回读时校验，复跑不采用旧程序的结果。

```powershell
$env:PYTHONPATH = "build/gerberparser;build/em19/independent;experiments"
$env:OPENBLAS_NUM_THREADS = "1"
$env:OMP_NUM_THREADS = "1"
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/signal-access
python -B -c "from pathlib import Path as P; import composition as a, module_access as m; print(m.study(P('build/access-repeat'),a,P('build/access3/station.exe'),P('build/rt2/weave.exe')))"
```
