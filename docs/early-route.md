# 四层组合板提前协商断线

[八份声明和程序摘要](../output/composition-modules/early-route/primary/freeze.json) 和 [交叉复验计划](../output/composition-modules/early-route/crossed/freeze.json) 都绑定实测程序和 354 份库文件。沿用 hardware_project、自动放置、扇出、协商、表面修复和独立制造回读。属于开发实验，保留公开分级和盲题状态。

## 搜索次序

四层板在进入原有候补集合时，若断开 1 至 6 个非平面网，且时钟与旁路检查通过，允许先尝试重连。对同一引脚分配，只有未连通网数和断开分支数组成的序对严格改善才触发。原协商总额为 96 次，提前路径至少留下 48 次供后续路径使用。提前重连只在连通、表面无待处理项且外层铜覆盖率差异的四种度量均通过 15 的阈值检查时返回。完整候选和独立 CAM 判据仍保留。

[独立重放](../experiments/module_reconnect.py) 从记录回算每次选择的来源、断口、每网展开数、续搜关系和剩余额度，检查平面未参与拆线。每次协商最多 32 步，展开上限 350,000，每网上限 32,000。8 份设计共 48 项复核全部通过，56 处故意改动全部被拒。[重新分组](../output/composition-modules/early-route/primary/move/package/source.json) 和[六路叠加电阻网络](../output/composition-modules/early-route/primary/triple/package/source.json) 各有一次连通后未选用的提前结果，重新分组还需第二套引脚分配。

## 同输入交替测量

固定逻辑 CPU 0 至 7。每个输入按 ABBA 顺序从新进程交付，A 为 f1ce2dc1 的开发构建，B 只改上述通用搜索，均以 0.72.0 构建。各自两次交付逐文件相同共 212 个文件含回执。B 与首次八份实验的对应四份也一致。对照中的六路组合两次 M09 均为 UNKNOWN，有同网封闭空腔。其余独立项通过。本组不包含后续的焊盘入口算法，铜图改变也能绕开缺陷，不等同于修好旧路由的入口。

|声明|全部展开 A → B|完整布线轮数|过孔数|中心线 mm|最高温升 K|两次实测秒 A / B|
|---|---:|---:|---:|---:|---:|---|
|[四路](../output/composition-modules/early-route/primary/four/input.json)|7,953,200 → 4,503,865|19 → 15|112 → 116|1230.69 → 1212.74|5.64 → 5.68|36.51、73.49 / 96.46、95.49|
|[四路加 CAN 与电阻网络](../output/composition-modules/early-route/primary/can/input.json)|4,758,289 → 3,495,663|20 → 13|115 → 125|1248.95 → 1276.31|14.23 → 14.29|52.20、89.21 / 90.42、50.51|
|[六路加电阻网络](../output/composition-modules/early-route/primary/triple/input.json)|43,805,055 → 6,217,190|132 → 17|166 → 151|1589.35 → 1649.26|6.71 → 7.43|241.60、147.69 / 143.89、69.34|
|[八路重新分组](../output/composition-modules/early-route/primary/move/input.json)|42,522,720 → 24,926,337|132 → 74|171 → 167|1776.94 → 1722.90|5.97 → 6.98|151.82、142.46 / 108.70、132.25|

每种输入计一次，所有引脚分配的 route.expanded 加独立 reconnect 记录合计 99,039,264 → 39,143,055，减少 60.48%。过孔、总长度和模型温升均有变差的样本。热结果不含实测或合格结论。阶段内工艺筛选不能替代最终回读。

|CLI 简报|次数|合计字节|o200k_base Token|耗时秒|采样 CPU 秒|峰值 RSS 字节|独立复核另计秒|
|---|---:|---:|---:|---:|---:|---:|---:|
|B 首轮八份|8|27,484|9,606|522.560|1,458.48|366,170,112|39.076|
|交替 A|8|27,052|9,448|934.979|2,235.16|362,143,744|45.719|
|交替 B|8|26,845|9,406|787.062|2,278.88|345,903,104|40.062|

计入输入及输出。并发系统负载逐轮变化，耗时合计下降 15.82%，采样 CPU 反升 1.96%，四路有明确退步。不要据此承诺端到端加速。通用搜索 Rust +119/−10，单元测试 +56，特定板型分支增量 0。Python 复验 +255。调试测试 913 项通过，1 项默认忽略，格式、Clippy 通过。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/early-route
python -B -c "from pathlib import Path as P; import composition as api, module_reconnect as r; print(r.measure(P('build/new-early'),api,P('build/prior/aieda.exe'),P('target/release/aieda.exe')))"
```

第二行需要旧、新两个可执行程序和新建目录，读取归档的声明重建，不读取任何坐标或走线作为设计输入。
