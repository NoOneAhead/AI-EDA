# 双总线载板的降压重构与热复算

## 使用入口

以现有中文需求、尺寸和层数调用 `hardware_brief`，显式设置 `stage=review`、`recover=true`。主结果继续记录原始 LDO 供电方案和失败项。另一个 `recovery` 字段给出搜索结论。要求独立审查且不带 `--out`、`portfolio` 或人工指定的修订。缺省请求不增加候选开销。原始方案未触发热筛查失败时返回 `no_thermal_trigger`。

```python
import json
from pathlib import Path
import subprocess

card = next(v for v in json.loads(Path("examples/acceptance/public.json").read_bytes())["projects"] if v["id"] == 6)
q = dict(op="hardware_brief", stage="review", detail=True, recover=True,
         text=card["requirement"], size_mm=card["size_mm"], layers=card["layers"])
p = subprocess.run(["aieda", "hdi", "-"], input=json.dumps(q).encode(), capture_output=True)
r = json.loads(p.stdout)
if r.get("recovery", {}).get("conditional_screen"):
    chosen = r["recovery"]["candidate"]
    Path("candidate.source.json").write_text(json.dumps(chosen["source"]), encoding="utf-8")
```

`detail=true` 时，`recovery.history` 保存逐案输入、耗时、布局布线尝试、补点前温升、补点后工况及拒绝原因。候选 `source` 是可编辑的 `can485_design` 输入。运行后可用 `power_access`、`repair=true`、`detail=true` 对其 `solution.board` 和 `solution.routes` 补点，再用 `rail_audit` 对该版板和线、各个 `conditions` 单独复算。详细候选的 `design`、`access`、`sensitivity`、`stress`、`limits` 分别对应上述生成、探点、效率扫点、热压力与额定比较数据。候选直接按原理图生成，未把原板的 PCB 结果当作放行凭证。

## 设计与门限

- 以已有双总线综合器构建 TPS62172 固定 3.3 V 方案。变换限于稳压器、输入输出旁路和新增电感。冷验载板其他 BOM、功能端口、接地、常态接收、两路独立可移除 120 Ω 端接以及通信速率不变。反馈引脚 6 就近接 COUT.1，1、4、5 回 EP，7 接电感，PG 未接。VOS 压差、纹波和控制环稳定性仍未知。
- `package_revisions` 使用已有签名登记流程换入 TCAN332DR 原厂 D0008A 修订，最大包络 6200 × 5010 × 1760 µm，旧输入继续走历史库。新卡 UC.1 按输入引脚核验。登记冲突或设备不可核验时拒绝。当前只在该器件有唯一可用修订时自动选定。
- `converter_outer_um` 仅对启用局部取样的降压候选有效。保持 1.6 mm 板厚、四张 35 µm 铜、层序及 150/150 µm 设计规则。按原 180/1100/180 与既有 70/1320/70 两个离散介质方案依次生成，首个通过全部工况的方案才可进入候选。各自沿用原 120 万布局预算、32,000 每网和 350,000 整板路由预算。逐案耗时和实际展开量保留在历史中。未宣称该叠层可直接下单。
- 保留 5 V ±5%、CAN 60 mA、RS-485 50 mA、45 °C、10 W/(m²·K)、30 K 板温升和 3% 压降。旧比较项沿用 5.25 V、输出上界计热和下界验压、按全焊盘分摊原模型。首轮在补点前检查原有场与电热门限，再核查补点后的 90%、85%、80% 假设。三者均为灵敏度试验，效率没有原厂保证下界。
- 新压力项选最低 4.75 V 输入、最大初始输出 3.432 V、80% 效率。两 TX 吸流时分别追加 0.74167 mA，经实际拉阻供电脚与逻辑连接器地端计算。DIR 高电平的 2.545 mW 电阻热来自外部控制端。原 110 mA 不减。两个收发器热量仅分给已接脚，空脚不分热。转换级全部损耗集中在 EP，已含电感电容损耗。使用相同直流电流，将铜压降从 3.1845 V 下界扣除并和器件限值比较，这只是静态裕量。
- 按实际输入引脚电压更新输入电流，输入功率目标为输出端总电流乘 3.432 V 再除效率。器件功率取实际端压与电流乘积。转换损耗仅计一次。外部 DIR 与输入端功率之和扣去器件热和铜损，误差、转换端口功率偏差及每路器件热修正均需不超过 0.1 µW，5 次上限。动态电流、开关节点、驱动信号线损耗、外部负载的能量传输未闭合。
- 电阻按 20 °C 到允许环境上界加温升的 55 K 扰动，初始公差与温漂相乘。两 DIR 输入各 2 µA 泄漏导致低电平约 19.09 mV。端接元件 119.715 至 120.285 Ω，至输入容差尚余 0.915 Ω，未包含实际跳帽和铜。历史 0.52 W 仅对应增强额定模式，不能视为普通模式功率。普通模式降额、短接件与实际端接发热另查器件复核。没有将 60 mA 静态显性等同连续动态负载。

## 公开板筛查结果

原 LDO 设计补点后温升约 61.028 K。原 v0.42 的 85% 直连条件 30.00475 K 失败保留。下表是修订封装、局部反馈和补点后，以原分摊方式计算的结果。

| 介质 µm | 90% | 85% | 80% | 决定 |
| --- | ---: | ---: | ---: | --- |
| 180/1100/180 | 29.5303 K | 29.99985 K | 30.5281 K | 拒绝，85% 亦无可用数值余量 |
| 70/1320/70 | 19.7480 K | 20.2195 K | 20.7499 K | 进入附加压力复核 |

第二组 21 件、15 网、三个专用探点。压力项点热源网格 500 和 250 µm 分别为 23.393 和 24.605 K。500 µm 有限面积热源为 17.620 K。三组源端能量残差绝对值均小于 0.1 nW，转换器输入裕量大于 315 mV，初始逻辑供电静态最小裕量约 169 mV。热源模型差异大，网格未定标。工艺、信号完整性、完整动态电流、结温、接线及实物都未验证。只返回 `conditional_screen=true`，`accepted`、`qualified` 和 `adopted` 均为假，原案不被改写。

仓库根运行 `python experiments/carrier_recovery_047.py --exe <aieda.exe> --out <新目录> --short`。脚本读取公开中文输入，独立进程重跑所选方案和电热工况，重读制造文件并注入异常。需保留 v0.42 转换效率报告及独立 CAM 解析环境。省略 `--short` 可跳过第二次精简返回的新搜索。测试导出的制造资料仅供回读。
