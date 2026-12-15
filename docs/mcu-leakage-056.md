# 公开四层 MCU 的 MLCC 漏电与负载边界

从 [板源](../output/v0.56.0/project56/cold/initial/package/source.json) 重建正电源支路，逐一核对网表、引脚、物料及旁路归属。程序核对 mcu_supply 与 STM32F072C8T6 时序卡的摘要，资料变更后需要重新审核。

## 复验

在仓库根目录执行。

```powershell
$Package = "output/v0.56.0/project56/cold/initial/package"
python -B experiments/mcu_leakage_056.py $Package --out build/leakage-056.json
python -B experiments/test_mcu_leakage_056.py $Package -v
```

代码入口为 mcu_leakage_056.assess(src)，输入解析后的源对象。它检查实际网表、物料、焊盘绑定、每只旁路归属及独立供电账本，逐只复算并与 mcu_load_053.passive 的旧灵敏度对照。命令行另记源摘要。15 项回归覆盖物料与电气条件变异。

## 逐只规格

|已装料号|标称值|最高直流额定|绝缘电阻最小值|额定试验点换算上限 µA|
|---|---:|---:|---:|---:|
|[C2012X7R1E475K125AB](https://product.tdk.com/system/files/dam/doc/product/capacitor/ceramic/mlcc/charasheet/c2012x7r1e475k125ab.pdf)|4.7 µF|25 V|106 MΩ|0.2358491|
|[C2012X7R2A104K125AA](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R2A104K125AA)|100 nF|100 V|5000 MΩ|0.0200000|
|[C2012X7R1E105K125AB](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R1E105K125AB)|1 µF|25 V|500 MΩ|0.0500000|
|[C1005X7R1H103K050BB](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C1005X7R1H103K050BB)|10 nF|50 V|10000 MΩ|0.0050000|

各项按 V额定 / R最小 换算，表中上限向上取整。四种已装 X7R 的标称温区均为 −55 至 125 ℃。器件库混合 X5R 与 X7R 时采用的 −55 至 85 ℃ 是保守公共窗口。环境温度 0–45 ℃ 加允许温升 30 K 后，若热设计满足要求，可将额定检查扩至 75 ℃。这只能检查温度等级与电压额定。热求解、温度作用下的漏电、有效容量及 ESR 仍需各自适用的证据。

[TDK GC11010030 表 1 第 2 项](https://product.tdk.com/en/system/files/dam/doc/product/capacitor/ceramic/mlcc/specification/mlccspec_commercial_general_midvoltage_en.pdf#page=7) 指定额定电压、60 s 的绝缘电阻测量。[同规范第 16 项和表下注](https://product.tdk.com/en/system/files/dam/doc/product/capacitor/ceramic/mlcc/specification/mlccspec_commercial_general_midvoltage_en.pdf#page=13) 的 Class 2 去老化条件只涉及第 7、11、12、13、14 项初始测量，为 140–150 ℃、1 h 后在环境中恢复 24±2 h。第 15、16 项另有电压预处理。最高工作温度寿命试验为 1000 至 1048 h，Class 2 试后也须在环境条件恢复 24±2 h，寿命试验电压及其 IR 判据需要向原厂另行取得。以上均不支持把第 2 项的初始 IR 数字解释为在板 0–75 ℃、连续偏置下的线性最小电阻。

## 网表复算

|网络或用途|接点|数量|额定试点电流上限之和 µA|若 IR 保持不变的在板灵敏度 µA|
|---|---|---:|---:|---:|
|VCC|C2–C10|9|0.842548|0.106055|
|VEXT|C15|1|0.235850|0.032066|
|VIN|C1、C14|2|0.471699|0.099057|
|NRST|C11|1|0.020000|0.000690|

试点上限之和按元件各自的额定电压计算，向上取整。它们的测试电压可能互不相同。右栏用 VCC/VEXT 3.399 V、VIN 5.25 V、NRST 3.449 V 进行灵敏度计算，未计入实际工作上限。10 只直连输出电容加 1 只复位电容与两只输入电容已分开。C12/C13 在晶体端，仅属于振荡器网络。即使各额定试验点都满足 IR，一条电导曲线仍可在实际电压处高于另一条曲线。测试通过构造两条在额定点取值相同的正电导曲线及相同温度端点的两条漏电曲线证明此处无法由有限点推出全区间。

C11 的外部供电已由 R2.1 正电源支路限制为 1.569237 mA，不能作为第十一只 VCC 直连电容再计一次。来自 MCU 内部上拉的供电属于主控，来自探针的电流须满足接口无反灌条件。按 [ST DS9826 复位输入门限](https://www.st.com/resource/en/datasheet/stm32f072c8.pdf#page=84)，取 0.445 × 3.399 + 0.398 V 的高门限、低端供电 3.201 V、50 mV 参考预算和 2234.221 Ω 上拉最大值另加 1 Ω，忽略内部上拉帮助。静态高电平最多允许合计吸收约 554.954 µA，须由 MCU、开关、外接调试与电容共同分配。该数值是条件上限，未证明某一支路实际满足。

VCC 名义 15.51 µF 由 0 V 升至 3.399 V，若容量不变，则电荷量 52.71849 µC、储能 89.595074 µJ。VEXT 名义 4.7 µF 对应 15.9753 µC、27.150022 µJ。启动峰值还依赖上电斜率、实际 C(V,T)、ESR/ESL 和回路，禁止由静态 IR 或总电荷直接得出。

## 替代筛查

- [TDK C2012X7R1A475K125AC](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R1A475K125AC) 为原厂标注 Production 的 0805 4.7 µF、10 V X7R，额定试验最小 IR 只有 21 MΩ。若按不变 IR 模型，3.399 V 条件电流约 0.161857 µA，是当前 4.7 µF 外推值的 5.05 倍。没有找到实际热态漏电保证，拒绝以此换型消除缺口。
- [KYOCERA AVX TPS 第 5、10、11 页](https://datasheets.kyocera-avx.com/TPS.pdf#page=5) 的 TPSA475*010#1400 行，按 10% 与卷带编码对应 TPSA475K010R1400，具体供货状态须另核。额定电压 5 分钟 DCL 初始限 0.5 µA。85 ℃ 和 125 ℃ 各 15 分钟试验步的允许上限为 5 和 6.25 µA。对额定电压及温度区间不能直接内插。其 100 kHz ESR 允许上限 1400 mΩ，达到当前 [TPS7A20 数据表要求上限](https://www.ti.com/lit/ds/symlink/tps7a20.pdf#page=5) 的 14 倍，不能凭此证明合格。另有 3216 有极性封装、浪涌和反向应力问题，拒绝直接替代。

## 剩余边界

目前 M03 的 12 项未知全部保留。10 只正电源直连电容缺连续温度、偏压以及服役条件下的适用漏电上限。J2.1 仍直接连接 VCC，现板没有绑定具体探针和线束的参考电流上界。[三线 SWD 规范](https://pip-assets.raspberrypi.com/categories/885-raspberry-pi-debug-probe/documents/RP-008189-DS-1-debug-connector-specification.pdf) 仅能在确证无参考导线时将外部导电项计零，目标掉电耐受、信号电流和连接器绝缘不能由此免查。[ST DS9826 表 22、29、30、33、39](https://www.st.com/resource/en/datasheet/stm32f072c8.pdf#page=56) 中 120 mA 属绝对压力，18.6 mA 和 136 µA 对应 HSE 旁路测试，16.5 mA 和 111.9 µA 是外置晶体典型值，8.5 mA 仅属起振前段。没有五个供电脚同时覆盖晶体、I/O、外部负载、内部上拉及 VBAT 的工作上限。软件复核与上述边界均不作为实物或认证证据。
