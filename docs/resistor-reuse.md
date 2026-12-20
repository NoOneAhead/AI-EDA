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

## 串联支路改值能否复用布局

[六份设计](../output/composition-modules/series-values)沿用[串联支路](series-networks.md)和上文的布局复用规则。三次修改只改变指定电阻的型号。电源工况、热源、原理图和 BOM 重新计算，端点分区及走线未变。下表的电流是最高 VCC 和初始容差下的全部附加支路电流，功率为支路合计。每只电阻的独立发热上界另算，膜温仍为 UNKNOWN。

|四层采集板|修改|电流 mA|功率 mW|文件数|
|---|---|---:|---:|---:|
|[两条含 boot 电阻的支路](../output/composition-modules/series-values/revalue/edit/session.json)|上臂 4.7 kΩ 改 330 Ω|0.545681 → 0.644486|1.854771 → 2.190610|24|
|[三段串联](../output/composition-modules/series-values/change_two/edit/session.json)|前两段 1、4.7 kΩ 改 2.2、1.8 kΩ|0.512438 → 0.686667|1.741776 → 2.333980|24|
|[CAN、RS-485 与两条独立支路](../output/composition-modules/series-values/change_both/edit/session.json)|各改一只，1、4.7 kΩ 改 3.3、2.2 kΩ|2.319006 → 1.871366|7.882301 → 6.360774|25|

[对照程序](../output/composition-modules/series-values/before/freeze.json) `042c48b00729f7d16541c183b79179c8de7ef483927887c072056bd225784ad5` 与[合并程序](../output/composition-modules/series-values/freeze.json) `912040614f2bbdfc506b6925e43960c960fc6df7c0f59d9f5cc5cdc1fb47bd08` 共用 353 份 JSON。每个程序的六次直接交付和三次会话修改均通过六项独立复核。三次修改都复验了冷算和回滚。每个程序六次直接交付的 152 个文件与各自冷算完全一致。两程序对同一声明生成的全部包文件也一致。24 个工况中，SciPy 对支路内部的 48 个网络单独复算，未覆盖供电平面。两种拒绝分别是缺少匹配的额定证据和超过单件功率上限，直接调用和会话预览均拒绝。未验证整机运行。开发实验不进入公开题分母。

[交错对照](../output/composition-modules/series-values/pairs)每项在已打开的 MCP 会话里按旧、新、新、旧各做一次同输入预览。下表为各自两次均值。机器同时在运行发布回归，单次耗时波动较大。三段串联的第二次旧版 CPU 时间为 56.88 秒，低于两次新版，仍计入均值。

|预览|请求与应答字节|o200k_base Token|CPU 秒|墙钟秒|
|---|---:|---:|---:|---:|
|单件|3714 → 3737|1204 → 1210|121.63 → 104.81|54.704 → 34.878|
|同一支路两件|3882 → 3905|1243 → 1249|68.05 → 60.29|33.332 → 16.642|
|两条支路各一件|3985 → 4008|1258 → 1264|91.74 → 55.30|35.827 → 15.725|

完整实验按程序分时执行。日常 CLI 各 6 次，18586 → 18538 字节，6250 → 6238 Token，212.532 → 164.973 秒。三组 MCP 操作各 18 次，43463 → 43599 字节，14543 → 14579 Token，247.973 → 106.614 秒。详细冷算各 6 次，190383 → 190335 字节，73143 → 73131 Token，337.069 → 145.559 秒。修改重放各 3 次，均为 9199 字节、3361 Token，262.439 → 148.234 秒。交付与编辑独立复核另计 19.173 → 16.980、11.209 → 8.329 秒。分时数据只记录成本，不能单独归因于布局复用。

本次将已有电阻布局复用、串联支路和两层热求解合到同一程序。相对合并后的代码，通用与板型专用 Rust 均无新增，复用验证编排，Python +67/−10。调试测试 900 项通过，1 项忽略，格式与 Clippy 通过。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/series-values
python -B -c "import sys;sys.path.insert(0,'experiments');from pathlib import Path as P;import composition as api,module_values as v;print(v.study(P('build/test-series-values'), api, P('target/release/aieda.exe'), P('build/prior/aieda.exe'),series=True))"
```
