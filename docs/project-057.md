# 0.57 · 多触点电源重布与热流驱动的局部细化

[原始需求](../examples/acceptance/hardware-project.json) · [冻结合同](acceptance-v1.md) · [工程复验](validation-057.md) · [上版](project-056.md)

## 从需求到新候选

解压 Windows 便携包，在包根目录用 `dist/aieda.exe hdi examples/acceptance/hardware-project.json --out build/controller57` 生成首板。输出目录应当是新路径。下例通过标准输入发送 JSON，保留 `source.json` 原始字节对应的字符串。程序自行选择需要移动的器件和重新布线的路径。完整铜形只在请求 detail 时用于复算。

~~~python
import json
from pathlib import Path
import subprocess

pkg = Path("build/controller57")
raw = (pkg / "source.json").read_bytes()
design = json.loads(raw)

def query(op, **fields):
    request = json.dumps(dict(op=op, **fields), ensure_ascii=False).encode()
    return json.loads(subprocess.check_output(
        ["dist/aieda.exe", "hdi", "-"], input=request))

trial = query("mcu_supply_trials", source_json=raw.decode(),
              place_and_route=True, detail=True)
for layout in trial["layout"]:
    after = layout.get("repair", {})
    print(layout["status"], layout["adopted"], after.get("diagonal", {}).get("cost"))

pressure = max(design["physical"]["cases"],
               key=lambda row: sum(row["conditions"]["watts"].values()))
cfg = dict(pressure["conditions"], heat_model="refined", pitch_um=500,
           plane_refinement=1, h_w_m2k=7, flux_parents=386)
heat = query("rail_audit", board=design["board"], routes=design["routes"],
             conditions=cfg, detail=True)
print(heat["status"], heat["converged"], heat["max_rise_k"],
      heat["flux_refinement"].get("applied"))
~~~

### 供电搜索

1. 用器件书、源板、实装物料和电容配置构造独立候选。每个域分别登记全部实体输入和输出脚，检查每脚对应的旁路端及网络。实际板的极性、固定端、铜和探针不得从另一候选借用。
2. 先试已有位姿。若有供电脚不能在规定旁路长度内引出，检查给定网格上相邻 ±8 步的位姿。每次尝试计入预算。对每个引出检查焊盘障碍、正交及斜线段和长度，仅用于淘汰明显不利的位姿。候选仍要实际布线、核对旁路和探测空间。看似独立可引出的端口可能在联合布线时互相阻挡。
3. 对同一器件的 EP 和地脚，先尝试短接并保留各自的回流孔。对同一电源域的多个输出脚，先为受控电源端预留入口。同网的起步例外只适用于共享旁路的局部引出。由独立复核器逐一移除受控电源焊盘，检查其他 MCU 正电源脚能否从任一实际输出绕过该端。固定温度、电阻为正、负载不倒灌时，该结构能给出电位次序。封装内部行为、上电瞬态和稳压精度仍单独判定。
4. 对斜线和直线形成的小铜缝，沿直边裁剪候选区，检查斜线两端及相邻平行段，限额搜索开口和封闭区域。只在铜形未变时复用已拒绝区域。仅改变线宽，重验线间距、同网缝隙、连通、探针与工艺。预算耗尽或复验不通过时回退，保留尝试记录。它不保证能消除任意多边形铜缝。
5. `ROUTED_GEOMETRY_ONLY` 表示已布通。候选的 `repair.access` 含最终板和铜。需要重新提取矩阵并生成、回读同候选的制造文件，才有资格进入对应的合同项。当前 `adopted=false`。

[直流复核](../experiments/bank_pressure/README.md)记录成组并点、正导纳桥、分流端点、辅助电流和功率守恒的假设。两个稳压器的输入、输出各有两个触点。独立复核同时保留最差电位差、正向及反向电流与铜损，禁止在不同端点或不同板之间拼装工作状态。[联合热复核](branch-thermal-057.md)只覆盖声明的单触点承流压力。两个分析的假设和极值集合不同。

### 热流细化

在 `rail_audit` 的 `conditions` 中，`heat_model="refined"` 启用孔壁、热源和焊盘邻域细化。`flux_parents` 默认 0，正数表示额外父格的预算，上限 300000，实际还受网格容量限制。不能用于端口导出或其他热模型。

先收敛一遍基础局部网格。从相邻单元的导热量绝对值给两端分配权重，按面内父格跨层累积。排除已细化区域和微小背景量，以热流降序和稳定的索引顺序选取。细化时重新装配热网格，重新开始热迭代，保留同一电源网络。基础场未收敛、超域或没有可用预算时，回执给出是否实施和原因。采样的节点、热平衡、热点及迭代状态与基础场分开保留。该排序衡量传热强度，无法证明峰值误差的上界。

每个发布工况重新绑定源、端点、功耗、换热和网格。独立小板复算离散热场和选择顺序，整板核对首轮、次轮的摘要、误差、能量与热边界。替代板还逐步检查迭代序号、冷启动、阻尼、热量下界、最大温升和停止条件。若板面积为 A、两面换热系数为 h，则最高温升至少为 (总功耗 − 热平衡绝对残差)/(2hA)。适用条件是该模型的全部对外散热都经两面均匀对流。对实际机箱、插头或散热器需另建边界。

## 证据与适用范围

- 主板从 [分流与漏电](mcu-leakage-056.md)、[调试器](probe-057.md)、[输入限流](limiter-057.md)和[连接器](header-bank-057.md)分开评估。替换电容或排针后须重新证明额定、引脚、时序和装配。
- 时钟工具同时回放[历版证据](clock-replay-057.md)、[时钟含义](clock-semantics-057.md)、[主动时序](clock-topology-057.md)、[器件端外部时钟](clock-target-057.md)和[替代晶体](xtal-boundary-057.md)。硬件工作范围不能用典型值或理想计数替代。
- 汇总接口 `public_matrix_052.report(root, project, engine, generation=57)` 必须用在具有完整回归中间件的结果目录中。它根据所选代际重算合同，再核对设计、源、回执和走线。发布流程在同一进程复用独立复核结果。已归档的主板可用[独立复验命令](validation-057.md)重算，无需重新构建所有历史程序。
