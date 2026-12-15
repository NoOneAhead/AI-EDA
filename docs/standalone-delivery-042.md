# HDI 独立交付复核增量

本工具补查多轮未导出或单独求解的电路。沿用 delivery_042 的逐件台账、原厂记录、完整性检查与制造回读。支持 analog_capture、precision_adc、can485_design。原生 brief 的精密 ADC 与双通道 ADC 同属 analog_capture，按所用模型字段选择复核器。一次输入一份 JSON。完整 brief 有 request 记录时绑定原始输入与编译摘要，其他单独解只按显式选择的公开工艺和尺寸复核，不声称已证实自然语言的全部语义。

```powershell
python experiments/standalone_delivery_042.py --engine analog_capture --project 3 --design build/s42/results/briefs/3/review.json --cam build/s42/results/briefs/3/review --out build/precision-recheck
python experiments/test_standalone_042.py --dual build/s42/results/sar/selected.json --dual-cam build/s42/results/sar/selected-cam --ldo build/s42/results/briefs/6/review.json --buck build/s42/results/conversion/90-star-500/result.json --precision build/s42/results/precision/result.json --precision-cam build/s42/results/precision/cam --out build/solution-mutations
```

运行于仓库根目录，依赖同目录 delivery_042、copper_graph_042、cam_022、历史各专项电路复核器和 Shapely。新器件册默认 library/thermal_parts/parts.json，可用 --thermal 指定带同名校验文件的实验副本。测试可另传 --precision-cam，但须与该版输入完全配套。--project 指定已公开的工艺合同。单独结果若未给 --cam，CAM 保持 UNKNOWN，磁盘没有制造文件时不合成替代品。输出 audit.json 和逐件 ledger.json。0 表示绑定、工艺声明、几何及回读步骤均完成，1 表示明确失败，2 表示有缺项或适配限制。0 仍可对应工程 UNKNOWN。

## 检查范围

* 审查输入 PCB 和最终 PCB 的器件、额定记录、引脚、原理网表、显式 NC、布局冻结字段及夹具。独立可拆短接件单列，不作为贴装件。主卡、依赖册和附加热优化器件按来源合并，记录冲突拒绝。
* 二维铜接触图不调用布线器。根据名义矩形盘、圆截面线、内层平面、通孔环及平面避空分别重建各层多边形。钻除芯孔，采用孔环中径见证圆跨层合并，逐端子检测开路、短路、孤铜和异网间距。圆弧每象限 96 段，切除圆外扩至外接多边形，本批 900 µm 避空径的径向扩大量约 0.0151 µm。几何 PASS 仅限此离散名义模型，不含公差、残铜工艺、壳体、阻焊桥、信号和电热资格。暂不接收复杂铜盘、非均匀间距、NPTH、盲孔或外层平面。位于离散误差范围内的间隙应通过独立高精度复核。
* 条件列从结果重算各工况余量，不重新求场。未知输入不改成实测，已阻塞的上游结论原样保留。独立判断封装冲突及额定条件。TCAN332DR、TLV9002IDR 的 HDI 高度 1750 µm 比器件证据上限低 10 µm，机械包络未闭合。TLV75533PDBVR 的阻焊和钢网差异仍在记录中。

## 已复核的公开数据

| 输入 | 器件 / 端子 / NC | 网络 / 孔 | CAM | 已知缺口与条件 |
|---|---|---|---|---|
|.40 双路原板|19 / 64 / 4|13 / 28|未导出|温升超限 8.152 K，保留 FAIL|
|.42 双路 ADS7866|19 / 60 / 0|13 / 32|通过|四工况最高温升 12.083 K，含回路的条件误差 11.307 mV，3.3 V 实际偏差和主机负载待证|
|.40 精密 ADC|33 / 109 / 11|22 / 53|通过|剩余条件余量 25.883 µV，参考纹波和偏置未确定|
|.42 双总线 LDO|20 / 60 / 3|14 / 29|未导出|最高温升 61.028 K，保留 FAIL|
|.42 双总线降压|21 / 66 / 3|15 / 31|未提供|90% 效率假设下最小温升余量 0.466 K，满载调整率未知|

本批只在指定历史输入上复现。测试另用 .37 直接的精密 ADC 解，无 CAM，单独检查其余量和未知纹波。在四个输入中注入 11、12、12、13 项故障共 48 项，含移除导体、异网叠铜、悬浮段、孔径篡改、冒报测量、减少终端短接件、漏算回路、未证纹波和温升余量矛盾。既有热失败的反例须命中特定注入原因，不因原设计已失败就视为检出。
