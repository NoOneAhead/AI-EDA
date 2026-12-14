# v0.23 AI 接口

`aieda hdi` 读取 JSON 文件、单个 JSON 参数或标准输入 `-`。MCP 复用 `inspect`，参数为 `{"topic":"hdi","query":{...}}`。不新增工具。以下命令在解压目录执行。

```powershell
./dist/aieda.exe hdi examples/route23/B.json
./dist/aieda.exe hdi examples/route23/D.json --out new-cam
./dist/aieda.exe hdi '{"op":"project","mpn":"STM32F103C8T6","height_um":1600}'
```

目标目录必须尚不存在。原始字段见 [v0.22 协议](protocol-022.md)，完整新例见 [B](../examples/route23/B.json)、[D](../examples/route23/D.json)、[E](../examples/route23/E.json)。坐标、尺寸、层厚用整数 µm，层号从 1 开始。独立器件扩展与工艺在 [parts23.json](../library/hdi/parts23.json)。

|query 字段|含义|
|---|---|
|op|默认 solve。compare 同板候选，check 重放 routes，repair 指定 previous.routes 与 dirty，optimize 生成局部布局候选|
|solver|guided 默认，single 关闭后续协商，flat 去掉稀疏走廊与通道价格，quality 增加预算，v22 旧求解，matched 与显式 board_limit 配合|
|board.budget|每网累计搜索上限，0 使用 20000。quality 至多四倍、上限 2000000。旧引擎保留原有每次搜索计数方式|
|board_limit|新引擎的全板扩展上限。区域预算按板和单网预算派生|
|detail|true 返回原始端点、铜段、孔、迭代、场摘要、revision 和各项诊断|
|movable、step_um、rounds、beam|optimize 的可动器件集、步长、轮数和每轮合法候选数。默认 500 µm、2 轮、4 候选。serial 可强制串行|
|conditions|给定负载引脚与回流引脚、电流、热源及边界。示例见 [E 工况](../output/v0.23.0/E/field.json) 的 request|

`board.rules` 是可选对象。`fixed` 是固定器件 ID。`rotation` 按器件列出法定角度。`window` 是容纳完整包络的左右下上角坐标对。`distance` 各行为 [器件, 器件, 最小距离, 最大距离]。`no_body` 各行为 [面, 中心, 尺寸, 允许高度]。`exclusion` 是 [信号层, 中心, 尺寸] 列表，不在整面电源层生成分割。`clearance` 仅能在原净距之上加大间距。`priority` 值越大越早处理同一优先级网络。`heat` 是器件 mW 权重，`attract` 是 [器件, 器件, 权重]。`board.locked` 用于保留旧解中的网络。器件库 `unused` 是设计明确悬空的未用脚，仍生成焊盘。

`board.coupled` 声明成对端口。`nets` 与 `pins` 都按正、负排序。`pitch` 是铜中心距，`skew`、`free`、`min_length` 约束对内差、最大解耦总长与最短长度。`stitch` 是两孔到同一地孔的最大半径，`reference` 指向地平面，`group` 可声明组名及组间平均长度差上限。旧 `pairs` 只检查长度。`section` 操作另需 board、net、layer、basis 和 `section` 对象。使用 `{"level":3,"er":4.1,"widths_um":[120,150,200],"gaps_um":[120,180,240],"target_ohm":100}` 时同时正向复核最优截面。板材料和制造公差需另外确认。

## 增量事务

1. 在同一 MCP 进程发送 `{"op":"begin","board":...}`。使用返回的 revision。还未全通的初始板也可作为诊断基线。
2. 发送下列增量。加 `"preview":true` 只生成候选，去掉才会在成功后替换会话头。

```json
{"op":"patch","revision":"从上一条读取","edits":[{"op":"move","id":"C1","at":[7000,4500]}]}
```

3. `{"op":"peek","net":"CANH","detail":true}` 只取单网和诊断。`undo` 带当前 revision 可回退一级。CLI 无持续内存，可向 patch 传递 `previous` 为前次 detail 完整结果和 `revision`。CLI 将候选返回调用者，不改原文件。

|edits 元素|附加字段|
|---|---|
|move|id、at、可选 rot|
|bind|id、pin、net|
|insert 或 replace|完整 part，替换沿用 ID|
|coupled|完整 pairs 数组，使用新双轨结构|
|exclusion|blocks 替换禁布区集合|
|repair|nets 选择要重新布线的网络|
|region|layer、center、size，选中与该区域相交的现有铜|
|lock|nets、parts 两个数组，可为空|

新引擎逐条提交前检查旧解内容摘要、部件、绑定与锁。变更触及的网络和新增障碍导致冲突的网络进入重布，必要时扩大到差分或地网。余下铜线按原层跨重放。局部失败可尝试全板候选，有锁时保留锁定解。回传的 change 列出真实变动、影响层及失效域。保留的是板和铜解，未做跨请求搜索堆或数值因子长期复用。每次仍有编译、空间索引重建与全板核验成本。完整事务记录见 [transactions.json](../output/v0.23.0/transactions.json)。

## 解释结果

`ok` 表示当前必连网络和所声明几何检查通过。`geometry_drc` 对未通解只评价已放置铜。`qualified` 和 `measured` 均为 false。失败时查看 `open`、`failure` 和逐网 `diagnostic.net`。预算耗尽、有限候选搜索耗尽、非法绑定、锁定和间距冲突分别返回。搜索失败不构成不可行性证明。`diagnostic.iterations` 是尝试历史，逐网记录可能含未采用轮次的工作量。`tiles` 依次为层、区块 X、区块 Y、占用铜长、孔数、预测需求、拒绝次数和历史代价。`critical_cuts` 是层、区块 X、区块 Y、拒绝数、水平与垂直剩余直通槽、中心贯通孔可用性。拒绝次数含重复搜索。

`project` 接受 mpn 或旧 .board 的 text 以及显式 height_um。前者返回封装，后者返回带位置与连接信息的物理端点，需补充工艺和电源源端等声明。没有将盲孔或微孔改写成贯通孔。
