# 0.60 · 从负载和热点到可复验的 PCB 修改

[验收结果](validation-060.md) · [判据](acceptance-v1.md) · [上一版物理模型](project-059.md)

## 从需求生成

Windows 便携包解压后，在根目录执行以下命令。输出目录须为新的路径。首条请求只含原始中文需求、公共条件和输出详细度。生成的工程不包含人工布点或布线。

~~~powershell
dist/aieda.exe hdi examples/acceptance/hardware-project.json --out build/controller60
python -B -c "from pathlib import Path; import json; p=Path('build/controller60'); (p/'trial.json').write_text(json.dumps(dict(op='control_header',source=json.loads((p/'source.json').read_bytes()),detail=True)),encoding='utf8')"
dist/aieda.exe hdi build/controller60/trial.json
~~~

第二条命令只用于生成详细查询，也可直接向引擎提供等价 JSON。Rust 运行时无需 Python。全流程自动重建和独立验收使用仓库中的验证脚本。查阅 [首板包](../output/v0.60.0/project60/cold/initial/package/receipt.json) 时，以同一板源和同一路由为准。通过一个候选的检查不能填入另一个候选的验收表。

## 识别和迁移被动控制支路

[电路识别](../src/hdi/carrier/strap.rs)对照原理图、BOM、器件封装端子、引脚功能与实际绑定消解别名。检查双端无源件、偏置电源、开关触点、串联电阻、公共回流和未使用的排针端子，保留 SWDIO、SWCLK、参考及地。新增接口限于所识别的电路族，拒绝不完整或冲突的网络。任意外接线的电压和责任边界仍需另外确认。

[候选搜索](../src/hdi/carrier/control_route.rs)同时比较保留限流和减少器件的接法，在受影响的局部搜索姿态与走线，校验保留的完整网络，检查接入、电源及旁路。每次尝试都计入搜索记录。原生 `hardware_project` 回复中的 `control_alternatives` 只返回有限的候选摘要。详细的 `control_header` 查询可读取编辑与路线。独立控制器按连接、电流限制和代价[筛选候选](../experiments/control_decision_060.py)，逐一核对焊盘和铜图，再作物理复验。保留串阻的外部控制仍需验证连接器配合、回流、信号电平、瞬态、操作寿命和用户可访问性。[装配条件](connector-060.md)另列。

## 从静态支路重新计算发热

`rail_audit` 新增顶层可选字段 `feedback`。[请求示例](../output/v0.60.0/project60/physical/controls/feedback/parent/6/request.json)使用 `slices`，固定注入 `watts` 为空，按负载顺序提交模型。每个 `sink` 必须与正端和回流端一致。不能与表面细分请求、另一个端口工况或矩阵导出混用。旧的指定负载和功耗路径保留。

|支路类型|工作点与热源|
|---|---|
|device|以给定电流和当前端压计算损耗，热量送到指定位置|
|series|用串联电阻和可选压降或单调分段线性二极管曲线求电流，分别分配损耗。超出曲线直接停止|
|external|分离板内损耗和外供功率，外部负载功率不在板上重复发热|
|linear|使用实际输出域的电流、输出功率和静态接地电流，按能量差计算稳压器损耗|

[电热循环](../src/hdi/physics/rail/feedback.rs)在同一份网络上更新支路工作点、铜温及导体电阻。[独立复核](../experiments/feedback_power_060.py)核对端子关联、工作点和功率去向。电压用 V、电流用 A、电阻用 Ω、功率用 W。模型不含稳压器环路、动态电流波形、结温或量产分布。使用的输入电流、LED 曲线和热源分配有工况限制。即使收敛也不能据此认定实际最大电流或证明稳定性。[离散误差](thermal-bound-060.md)与[稳压器选型限制](rail-alternatives-060.md)分别说明。

## 从热点修改铜形

[独立请求示例](../output/v0.60.0/project60/physical/controls/spread/parent/request.json)可直接传给 `hdi`。输入包含原工程的 `board`、`routes`、`bypass`、`conditions`、递增的 `pitches_um`、`evaluations` 和可选的 `detail`。最多 4 个不同的网格间距，每个 100–1500 µm 且整除板框长宽。首档与工况相同，采用 slices 和一级平面细化。求解次数预算为 1–12，覆盖失败和重新求解。使用 `detail=true` 可取回各步记录和最后的铜线。

1. 从声明的工况选择总热输入最大的一项，保留原来全部条件。附加较弱的散热边界只用于灵敏度检查。
2. [热场检查](../src/hdi/carrier/thermal_repair/spread.rs)核对板标识、实际间距、收敛性和热量残差。只有符合条件的表层超限才生成几何建议。优先交换末端拐角，再评估焊盘附近的同中线加宽和偏移。保留孔位、保护网络和旁路要求。
3. 每次改铜重查连通、供电、旁路和狭缝，从最细一档重新开始。最多两次修订。用尽预算或无合法修改时保留失败记录。最后三次通过必须来自完全相同的铜。
4. [独立重放](../experiments/spread_replay_060.py)按热点和原始路线复核变化，逐步冷算，核对热源和能量。[工程复查](../experiments/spread_study_060.py)重建电阻网络，回读 CAM，对照阻焊和钢网，追加网格与孔壁条件。固定热源下的线性方程残差界只对指定的离散问题有效。
5. 本版保留这些修改为分支，`adopted`、`qualified` 和 `measured` 均为假。多分辨率都达标仍需验证网格误差、环境与实际工作模式。原板超限完整保留在结果中。

## 时钟与应用边界

- [引脚适用性](clock-applicability-060.md)和[晶体动态反例](clock-hse-060.md)将拟合条件与器件保证分开。正弦周期解可以否定某项推断的充分性，不能证明实物一定发生该响应。
- [联合角点](clock-joint-060.md)、[分域](clock-split-060.md)、[主机条件](clock-host-060.md)、[有限边沿](clock-ramp-060.md)、[并联上拉](clock-shunt-060.md)、[可达性](clock-reachable-060.md)与[替代器件](clock-renesas-060.md)分别给出假设。理想计数、无源释放后的上界、带边沿的可实现速率和协议服务能力不可互相替代。
- 接口额定新增两项必要检查。触点、串阻及引脚压降必须相容，两路串口显式共用同一时钟时，其频率区间必须相交。缺失数据不会自动转成通过。
- [传输审查](../experiments/transport_060.py)从实际请求和回复重放局部修改、拒绝、撤销及失效范围。完整证据和机器摘要分别保存，回滚后仍核对源字节和回执。
