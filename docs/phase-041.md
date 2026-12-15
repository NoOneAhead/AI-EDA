# 三相功率桥的离线综合与故障复核

公开第 12 类。**工程状态 BLOCKED**。以下证据覆盖需求到电路、条件模型、布局和受约束的审查布线。无外部控制、实物操作、打样、功能安全或生产许可。即便布通，也不能据此证明 8 A 过流能在 3 µs 内关断。

```powershell
cargo test --locked --offline --bin aieda -- hdi::phase::
aieda hdi examples/acceptance/phase.json
python experiments/phase_041.py --exe target/release/aieda.exe --out build/phase041
```

## 请求及可重放证据

输入参考 [phase.json](../examples/acceptance/phase.json)，单位 mm、V、A、Hz、µs、℃、K。op 为 `phase_bridge`。stage 可选 netlist、place 或 route，policy 为 initial 或 search，默认搜索。可设置 external_dead_ns（默认 1000）、duty_max（默认 0.90）和 delay_logic（默认 false）。六层、三相六输入 3.3 V、五至五十千赫。detail 关闭时本次摘要 1002 字节。在 netlist 和 place 阶段，ok 表示请求阶段成功，route 阶段另看 routed，工程阻断时仍保持 ok 为 false，selected.status、qualified、release 分开返回。

详细结果含 schematic 电路和 BOM、request 分组布局请求、placement.board（摆放成功时）、solution（route 阶段）、copper（冷态几何复核摘要）、review.alternatives、review.dynamic.request 和逐项波形指标、供电器件摘要。例程自动构建频率与电流有关的驱动、采样、互锁和故障模型。使用主端子明确的重载约束，六层 70 µm 铜，第二层 GND、第五层 BUS。辅助线路保持 150 µm 基线。走线宽度、电流路径和三孔要求由独立功率路由器复验。简化的 [功率几何试片](../examples/validation/phase_power_fixture.json) 只包含重载端口和功率器件投影，不得充当完整电路。

## 接线与边界

