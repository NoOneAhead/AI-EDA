# 组合设计的铜面复核和焊盘入口

开发实验，四层独立 SPI 组和电阻网络同时展开。模块、供电、器件和约束来自结构化声明，复用 `hardware_project` 和六项独立复核。布局、入口、走线和修复点均由内核选择。本组不改公开题成绩，无实物证据。

## 两个断点

[初始程序](../output/composition-modules/pad-entries/initial/freeze.json) 在 5 份设计的 30 项复核中通过 28 项。保留两处 M09 UNKNOWN。旧搜索在四路板检测到了 IN2 开缝，短距离移动和加宽都无效。六路板的 SDATA 切向封闭空腔漏检，导出铜图的独立回读才发现。额外三份为附加 CAN、同时附加两种接口和三输入模拟网络。

* 表面普通信号靠近焊盘时，现有短移和加宽优先。余下次数可尝试 8 倍间距内滑移或交换两段的接近方向。保持两端、线宽和八方向总长，限制同层拓扑和中间端点，继续检查冲突、工艺和铜平衡。
* 相切边缘被斜线封口时，在原探测点无效处补 1 µm 偏移的种子。仍需原有有界连通搜索确认封闭。合成测试覆盖旋转和镜像八种方向，移除封口后不能报空腔。有限采样仍可能漏掉其他几何，保留独立回读。

[改进程序](../output/composition-modules/pad-entries/entry/freeze.json) 固定同一 354 份库数据。8 份设计共 48 项通过，包括四、六、八路和重新编组，以及下列四份交叉组合。复验逐项核对新旧的原理图、端口、布局、路由候选历史、节点展开和每网过孔。各项均一致，最终铜图变化如下。

|输入|变化|结果|
|---|---|---|
|[四路加电阻网络](../output/composition-modules/pad-entries/entry/dual/input.json)，65 件 41 网|IN2 改入口，GND 重平衡|工艺尝试 40 → 41，开缝清除|
|[六路加电阻网络](../output/composition-modules/pad-entries/entry/triple/input.json)，79 件 49 网|SDATA 改入口，VREF 既有修复保留|工艺尝试 283 → 284，空腔清除|
|[叠加 CAN](../output/composition-modules/pad-entries/entry/can/input.json) 及[双接口](../output/composition-modules/pad-entries/entry/full/input.json)|无|两份 source.json 解析内容各自一致|

[变化两板冷算](../output/composition-modules/pad-entries/entry/cold.json) 共 53 个交付文件含回执一致。六项为 L2、几何、M09、M10、M11 和 CAM。仍需另审电气边界、热模型与动态总线性能。双接口工程不能据此推定可投产。

## 成本与复验

输入输出合计，Token 用 o200k_base。Windows 并发负载不同，记录实测值，不能据此隔离几何算法耗时。

|模式|调用|字节|Token|秒|采样 CPU 秒|独立复核另计秒|
|---|---:|---:|---:|---:|---:|---:|
|同四份旧简报|4|15,704|5,446|410.600|874.12|19.421|
|同四份新简报|4|15,709|5,466|459.553|1,092.59|21.826|
|五份旧简报全量|5|19,141|6,680|410.681|874.20|19.732|
|八份新简报全量|8|27,678|9,685|1,079.533|2,804.45|47.564|
|两次详细冷算|2|508,905|198,499|419.160|827.67||

通用 Rust +69/−17，测试 +29/−1，特定板型增量 0。Python 独立复验 +119。调试测试 914 项通过，1 项默认忽略。格式及 Clippy 检查通过。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/pad-entries
python -B -c "from pathlib import Path as P; import composition as api, module_combinations as m; print(m.entries(P('build/new-pad-study'),api,P('target/release/aieda.exe'),P('build/prior/aieda.exe')))"
```

第二行依次接收新程序、旧程序，要求目标目录全新、两者库相同。旧程序源码在 f1ce2dc1，两份开发构建的 Cargo 版本均为 0.72.0。可执行文件摘要以各自冻结记录为准。
