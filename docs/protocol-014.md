# 0.14 空间操作和装配协议

## 直接使用

在解压根目录执行。源代码构建的程序位于 `target/release/aieda.exe`。输入可为单个 JSON 对象、UTF-8 文件路径或 `-` 标准输入。路径相对于进程工作目录。下列示例均离线运行，写入操作须使用尚不存在的输出目录。

~~~powershell
$eda = ".\dist\aieda.exe"
& $eda assembly examples/assembly/check.json
& $eda assembly '{"op":"probe","design":"examples/assembly/edge.json","net":"GND"}'
& $eda assembly '{"op":"distance","design":"examples/assembly/edge.json","a":"pin/J1.1","b":"case/base"}'
& $eda assembly '{"op":"export","design":"examples/assembly/edge.json","out":"build/review-3d"}'
& $eda assembly examples/assembly/repair.json
& $eda assembly examples/assembly/poses.json
~~~

`edge.json` 是设计源，`check.json` 是引用它的请求。`status=fail` 和输入错误返回非零进程码，`unknown`、`unsupported`、`conflict`、`rejected` 都不代表通过。决策操作独立检查 `accepted`。输入故障返回 `code/error/hint`。装配规则问题返回对象、位置、实际间距、要求、公差、裕量、原因和处理建议。`unknown` 计入问题总数。

MCP 继续使用 `inspect`。同一进程 `open` 后可省略 `design`，`update` 只能编辑当前场景中显式创建的对象。示例为 tools/call 的 params。

~~~json
{"name":"inspect","arguments":{"topic":"assembly","query":{"op":"open","design":"examples/assembly/edge.json"}}}
~~~

后续传 `{"op":"motion","id":"insert/J1"}`。传 `revision` 可检测场景过期。`open` 固定加载时的快照，上游文件变化须重新打开。`update` 使用 `{"op":"update","revision":"返回的修订号","changes":{"guide":{"at":[1000,1500,1800]}},"commit":true}`。只有检查通过才替换会话状态，默认预览。此操作不写入板源。

## 字段约定

~~~json
{
  "unit":"um",
  "models":{"body":{"kind":"box","size":[4000,2500,1800]}},
  "objects":{
    "mount":{"role":"frame","at":[8000,5000,0],"rotation":90},
    "J1":{"model":"body","parent":"mount","at":[0,0,900],"tolerance":30,"role":"connector","source":"fixture A"},
    "rib":{"shape":{"kind":"cylinder","radius":500,"height":3500},"at":[14000,5000,1750],"role":"rib"}
  },
  "clearance":100,
  "frozen":["mount"],
  "constraints":{"normal":{"object":"J1","axis":[0,1,0],"local_axis":"x"},"roof":{"object":"J1","max_z":2300}},
  "relations":{"service":{"a":"J1","b":"rib","policy":"clearance","gap":500}},
  "motions":{"replace":{"object":"J1","from":[0,0,0],"to":[0,0,9000],"gap":100}},
  "sequence":["replace"]
}
~~~

`objects` 使用相对父级的 `at`、绕 Z 的标量角或三角向量 `rotation`、可选 `mirror:"xz"`。无父级时使用产品世界坐标。默认静态规则检查不同 owner 的非临时实体，零间隙允许接触，禁止穿透。`passive:true` 用于虚拟工具、探头及显示层，这些对象必须通过运动或显式关系检查。`seat` 表示基板上的预期贴合。不要给不属于同一装配单元的对象共用 owner。

