# v0.22 的 JSON 硬件接口

`aieda hdi` 可接收文件、单个 JSON 或标准输入。便携包在根目录用 PowerShell 运行。所有例子都离线，输出目录须为新路径。

```powershell
$exe = '.\dist\aieda.exe'
'{"op":"capacity","um":[800,400,100,100]}' | & $exe hdi -
'{"op":"array","mpn":"TCA6416AZQSR"}' | & $exe component -
'{"op":"map","part":{"id":"U1","mpn":"TMP108AIYFFR","at":[4000,4000],"rot":90,"bottom":true}}' | & $exe hdi -
& $exe hdi examples/hdi/B.json
& $exe hdi output/v0.22.0/B/solve.json --out review-B
& $exe hdi examples/hdi/span-B-2.json
& $exe hdi examples/hdi/span-B-4.json
```

最后一项预期因同 XY 跨层碰撞被拒绝。`--out` 只接受连通的 solve、compare 或 repair，写入 CAM 后仍需独立回读。MCP 复用 `inspect`，参数示例为 `{"topic":"hdi","query":{"op":"capacity","um":[800,400,150,150]}}`。MCP 不写目录。器件扩展也可用 `inspect` 的 component 主题及 op=array 获取。旧 component 的 inspect 遇到超过四条曲线时返回 count 和 field，精确读取用 `field="curves"`，采样仍用 curve。

## 数据契约

设计由 board 描述，单位 µm，直角坐标原点为板左下。见 [细间距板源](../examples/hdi/B.json)、[选中方案](../output/v0.22.0/B/solve.json)、[候选集合与记录](../output/v0.22.0/B/comparison.json)。

|操作|请求|输出|
|---|---|---|
|inspect|id 为 MPN 或 ML、HDI1、HDI2|独立索引条目及来源|
|map|part 含 id、mpn、at，选用 rot、bottom、bind 或内联 package|每个球位和焊盘局部定义，缺球 land 为空。独立预览固定按四层显示面号|
|capacity|um 依次为节距、盘径、线宽、间隔|通道数、局部裕量及未知全局状态|
|process|board 与单孔 via|检查工艺，返回孔深、Z、壁电阻与近似寄生|
|solve|board，detail 默认为 false|返回已连网数、可确认逃线球数、未通网、每层线长、受阻移动数、残桩与参考风险、搜索成本|
|compare|board 和 variants 数组，serial 可禁用并发|每组分别执行，selected=0 是基线，其他从 1 起计，minimum_feasible_in_set 只对候选集合有效|
|repair|board、previous.routes 和 dirty 网名数组|重新布线并复核，retained 为复用计数上界|
|check|board 与完整 routes|重新检查铜与连通。几何错误返回 error，开路返回 ok=false 与 open 列表|

- board.size、grid、line、gap、process、copper、dielectric、planes、ground、parts 是基础字段。铜厚数组长为层数，介质数组少一项。planes 是内层号到单一整面网络的映射。npth 每项为 [中心,孔径]。probes 声明应额外布出的测试端网络。pairs 每项为 [正网,负网,最大长度差]。locked 按名字保护候选布局或修复网络。max_height 限制本体高度。strategy 为 center、peripheral、channel。budget 限定单次搜索弹出的状态量，缺省 20000。
- parts 中每个封装以 bind 显式指定物理标签与网络。package 包含 kind、body、height、tolerance、court、source、lands 和 sites。site 为 [标签,逻辑功能,角色,本地 XY,焊盘组]。角色包括 signal、input、output、passive、source、power、ground、missing、nc、dnu、reserved。隔离角色禁止绑定。source 用于供电接点。基础 ERC 检查必连、供电方向和多驱动，器件功能、电压域兼容及模拟稳定性仍须另外审查。
- land 定义 size、mask、paste 的 XY 尺寸，rect 表示矩形，smd 表示阻焊定义焊盘。paste_offsets 按局部坐标设置多个等大钢网开口，空数组代表无锡膏。省略时中心单开口。
- 每个 Run 包含 net、lines、vias、probe。线段项为 [起点,终点,铜层]，probe 为 [点,板面层]。Padstack 包含 at、first、last、tool、finished、plate、land、anti、drill。drill 允许 through、blind、buried、laser，可附 vip、filled、capped、nfp 和 backdrill。高级表达不等于已有制造能力，参见[工艺边界](architecture-022.md)。
- compare 的 variant 要求 strategy，place 可指定器件到 [坐标,旋转] 的映射，stack 可指定 [工艺,铜厚,介质厚度,平面表]。精简 candidates 每行依次为序号、已连网数、孔数、激光孔数、线长和搜索微秒。detail=true 才返回选中 board、routes、pins、首轮错误记录、全部候选指标及孔模型。errors 中保留已被修好的首轮冲突，最终状态以 open 和 ok 为准。
- conditions 可选。pitch 为采样步长，ambient_c 和 h_w_m2k 定义环境，watts 以物理端口为键，loads 每项为 [供电脚,地脚,安培]，basis 记录假设。仅在连通后计算选中方案。return_risk 顺序为地投影交叠段数、远回流孔数、总残桩 µm。blocked_moves 是网格搜索时的受阻移动计数，不能解释为物理阻塞面积。
- 工作流须同时检查命令错误、ok、open、qualified、measured。未布通的部分结果仍可能有有效几何，进程返回码不能代替硬约束判定。预算不足不代表数学不可行。独立验证 Python 只在开发和复核阶段使用，工程与运行时不需要 Python 后端。
