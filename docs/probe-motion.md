# 保留夹具的局部移动

这批开发题接续[电源筛查](rail-screens.md)。同一个 `hardware_project` 与 `review_move` 入口，原有双电源、单稳压、单基准各取七种板框。每块能打开的板分别移动同一分流电阻，沿两个轴的正反方向各试 100、200 µm，每次从原始修订开始。原题、历史失败、盲题和等级不变。

[冻结记录](../output/composition-modules/probe-motion/freeze.json)包含 21 份设计声明的摘要、八组位移和两个 Windows 开发程序。基线 `8b907290` 的 SHA-256 为 `965cf87e2976cec563e17c225af220d12a448047052e8d574d0f1fc81215529a`。本次程序为 `21d4b878b4b09d6e23d6f3696d349ab143216118065e96030cf2afac4c7beb3f`。共用 348 份库文件，摘要 `11269aaf1c3b0be30a5095074f7aab03b49ca258cfeeaba04eccfcce1de89260`。

## 同一修订的独立复核

[结果和成本](../output/composition-modules/probe-motion/summary.json)按原始设计、移动和拒绝分别计数。

- 20 个父项目的 420 份文件在两个程序中逐字节相同，L2、几何、CAM、M09、M10、M11 全部通过。[双电源 50 × 36 mm](../output/composition-modules/probe-motion/dual_50_36/blocked.json)没有开路，REF 缺少接入点。保持 170 µm 搜索余量和原夹具时，基线用了 4,301 次检查，拒绝写包。
- 160 次预览中，96 次有候选。另有 26 次间距、24 次器件占位、10 次过孔、3 次全局检查和 1 次测试点冲突。拒绝原因和父修订不变。
- 96 次中有 93 个修订保持不变。对全部新版候选和 3 个不同的旧版候选执行确认、回读、回滚及独立冷算。共 99 次事务，2,079 份冷算文件，198 个电源工况。未变化的候选以相同修订、设计、原理图、CAM 清单和收据摘要共用回读。六项均通过从 86 增至 89。M09 通过从 90 增至 93，M11 仍有 4 次失败。其余四项全部通过。
- 另外原样复跑 16 次电源板移动，9 个可提交结果全部通过，原先有 1 个 UNKNOWN。7 次拒绝保留。这组与上面部分重合，不相加。

## 修复范围和反例

[52 × 38 mm 的正向移动](../output/composition-modules/probe-motion/dual_52_38/frozen_0/session.json)把电阻沿 X 轴移动 100 µm。原铜线留下 90 µm 同网窄缝。新程序把 V33 测试支线在主干上的接入点向左移 100 µm，保留原测试盘中心和层。主干、过孔和未涉及网络均未改变。原 76 段中保留 72 段，增加 8 段。44 × 32 和 56 × 40 mm 也消除同类窄缝。这三例属于同一拓扑，不能据此推断其他拓扑的修复率。

局部编辑复用表面几何检查。只有夹具固定、原有单支线垂直落在主干内部、无锁定、无变宽和无平面连接的情形才试移接入点。每条候选路径消耗原移动预算一步，额外尝试合计不超过 32 条。全板连通、旁路、电源规则和本网络表面复查通过后才能替换。简报中的 `surface_estimate` 是估计值，`impact.surface_estimate` 给出具体线段和待核位置。独立回读使用最终制造图形。程序不会自行签署通过。

- 预算 2 步时拒绝。3 步时保留旧铜线，提示 V33 待复核。4 步时完成修复。同一试验篡改主干、原支线、触点、索引、路径和计数等 30 次，独立重建全部拒绝。
- [40 × 30 mm 的负向移动](../output/composition-modules/probe-motion/dual_40_30/frozen_7/independent.json)等三次留下 GND 50 µm 狭缝，全部给出网络和位置。每次尝试 8 条支线替换，未清除风险，M09 保留 UNKNOWN。
- [200 µm 正向移动](../output/composition-modules/probe-motion/dual_52_38/frozen_4/independent.json)等四次出现 GND 测试点与电阻占位干涉。前后程序均产生候选，独立回读 M11 FAIL。示例标称余量 −25 µm，须在移动前检查定位公差。通过几何和连通的包仍需夹具复核。
- 本实验没有实物、额定值签核或量产放行。软件温升筛查保留既有边界。

## 调用开销

单次成对运行，耗时含本机负载波动。预览会话包括 20 次打开、160 次预览、20 次读取和 20 次关闭，查询完全相同。Token 为项目分词器计数。

|调用|次数|输入 / 输出字节|输入 / 输出 Token|秒|
|---|---:|---:|---:|---:|
|原 CLI 生成|21|26,866 / 33,368|8,925 / 11,330|3.027|
|新 CLI 生成|21|26,866 / 33,347|8,925 / 11,330|3.075|
|原 MCP 预览会话|220|83,132 / 554,062|29,393 / 190,049|8.955|
|新 MCP 预览会话|220|83,132 / 556,772|29,393 / 190,913|9.789|
|额外 MCP 验收|594|273,455 / 1,253,469|97,917 / 429,984|22.735|
|额外 CLI 冷算|99|150,547 / 144,695|52,870 / 55,927|21.376|

99 次事务首次独立检查共用 43.684 秒。直接生成的目标目录名长度相差一个字符。复用原有局部编辑、制造回读、拒绝检查、电源解算和会话编排。通用 Rust +220/−3，Rust 测试 +88，专用板型 Rust 0，实验及独立检查 Python +677。离线 Rust 回归 838 项通过，1 项历史消融忽略，Clippy 严格检查通过。

以下命令分别复核已归档结果和在新目录重测。编译设置沿用电源筛查的 Windows 优化构建。重编译须重新冻结摘要。

```powershell
$env:PYTHONPATH = "build/gerberparser;build/em19/independent;experiments"
$env:OPENBLAS_NUM_THREADS = "1"
$env:OMP_NUM_THREADS = "1"
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/probe-motion
python -B -c "from pathlib import Path as P; import composition as a, module_probe as m; print(m.study(P('build/probe-repeat'),a,P('build/screens/tap.exe'),P('build/screens/mesh.exe')))"
```
