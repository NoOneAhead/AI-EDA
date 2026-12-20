# 把本地子模块组合成两层 PCB

公开组按 [v0.71 原成绩](validation-071.md)保留正式 L3 6/10，本次没有新增公开题通过。这里的 11 份声明是开发实验。复用 `hardware_project`、模块库、现有层级编译器、原理图、BOM、布局布线、CAM 和 MCP 分支。板型和新模块没有新增 Rust 分支。器件型号、走线和坐标都不由验收脚本注入求解器。

## 断点和冻结条件

把 `divider`、`passive` 的接插件由 `header` 换成已有的 `edge`。这个模块内含一层 `header`。两个请求均已交付，旧复核脚本要求每个模块都是叶子，在同一条断言处停止。[旧检查器和失败修订](../output/composition-modules/nested/prior.json)记录了此次断点。原始两包与新增库数据后的两包逐文件相同。独立解析器现在从声明和库文件递归重建版本、路径、前缀、选项、局部网、所有者和焊盘，核对层级锁与真实板图。复查既有 547 份组装工程的声明和焊盘关系均通过。

[程序及输入摘要](../output/composition-modules/nested/freeze.json)使用 Windows x64 候选程序 `b32e77d735e451d96a656f38bd290f174d97a138fa1173d1776dab2098c9c491`。原 350 份库 JSON 只增加 [RC 级联](../library/modules/rc_series/1.0.0.json)、[滤波跟随器](../library/modules/filtered_buffer/1.0.0.json)和 [RS-485 端口](../library/modules/rs485_port/1.0.0.json)。353 份的联合摘要为 `32b4ece9ab72691df8d62e6b7f7b3603ea881afa9f94c8af45385aabcec31555`。模块复用既有额定记录和封装。独立回读在 23 个旧示例的原包上复现 138 项结论。原题、预算和盲题均未修改。

## 可复验的设计变化

|设计及证据|器件 / 网|结果|
|---|---|---|
|[分压](../output/composition-modules/nested/divider/input.json)、[双 RC](../output/composition-modules/nested/passive/input.json)|4 / 3、6 / 5|嵌套接插件通过回读。|
|[两路一级](../output/composition-modules/nested/pair/input.json) → [一路二级](../output/composition-modules/nested/asymmetric/edit/session.json) → [两路二级](../output/composition-modules/nested/both/edit/session.json)|6 / 5 → 8 / 6 → 10 / 7|每次只改一个实例的 `stages`。新增 1 阻 1 容。两个私有中间节点互不相连，未改通道保持连接。|
|[替换一路电阻](../output/composition-modules/nested/fast/edit/session.json)|10 / 7|一个参数改两只电阻，BOM 变化，网表连接不变。|
|[稳压供电的一级](../output/composition-modules/nested/active/input.json) → [二级跟随器](../output/composition-modules/nested/cascade/input.json)|9 / 7 → 11 / 8|滤波器中再嵌入 RC 子模块。编辑同时声明新的频响目标。见[同修订回读](../output/composition-modules/nested/cascade/independent.json)。|
|[总线节点](../output/composition-modules/nested/segment/input.json) → [末端](../output/composition-modules/nested/terminated/input.json) → [替换收发器](../output/composition-modules/nested/replaced/input.json)|7 / 7 → 8 / 7 → 8 / 7|加装 CRCW0805120RFKEA 跨接 A、B。再将 THVD1410DR 改为 THVD1450DR，保留接线。|

滤波器标称直流输出均约 0.99999 V。10 kHz 标称增益从 −16.115 dB 变为 −32.680 dB，区间为 [−16.283, −15.945] 和 [−33.000, −32.358] dB。分别核对 32、128 个元件误差顶点和区间。把一级目标直接施加给二级板，1 kHz 的 −5.956 dB 落在 [−3, −1] dB 外，[拒绝直接交付](../output/composition-modules/nested/refused/gain-direct.json)并[保留父修订](../output/composition-modules/nested/refused/gain.json)。其余 7 例覆盖级数、阻值、错误单位、端口别名、驱动和端接选项。旧程序的部分选项错误只提示未知选项。另有 13 个层级记录篡改被拒绝。

[交付和编辑](../output/composition-modules/nested/summary.json)共 17 组、102 个连通、几何和制造检查通过。[详细冷算](../output/composition-modules/nested/cold.json)逐字节复核 231 份文件，另有 6 次编辑经预览、确认、读取差异、回滚、关闭、冷重放，核对 126 份文件含分支收据。声明级编辑允许重编和重新布局，文件差异不等于只局部求解。没有推断总线时序、线缆、动态稳定性、温升或投产资格。

## 复现及开销

在带有这些模块的检出目录运行。新计算的输出目录必须可新建。原样回读只用第一条验收命令。下例假定已配置项目的 Python 验收依赖及本地分词数据。

```powershell
$env:PYTHONPATH = "build/gerberparser;build/em19/independent;experiments"
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/nested
./dist/aieda.exe hdi output/composition-modules/nested/cascade/input.json --out build/demo-buffer
python -B experiments/composition.py --audit build/demo-buffer
python -B -c "from pathlib import Path; import composition as api, module_nested as test; print(test.study(Path('build/test-nested'), api, Path('dist/aieda.exe')))"
```

|用途|调用|收发字节|o200k_base Token|耗时 s|
|---|---:|---:|---:|---:|
|直接简报|11|25,577|8,759|2.638|
|[默认 MCP 编辑](../output/composition-modules/nested/daily.json)|30|40,936|14,289|2.955|
|详细冷算|11|300,238|110,107|2.519|
|详细编辑含完整差异|36|75,107|27,142|3.188|
|编辑冷重放|6|14,659|5,532|2.970|
|拒绝直接调用|8|10,617|3,511|0.209|
|拒绝编辑含父修订复核|32|50,968|18,956|1.944|

直接及编辑独立复核另计 7.288 s，直接调用采样峰值 RSS 为 16,846,848 字节。首轮无分词表，补测用同一程序和声明，交付、冷算及重放文件完全一致。不同用途的调用分开统计，不能据此推断提速。另从空目录重放整组实验，直接交付、冷算和编辑重放共 588 份文件逐字节一致。通用 Rust 和板型专用 Rust 增量均为 0。模块数据新增 250 行，Python 层级复核与实验编排合计 +606/−143 行，复用现有编辑、冷算、负例和计费脚本。
