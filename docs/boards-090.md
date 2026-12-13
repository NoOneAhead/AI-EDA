# B1 与 B2 调理板改进报告

**原始验收两板各 32/32 通过。B2 在另设的 ±1% 供电联合压力测试下仍有 36,480/65,536 个偏置越界。** 结论限于下述模型与离散工况。未打样、未做台架测量。

| 工程 | 锁定需求 | 旧输出 | 本轮实际交付 |
|---|---|---|---|
| B1 | [sensor.intent](../examples/intent/sensor.intent) | [0.8](../output/v0.8.0/sensor/) | [原理图](../output/v0.9.0/sensor/bca1232688cb5f9a444c/schematic.svg) · [PCB](../output/v0.9.0/sensor/bca1232688cb5f9a444c/board.svg) · [BOM](../output/v0.9.0/sensor/bca1232688cb5f9a444c/bom.csv) · [板源与 CAM](../output/v0.9.0/sensor/bca1232688cb5f9a444c/) |
| B2 | [sensor_gain.intent](../examples/intent/sensor_gain.intent) | [0.8](../output/v0.8.0/sensor_gain/) | [原理图](../output/v0.9.0/sensor_gain/3863d5e6ca9ceba0212e/schematic.svg) · [PCB](../output/v0.9.0/sensor_gain/3863d5e6ca9ceba0212e/board.svg) · [BOM](../output/v0.9.0/sensor_gain/3863d5e6ca9ceba0212e/bom.csv) · [板源与 CAM](../output/v0.9.0/sensor_gain/3863d5e6ca9ceba0212e/) |

v0.10.0 勘误。v0.9.0 报告误将 B2 的负载写成 B1 的数值。脚本实际读取了各自的需求，历史输出与失败数量保持不变。

## 复现与根因

基线二进制重放旧候选，独立脚本读取各自首选板。原始意图与两代 source.intent 字节一致。供电 5 V，稳压后 3.3 V，输入偏置 1.65 V、源阻 10 Ω，B1 负载 1 MΩ，B2 负载 100 kΩ，板框 46 × 36 mm 双层。按 25 °C 初始公差，同时枚举 R1、R2、R3、R4、C4 的上下界，掩码 0 至 31 全部保留。两版都要求偏置 1.6–1.7 V、截止 140–175 Hz，增益范围 B1 为 −1.02 至 −0.98，B2 为 −2.18 至 −2.05。

| 方案 | 增益范围 | 偏置 V | 截止 Hz | 越界角点 |
|---|---|---|---|---:|
| B1 旧 | −1.009980 … −0.970569 | 1.616770 … 1.683098 | 143.255 … 178.627 | 20/32 |
| B1 新 | −1.001882 … −0.997882 | 1.646631 … 1.653237 | 157.423 … 160.925 | 0/32 |
| B2 旧 | −2.165919 … −2.081079 | 1.597659 … 1.702132 | 143.257 … 178.629 | 24/32 |
| B2 新 | −2.131398 … −2.122891 | 1.644730 … 1.655063 | 157.425 … 160.927 | 0/32 |

- 旧板的 10% 电容使两板各有 16 个截止越界。仅将 C4 调到公差上端，截止变化约 −14.47 Hz。R4 同时影响反馈时间常数和增益。
- B1 原先用 1 kΩ 输入、1 kΩ 反馈，10 Ω 源阻已占输入电阻的 1%。再叠加电阻比误差，8 个增益越界，其中 4 个与截止越界重复。
- B2 原先用 4.7 kΩ 输入、10 kΩ 反馈，参考分压误差被噪声增益放大。单独增大 R1 达公差上端，偏置下降约 25.64 mV。16 个偏置越界，其中 8 个与截止越界重复。

## 重新选型和生成

两板仍采用缓冲参考与反相有源低通。各筛选 1,322,100 组参数组合，按容差裕量和预算排序，各落板一个可行解。未强制指定新料号、布点或路径。搜索日志包含未展开的组合和排位，见 [B1](../output/v0.9.0/sensor/search.json)、[B2](../output/v0.9.0/sensor_gain/search.json)。

