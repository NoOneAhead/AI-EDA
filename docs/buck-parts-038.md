# 双路降压器件与独立审查

公开第 4 类，12 至 18 V 输入，同时输出 5 V 1 A 与 3.3 V 0.8 A。这里核实两套独立开关回路的选型、引脚、部分制造几何和有条件的电气裕量。没有实物操作、测量或额定放行。

## 重跑

```powershell
python experiments/buck_parts_038.py
python experiments/buck_parts_038.py --assembly build/s38/full-layout.json --out build/s38/buck-check.json
```

第二条使用包含 design、geometry.ir 和 geometry.request 的完整响应。AIEDA_EXE 指向待验程序，默认 target/release/aieda.exe。脚本离线读回索引及 18 张带独立摘要的卡片，按原生 footprint 对照名义铜盘。仅器件资料时拒绝 17 个反例，完整响应另核 16 个，带顶层铺铜的响应再核 1 个避让变异，包括端子缺脚、换件、分压角点篡改、跨域供电、端子反接、错误旋转、线宽边缘侵入电感禁区、孔和遗漏铺铜避让。对贴片盘的旋转和引脚图核查不替代 CAM、DRC 或物理电流回读。

## 来源和选型

BuckParts/1 将目标电压与电感、反馈阻值候选组关联，所有候选由内核重算。沿用已有器件目录五件，新增十三件。