| 功能 | 操作与输入 |
| --- | --- |
| 整板信息 | `summary` 给出含工具和公差的整体范围、最高本体或引脚、板尺寸及覆盖数。`source` 给出具体来源、安装高度、层叠、孔槽、开窗和夹具 |
| 定位 | `object id` 返回形状和变换。`objects region:[[xmin,ymin,zmin],[xmax,ymax,zmax]]` 按包围盒筛选，可加 `role` 和 `target`（ID、owner、位号或网络）。`view:full` 包含形状 |
| 查询间隙 | `distance a b`、`clearance id`、`near id radius`。`height point` 看沿 +Z 到首个障碍的净空，可用 `ignore` 排除起点所在板。`contains id point` 包含边界 |
| 坐标 | `transform_point id point` 返回正、逆变换。无设计时 `transform frames point` 或 `convert from to value`，单位支持 um、mm、m、mil、inch |
| 限位 | `constraints` 的每条记录指定 `object`，可用 `datum` 的世界原点对齐。`at`、`xy`、`max_size`、`min_z`、`max_z` 和 `axis` 可组合。轴向 allowance 是两个单位向量之差的范数，位置 allowance 是 µm。局部禁放和限高也可用固定实心限制体 |
| 配合 | `relations` 每对只设一条。`allow_intersection` 允许相交，`allow_contact` 允许贴合，`forbid` 禁止接触，`clearance` 为最小间距，`mate` 要求指定间距 |
| 运动 | `motion id` 或 `motion motion:{object,from,to}`。起止均为相对于原位的世界偏移。`also` 随动，`group:true` 按 owner，`contact` 允许贴合，`ignore` 排除已获许可的交叠。`sequence` 中后续 `install:true` 单元在安装前视为缺席，`after` 声明前置步骤。`probe net` 查询指定网络的所有探头 |
| 检查 | `check` 默认统计与首项。`view` 可用 `full`、`issues`、`motions`。列表 `offset` 从零起，`limit` 默认 10，上限 20000 |
| 截面与显示 | `section normal offset_um` 返回平面与三角面交线，可选 target。偏移对应单位法向量，共面三角形略过。`export out` 写入独立目录 |
| 比较 | `diff base candidate` 返回各实例变更类型、关系和运动、来源变更、复用和违规增减。对比实例改动可分页 |

## 由板生成装配体

`board` 接收已有 CAM 目录、放置好的 .board 路径或 `{"code":"板源"}`。参考[双面异形板](../examples/assembly/sense.json)、[工业板](../examples/assembly/edge.json)和[双层 MCU](../examples/assembly/mcu.json)。`dimensions` 可选 `max`、`nominal`、`min`，缺项会按可用典型、上限或下限回退，须检查原始三元组。声明工艺的 `seating.default` 为离板间距，位号设置优先。`placement_tolerance` 以各对象的各向同性平移包络计入。

`case.top/bottom/side/wall` 分别为板面以上净高、板底以下净深、板边余量和壁厚。外壳随板框外接矩形生成。圆形非金属化孔用于支撑柱和紧固件。`posts` 可按孔号另设轴心。`plug` 用于朝上的排针，`openings` 可按位号指定中心，false 表示封闭。重叠窗口默认报错，`combine_openings:true` 才允许外接矩形联合开孔。`probe` 用声明的直径、长度、行程、间距和盖合阶段生成测试工具。数值和配合假设见[工程记录](boards-014.md)。

## ECO 与搜索

- `base` 和 `candidate` 都能引用 JSON 文件或设计对象。通过 `summary` 取基准 `revision`。`eco` 需要 `reason`、`patch`、`allow`。路径遵循 JSON Pointer，斜杠转义为 `~1`。可增加 `deny`、`ranges`、`preconditions`。`frozen`、模型依据、公差、原有运动定义和规则受保护。
- [repair](../examples/assembly/repair.json) 使用 `variables`，每轴由 path 与 values 或 min/max/step 构成，cost 可逐值指定。`infer:true` 可推导壳体上下净高、已有 posts/openings 的基准位置或按依赖生成顺序。推导值需复验，不承诺全局最小。加 `view:"full"` 获取所有试验。加 `out` 保存判定与候选，原件不变。
- [merge](../examples/assembly/merge.json) 的 `a`、`b` 为分别从 base 导出的设计或 patch。两分支逐一检查，再合并和复验。此示例预期被拦截。
- [pcb_eco](../examples/assembly/pcb-eco.json) 输入锁定 job、与其匹配的 CAM 装配和 `orders`。也可用[位姿搜索](../examples/assembly/poses.json) 的 `search`。模板 order 沿用 [0.13 权限](protocol-013.md)，`offsets × rotations` 枚举位姿，`faces` 和 `lower_profile` 分别生成独立换面或替换候选。兼容性要求知识库确认引脚和焊盘相同，低高度还要确认最大高度更低。没有证据会拒绝。实际可用变更取决于板源、冻结对象、授权与求解结果。
- 导出 HTML 在本地运行。可切换视角，拖动、缩放、搜索网络、隐藏单件、显示壳和夹具、拖动爆炸间距及任意截面。红色表示违规或待核实，点击详情定位，间距标记来自原位检查。爆炸视图不重算物理间距。导出请求可添加 `measure`，最多 128 对 ID。参照[带标注导出](../examples/assembly/export.json)，点击侧栏间距按钮可在原位显示内核给出的最近点及连线。
