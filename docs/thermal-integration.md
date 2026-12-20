# 同一铜图的温升采样敏感性

在原 `hardware_project` 的 `brief.electrical.rail_screen` 中增加 `slice_counts` 即可。示例见[四层供电](../output/composition-modules/thermal-integration/pair/input.json)和[二层双路负载](../output/composition-modules/thermal-integration/two/small/input.json)。默认保留每个热网格单元每轴 8 个采样点。可从 8 开始依次加入 16、32、64 中的若干档。单次 `rail_audit` 可在 `heat_model="slices"` 下指定 `conditions.slice_samples` 复验一个工况。

- 复用原有电流和热传导求解。横向扫描用整数区间和位掩码计算单元铜覆盖，保留图形极性、孔、边界判定、取整与求和顺序。热算子缓存区分积分密度。
- 先前试编的程序在制造复核中把 24 个内部工况当作外部 8 个工况上限，返回 `E_HDI power cases`。现只对由有效声明重新生成的工况按每档最多 8 个散热点、最多 4 档检查。保留原有外部输入上限、计算资源和时限。
- 简报中的 `integration` 包含全部完成组数、最大温差和跨越上限的组数。每一组固定网格间距和表面散热系数。每档都参与判定。已有超限保留 FAIL，无已知失败且未收敛则为 UNKNOWN。变化幅度只反映采样敏感性，没有提供网格误差界或实测证明。

## 结果

[冻结程序](../output/composition-modules/thermal-integration/freeze.json) `023a3b99bb8e38b69b3f8e27c0d002f74a4199a8e4bf908d71b363e6bd3852da`，同一 354 文件库。下表为四层 5.25 V、140 mA、两处热过孔的声明。网格间距 250 µm，表面换热系数假设为 5 W/(m²·K)，温升上限 30 K。每个板框内固定走线与负载。跨板框重新求解。

| 板框 mm | 每轴 8 点 K | 32 点 K | 64 点 K | 全部 24 个工况 |
|---|---:|---:|---:|---|
| 52 × 38 | 31.278 | 26.537 | 26.545 | FAIL，1 组跨限 |
| 54 × 40 | 30.164 | 25.422 | 25.430 | FAIL，1 组跨限 |
| 56 × 42 | 29.195 | 24.453 | 24.461 | screened，无跨限 |

二层双路负载在 500 µm 下依次得到 14.769、15.331、14.970、15.054 K，最热档为每轴 16 点。密度增加时结果可上可下。沿用独立 Gerber/钻孔回读和热矩阵重建，使用原程序导出的焦耳热分布。[四层](../output/composition-modules/thermal-integration/loss) 13 个点和[二层](../output/composition-modules/thermal-integration/two/loss) 4 个点的热点单元相同，同离散条件最大温差小于 3.60×10⁻⁷ K，最大热平衡残差小于 5.38×10⁻¹² W。此项未独立重算每个点的电损耗。

共 7 份设计、98 个工况和 2 次只改采样的操作。直调与编辑的 L2、几何、CAM、M09、M10、M11 共 54 项通过，2 份设计仅交付结构复核件并保留热超限。159 份冷算文件相同。修改不变更网表、BOM、布线和 CAM，原 8 点数值逐项相同，回滚恢复原修订。6 个非法声明在直调与会话中均拒绝，另有 7 种篡改被检出。历史二层样本继续保留原先的制造缺证。本次新算有成品孔径和开窗字段。开发实验不计入冻结十题。

## 成本

[对照](../output/composition-modules/thermal-integration/timing.json) 在两个未指定新选项的设计上按原、新、新、原重复。原程序 `f5dfd09c99126b1f61942ab9c2ad792e1d3646413b3ee79ff7d3657c7fe40d25`。收据相同，记录中略去本机临时路径，计费保留完整调用。原、新采样 CPU 合计 77.52、75.06 秒。机器有并发负载，不据此推算普遍加速比。

| 工作 | 调用 | 双向字节 | o200k_base Token | 秒 |
|---|---:|---:|---:|---:|
| 原程序默认采样 | 4 | 13866 | 4798 | 40.877 |
| 新程序默认采样 | 4 | 13866 | 4798 | 39.646 |
| 日常直调 | 7 | 27205 | 9244 | 167.724 |
| 详细冷算 | 7 | 265331 | 100624 | 171.383 |
| MCP 修改与回滚 | 12 | 42370 | 14249 | 72.724 |
| 修改独立重建 | 2 | 7802 | 2779 | 72.534 |
| 拒绝直调 | 6 | 8718 | 2692 | 0.096 |
| 拒绝 MCP | 24 | 46274 | 16030 | 2.498 |
| 详细焦耳热导出 | 17 | 18189195 | 10776025 | 35.834 |

独立热解另用 35.226 秒。直调与修改的制造和几何复验另用 3.346 和 0.733 秒。通用 Rust +247/−28，测试 +121，专用分支增量 0。Python 编排与复验 +261/−5。fmt、Clippy 通过，调试测试 922 项通过、1 项默认忽略。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/thermal-integration
```

重新生成使用 [module_integration.study](../experiments/module_integration.py)，传入新目录、composition 模块、新程序和对照程序。
