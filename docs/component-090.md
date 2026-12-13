# Component IR v1、订货规则与资格

以 [ERA6AEB104V](../library/knowledge/records/ERA6AEB104V.json)、[C0805C103F5GACTU](../library/knowledge/records/C0805C103F5GACTU.json) 与 [TLV9002IDR](../library/knowledge/records/TLV9002IDR.json) 为可读写样本。JSON 为 UTF-8，签入时按键排序、紧凑序列化，末尾一个 LF。摘要用实际字节算 SHA-256。

## 记录与字段

| 路径 | 含义 |
|---|---|
| `format / revision` | 格式版本和单项模型版本。快照的 revision 独立记录 |
| `mpn / manufacturer / family / category` | 保留完整订货字符串，族规则只共享提取逻辑、资料和约束 |
| `package / package_code / suffix / temperature_c / carrier / reel_qty` | 封装、后缀、温度和包装随具体行保存，未取得的项可缺省 |
| `order / lifecycle` | 原厂具体型号记录为 listed，仅编码推导为 rule_only，未证实为 unconfirmed。生命周期另列，未知不代表在产或有库存 |
| `fields.<名称>[]` | 一组观测。含 kind、state、conditions、evidence，数量用 raw、unit、dimension、si，文本和区间用 value |
| `evidence[]` | 文档摘要 doc、页号、行号范围、表或节、方法、匹配原文与可选 bbox。索引从 0 开始，页和行从 1 开始 |
| `pins / orientation / land / geometry` | 脚号、名称、角色、来源或端子依据、视图、焊盘来源、内核封装表达式。未决方向不能自动制造 |
| `status / capabilities / missing` | 阶段、允许操作和未覆盖信息 |
| `model_level / test / projections` | 行为适用等级、夹具期望与实际输出、可用旧格式投影摘要 |

数值统一用 Ω、V、A、F、H、Hz、m、W 等，容差用比例。温度字段 `temperature_c` 为摄氏度，`tcr` 为每 K 的相对变化，机械信息 `*_m` 用米，`land` 与封装字符串显式用 mm。`common_mode` 为相对负电源的下偏移与相对正电源的上偏移。不能把条件不同的观测合并成单个保证范围。

`kind` 包括 nominal、typical、minimum、maximum、tolerance、absolute、recommended、geometry、identity、curve、computed、fitted、inferred、assumption、measurement 和 unknown。`state` 独立区分 extracted、verified_source、derived、estimated、assumed、conflicting、unknown。相同语义和条件的矛盾观测并存并标冲突。不同条件保留各自条目。单值求解拒绝歧义，保证查询还要求限值类型、独立复核及完整条件精确相等。公式推导保留 derivation，曲线按图和条件单独保存。

沿 `fields.vos_max[0].evidence → evidence[3].doc → index.documents[摘要]` 可以定位 [TI SBOS833R 第 17 页](https://www.ti.com/lit/ds/symlink/tlv9002.pdf#page=17)。该行在 5 V 条件下给出失调幅度。按 3.3 V 请求同一保证值会得到 unknown。独立核对表见 [review.json](../knowledge/review.json)。其余抽取值不自动获得 verified_source。

## 系列与变体

- Panasonic ERA6AEB 的受支持子集用末位十进指数还原阻值，V 为包装后缀。代码、单品记录、系列额定限制和本体尺寸分别核对。工作电压取额定电压限制与 √(额定功率 × 标称阻值) 的较小者，还需另查温度降额。
- KEMET SMD Comm 支持 0402、0603、0805、1206 的指定编码。两位有效数加 pF 指数，F/G/J/K 分别为 1/2/5/10%，本版本处理电压代码 5 与介质 G/R、尾码 ACTU 的子集。在明确的测量条件下比对单品规格、外形、公差和端头。Vishay CRCW0805 的 R/K 小数标志与 FKEA 子集用于旧件回归。
- TI 以订单页中的具体行确定族、后缀、封装、温区与包装，再按对应列读取引脚及电气项。相同基础型号无法替代完整料号。对不匹配的汽车级后缀、其他引脚列或未知命名规则不猜测。
- 共享的 [来源表](../knowledge/sources.json) 按族声明页号与解析方法。构建时先绑定文档摘要，展开各记录后按完整 MPN 去重。不同修订在两个快照之间比较，重复冲突会中断构建。

## 从草稿到使用

外部资料先生成 draft。解析结果为 parsed，通过基本身份、范围和一致性校验后成为 validated。夹具构建、仿真和独立公式核对通过才加 simulation。`qualified` 还需有确定的订货依据、适用端子和几何校验。rejected 和 deprecated 不得参与新资格构建。失败构建保留在独立位置，须使用新空目录重试。不存在根据相似度自动升级为制造级的路径。

| 类别 | 当前模型与检查 | 保留限制 |
|---|---|---|
| 电阻、电容 | 1 kHz 分压或 RC 幅值，与独立公式核对。投影保留初始容差、电压及适用的功率、温漂或介质 | 缺失的 ESR、ESL、老化和偏压曲线不按零保证 |
| 电感 | 2 MHz 的 L、DCR、1 Ω 负载 | 不推断饱和、磁芯损耗或自谐振 |
| 运放 | 典型开环增益与 GBW 构造单主极点，在 1 kHz 核对一个通道 | 混合测试条件，不能保证共模外行为、噪声、全温、摆幅或瞬态 |
| LDO | 使能、5 V 输入、1 mA 负载，检查稳态、压差裕量及静态电流模型 | 无启动、环路稳定性和热保护证明 |
| 肖特基 | 单结典型 1 至 10 mA 两点对数拟合，在 10 mA 对照 | 不覆盖双结内部连接、反向、温度外推 |
| LED、逻辑、MCU | 提取可读的静态参数或部分引脚。MCU 复用与外围约束继续使用历史库 | 无新增通用逻辑、指令集或发光模型 |

`model_level=0` 为信息记录，1 为有范围限制的等效模型。[夹具](../library/knowledge/fixtures/) 采用 Electrical IR，仿真误差容限按相对 1e-5、绝对 1e-10 检查。与建模公式一致只能证明实现吻合。

## 焊盘门禁

31 份 [SVG 核对图](../library/knowledge/views/) 显示实际算出的脚号和焊盘。TI 的 vendor example 与项目计算焊盘分开记录。[TLV9002IDR](../library/knowledge/views/TLV9002IDR.svg) 有示例焊盘，新记录方向尚未独立确认。它不会取代原工程中已有的基准模型。

本版只为已核对的双端无极性 0805 新器件开放 synthesis、layout、export。电阻中心距、焊盘长和宽为 1.95、0.95、1.45 mm，电容为 2、0.9、1.2 mm，来源是项目装配规则 v1。独立检查端头、外形包络和空隙，按中心距在 X 轴正负两侧计算微米矩形，逐块与 Rust 输出比对。A/B 为项目定义的等价端子。绝不据此推断带极性件的方向。阻焊与钢网仍服从原导出规则，装配公差须复核。
