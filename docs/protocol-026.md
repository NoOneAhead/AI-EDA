# 0.26　机器接口

沿用板源 DSL 和 `hdi`。PowerShell 在解压根目录执行 `& ./dist/aieda.exe hdi examples/field26/A.json`。`hdi -` 从标准输入读一个 UTF-8 JSON 对象。`text` 直接承载板源，可用 `board` 承载现有 HDI 工程。使用旧板源的 `part`、`device`、`layer`、`dielectric`、`net` 和 `class` 声明。物理条件和有方向的端口在同一个请求中给出，避免单独维护导出网表。旧版 `peec`、`pulse_mna`、`dpt`、`power_board`、`pulse_open` 和 `power_optimize` 保留。

| 操作 | 输入与作用 | 主要输出 |
|---|---|---|
| [distributed](../examples/field26/A.json) | `bars` 理想铜条，或板源加 `loops`、`reference` 和 `switch_net` | 摘要默认给 L00、R00、端口、单元数。`detail:true` 给 `l_h`、`r_ohm`、`mesh` 和频域记录 |
| [model_audit](../examples/field26/audit.json) | `mpn`，可选 `compact` | 审计、缺口、恢复条件，详细模式给封装。链接文件是原图标定表 |
| [dynamic_model / dpt](../examples/field26/B.json) | `compact` 取 legacy、graph 或 charge。`package_corner` 取 0、1、2，须有对应封装。`distributed:true` 在有板源时重提 | Qoss、Eoss、跨导，或双脉冲波形、能源账本和越限 |
| [robust](../examples/field26/C.json) | `candidates` 配对 `scenarios`，首行作标称，工况共享板几何 | 电气初筛 `nominal`、`robust`、`low_loss`、`low_bom`、`pareto`。每项为候选索引。`trials[i].worst` 为工况索引 |
| [three_phase](../examples/field26/D.json) | 3 个 `phases`，各含绕组 R/L、emf_v、开关网络、事件和物理端口。`monitor` 可选 | `peaks_v` 顺序为每相下、上管，`star_kcl_a`、`sampling`、`numeric`。详表列名随结果返回 |
| [thermal_network](../examples/field26/thermal.json) | 显式 `nodes`、`links`、`power`、`step_s` 和 `basis` | 各节点温度及能量残差。`switch_thermal` 继续支持已知恒定壳温的 Foster 计算 |
| [touchstone](../output/v0.26.0/A/order.json) | `field` 的旧接口，新增 2.0 两端口全矩阵子集 | 明确端口顺序，拒绝冲突。未实现任意 2.0 关键字和每端口不同参考阻抗 |

### 铜与频域

- `loops` 的每个 `kind` 唯一。`paths` 是同网焊盘对的有序列表，示例见 [F 板](../examples/field26/F.json)。求单个端口电压时保留完整回流。网格尺度 `mesh_um` 取 100–2500，孔壁 `sectors` 取 6–48，板级建议从 1050 μm、8 段开始。大算例的开角在 0.15–0.70 内选择。`radius_m` 在体模型拒绝。电源板材料缺失不得借半径调参补偿。
- `hz` 可为递增非负频率数组，或使用 `sweep` 的 `start_hz`、`end_hz` 和 `points`。`refinements` 最多四轮。`slab_um`、`shunt_f` 和 `shunt_s` 每端口各一个非负数。`network.rows` 的复数格式为 [实部,虚部]。`network.parts` 可直接放入 `pulse_mna`，另加外部源和端接。[可执行电路](../output/v0.26.0/A/realization.json)保存在 `deck` 字段。
- `current_map:true` 和 `observe_m` 都需要详细模式。`field_port` 从 0 起。坐标 m，输入板源依原有 mm/μm 语法。样本按 [位置,矢量] 返回。表面原点在第一铜层中心，向其余层为正。
- `thermal_network.links` 每项为 [节点 i,节点 j,K/W]。节点热容单位 J/K，环境边界 `boundary` 需要 `temp_c` 与 `k_w`。没有散热通道的分量拒绝求解。

### 三相与诊断

初始低侧接通。每相 `edges` 按时间列出 [原管关闭命令时刻,死区]，单位秒，逐次交替。空数组保持原态。驱动延迟和有限边沿另算。绑定低侧、上侧、驱动、低侧栅阻、测量芯片和分流器。高侧栅阻与新增滤波器值由声明式生成脚本同步，直接手改 BOM 时须对照请求。`monitor.corners` 是 ±误差符号和拾取比例，`filters` 为端口假设。变更硬件后应像 [pcb4](../output/v0.26.0/D/pcb4/0/request.json) 一样改板源并重提铜。

`sampling.filters[i].tests` 按角点、相号排列。`deadline.error_lsb` 是建立误差，`total_a` 是相对分流电流的总误差，`phase_error_a` 对照低侧导通时的负相电流。`first_window_s` 从最后一次接通算。`traces` 仅返回首个角点的基准与指定滤波器，`windows` 给出每次事件后首个满足连续长度的起点，null 表示没有足够的已验证窗口。

`ok` 按当前操作定义。波形可以收敛同时 `outside_rating=true`。`qualified` 始终不表示硬件通过。`numeric.rejected`、`max_row_residual`、`normalized_lte`、`all_state_lte_if_storage` 和 `E_STEP` 失败行用于定位。先看激励断点、浮动节点、支路方向和误差模式，再比较不同积分法。不要以隐式泄放、附加寄生或删除工况替代诊断。

### MCP 局部读取

通过已有 `inspect` 工具的 `topic=hdi` 调用。以下是同一会话内的 arguments。实际传入 `request` 时应用完整示例对象。默认只保留最近一次成功求值后的单个结果，含越限结果；失败不会替换旧对象。key 覆盖版本、请求及求解内容。不同版本的旧 key 不可复用。

```json
{"topic":"hdi","query":{"op":"study_open","request":{"op":"distributed","bars":[{"kind":"rail","segments":[{"line_m":[[0,0,0],[0.01,0,0]],"width_m":0.001,"thickness_m":0.00007}]}],"hz":[1000,1000000]}}}
```

取返回的 key，按 JSON Pointer 分页。以下请求中的 key 需替换为上一步返回值。

```json
{"topic":"hdi","query":{"op":"pulse_read","key":"KEY","view":"array","path":"/network/rows","offset":1,"limit":1}}
```

可用路径还包括 `/l_h`、`/samples/current_a_m2`、`/sampling/traces/0/windows`、`/sampling/filters/0/tests`、`/trials/7/sensitivity` 和 `/trials/7/rows`。`/sampling/traces/0/wave` 可配合 `from`、`to`、`stride` 和 `limit` 读取局部时间窗。页大小以行为单位，多端口整行及完整候选工况可能超过 2 KiB。一次读取一个数组元素起步。`study_open` 会在内存中保留详细结果，减少传输量不代表免除求解开销。
