# 公开第 11 类的器件、端子与制造边界复核

此检查覆盖单颗 x16 DDR3L 的指定设计。库位于 `library/ddr/parts.json`，旧卡通过 `interfaces.imports.bga` 按料号引用。引脚、标称值、原厂限制和应用假设分别记录。未确认可购状态，未制板，未试验。

## 独立重读

- [TI AM3358 SPRS717L](https://www.ti.com/lit/ds/symlink/am3358.pdf) 第 15–17 页顶视图建模。第二条读取途径按第 19–48 页表 4-2 的 ZCZ 列与引脚名逐项反查，324 个球位均吻合。第 260–262 页 ZCZ0324A 给出 0.8 mm 节距、圆铜 400 µm、阻焊 500 µm、钢网 400 µm。以顶视 A1 左上统一方向。
- [Alliance AS4C128M16D3L-12BCN](https://www.alliancememory.com/wp-content/uploads/AS4C128M16D3L-12BCN_2GB-AS4C128M16D3L.pdf) 第 3 页图 1 手工录入，另按 PDF 坐标将六列文字重组，96 个球位及 A10/AP、A12/BC# 复用含义均吻合。第 83 页给出机械尺寸，未取得独立推荐焊盘图。400 µm 铜、500 µm 阻焊与 400 µm 锡膏为工程试选。此公开链接对应的文件页内有保密字样，本项目仅保留核查所需事实和散列，不附原文。
- `knowledge/data22/oracle-*.json` 固定终端名和坐标。上述两组交叉核对均使用同一厂商资料，不能证明资料本身没有勘误。重读器校验原始文件指纹，文档改版需重新审阅。坐标按 µm，右方为 x 正向，上方为 y 正向。
- [TPS65217 SLVSB64I](https://www.ti.com/lit/ds/symlink/tps65217.pdf) 第 5–8、77–78、91–93 页与 [SLVU551I](https://www.ti.com/lit/ug/slvu551i/slvu551i.pdf) 第 1、8–11 页给出 D 型无电池 AC 供电接法和上电次序。BAT、BAT_SENSE 短接悬空，SYS 反馈至输入组，TS 悬空。PWR_EN 需在规定的 5 s 窗内满足，仍需复核实际时序和停机条件。VIO 接 1.8 V 提供 PGOOD 和 LDO_PGOOD 输出电平，SCL、SDA 和 nINT 上拉至 VDDSHV6 同源的 3.3 V。未用 WLED 和 USB 端子的处置仍需原厂复核。

## 800 MT/s 的边界

[TI 表 7-58、7-60](https://www.ti.com/lit/ds/symlink/am3358.pdf) 要求 2.5–3.3 ns，2.5 ns 对应 DDR3-1600 档。2 Gbit、128M×16 的 -12BCN 容量为 256 MiB。在 400 MHz 时钟下，Alliance 第 26 页表 18 的七档组合只有 CL6/CWL5 同时满足 tCK 与 tAA，tRCD、tRP、tRC、tRAS 向上取整分别为 6、6、20、14 周期。此计算只覆盖这些时序下界。

[SiTime SiT8008](https://www.sitime.com/datasheet/SiT8008) 24 MHz ±20 ppm 属于 TI 第 109 页 OSC0 输入容差内。假设 PLL 等比例传递频偏，+20 ppm 角点的时钟周期为 2.499950001 ns，较控制器下界少约 0.050 ps。该端内存可用 CL7/CWL6 或 CL8/CWL6，但控制器越界，反方向频偏又超出这两档允许区间。更高内存速度等级也无法消除控制器下界。该假设下没有满足全部角点的组合。24 MHz 实际抖动、PLL 调节和启动过程缺少证据，未下调 800 MT/s 门槛。

- 表 7-64、7-65 的两端大容量和高频电容按电源脚归属复查。32 只高频电容的中心至最近适用电源和地脚均未越过 400/150 mil，另列指定供电脚距离，20 只在控制器背面投影内。此项未证明电容到过孔线长、共享过孔、回流完整性或有效容量。
- 单颗点对点省略地址及控制 VTT 需要 TI 第 179 页要求的实际 PCB SI 复核。时钟并联终端按图 7-58，数据依赖片上 ODT。VREF 采用 1 kΩ 对分、两臂和端点旁路，静态偏差、漏电、噪声未完全闭合。
- Alliance 第 53 页要求 240 Ω ±0.1%。按初差与 55 K 温变乘积估算，[TNPW0402](https://www.vishay.com/docs/28758/tnpw_e3.pdf) 的上偏 0.2376375% 超限。[TNPU0402](https://www.vishay.com/docs/28779/tnpue3.pdf) 精密候选的 0.05% 和 5 ppm/K 对应上偏 0.07751375%。两者均以原厂选型编码建模，后者为 E24 240R、A、Z、EP 组合。未证明具体库存、装配漂移和寿命末期精度。DRAM 0–85 °C 为正常壳温，扩展温度需加快刷新并配置自刷新。

## 供电与装配

| 检查 | 直接供电 | 辅助稳压 |
|---|---:|---:|
| 器件 / 网络 / 端子 | 167 / 108 / 807 | 173 / 110 / 825 |
| LDO3 外接并联标称容量 | 30.18 µF | 10 µF |
| LDO4 外接并联标称容量 | 70.18 µF | 10 µF |
| A18 / V33 后级标称容量 | 同 LDO3 / LDO4 | 24.88 / 64.88 µF |

按每条电源网直接跨地电容求和，TPS65217 第 13 页 8–12 µF 条件在直接供电时失败。两只 [TLV755P](https://www.ti.com/lit/ds/symlink/tlv755p.pdf) 由 SYS 供电，分别取 LDO3/4 使能。按初始容差，原 PMIC 输出各为 9–11 µF，后级各在 1–200 µF 标称配置区间。DCDC1 直接并联标称 113.2 µF，数据手册第 11 页列出 10 µF 最小、22 µF 典型，没有提供这个配置的闭环验证。未考虑 MLCC 直流偏压、互连阻抗、反馈环路和浪涌。上述筛查不能确定系统稳定性。

TLV755P 启动 550 µs 是 25 °C、1 mA、1 µF 参考条件下的典型值。实际启动及上升时间上界未知，新增稳压器后的顺序、复位和热耗散均待复核。500 mA 额定输出也受封装和 PCB 散热限制。DCDC 路径的 [74437324022](https://www.we-online.com/components/products/datasheet/74437324022.pdf) 记录中央 2200×2400 µm 禁布区。脚本核对约束是否存在，未证明实际走线都合规。

PMIC 封装从第 93 页 1 脚左下图旋到左上，裸露盘中心为 (−225, +225) µm。钢网以该盘为中心，3×3 方孔边长 1050 µm、节距 1350 µm。原厂示例厚度 125 µm，与 MPU 的 150 µm 不同，尚需确认同板工艺。圆角端头以矩形近似，热孔选项和焊接可靠性未验证。

## 重跑

在仓库根目录运行。可选 `--assembly` 读取完整 `detail=true` 组板结果，不接受局部试片冒充整板。默认离线，无需下载原厂资料。

```powershell
cargo test --offline stencil_tests
python experiments/ddr_parts_039.py
python experiments/ddr_parts_039.py --assembly <组板结果.json> --out <独立报告.json>
```

可选 `--pdf-dir` 指向本地 `mpu.pdf` 和 `mem.pdf`，需 PyMuPDF。可选 `--stencil` 通过 Gerbonara 与 Shapely 所在的独立回读环境检查钢网，验证两款旧 2×2 与新 3×3 的顶底面四向变换共 24 组和 6 个畸形窗口。该测试只核对钢网坐标变换。器件与封装异常注入 12 项，载入完整原理网表时新增 12 项信号、电源和启动脚错接反例。报告中通过的项目只代表所列软件检查，`qualified` 与 `measured` 保持 false。
