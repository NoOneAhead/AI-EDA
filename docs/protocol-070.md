# 物理查询、候选与回放协议

CLI 在 `field JSON` 上运行板外试件，`physics FILE JSON [--variant N]` 会先求解并验证板。板文件可用 `-` 走标准输入。MCP 仍有六个工具。已有会话先 `eval` 加载源文本，再以 `inspect`、`topic=physics` 发送相同的 `query`。以下片段适用于支持原生命令 JSON 引号的 PowerShell 7.3+。

```powershell
$exe = '.\dist\aieda.exe'
& $exe field '{"op":"materials","material":"copper","property":"k"}'
& $exe field '{"op":"impedance","height_um":200,"width_um":400,"copper_um":40,"er":4.2,"level":1}'
& $exe field '{"op":"sheet","nx":400,"ny":250,"width_mm":40,"height_mm":25,"thickness_um":35,"amps":1}'
& $exe physics examples/distribution.board '{"op":"ir","net":"BUS","detail":true,"plating_um":20}'
& $exe physics examples/f405.board '{"op":"impedance","net":"DM","layers":[1,6],"widths_um":[200,220,250],"gaps_um":[200,300,400],"target_ohm":90,"tolerance_ohm":3,"corners":[{"er":4},{"height_um":160}]}'
& $exe physics examples/f405.board '{"op":"pair","net":"DM","driver_ohm":25,"load_ohm":100000,"load_f":5e-12,"swing_v":3.3,"rise_s":1e-9,"gap_um":300,"plating_um":20,"terms_ohm":[0,22,33]}'
& $exe physics examples/f405.board '{"op":"return_path","net":"SCK"}'
```

## 一次调用产生候选

以下是 `tools/call` 的参数对象。先加载 `examples/distribution.board`。供电电压、负载与负载端子需要明确指定。观察单负载与验收板六路同时工作会得到不同指标。

```json
{
  "name": "inspect",
  "arguments": {
    "topic": "physics",
    "query": {
      "op": "physical_optimize",
      "class": "rail",
      "widths_um": [300, 400, 500],
      "freeze": ["J1","J2"],
      "objectives": ["max_drop_v", "loss_w", "via_count"],
      "analysis": {
        "op": "power", "temp_c": 25, "plating_um": 20,
        "rails": [{
          "source": "J1.1", "return": "J1.2", "volts": 1.65,
          "loads": [{"pin":"R1.1","return":"R1.2","amps":0.05}]
        }],
        "limits": {"max_drop_v":{"max":0.001}, "min_load_v":{"min":1.649}}
      },
      "electrical": {"op":"dc","select":["v:BUS"]},
      "source": true
    }
  }
}
```

`physical_check` 对现状使用同一 `analysis`。`physical_optimize` 限制为原板外最多 32 个候选，目标最多 8 个。字符串目标默认最小化，`{"metric":"min_load_v","maximize":true}` 最大化，`{"metric":"diff_ohm","target":90}` 最小化绝对偏离。按目标顺序从可行方案中选择字典序最小者，另给 `pareto`。0 号是原板。`limits` 支持对结果中的标量给 `min` 和 `max`，缺失指标为未知。硬门限应写在 `analysis.limits`，使它参与逐候选筛选。

`candidates` 可列出以下修改。每个方案都从同一原板生成，返回 `committed:false`。支持的变量以这些入口为准。

- `patch` 修改 DSL 赋值右侧，`edits` 单独使用原有语义编辑。`variant` 切换策略。`replace` 是含 `old`、`new` 的唯一物理指令行替换，支持 `layer`、`dielectric`、`class`、`zone`、`path`、`stitch`、`keepout pour`。`insert` 可以添加后四类指令。
- `freeze` 冻结器件，`freeze_nets` 保护网络铜形状和堆叠。候选需通过板级求解，原始最小线宽及间距不可下调。默认检查 ERC，可用 `electrical` 指定附加电路计算。`unknown`、`fail`、`unconverged` 不能入选。`source:true` 返回可另存的最佳源文。提交使用独立的 `eval` 或现有分支事务。
- `detail:true` 返回原始请求、逐候选物理、电气结果以及失败原因，`affected` 是变化的几何网络。堆叠修改保守影响所有网络。几何变化后确定性重建，不能推断所有候选都享受增量加速。

