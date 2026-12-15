# 统一工程交付复核 0.42

脚本在仓库根目录离线读取明确指定的文件，不启动求解器，也不按题号选择设计。验收输入只有已公开的工程。脚本没有解密、搜索其他题目或访问外部数据的入口。复核对象是一次交付的自洽性。器件实物、工程模型精度、认证和量产分别保留未知。

## 调用

使用 Python 3.13、Shapely 2.1.2、Gerbonara 1.6.3 复现。本地 Gerbonara 若安装到 build/gerberparser，须将该目录加入 PYTHONPATH。禁用 Python 的 -O 优化，因为旧 CAM 独立复核器包含断言。输出路径必须尚未存在。下面的输入目录是 .42 当前的公开回放。可替换为同一格式的其他公开回放，旧产物保持只读。

```powershell
$env:PYTHONPATH = (Join-Path $PWD "build/gerberparser") + ";" + $env:PYTHONPATH
$base = "build/s42/results/briefs"
python experiments/delivery_042.py --public examples/acceptance/public.json --case "$base/2" --case "$base/5" --case "$base/9" --out build/delivery-audit
python experiments/test_delivery_042.py --briefs $base --out build/delivery-faults
```

也可指定 `--design path/to/review.json --cam path/to/review` 复核单个产物。公开合同通过完整文本、层数、尺寸匹配。只对合同中的工艺最小值和导出数值进行逐项比较，记录摘要匹配与缺失项。数字典型值、热模型或假设工艺的声明不构成硬约束达标依据。独立测试只在新输出目录中复制公开输入并注入故障。

## 输入与返回

* `review.json` 必须为硬件需求的详细 review 输出。旁边的 `record.json` 和 `summary.json` 把原始请求、执行程序声明的摘要、MCP 响应和结果文件绑定。存在 `compile.json` 时还比较编译结果、政策摘要和需求解释。指定公开合同时缺原始请求为 UNKNOWN。未指定公开合同时仍可单独复核交付，缺原始输入列入 unknown。对照使用 UTF-8、排序键和紧凑 JSON，支持本批浮点数表示。不同序列化器的指数格式会造成摘要拒绝，不能把摘要当作签名或量值证明。
* `review/` 包括 CAM、BOM、贴装和逐文件清单。导出声称成功而文件缺失视作 FAIL。签名卡片一词在此仅指本地 SHA-256 校验及证据指向，不证明原厂签署或实际库存。脚本保留原始网址与定位信息，不联网。
* `audit.json` 为批索引，每个 `ledger-NNN.json` 对应一个输入。逐器件 `parts[ref]` 记录料号、封装、贴装朝向及 `pins[slot]` 的原厂逻辑标识、功能、角色、网络、局部和整板中心坐标、铜尺寸。net 为 null 表示显式 NC。所有坐标以 µm 计，先对底面镜像再逆时针旋转。按 `evidence[mpn].refs` 可反向追到每个引用及总数量。遇到错误停止该工程当前阶段，保留已读证据与第一处矛盾，不把不完整的清单视为通过。
* `binding` 比对设计与贴装端子，`identity` 仅指实料、料号、引用、来源及库文件完整性，`footprint` 单列局部封装声明，`cam` 重建制造文件形状和接触关系。`physical.reported_only` 保留原软件模型结论，不作为重读证据。`physical.declared_margins_um` 按工艺声明相减，负值触发 FAIL。未独立验证的物理条件、量产、实物和认证保持 UNKNOWN。顶层 status 不会因局部 PASS 自动升级。CLI 退出码 0 表示所需绑定与回读完成，1 表示明确失败，2 表示缺少所需输入或适配能力，均不表示工程端到端通过。

## 证据链与历史回放

* 旧 DSL 从 source.board 和器件卡片的 geometry 独立重建端子。数值、符号别名、ERC 引脚、设备表、trace 选型与端口、SVG 端子标签、BOM 的值和数量以及位号逐件比较。按封装相对几何和坐标文件推导实盘，不从求解器抄焊盘坐标。导入 verify_050.check 的 supplied 分支用 Gerbonara 和 Shapely 回读图形与孔并重建端子分区。只支持现有 chip、header、五脚 sot 和 lqfp，顶面正交旋转、600/300 µm 通孔及统一间距。钻刀直径不代替成孔直径。
* HDI 取原生原理网表、送审 PCB 与实际落盘的候选，允许候选只增加测试点。按每一端子核对网络、NC、器件卡片、焊盘、阻焊和钢网。外部 HDI 封装与器件书不完全一致时记录差异。额外使用 usb_parts_032.wiring 复核桥与接口接线，BGA 使用器件 AF、固定球位、所选引脚及 cam_022.verify 的独立球位资料。后者按 Gerber 与钻孔重建铜接触，再比对终端分区。同时核对夹具坐标、钻表深度、孔壁、铜环与盲埋条件。只支持本批全通孔、普通平面贴片及既有矩形窗口阵列。HDI 无单独的传统原理图 SVG，核对的是原生电路的全部端子。
* 通用绑定仅证明多个表示之间一致。没有独立约束的同步设计错误仍可能漏检。采购替代、额定全角点、波形、实际贴片吸取中心、公差与工厂能力、测试针可达性仍需专项证据。

|.40 公开输入|器件 / 唯一料号|端子 / NC / 网络|绑定及 CAM|工艺声明余量 线宽 / 间隙 / 成孔 µm|整体|
|---|---|---|---|---|---|
|2 MCU|29 / 15|119 / 27 / 18|通过|0 / 0 / 未知|UNKNOWN|
|5 USB|18 / 11|79 / 17 / 15|通过|2 / 0 / 50|UNKNOWN|
|9 BGA|38 / 11|246 / 84 / 38|通过|20 / 20 / 0|UNKNOWN|

第 9 类 UR 的 TLV75533PDBVR 在 HDI 库为 DBV5、3100×3100 µm，器件卡为 DBV0005A、3000×3050 µm。铜位置和尺寸一致。实际 HDI 阻焊扩张 35 µm、钢网宽高收缩 20 µm，器件卡声明 50 µm 及等开口，别名存在差异。复核保留两份原始声明，将器件封装资格置为 UNKNOWN。

独立脚本分别拒绝 18、23、23 个故障，共 64 个。每次修改后同步更新 CAM manifest、产物摘要、MCP 摘要及 record 绑定，再检查预期失败原因。覆盖重复位号、替换料号、手改编译结果、贴装丢失或转角、层定义、ERC、SVG、断孔、钢网、错误引脚、改写 NC、夹具和 AF 等。DP/DM 同时交换原理网和两份 PCB 的桥端归属仍由独立接线复核拒绝。另有三次无原始请求和三次无适配器，分别返回 UNKNOWN 和 UNSUPPORTED，不计入明确失败数。
