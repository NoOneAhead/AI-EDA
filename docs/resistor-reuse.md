# 让 AI 只改阻值，复核实际交付

[实验归档](../output/composition-modules/revalue)使用 353 份相同的库数据和两个冻结的 Windows 程序。旧程序 SHA-256 为 `76cee6165d836aa339b61ab85bfb8fe32809bd45a6f1782e7a2c949c47e49c32`，新程序为 `62a310b90c51f20639323639e22251189d9fd84b9661959b8901e58934ddc36d`。四层 MCU 与双通道 SAR 采集板用现有 `hardware_project` 声明。另两块增加带终端电阻的 RS-485，修改围绕供电支路进行。无新入口。

在 `review_move` 中提交的修改之一如下。[完整会话](../output/composition-modules/revalue/higher/edit/session.json)保留父修订、预览、提交和恢复。

```json
{"op":"set","id":"sense","param":"mpn","value":"CRCW08052K20FKEA"}
```

|改动|器件 / 网络|父设计布线尝试|新程序复用布线|预览 CPU 秒，旧 → 新|预览墙钟秒，旧 → 新|
|---|---:|---:|---|---:|---:|
|[4.7 kΩ 改 1 kΩ](../output/composition-modules/revalue/lower/input.json)|47 / 29|14|是|54.21 → 41.53|28.26 → 11.63|
|[1 kΩ 改 2.2 kΩ](../output/composition-modules/revalue/higher/input.json)|51 / 32|15|是|46.55 → 42.48|21.22 → 12.08|
|[并联 1 和 4.7 kΩ 同改为 3.3 和 1.8 kΩ](../output/composition-modules/revalue/both/input.json)|52 / 32|15|是|43.58 → 33.93|16.83 → 9.82|
|[对调电阻两端网络](../output/composition-modules/revalue/reversed/input.json)|51 / 32|15|否|47.41 → 44.16|21.52 → 20.50|

[交替测量](../output/composition-modules/revalue/pairs)每行开两个独立进程，按旧、新、新、旧各预览同一修改两次，表中取算术平均。三项换值的请求各自相同，每次响应多 22 至 23 字节和 6 个 o200k_base Token。反接的响应大小不变。同机还有其他负载，完整会话单测中双换值预览曾从 21.09 增至 37.31 秒，不能承诺固定加速。

内核先重编电路，比较整个布局布线请求。仅允许有库数据的双无源焊盘同封装电阻替换，比较时只归一料号、同封装名称和封装来源引用。仍重跑布局和反馈，以旧标识重新编译后，逐次核对历史中的板摘要、尝试顺序与对齐。仅四层、常规两轮布局内有资格复用。遇到不同绑定、工艺、焊盘、未覆盖的修复历史或位置变化，退回完整搜索。命中时保留探针处理前的布线，更新板摘要与修复记录，仍重新做接入、负载、热和制造检查。

每份程序各生成 7 份交付、4 次修改和 4 次回滚，独立重读 L2、几何、CAM、M09、M10、M11 共 66 项通过。7 份冷算共 180 个文件逐字节一致。编辑后再冷算的 99 个交付条目及 4 份回执也在两版间逐字节一致。三次换值后制造目录仅 BOM、清单和工艺记录变化，所有铜层、钻孔、阻焊与贴装坐标保持。反接保留料号但改变两个网络和布线。33 Ω 超功率及缺少匹配功率模型的 120 Ω 在 CLI 和 MCP 均拒绝，父修订保持可用。

|流程|每程序调用数|往返字节，旧 → 新|Token，旧 → 新|墙钟秒，旧 → 新|
|---|---:|---:|---:|---:|
|简报交付|7|21631 → 21624|7502 → 7502|265.340 → 244.028|
|详细冷算|7|184244 → 184237|71055 → 71055|243.280 → 162.030|
|完整编辑会话|24|54598 → 54732|18930 → 18966|307.740 → 257.235|
|编辑冷算|4|12104 → 12104|4564 → 4564|344.460 → 339.984|

交付路径长度每次相差一个字节。独立交付复核另耗 27.251 → 29.646 秒，编辑复核 18.507 → 16.787 秒。冷算路径未做复用，耗时差也受负载影响。通用 Rust +170/−9，测试 +57，板型专用增量 0，Python 复验 +265。调试测试通过 891 项，默认忽略 1 项。结果限开发样本，不计入冻结验收，也未做实物测量。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/revalue
python -B -c "import sys;sys.path.insert(0,'experiments');from pathlib import Path as P;import composition as api,module_values as v;print(v.study(P('build/test-revalue'), api, P('target/release/aieda.exe'), P('build/prior/aieda.exe')))"
```

首条沿用模块实验统一复核入口，板层数取各声明。第二条需要分别用本次和前一提交编译的程序及对应数据，目标目录应为新目录。
