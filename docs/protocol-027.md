# v0.27 硬件系统与功率分析接口

无需插件或常驻后端。Windows 便携包在解压根目录使用以下命令。源码构建可改用 `target/release/aieda.exe`。所有 PWM、电流、负载和电压只表示离线边界。

```powershell
.\dist\aieda.exe -V
.\dist\aieda.exe hdi examples/system27/budget.json
.\dist\aieda.exe hdi examples/system27/assembly.json
.\dist\aieda.exe hdi examples/system27/A-three.json
.\dist\aieda.exe hdi examples/system27/field-pair.json
.\dist\aieda.exe hdi examples/system27/faults.json
```

`hdi -` 从标准输入接收同一 JSON DSL。`detail:false` 优先返回摘要。示例中部分请求故意开启详情以便复核。完整包另含 `output/v0.27.0` 下的实板输入，精简包只含当版 `examples/system27`、文档和运行库。

|操作|输入与决策|
|---|---|
|`hardware_budget`|`requirements, choices, minimize`。修改额定参数后重算所有关联预算。按 `rows[].fail` 定位失败，`pareto` 是预筛前沿|
|`hardware_system`|`boards, links, requirements`。以 `assembly.json` 创建系统、求解各板、检查契约。详情给出违规、载流与压降上界。将单板也放进 `boards` 并设 `links:[]` 可检查一体板|
|`hardware_synthesize`|`requirements, budget, variants:[{id,system}]`。从 `E/compile.json` 取 `request`。筛选已声明实现并布板，做局部设计修改时替换对应变体和显式独立契约。不能把预算前沿直接当成物理最优|
|`periodic`|`parts` 为原生 MNA 电路，或 `text` 加 `edges` 或 `phases` 绑定真实铜。见 `B/7/12/request.json` 及 `E/mid/56/2/request.json`。`pss` 控制周期映射，`method` 控制时间积分，两者分开。`monitor.samples_s` 为记录内的绝对秒，可声明多时刻|
|`fault_injection`|`chain.detectors` 及 `cases`，按 `rows[].id` 定位输入。`unknown` 必须阻断。`conditional` 只对声明的门限、延迟及能量包络有效|
|`axial`|`ports[].sections[]` 的宽、厚、圆孔内半径、位置和长度单位 m，频率 Hz。`rows[].z` 及 `currents` 为 [实部,虚部]。样例覆盖铜条、两导体、叠层、桶壁和投影|
|`dynamic_model`|按 `mpn`、`compact` 及 `bias_v` 请求多偏置电荷，见 `A/bias`。库文件以同名 SHA-256 校验。模型选项改变时要重算设计|
|`power_board`|输入三套 `thermal-request.json` 之一并加 `--out 新目录`，重新提取、求温度并输出 CAM。`revision` 关联物理报告|

## 会话读取

在既有 MCP 进程里调用 `tools/call`。工具名始终为 `inspect`，参数 `topic` 为 `hdi`，`query` 与 CLI 请求相同。例如在 Python MCP 客户端构造以下参数。

```python
import json
from pathlib import Path
q = json.loads(Path("examples/system27/A-three.json").read_bytes())
def args(query):
    return {"name":"inspect","arguments":{"topic":"hdi","query":query}}
open_call = args({"op":"study_open","request":q})
# 用上一步返回的 content[0].text 解码得到 key，复用同一进程
def pages(key):
    return [
        args({"op":"pulse_read","key":key,"view":"item","path":"/cycle/ledger/branches/H0"}),
        args({"op":"pulse_read","key":key,"view":"array","path":"/cycle/history","offset":0,"limit":1}),
        args({"op":"pulse_read","key":key,"view":"wave","offset":0,"stride":4,"limit":2}),
    ]
```

保留最近一次详细结果。键依赖引擎版本、展开请求和结果，包含计时的对象不能依赖跨会话键稳定。重新打开会替换原对象，过期键应重新求解。`item` 接受 JSON Pointer，序列化超过 1250 字节时改用细粒度字段或 `array`。分页按 `next` 继续，最多 1024 行。`from/to` 适用于时间轴。单行过大仍可能超过 2 KiB。

- 查询采样证据用 `/sampling/filters/0/tests/0/schedule/points`。检查低侧实际导通、ADC 保持、共模、误差及窗口，不可观测不作软件补偿。
- 查询保护或预算用 `/rows`。最坏项按余量或失效过滤，单个端点用 `/boards/0`。跨候选比较及热反馈重建见 `experiments/robust_027.py`。
- `status:error` 表示输入或算法错误，读取 `code,error,location,hint`。结构合法的失败工况也可能进程退出码为零，必须检查 `ok`、额定、采样、功率和 `qualified`。`E_STEP` 保留时间、行及误差，禁止用虚构旁路消除。
