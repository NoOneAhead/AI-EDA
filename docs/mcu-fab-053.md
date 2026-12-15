# F072 控制器的独立制造回读

[器件核对](../experiments/mcu_card_053.py)对照原厂资料复核器件、能力、复用、控制器、时序、供电六份输入摘要及交叉引用。[制造回读](../experiments/mcu_fab_053.py)按实际 BOM 选择 F072 控制器规则。旧 F103 仍由[既有检查](mcu-fab-052.md)处理。两者共用名义 Gerber、钻孔、图例、贴装、铜连通和测试点解码，无生成器调用。只读验收包，变异在独立临时副本上重签摘要再查语义。

## 检查边界

- [ST DS9826 Rev 6](https://www.st.com/resource/en/datasheet/stm32f072c8.pdf)图 8、13、50 和表 14 至 16、78。按第 116 页最大引脚外展和高度取 9200 × 9200 × 1600 µm，本体最大 7200 × 7200 µm。48 脚，节距 500 µm，排距 8500 µm，铜宽 300 µm、长 1200 µm。依据顶视图独立重建脚号，按装配位姿回投全板坐标。
- 必须连接 VBAT、VDDA、VDD_1、VDDIO2、VDD_2 及全部参考地。36 脚供电独立检查。物理 VDD 两脚与额外一颗 100 nF 分开计数。PB2 未用，44 脚 BOOT0，PF0/PF1 接晶体。分别检查 SWD、状态灯、两个不同 USART 单元和一条 I²C 的端子对。支持范围限于核对过的复用组。
- 两端器件比较实际两端、型号和重复次数。直接按键路径检查 10 kΩ。串联 330 Ω 的按键路径检查 2.2 kΩ 偏置。另一种 BOOT0 组合要求上臂、下臂 1.8 kΩ 和按键串联电阻同时存在。检查多余支路、开路、错误上拉及相同电容量被替换到错误电源域。启动时序、有效电容量和电气裕量另验。
- 上臂保留 10 kΩ，并支持模拟库里 39、43、47、51、56、62、68、75、82、91 kΩ 的 CRCW0805 FKEA。按[原厂 20035 第 2、3、11 页](https://www.vishay.com/docs/20035/dcrcwe3.pdf#page=2)标准工作模式，P70 为 0.125 W、限制电压 150 V、误差 1%、TCR ±100 ppm/K，保留独立料号与实际阻值。额定功率和最高工作电压均应满足，仍须复核开关开路电压、热降额和脉冲。
- [窗口复算](../experiments/mcu_window_053.py)从同一份收据和原始制造数据重建几何，调用[制造条件](process-window-052.md)和[探点条件](fixture-window-052.md)的判据。名义制造、附加工差筛查和供电探点可达各记结果。通电、认证、生产、探针接触力、阻抗和温升均无实物结论。

### 可选紧凑去耦

尺寸按 TDK 精确型号的 Size 与 Recommended Land Pattern，单位 µm。L×W×H 是最大值。PA 为焊盘内缘间隔，PB 为沿元件轴线的焊盘长度，PC 为宽度。0603 采用回流焊一行。

|TDK 型号|用途|最大外形|焊盘中心 x|PB × PC|
|---|---|---|---:|---|
|[C1005X7R1H104K050BB](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C1005X7R1H104K050BB)|24、36 或 48 脚，100 nF|1050 × 550 × 550|±400|400 × 600|
|[C1608X5R1C475K080AC](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C1608X5R1C475K080AC)|36 或 48 脚，4.7 µF|1700 × 900 × 900|±700|700 × 800|
|[C1005X5R1A475K050BC](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C1005X5R1A475K050BC)|36 或 48 脚，4.7 µF|1150 × 650 × 650|±400|400 × 600|
|[C1608X7R1V105K080AC](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C1608X7R1V105K080AC)|9 脚 VDDA，1 µF|1700 × 900 × 900|±700|700 × 800|

保留实际物料号，禁止把这些可选件扩展到稳压器输入或输出。偏压、时效、ESR、纹波及温度对有效容量的影响仍需独立证据。将逻辑快照中的连线核对与真实布局布线后回读分别记账。回退到 F103 的包只提供 F103 回归证据。

## 复算

在项目根目录复用 052 的 Python 环境和独立解析器。输出使用新路径。首条命令中 PDF 和紧凑件扩展可省略，省略 PDF 时原文摘要校验状态明确为否，省略紧凑件时只核对主器件。

~~~powershell
python -B experiments/mcu_card_053.py --lib library --datasheet <原厂DS9826.pdf> --compact library --out <新目录>/card.json
python -B experiments/mcu_fab_053.py --package <交付包目录> --out <新目录>/fab --mutate --require-screen
python -B experiments/mcu_window_053.py --package <交付包目录> --out <新目录>/window.json --mutate
~~~

主器件 12 类变异，上下臂料号 12 类，启用紧凑件时另含 12 类。制造包变异按实际支路、物料和域数决定，具体项目见结果中的 `counterexamples.reasons`。窗口的两组变异分别列入 `process.mutations` 和 `probe.mutations`。若全部实际测点都在顶层，尾针碰撞反例在独立副本中先构造合法的背面测试柱，再注入冲突。该副本只用于检验尾针模型，记入 `probe.supplemental_negative_fixtures`，不参与原包覆盖率。

## 出图前定位

[姿态复算](../experiments/mcu_pose_053.py)可以读取含完整布局、网表和旁路记录的研发诊断。以所有端子的局部坐标独立重建顶视坐标，检查旋转、庭院、分区、2.54 mm 排针脚序、供电角色和去耦中心距离。记录原求解器给出的连通数及未连网络。走线端点不与焊盘中心重合时，焊盘可能通过其它位置或平面接入，不能据此宣告开路或连通。

~~~powershell
python -B experiments/mcu_pose_053.py --capture <布局诊断.json> --out <新文件.json>
~~~

在 3 个布局诊断上分别读到 19/20、20/20 和 19/20，两个失败均保留 GND 未连。每份独立核对 138 个焊盘、12 条去耦关联并拒绝 6 类变异。20/20 候选的最小膨胀庭院轴向间距为 25 µm，最小旁路中心距离余量约 14.93 µm。以上仅是开发快照，交付必须以同修订实际制造包为准。