| 位置 | B1 | B2 |
|---|---|---|
| R1、R2、R4 | [ERA6AEB104V](https://industrial.panasonic.com/ww/products/pt/high-precision-chip-resistors/models/ERA6AEB104V)，100 kΩ ±0.1% | 同 B1 |
| R3 | 100 kΩ，同上 | [ERA6AEB473V](https://industrial.panasonic.com/ww/products/pt/high-precision-chip-resistors/models/ERA6AEB473V)，47 kΩ ±0.1% |
| C4 | [C0805C103F5GACTU](https://search.kemet.com/download/specsheet/C0805C103F5GACTU)，C0G 10 nF ±1% | 同 B1 |

两张新板均 13 件、8 网、39 个端子、14 孔、6 过孔，走线 147.400 mm。B2 物料种类由 8 增至 9。较大输入电阻降低源阻的相对影响，但需另核对热噪声、漏电及偏置电流误差。模型功耗从约 1.55 mW 到约 0.808 mW，给定电流下的铜压降估算由 9.10 µV 到 3.34 µV。这些数值不涵盖整机动态功耗。

[独立校验程序](../experiments/boards_090.py) 从实际板源、引脚和 BOM 识别分压、输入和反馈角色。取低频开环增益 A=100000，令 yi=1/(Rs+Rin)，yf=1/Rf，D=yf+(yi+yf)/A，直流增益为 −yi/D，截止为 D/[2πCf(1+1/A)]。按缓冲参考计算输出偏置，逐角对照 Rust 的增益、偏置和两个频带边缘。另以 NumPy 独立复数矩阵计算每板 241 个频点，最大复数绝对差分别约 3.33e−16 与 8.88e−16，只表征同一线性模型的数值一致性。

重新生成 ERC、DRC、坐标、铜层、阻焊、钢网、板框及钻孔。Gerbonara 与 Shapely 独立回读，两板连通、几何、阻焊与钢网、板框、丝印对阻焊检查均通过。焊盘为项目规则，待装配厂确认。

## 新增压力测试

每个单项扫描都保留原 32 角。温漂取四个电阻各 ±25 ppm/K 与电容 ±30 ppm/K，分别相对 20 °C、25 °C，独立选择方向。电容有效系数和负载网络为情景假设。[TLV9002 第 17 页](https://www.ti.com/lit/ds/symlink/tlv9002.pdf#page=17) 的失调限值对应 5 V。以下将 ±1.6 mV 用作 3.3 V 下的压力输入，不能作为该电压下的保证。参考随 3.3 V 电源变化，输入偏置固定。

| 工况 | 每板组合数 | B1 越界 | B2 越界 |
|---|---:|---:|---:|
| 电源 ±1% | 64 | 0 | 48 |
| 两个通道独立失调 | 128 | 0 | 0 |
| −20、70 °C 和 32 组漂移方向 | 2,048 | 0 | 0 |
| 有效容量 98%、100% | 64 | 0 | 0 |
| 反馈点外串 50 Ω，B1 负载 500、2000 kΩ，B2 负载 50、200 kΩ | 64 | 0 | 0 |
| 上述全部联合，电源 ±1% | 65,536 | 0 | 36,480 |
| 独立建议工况，联合但电源 ±0.5% | 65,536 | 0 | 0 |

B2 联合越界全部在偏置。最差为 70 °C、rail=0.99、两个通道均 −1.6 mV、有效容量 98%、负载 50 kΩ、mask=9、drift=9，输出 1.575001 V，比下限低约 25 mV。同组 B1 最低 1.602921 V。按每个组合中偏置对供电的线性关系反解，对称电源误差预算分别约为 ±1.0885% 和 ±0.5154%。B2 在 ±0.5% 时最低 1.600794 V，仅余 0.794 mV。

优先复核稳压器全温、线性和负载调整误差之和，以及运放 3.3 V 下实测失调。若无法保证裕量，可改为独立低漂移参考或更高精度的稳压方案，重新校核启动、噪声和全部角点。当前设计没有验证这种器件替换。角点比例不代表量产不良率。

[完整工程数据](../output/v0.9.0/engineering.json) 保留原角点和附加工况的逐组合失败位图。对 fail_map_b64_zlib 先做 Base64 解码再用 zlib 解压，每字节依 fail_bits 顺序标识越界项，顺序与 stresses 中的笛卡尔积相同。

## 复算

```powershell
$exe = './dist/aieda.exe'
$q = '{"catalog":"qualified","corners":true,"budget":{"parameters":5000000,"candidates":1,"beam":6}}'
& $exe design examples/intent/sensor.intent $q
& $exe generate examples/intent/sensor_gain.intent $q --out build/b2-check
& $exe designcheck build/b2-check
python -X utf8 experiments/boards_090.py $exe build/recheck
```

独立脚本本次使用 NumPy 2.4.4、SciPy 1.17.1、Gerbonara 1.6.3、Shapely 2.1.2。空输出目录将重新生成两板，已有候选则回读复验。建议使用新目录以保留旧证据。
