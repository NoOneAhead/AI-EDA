# v0.21.0 · 统一器件、资格和工程投影

## 设计边界

程序只运行硬件算法。新增 Rust 依赖为带内置 SQLite 的 rusqlite，免去单独安装数据库服务，支持只读事务、B 树、范围索引与 FTS5。既有数值、布线、三维和制造内核仍在同一可执行文件内。导入和复核脚本是开发工具，普通查询、选型和设计无需 Python、PDF、OCR、网络、GPU 或外部 CAD。

v0.20 的器件、引脚、机械、模型、供应与资格文件各有用途。以前的电源综合器在多个路径比较具体型号，且封装高度、工程模型和事实分散。迁移保留所有已发布字节。历史读取优先使用既有文件和摘要，相同角色的不同记录保留 variants。新器件只有通过资格检查，才会产生按需读取的设备和电气投影。缺失资料会阻断依赖它的能力。

| 层 | 入口 | 负责的工作 |
|---|---|---|
| 资料 | [doc21.py](../knowledge/doc21.py) 和 [plots21.py](../knowledge/plots21.py) | 读本地页段、表、引脚、向量曲线，输出隔离草稿和证据 |
| 编译 | [component21.py](../knowledge/component21.py) | 合并档案与声明，核对来源、资格和投影，事务写入单独的索引 |
| 运行 | [components](../src/components/mod.rs) | 查询、单位与条件筛选、Pareto、比较、模型摘要校验 |
| 电路与 PCB | [catalog](../src/catalog.rs)、[电气](../src/electric/board.rs)、[电源](../src/physics/supply.rs) | 引脚与封装实例化、模型、辅助电路、工作范围、元件选择、需求转板源 |
| 三维与审查 | [views21](../knowledge/views21.py)、[boards](../experiments/boards_021.py) | 功能分组、最大包络、焊盘与钢网、装配输入、独立 CAM 回读 |
| 热 | [面积映射](../src/physics/thermal/area.rs)、[热网格](../src/physics/thermal.rs)、[电热](../src/physics/fem/live.rs) | 导体单元与焊盘交叠、共享边、局部细化、温度回写、功率守恒 |

## Component IR 21

单个对象可用 `inspect` 加 `detail:true` 读取。格式由 [编译器](../knowledge/component21.py) 的 SCHEMA、assemble、insert 与 [示例记录](../knowledge/data21/parts_holdout.json) 一同约束。独立数据包的 [pack.json](../library/components/pack.json) 给出数据版本、最低运行版本、schema 及 SHA-256。版本号可单独演进。

| 字段 | 约定 |
|---|---|
| uid、maker、manufacturer、mpn | 规范制造商与完整 MPN 用竖线连接并取 SHA-256。区分大小写和订货后缀。当前 MPN 是库内主键，同号不同厂拒绝覆盖 |
| family、aliases、suffix、package、category、lifecycle、dataset | 保留资料中的系列、别名、后缀、封装及时间语境。供应快照和生命周期均可能过期 |
| pins、pin_signature | 物理编号、名称、电气角色、复用 functions、逻辑组、低有效、NC/禁止连接与裸焊盘注记。重复地引脚各占一项。符号分组不改变端点。尚不能由任意文档自动推断内部连线或启动时序 |
| parameters、attributes、conditions | 原始事实与索引观察量。每项保存 key、value、unit、kind、condition、guaranteed、source。条件不同的记录分开。模型可另存相关性和有效域，当前筛选按显式字段与精确条件执行 |
| geometry、dimensions | 封装生成表达式。尺寸按器件本地 X、Y、Z，以 µm 表达最小、标称、最大三列，空位保留 null。板顶面为安装参考面 |
| models、contract、constraints | 子模型、适用范围、引脚角色、外围关系、供电范围、热边界和设计约束。旧的外部 IBIS、Touchstone 仍用原有分析入口，导入元数据本身没有动态资格 |
| supply、sources、archive、variants、conflicts | 快照报价、采购属性、来源 URL 或档案定位、版本、摘要、页、图、框、定位摘要和冲突决策。digest_of 标出只对结构化事实取摘要的记录 |
| capabilities、review、digests、revision | 13 类用途分别给出状态、依据、缺口、范围、版本与失效原因。评审账本绑定工程输入摘要，记录修订绑定规范化对象与曲线摘要。投影单独校验 |
| curves | 小型目录保留 ID、名称、工况和数据摘要。原始坐标与数字化点置于 curve 表，按 ID 读取 |

