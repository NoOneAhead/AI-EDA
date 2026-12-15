# 从四层控制板复核电源端子与散热候选

[原始需求](../examples/acceptance/hardware-project.json) · [冻结合同](acceptance-v1.md) · [本轮结果](validation-058.md) · [上一轮用法](project-057.md)

在 Windows 便携包根目录执行 `dist/aieda.exe hdi examples/acceptance/hardware-project.json --out build/controller58`。请选择未使用的输出目录。保留原始 `source.json` 的字节。生成的回执列出每一份载荷的摘要，修改源、布线或物料后应另建候选并重算。

## 先取电源摘要，再决定是否展开矩阵

以下代码用 Python 标准库调用原生程序，在同一份板源上切换两种接触边界。取 75 ℃ 等温铜、500 和 400 µm 两个母网格，每个接触区沿每轴细化四倍。0.015 是本工程分配给局部路径的预算，原题全路径压降限制仍为 3%。

~~~python
from pathlib import Path
import json
import subprocess

source = json.loads(Path("build/controller58/source.json").read_bytes())
for h in (500, 400):
    for circle in (False, True):
        req = dict(op="rail_envelope", board=source["board"],
                   routes=source["routes"], domains=source["supply_audit"]["domains"],
                   copper_c=75.0, max_drop_fraction=0.015, pitch_um=h,
                   plane_refinement=4, contact_refine_max=5,
                   circular_land=circle, detail=True, matrices=False)
        p = subprocess.run(["dist/aieda.exe", "hdi", "-"],
                           input=json.dumps(req).encode(), capture_output=True)
        if p.returncode:
            raise RuntimeError(p.stdout[:400], p.stderr[:400])
        a = json.loads(p.stdout)
        print(h, circle, a["min_margin_mv"], a["contact_retries"],
              {k: v["residual_a"] for k, v in a["conductors"].items()})
~~~

默认接触将等势焊环内部的网格中心归并到同一电位。开启 `circular_land` 时，求中心连线与理想圆盘的交点，将穿入导体前的实际长度计入电阻。细化倍数必须大于一。两端均在圆外且接触弦可能横穿连线时，触发有限次细化或报告未解析接触。相邻异电位圆盘之间没有可用外部单元时拒绝推断。孔避空边界仍按阶梯处理，粗细交界仍采用两点通量。未校准接触电阻、铜厚、局部温度和蚀刻偏差。

需要导纳边及端口响应时设 `matrices=True`。超过 60000 个未知量的单网不导出完整矩阵。必须核查实际步距、细化次数、试算状态和端口集合。两个相邻网格接近只能说明离散解相近。判断哪一种更准确需要独立复算。

## 如何检查独立参考

1. 核对供电和回流引脚、使能端、额定工况与压力工况。源、地或端口编号发生变化时，拒绝沿用旧矩阵。用[均匀薄片](plate-058.md)核对解析解。
2. 对内层铜面分别构造内外多边形，用[电位能量与守恒电流](sheet-energy-058.md)给出片阻二次型的两侧估计。四档网格各自生成，禁止把旧档的两份端点换成同一份再用于收紧区间。
3. 在[端口归并](terminal-bounds-058.md)中独立拼接实际走线、孔壁和片阻。对压力传播同时保留无结构信息和使用割点证明的区间。只有严格无激励的单出口支路才能证明该项电流为零。另可[逐端子核对取流方向](sign-058.md)，或分析[正线顺序和本地回流反例](rail-topology-058.md)。
4. 逐档核对端子裕量、差值符号、负载角点与路径压降。数值误差以两端向外舍入，拒绝用显示精度作通过依据。1 µV 只用于选择进一步研究的细网格。当前结果没有替换原主板评级。

## 从热点到候选

`heat_branch` 接受同一候选的焊盘、走线、热点及冻结信息，搜索中段扩铜、侧向支路或两步组合。先核对热点确实落在声明的热源范围，再按支持数据选择修改轴。每次都查旁路长度、阻焊偏移、异网间距、平面开槽及原有冻结区。失败试验和拒绝原因留在结果中。详见[字段和边界](heat-branch-058.md)、[温升对照](thermal-sensitivity-058.md)、[散热面积及能量核对](film-058.md)与[稳压器工作条件](power-replay-058.md)。

四种替代供电设计各有自己的网络和工况。替代板即便能布通，也需独立证明电气、制造、工作电流和温升。未采纳的分支一直与原工程分开存放。

## 器件、时钟和接口

M02 按实装 BOM、物理端子与工况检查额定资料。M08 分开检查板上静态关系及外部接口条件。已知失败优先于缺项，未知外部参数保持未知。审查材料须与对应修订、来源和独立复核记录绑定。自报通过、合成输入、相同料号在其他电路的结论均不能代替这些证据。

- [时钟树与计数器](clock-tree-058.md)核查固定计数和时钟偏差的关系。
- [分布 RC 和上拉选择](clock-rc-058.md)保留原装阻值与同封装替代方案的供电代价。
- [外部晶体和旁路](clock-bypass-058.md)分别列出启动、驱动和负载限制。
- [接口矩阵](io-058.md)列出板上接触、对端电平、供电和时序条件。没有接入调试器或通电实测。

Rust 程序承担板生成和原生候选计算。独立数值对照、故障注入和历史验收脚本在源码仓库运行，所需的 Python 和第三方数学库无需随便携包部署。