- JPWR 依次为 BUS、GND，JM 为三个传感器后端 U、V、W。六只 CSD18540Q5B 的每块漏极铜含主焊盘、四个指状区和十二个钢网窗。独立电气端子数 332 包括 13 个悬置端子，合并漏极不重复计数。
- JPWM 依次为 GND、U 高低、V 高低、W 高低、ARM、TRIPPED。六路及 ARM 各有 10 kΩ 下拉。JMEAS 为 GND、三路 VOUT/VREF 交替、3.3 V 与 VDRV 高阻观测端。外部必须共地，不得回灌。未提供主机、固件或实际采样同步保证。
- 三路 OC 和三个欠压监控器开漏共线，24.9 kΩ 上拉，异步清零 FF。正常释放后仍需新的 ARM 上升沿。单个公共 FF、CLEAR_N 和 ARMED 构成共因风险。H/L 两片四与门的备用输入接地。UCC27282 的 HI 与 LI 重叠时两输出关断，外部仍须提供死区。[SNVSAQ5B pp.5–7、17–19](https://www.ti.com/lit/ds/symlink/ucc27282.pdf)。
- ARM 仅在全部电源与传感有效、复位恢复、PWM 均低时才允许。TMCS 启动 34 ms 是典型值。默认 CT 悬空给出 12–28 ms，delay_logic 另加 100 kΩ 至 V33 后为 180–420 ms。原厂条件为 100 kΩ、50 pF，本机负载不同。没有独立传感就绪联锁。[SBVS050N pp.4、6–7、11](https://www.ti.com/lit/ds/symlink/tps3808.pdf)。
- 3.3 V 和 12 V 经签名器件表调用共享降压选型与封装器，规划电流各 0.2 A。表中 100 nF 自举选 50 V 料号，维持原有额定电压筛查。反馈角点给出 3.235–3.351 V 和 11.856–12.290 V，无偏置、电感饱和高温、电容偏压、环路或启动保证。[SLUSEF6C 表 9-1](https://www.ti.com/lit/ds/symlink/lmr51420.pdf)。
- BUS、VDRV、V33 欠压下降筛查分别为 17.461–18.345 V、10.232–10.749 V、3.024–3.116 V。3% 稳压加 3% 配电预算下，V33 最低 3.102 V 与恢复上界试算 3.194 V 相冲，差约 92 mV。延长复位不能消除此项。断电失序、驱动器欠压、毛刺和外部接口断电反灌仍需复核。

## 参数搜索与故障记录

3 A RMS 按正弦峰值 4.243 A 筛选。每路独立从自身 1.65 V 参考分压得到 VOC，下臂 1 kΩ，上臂遍历 3 kΩ、3.32 kΩ、3.65 kΩ。阈值按 2.5 VOC/S、S=0.15 V/A。独立考虑参考初差、温漂、供电、典型负载调节、分压初差和 TCR，VOC 输入试算开路与 120 kΩ 对地两端，另计 OC ±10%。器件只在 120% 阈值阶跃给出 250 ns 界限，其余幅值是敏感度分析。[SBOSA24D pp.8–10、27](https://www.ti.com/lit/ds/symlink/tmcs1123.pdf)。

|分支|件 / 网|OC 阈值区间 A|8 A 减 1.2 倍上界 A|门极过阈值模型 µs|
|---|---|---|---|---|
|仅 EN，3 kΩ|92 / 52|6.111–7.609|−1.131|2.144|
|EN 与逻辑封锁，3.65 kΩ|96 / 58|5.255–6.546|0.144|0.647|
|同上加复位电阻|97 / 59|5.255–6.546|0.144|0.647|

三个版本均实跑分组摆放。候选按正弦峰值裕量、阶跃条件、动态结果、独立 PWM 封锁和最小阈值排序。10 A 附加试验回选 3 kΩ。若要求直到 6 A 都不动作，只考虑 ±10% 就要求名义阈值大于 6.667 A，而 8 A 满足 120% 激励则至多 6.061 A。所选版本可能提前封锁，测量范围不能当作持续驱动范围。

3 路差分读数按 (VOUT−VREF)/S。0–75 ℃、V33 偏移 0.198 V，增益、失调、漂移、寿命、PSRR 和按满 3.3 V 摆幅试算的典型非线性合计 0.14924 A。距目标 0.00076 A，非线性无最大值，主机、噪声、磁耦合与动态误差未知，无法确认满足 0.15 A。

复用 dynamic_fault。每个版本三路正负 8 A 阶跃与正负正弦峰值共 12 项，另有 21 项故障。模型统计为 15 条件成立、12 失败、6 未知。各路 clear_open、latch_stuck、stuck_mid、oe_stuck 均失败，传感开路及上拉开路未知。supply_loss 采用模型强制关断，不能证明断电行为。简化 RL 为 1 mH、0.3 Ω，10 mJ 仅为诊断阈值。门极电压过门限后绕组仍有能量。

1 ns 与 2 ns 步进对优选差约 2 ns。Python Decimal 对 128 + 512 + 512 个分支角点分别检查。后两组重复各自电气输入。连续 RC 闭式为 646.820 ns，和 1 ns 步进差 0.171 ns。误差只描述离散算法。模型假定 1 ns 传感前端、50 pF 共线、静态下拉、1 Ω 驱动等效电阻、固定 Ciss。EN 关断仅有典型值，[HCS74](https://www.ti.com/lit/ds/symlink/sn74hcs74.pdf) 清零传播借用 2 V 条件，[LVC08A](https://www.ti.com/lit/ds/symlink/sn74lvc08a.pdf) 与门为 3.3 V ±0.3 V。UCC 30 ns 为 12 V 空载。独立收紧至 0.1 µs、0.05 A、10 ns 死区均保留失败，十项异常请求被拒。

MOS 电荷用 10 V 条件，100 nF 按 −10% 试算高侧 80.83 nC、0.898 V 下垂，未覆盖直流偏压、上电充电、米勒效应和实际换流。60 V 额定与 28 V 母线之差不含开关尖峰。回生、短路、热耦合、绝缘、端子和寄生参数均未取得产品级依据。