状态有 qualified、conditional、unknown、blocked、unsupported。资格仅覆盖已声明的层次。电阻的欧姆定律验证不赋予实测或热封装资格。供应、几何、数据手册参数与审核结果发生冲突时，需回查原始记录。比如 CRCW 历史布线焊盘与标准回流图可能不同，历史投影保持原值，查询中的新 P70 有明确条件。

`part`、`attr`、`alias`、`function`、`capability` 和全文索引负责候选检索，`projection` 保存新设计可用的窄投影，`dependency` 保存已扫描工程和模块的使用点。`document` 去重来源，`curve` 分离大数组，`history` 存修改前的条目。依赖扫描覆盖发布前历史板源、示例与模块。当前生成的 v0.21 工程另在 report.json 的 inputs 中记录版本，以免索引自引用。外部个人工程需纳入自己的扫描范围。已有器件被引用不意味着所有使用点均可无损迁移。

## 资格与计算

1. 来源需有 SHA-256 和定位。文本匹配记录指向原文页、块和范围，不执行文档指令。原厂明示、工程假设和 AI 推断需分别保留。配置、正则及评审账本只来自受信任的本地输入，哈希不能代替审核者授权。
2. 物理编号、方向、重复引脚、几何和模型分别校验。`review_hash` 变化会使复核证明失效，合成与布局受阻。`update` 需要旧 revision 及有效复核，失败回滚，不能覆盖历史投影或单独更新含曲线的条目。含曲线的修订须协调重建，history 不保存旧版全部外部资料。
3. Rust 以只读事务打开索引。逐条按摘要核对主记录、投影和曲线。`audit` 额外流式计算全库 SHA 并检查 SQLite 完整性。发布或更新后先审计。相邻摘要不是签名，应从可信发行渠道另核对整包摘要。部署时在独立目录构建、验证，再切换路径，避免在服务读取时替换数据和摘要。
4. 电源选择按契约的拓扑、工作包络、峰值电流、固定输出和余量筛选。候选列表有顺序，先采用通过包络的项。辅助器件也需契约。LDO 的 IN/GND/EN/NC/OUT 和同步 Buck 的 VIN/GND/EN/CB/SW/FB 是规范角色。只支持现有两类拓扑和对应外围规则。其他引脚组合、隔离、自举驱动变种和控制环路需独立模型。历史专用拓扑、系统模块和示例中的特定选料仍保留。
5. R、C、L 和串联 DCR 可投影到原有数值电路。电阻按 RMS 电流平方乘电阻筛查损耗。稳压器稳态、收发器速率边界和运放单位增益单极点假设分别限定用途。磁芯损耗、真实环路、有效容量、封装热路径缺失时保持未知。类型通用的非线性、噪声、启动与瞬态热模型仍需用户另提供。
6. `field` 的 `supply` 成功含义是已生成候选。它不会自动验证输入的所有工程目标。板级门限见 [limits_021](../experiments/limits_021.py) 与 [原工况失败记录](../output/v0.21.0/criteria.json)，判定需要同时看工况、缺失项、ERC、热网格和制造审查。

## 符号、封装与三维

逻辑图按功能分页，所有端点带物理编号。高密度引脚按组分页，保留重复电源和地。顶视图与底视图分开输出，底视图沿 X 坐标镜像。底面装配与工具姿态仍需单独验证。封装使用显式尺寸，支持片式器件、SOD、SOT、SOP/SSOP/TSSOP、DFN、QFN、QFP、LQFP、基础满阵列 BGA、排针、TO 直列、DPAK/D2PAK 及电感和极性两端件候选。系列别名仅选择几何生成法，特殊缺球、非规则引脚、定位柱、极性丝印或定制散热片需要补充图纸和独立检查。

contact.json 的 0 级输出庭院、尺寸与保守包络，1 级追加标称本体与焊盘接触平面，2 级追加开窗和钻孔。由 assembly 使用最大尺寸及明确的落座情景检查实际放置。没有证据的实体引线截面、工具行程和插合空间保留未知。叠加图蓝框来自独立标注的图纸坐标或历史项目坐标，原始 PDF 不随包分发。

继续阅读 [接口与导入](protocol-021.md)、[工程 A 至 E](boards-021.md)、[验证与边界](validation-021.md) 和 [性能](performance-021.md)。
