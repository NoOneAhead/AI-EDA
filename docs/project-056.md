# 0.56 · 分段扩铜、局部热网格与替代电源搜索

[冻结合同](acceptance-v1.md) · [同一修订的验收](validation-056.md) · [原题入口](../examples/acceptance/hardware-project.json)

## 可执行入口

在仓库根目录用 `dist/aieda.exe hdi examples/acceptance/hardware-project.json --out build/controller56` 从中文原始输入生成审查包。使用未占用的输出目录。独立评分另从最终回执重读，检查输入、BOM、网表、板和走线的一致性。下例依次从同一份 `source.json` 派生三个查询。单独运行 Python 示例需先完成上面的生成，使用标准库即可。

~~~python
import json
import subprocess
from pathlib import Path

raw = Path("build/controller56/source.json").read_bytes()
board = json.loads(raw)

def query(op, **fields):
    payload = json.dumps(dict(op=op, **fields), ensure_ascii=False).encode()
    return json.loads(subprocess.check_output(["dist/aieda.exe", "hdi", "-"], input=payload))

alt = query("mcu_supply_trials", source_json=raw.decode("utf-8"), place_and_route=True)
print(alt["source_sha256"], alt["eligible_count"], [r["status"] for r in alt["layout"]])
config = board["timing"]["conditions"]
clock = query("clock_margin", contract=True,
              design={k: board[k] for k in ("key", "board", "schematic", "routes")},
              shunt_pair=dict(skew_pf=1, mutual_max_pf=3, assumed_gm_max_ms=10,
                              assumed_rf_min_ohm=200000),
              **{k: config[k] for k in ("anchor", "er", "ambient_c", "test", "bus_pf")})
print(clock["decision"], clock["current"], clock["proposal"])
case = max(board["physical"]["cases"], key=lambda v: sum(v["conditions"]["watts"].values()))
heat = query("rail_audit", board=board["board"], routes=board["routes"],
             conditions=dict(case["conditions"], heat_model="refined", h_w_m2k=7,
                             pitch_um=500, plane_refinement=1))
print(heat["converged"], heat["max_rise_k"], heat["balance_w"], heat["refined"]["cells"])
~~~

保留原文件字节以复算 SHA-256。重新序列化浮点数可能改变文本，`parsed_sha256` 与 `source_sha256` 分列。局部分析可按需要求 `detail`。替换方案不覆写设计。新增的温升、寄生及器件压力条件不计作已知工作上限。

## 主设计的分段扩铜

[扩铜器](../src/hdi/carrier/thermal_repair/flare.rs)从已收敛的热源和过孔支路中筛选能拓宽的直段。沿原中心线分片，保持端点、方向、连续性和孔位，以铜方块数减少量和热源功率安排试算顺序。每条原段最多 64 步，增宽步长 10 µm，一轮最多试 12 次，修改最多 4 处。受控供电端和冻结区域受保护。原本分离的同网铜也检查间隙，遇到第三块铜遮挡可能保守拒绝。实际外层铜和开窗另行回读。

[调用方](../src/hdi/carrier/project/reinforce.rs)保留原线路，在允许温升剩余不足 10% 时才尝试扩铜。这个阈值只用于触发搜索。原判据不变。先看供电端序及新热解是否改善，再做外层铜平衡。最后重算板键、线路、连通、电源宽度、旁路、双网格电源和弱换热热响应，记录回退所需的原始走线。单独验证制造和探针，不把均铜前后的证据拼接计分。

## 过孔附近的热网络

`rail_audit` 支持 `conditions.heat_model="refined"`。[分区](../src/hdi/physics/sheet/refined/grid.rs)和[热传递](../src/hdi/physics/sheet/refined.rs)分离，复用已有电气离散。局部热单元按孔壁和空腔相交面积处理。网格面共享边建立导热支路。传递热功率和回取温度使用相同的权重，热点取细网格场值，检查总热量、孔壁面积、细网格索引和坐标。最多 300000 个热节点。仅处理连续空心通孔，不支持盲埋、填孔、盖帽、去非功能盘和背钻等结构。用独立小板逐场复核，不能从小板的离散误差推断整板物理精度。

另从板面网格采样器件覆盖区。板面峰值、局部空气温度和器件结温分别记录。没有对流场、接触热阻及器件模型时，局部空气和结温无证据。保留原分片、点热源、焊盘面积投影及额外换热边界的矛盾，不能依靠选择单个模型消除超限。

## 电路与外设

- [供电库](../library/mcu_fit56/parts.json)中登记替换选项、物理引脚组、焊盘和额定条件。[物理源端登记](../library/hdi/source_banks.json)限制同一器件的并接输出。编译 PCB 时校验料号、来源、封装散列、完整输出脚和同网绑定。两个独立的稳压器不能因此短接。独立供电分析仍需刻画各触点间的分流。
- [搜索器](../src/hdi/carrier/supply/fit.rs)检查原供电结构和各触点，按域枚举可选输出电容，重建完整引脚分区与限制，尝试新摆位、旁路、扇出及测试接入。所有实体输出脚都要求独立验证去耦连接。未打通时保留断网、搜索消耗和超长旁路记录。几何完成时也要另做电气、热与制造审查。原厂 [LT3062 资料第 10 页](https://www.analog.com/media/en/technical-documentation/data-sheets/3062fa.pdf#page=10)还要求裸焊盘与地脚直接连接。0.56 尚未证明。
- [漏电与运行负载](mcu-leakage-056.md)、[排针配合与接触约束](m20-interface-056.md)分别核算。绝缘试验的漏电不能当作全温工作保证。复位、启动、按键及外部端口的静态测试保留适用工况。
- [时钟与总线](clock-service-056.md)对晶体两侧电容进行有序搜索，另列频偏、驱动和有限边沿。寄生、跨导与反馈电阻沿用明确声明的条件。候选可能改善负载匹配同时降低增益下界。没有足够证据时不改 BOM。误差区间用有理数运算并向外包络，不能因为浮点舍入消失而获得通过。

[控制器复核](../experiments/controller_056.py)每次重新计算独立证据，校验软件摘要、板修订、源文件和路由，再由[合同执行器](../experiments/contract_053.py)合并。新诊断不直接提升缺证据的门槛。运行时无需第三方 EDA 后端。独立的数值与制造复验需要开发环境的验证库。