- [TI LMR51420 SLUSEF6C](https://www.ti.com/lit/ds/symlink/lmr51420.pdf) 第 3–6、16–19、21、26 页和 DDC0006A 4214841/E。LMR51420XFDDCR 是 500 kHz 强制 PWM 型。X 选项采用 PFM，轻载不能套用同一纹波模型。§7.6 给出的典型电路调整误差在 24 V 条件，PFM 为 −1.5% 至 +2.5%，FPWM 为 ±1.5%。没有据此保证本项目 12 至 18 V 负载范围，也未与 VFB 初差重复相加。
- 1 脚 GND、2 脚 SW、3 脚 VIN、4 脚 FB、5 脚 EN 同 VIN、6 脚 CB。每路 CB 对 SW 100 nF、25 V X7R。输入 2 × 4.7 μF、50 V X7R 并 100 nF。复用 [TI EVM SLUUCG9 第 6 页](https://www.ti.com/lit/ug/sluucg9/sluucg9.pdf) 的输入、旁路和自举料。原厂 §9.2.2.5 设计示例输出 2 × 22 μF、25 V X7R。新选 [Murata GRM32ER71E226KE15 系列](https://www.murata.com/-/media/webrenewal/tool/library/common-pdf/dynamic-model/component-list-d-mlcc-2506.ashx?cvid=20250805040419000000&la=en#page=38) 1210 ±10%，L 尾码参照 [Murata SimSurfing 产品索引](https://ds.murata.com/simsurfing/mlcc.html?oripartnumbers=%5B%22GRM32ER71E226KE15L%22%5D&partnumbers=%5B%22GRM32ER71E226KE15%22%5D)。未取得完整单料号规格确认，保留工程焊盘、采购及端码复核。有效容量、ESR、ESL、允许纹波电流与负载动态均未保证。
- [WE 74437349100](https://www.we-online.com/components/products/datasheet/74437349100.pdf) 10 μH 和 [WE 74437349082](https://www.we-online.com/components/products/datasheet/74437349082.pdf) 8.2 μH 与 TI 表 9-1 的 5 V 和 3.3 V 推荐值对应。初差 ±20% 的条件为 100 kHz、10 mA。10% 降感电流分别为典型 5.6 A、6 A，40 K 温升对应特定试验板。20 °C 直流电阻上限 69、63 mΩ。两款中心均设 2.50 × 3.50 mm 避让，焊盘 2.95 × 3.50 mm、中心距 5.45 mm。独立脚本核旋转、线段半宽、钻孔工具半径和顶层矩形避空声明。真实铺铜形状需另由 CAM 回读。
- [Vishay TNPW e3 28758](https://www.vishay.com/docs/28758/tnpw_e3.pdf) 第 1、3、4、15 页给出 0603 的 B/Y/EA 选项，±0.1% 和 10 ppm/K，按原厂编码生成 E192 料号。没有库存结论。[Vishay 28950](https://www.vishay.com/docs/28950/recsoldpaddims-drabeyresfus.pdf) 第 1 页 IPC-7351 回流建议为间隙 0.70、焊盘 0.90 × 1.00、总跨 2.50 mm。P70 0.21 W 仅用于特定安装条件下的筛查。
- [Samtec TSW-D 原厂板图](https://suddendocs.samtec.com/prints/tsw-d.pdf) 推荐孔 1.02 mm、两方向节距 2.54 mm。铜盘 1.8 mm 为工程选值。板内定义 1/3 正、2/4 地。图中没有定义该电源极性。每极两针并联，[TSW 系列样本](https://suddendocs.samtec.com/catalog_english/tsw_th.pdf) 的电流表按指定对插件和两个载流位置给出，不能自动推广至实际插接、四针同时载流或热环境。

## 分压与功率复算

以 20 °C 为工程容差基准，检查 0、20、75 °C，覆盖 0 至 45 °C 环境与 30 K 温升。上、下臂分别枚举初差、温漂符号与 0.591、0.609 V 的 VFB 边界，逐项相乘。按 TI 公式 9，输出为 VFB × (1 + RT/RB)。把 ±50 nA × RT 另作敏感度，原厂泄漏测试在 FB=1.2 V，未给出 0.6 V 工作点最坏值。90 至 100 kΩ 上臂探索范围由 TI 示例附近选取，无厂商强制含义。

| 目标 | 最小最坏误差组合 | 标称 | VFB 与电阻角落 | 再施加泄漏敏感度 | 到 −3% 的剩余压降 |
| --- | --- | --- | --- | --- | --- |
| 5 V | 95.3 kΩ / 13.0 kΩ | 4.99846 V | 4.91007 至 5.08730 V | 4.90532 至 5.09207 V | 55.32 mV |
| 3.3 V | 96.5 kΩ / 21.5 kΩ | 3.29302 V | 3.23542 至 3.35091 V | 3.23060 至 3.35574 V | 29.60 mV |

上述裕量尚未分配给取样点至负载的正线、回流、接触、负载调整或动态。首版选择器将初差和温漂直接相加，独立复核按乘积角点拒绝。新选择器按正乘积最大偏差对称外扩，比独立逐角点多预留约 2.9 至 4.94 μV。选型顺序未变。

额定双路标称输出 7.64 W，效率 80% 对应损耗总预算 1.91 W。按 18 V、450 kHz、标称输出、电感初差下限再假设偏流降感 10%，三角波电流峰峰值约 1.115 和 1.014 A。10% 负载谷值约 −0.457 和 −0.427 A。FPWM 允许负电流，负向限流仅典型 −1 A。额定峰值分别约 1.557 和 1.307 A。控制器峰值限流 2.7 至 5.1 A，电感 10% 降感电流只给典型值，不能据此保证过流瞬态。

试取并联总 ESR 5 mΩ、名义总容量 44 μF，按 ΔI × (ESR + 1/(8 f C)) 粗估低频纹波 12.61 和 11.48 mVpp。只满足该式的 50 mVpp 需有效容量约 6.97 与 6.27 μF。没有覆盖开关尖峰、寄生、20 MHz 测量链、瞬态及闭环稳定性。实际有效容量和环路要求可更高。MOSFET 电阻只给 25 °C 典型值，PFM 静态电流不能用于 FPWM，门电荷、切换损耗、磁芯损耗与热态电阻没有完整上界。JEDEC 热阻只能作比较，TI §9.4 建议设计结温低于 125 °C。脚本不输出保证效率、纹波或结温。

## 布局分支

初稿 5 V 支路 VIN 到两只大电容正端约 16.99、15.68 mm，3.3 V 支路电感输出到两只输出电容约 12.69、16.74 mm。沿用同一器件集，加入电容相对位置与顶层局部地后，局部返回候选中对应最大距离分别降到 4.95、5.39 mm，两个高频输入回路均在顶层。4 个续流回路中仍有 3 个经过换层。两路上臂到输出连接器直线距离约 45.22、33.06 mm。端点距离没有证明实际负载点取样。23 件、60 脚、10 网图可核对，实际压降、发热与开关验证仍需独立证据。
