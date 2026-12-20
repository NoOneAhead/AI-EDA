# 混合采集电路的局部换料

[基板](../output/composition-modules/reuse-mix/full/input.json) 上有两个 SPI 总线、四路 ADC、CAN 和 RS485。用同一条 `review_move` 的两个 `set` 互换 1 kΩ 和 4.7 kΩ 两只电阻。原来只要首次摆放失败、切换搜索步长或提前重连过，程序就重新搜索全部铜图。现在从活跃修订复现原摆放和试探顺序，逐次核对几何、标识和重连所用的布线记录。跨摆放回退、身份不明、封装变化或重试记录不符均退出复用。外部输入不提供历史铜图。

## 冻结结果

[原程序](../output/composition-modules/crossover/freeze.json) `f5dfd09c99126b1f61942ab9c2ad792e1d3646413b3ee79ff7d3657c7fe40d25` 和[新程序](../output/composition-modules/reuse-mix/freeze.json) `2a803057e998c364ffe70d38817a0a77b9d446d35ef0281aaeeaa8e4c1c09378` 同用 354 个库文件。

- 两份直调交付的收据分别与原程序完全一致。[独立冷算](../output/composition-modules/reuse-mix/cold.json) 54 份文件相同。两次直调和一次修改的 L2、几何、CAM、M09、M10、M11 共 18 项通过。四次会话另逐份验证修改后的交付与回滚，包括修订绑定。
- 73 个器件、48 个网络、147 个过孔。原理图上的两个料号改变，网络、布线、钻孔和铜箔图形相同。CAM 变化仅限 BOM、板标识和清单。8 个工况重新计算，最大温升由 21.711867 K 变为 21.714244 K。
- 仍须核对驱动电平、参考、噪声、时序和装配。只验证当前受支持的同封装替换，保留已有工程风险。开发实验不计冻结十题，无实测与量产结论。

## 成本

沿用上一组的[第一次](../output/composition-modules/crossover/reverse/edit/session.json)原程序会话，接着跑[新](../output/composition-modules/reuse-mix/reverse/edit/session.json)、[新](../output/composition-modules/reuse-mix/reverse/third/session.json)、[原](../output/composition-modules/reuse-mix/reverse/fourth/session.json)。主机负载有波动。预览依次 45.879、27.241、33.921、65.743 秒，均值由 55.811 降到 30.581 秒。每次预览多 23 字节和 6 Token。包含打开工程的全会话和独立重建分列。

| 项目 | 调用 | 双向字节 | o200k_base Token | 秒 |
|---|---:|---:|---:|---:|
| 原程序直调 | 2 | 8931 | 3086 | 101.863 |
| 新程序直调 | 2 | 8931 | 3088 | 98.600 |
| 新程序详细冷算 | 2 | 101507 | 39160 | 97.578 |
| 原程序 MCP 两轮 | 12 | 33154 | 10976 | 232.639 |
| 新程序 MCP 两轮 | 12 | 33246 | 11000 | 163.342 |
| 原程序修改独立重建 | 2 | 8078 | 2998 | 224.876 |
| 新程序修改独立重建 | 2 | 8078 | 2998 | 253.413 |

独立重建采样 CPU 由 604.11 增至 700.38 秒，本组未显示重建提速。新程序初次打开为 48.101 和 53.562 秒。直调和首次修改独立复核另耗 8.030 和 4.092 秒。通用 Rust +101/−32，测试 +20，Python 编排及复验 +112/−16，专用分支增量 0。fmt、Clippy 通过，调试测试 920 通过，1 项默认忽略。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/reuse-mix
```

[重新生成](../experiments/module_combinations.py) 使用 `reuse_study`，新目录与基准 `crossover` 同级，依次传入新目录、composition 模块、新程序和生成基准的原程序。重编程序需用该程序先重建对应基准。