## 操作索引

| op | 主要字段 | 计算内容 |
|---|---|---|
| `materials`、`ir` | `library`、`property`、`material` 或 `net` | [材料和几何视图](ir-070.md) |
| `bars`、`barrel` | `branches` 含 `length_um` 及宽厚或成品孔径、镀厚 | 并联 R 与电流比例 |
| `sheet`、`plate`、`network` | 见 [标准试件输入](../output/v0.7.0/oracle.json) | 铜面、平板或热阻网络。槽坐标为半开网格范围 |
| `impedance` | `height_um`、`width_um`、`copper_um`、`er`，可选 `gap_um`、`upper_um`、`coplanar_um` | 外层、双参考面、偏置、边耦合及共面截面。`layer` 或 `layers` 从实板取叠层 |
| `power` | `rails`、`temp_c`、`plating_um` | 正负端口、压降、面电流、损耗、热点及守恒 |
| `reduce` | `ports`、`plating_um`，可加 `extra` 和 `analysis` | 同网多端口电导消元与支路复算 |
| `extract` | `net`、`from`、`to`、`frequency_hz`、`sections` | 中心线分支、RLGC、延迟与 π 链 |
| `annotate` | `links`、`bind`、`gbw_hz`、`analysis` | [板级回填样例](../output/v0.7.0/analog-models.json) |
| `pdn` | 单负载 `rails`、`source_model`、`loop_h`、`mount_h_m`、`caps` | `port` 取 `load` 或 `source`。`start_hz`、`stop_hz`、`points` 扫频，`transient` 指定脉冲、步长、终值 `final_a` 和探针 |
| `signal`、`pair` | 显式驱动与接收、摆幅、边沿、端接列表，`pair` 需硬差分声明和代表性边隙 | `falling:true` 指定下降沿，`rise_s` 表示输入斜坡全长。可指定 `mate_from` 和 `mate_to` |
| `coupling`、`return_path` | 耦合需 `rise_s`、`swing_v`，可选 `screen` 限定计算对数。回流可选网名 | 近远端筛选、几何中断定位与绕行估计 |
| `thermal`、`coupled` | `watts`、`ambient_c`、`h_w_m2k`、`plating_um`、可选 `fixed`、`package`。反馈要求 `rails` | `thermal_um`、`raster_um`、`rounds`、`damping`、`tol_k`、`tol_a` |
| `batch` | `cases` 为 1 至 32 个非嵌套分析，不含优化 | 共享缓存，逐项带状态和追溯摘要 |

## 成本和证据

`power` 的 `pitch_um` 为偶数 10 至 500，`block` 为 1、2、4、8、16 或 32。`refine_um:[[x,y]]` 指定局部细化坐标。`field:true` 才发送空间数据，`layer` 与 `region_um:[x0,y0,x1,y1]` 只裁剪 PI、热场输出。物理边界不随显示区域变化。`matrix:true` 请求稀疏系统或导纳表，`waveform:true` 请求动态曲线，`circuit:true` 请求相应等效电路。`detail:true` 可查看端接候选、各端子、贡献项和热历史。避免默认将这些数据送入模型。

`computed` 表示所请求的模型已完成，`pass` 仅覆盖指定检查，`candidate` 表示尚未提交。检查 `status`、`constraints`、`checks`、`scope` 和 `numeric`，不能只读退出码。`E_MISSING` 需补充输入，`E_MESH` 应细化接点，`E_SINGULAR` 应检查浮置域，`E_CONVERGE`、`E_RESIDUAL` 需检查边界、步长与数值预算。`compute_us` 不含 CLI 启动和建板，在 MCP 上另有 `us`。核验版本及工况使用 `trace`。批量请求、详细结果、候选源文和复杂输出不承诺小于 2 KiB。

## 按需生成图形

`python -I -S experiments/views_070.py dist/aieda.exe output/v0.7.0 build/views` 使用 Python 标准库和已验证的输入重画八张 SVG。物理分析本身只需便携程序及库。生成器亦可直接作为读取这些 JSON 字段的客户端范例。
