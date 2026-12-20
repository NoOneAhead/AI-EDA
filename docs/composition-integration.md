# 同一程序交叉组合验收

[冻结摘要、输入及编辑](../output/composition-modules/crossover/freeze.json) 使用 `hardware_project` 和现有 MCP 审查分支接口。Windows 程序 SHA-256 `f5dfd09c99126b1f61942ab9c2ad792e1d3646413b3ee79ff7d3657c7fe40d25`，354 份库数据摘要 `4ccd025daf0c39c1d1aab3e594abb3b863a51fe13a464c966e5c2faecb6e72ef`。输入在运行前确定，期间程序和库不变。复用双 SPI、端口激励、电阻网络和供电实验的声明，部分基准为已有设计。本组检验它们在集成后能否一起使用，不增加公开或盲验题数。

## [实际交付](../output/composition-modules/crossover/summary.json)

| 设计 | 层 | 器件 | 网络 | 过孔 | 直接交付秒 |
|---|---:|---:|---:|---:|---:|
| 双 SPI 四通道与电阻网络 dual | 4 | 65 | 41 | 128 | 28.156 |
| 增至六通道 triple | 4 | 79 | 49 | 151 | 49.099 |
| 四通道增加 CAN | 4 | 68 | 43 | 125 | 30.596 |
| 四通道、CAN、RS485 和终端 full | 4 | 73 | 48 | 147 | 47.093 |
| 两个电阻阻值互换 reverse | 4 | 73 | 48 | 147 | 54.770 |
| 两输入 mix | 2 | 4 | 4 | 4 | 0.042 |
| 三输入 analog | 2 | 6 | 5 | 6 | 0.081 |
| 共享输入 shared_bank | 4 | 13 | 5 | 16 | 12.036 |
| 独立输入 independent | 4 | 14 | 6 | 14 | 12.342 |
| 两个回流导热孔的供电试验 cooled | 4 | 15 | 5 | 18 | 16.127 |

- 四通道到六通道的编辑改动 14 个 BOM 位号、12 条网络，增加 CAN 的编辑改动 5 个位号、14 条网络。交付件分别含 6 个 ADS7866 与 TCAN332，完整组合另含 THVD1410。
- [互换 1 kΩ 和 4.7 kΩ](../output/composition-modules/crossover/reverse/edit/session.json) 只改变两个 BOM 位号，网表拓扑、走线、钻孔文件、Gerber 与贴装坐标一致。CAM 的差异为 BOM、工艺文件的修订键、清单。当前打开分支、预览、确认分别用时 44.544、45.879、0.234 秒。前两项仍有较大复算开销。
- 增加第三路反相激励，输出偏置从 0.25 变为 0.60 V，800 Hz 增益从 −6.021 变为 −10.752 dB。共享和分离两路稳压器输入得到 21.004 K 和 23.877 K 的模型峰值温升。cooled 为 29.195 K，保留[铜面离散敏感性](feed-paths.md)和实际温度未知。
- [5 个反例](../output/composition-modules/crossover/refused) 包括跨总线误接、奈奎斯特频率低于阻带、增益超限、私有电源节点外接和从另一输出倒供。直调、分支预览均拒绝，核对原修订不变。

每份交付与每次修改都按本修订分别复核 L2、几何、CAM、M09、M10、M11，共 90 项通过。5 次修改单独核对 119 个交付条目与回滚原修订。[10 次冷算](../output/composition-modules/crossover/cold.json) 含收据共 244 份文件相同。混合采集仍待驱动边沿、参考、ADC 噪声与时序验证，全部为软件开发试验，未量产放行。保留冻结十题和历史结果。

## 成本

| 工作 | 调用 | 双向字节 | o200k_base Token | 秒 |
|---|---:|---:|---:|---:|
| 日常直调 | 10 | 38453 | 13420 | 250.341 |
| 详细冷算 | 10 | 410247 | 156860 | 251.724 |
| MCP 修改、确认、回读及回滚 | 30 | 98154 | 33247 | 275.609 |
| 修改独立重建 | 5 | 19046 | 7078 | 274.805 |
| 拒绝直调 | 5 | 9683 | 3330 | 0.103 |
| 拒绝 MCP | 20 | 43415 | 15246 | 104.488 |

直调和修改独立复验另用 21.794 和 12.497 秒。日常直调累计采样 CPU 669.59 秒，最大采样 RSS 582246400 字节。当前组只增加 Python 组合编排与复验 139 行，通用 Rust 与板型分支增量均为 0。集成后 fmt、Clippy 通过，调试测试 919 项通过、1 项默认忽略。另复核 dual-spi、early-route、pad-entries、multi-input、series-values、branched-rails、feed-paths、acquisition、stacked-thermal 的历史记录。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/crossover
```

重新生成通过 [module_combinations.crossover_study](../experiments/module_combinations.py) 传入新目录、composition 模块和同一程序路径。
