# 制造配置、DFM 与公差

[工艺库](../library/process) 使用离线 JSON。`id`、`version`、`unit=um`、`source`、`limits` 和 `options` 是基本字段。`observed`、`revision`、`scope`、`status`、`notes` 记录来源和假设。可在查询中传完整对象并用 `profile_sha256` 固定按 serde_json 紧凑序列化的内容。可选 `expires` 与查询的 `as_of` 使用 ISO 日期。如未传日期，使用本次离线基线日 2026-12-13。过期检查需要显式维护有效期。没有自动抓取或实时更新。

## 来源与适用条件

conservative、economy、fine 是自定义工程假设，含示例生产费用。它们不代表任何厂商承诺。jlc 为 2026-12-13 核对的公开页面子集，页面未注明统一修订号。下面的映射对同一行所有参数共享页面、核对日和条件。厂商参数仅做标称筛查。后续应在下单前核对实际工厂、材料选项及报价单。

| 来源 | 参数组 | 解释与限制 |
|---|---|---|
| [JLCPCB PCB 加工能力](https://jlcpcb.com/capabilities/pcb-capabilities) | layers、min_size、max_size、thickness、copper、finish、multilayer | 常规 FR-4，双层常规外铜与多层条件分列，35/70 µm 为 1/2 oz 名义映射。只列选用子集，未列选项须另审 |
| 同一 PCB 页面，线路与焊盘 | width、gap、copper70、smd_gap、pth_ring、edge、inner_via、inner_pth、hole_cu、pth_cu | 1 oz 与 2 oz 分开，PTH 取绝对下限，外形按常规铣边。局部 BGA、线圈和同网线间距特例未建模 |
| 同一 PCB 页面，钻孔与槽孔 | via_ring、drill、npth、slot、plated_slot、pth_pitch、via_pitch | 过孔环取直径差的一半。0.15 mm 仅对应普通过孔孔径条件，不能推断任意孔的实际钻刀，薄板小孔特例排除。孔距按孔缘解释，混合孔型需复核 |
| 同一 PCB 页面，阻焊与丝印 | mask_bridge、mask_expand、silk_width、silk_height、silk_pad | 常规绿色和 1 oz 假设。阻焊桥受焊盘间距、颜色及补偿影响。没有据此确认实物残桥 |
| [SMT 能力](https://jlcpcb.com/capabilities/pcb-assembly-capabilities)、[拼板说明](https://jlcpcb.com/help/article/96-PCB-Panelization) | panel_max、rail、tooling、fid、route_gap | 经济型装配与工艺边的条件子集。外形、定位和铣刀仍需确认。双面装配超出该配置的经济型范围 |
| [V-Cut 公开说明](https://jlcpcb.com/blog/v-cut-panelization-standards) | vcut_edge、vcut_min、fid_edge | 直线贯通，留意板厚、分板线铜净空及基准点位置 |

从 `limits` 读取的线性最小值为 µm，`aspect_x100` 为厚径比上限乘 100，`area_ratio_ppm` 为钢网面积比乘一百万。`options` 中定义层数、板材厚度、铜厚、成品尺寸、表面处理、面板上限及加工方式。`multilayer` 对多层的部分值覆盖双层默认。空值触发未知，不能作为工艺合格证据。`propagate:true` 在布局布线前向规则和铜层传播线宽、间距、板边和装配间距的下限。查询其他配置只检查现板。

## 规则执行与证据

- DRC 负责设计合法性和全网连通。DFM 在制造图元上按层排序、包围盒初筛后计算距离，检查层别和铜厚线宽、异网间距、铜到外形与内孔、实际孔型、槽宽、孔径、孔距、孔铜、孔边、厚径比、名义孔环、过孔入焊盘、开窗间距和面板边界。Via in pad 需要另行确认填孔或塞孔工艺。
- `tools.json` 区分名义成品尺寸、明确指定的孔壁厚度及估算钻径。估算钻径为成品孔径加两倍孔壁厚度。未给镀层时不推算 PTH 钻刀。加工补偿和公差仍待厂家确认。JLC 的公差备注保留在配置中，没有作为实测漂移或实际最小残环使用。
- `dfm.json`、`dfa.json` 包含版本、来源、规则 ID、对象、网络、所在层、定位点、关联对象、实际值、要求、裕量与修复提示。定位点为关联图元锚点，非最近点坐标。二元距离取整向下，恰好达到下限为合法。上限转为负量比较。孔环按穿层焊盘分别计数，不能把违规记录数当作缺陷个数。
- error 阻断，warning 提请审查，unknown 表示缺少能力或资料，unsupported 表示超出能力。信息性说明由范围和工艺备注承载。缺项的统计与数值错误分别报告。`review_required` 仍需人和工厂复核。
- 尚无蚀刻后残铜集合的精确形态分析，孤岛、铜颈、同网铜屑及工具可达性只见已有区域检查和局部筛查。无法证明的项目保留未知。公差叠加、特殊阻抗生产保证、阻焊碎片、背钻和任意槽加工未放行。
