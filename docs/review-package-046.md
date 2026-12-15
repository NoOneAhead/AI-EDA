# 一次请求生成审查资料

```powershell
dist/aieda.exe hdi examples/acceptance/review-package.json --out build/first-review
```

示例使用公开的双路采集需求，板框 48 × 32 mm、两层，输入没有料号、器件坐标或走线。请先准备好父目录，输出目录须为新路径。MCP 通过现有 hdi 请求执行，省略目录只计算摘要。运行时只需本机 CPU、程序和库。

## 请求和可追溯性

`op=review_package` 接受 `brief`、`books` 和 `detail`。brief 为 [受控硬件需求](../examples/acceptance/review-package.json) 且 stage 为 review。books 可省略，指定后从校验过的器件表按料号、焊盘和封装核对原理图无源器件值。detail=true 增加完整索引，不把所有图元和铜层塞进响应。可处理已有 HDI 制造审查的采集板、传感器、BGA、收发器、FPGA 和 USB 串口板。旧式 board、单独电源铜、存储器、综合板和功率板尚不接入。

- 双路 SAR 输入无指定器件策略时启用目录比较。保留每款器件的装配尝试、最坏温升和电气筛查。显式 portfolio 按原要求执行。
- FPGA 输入未指定布线策略且 guided 出现部分连通时，另启一组同预算 bridge 候选。每组的布局和搜索支出分别记录。不能把两组费用算成一次。显式指定的策略不会被替换。
- USB 审查至少对原始铜执行双网格复核。粗网格曾通过而细网格越界的输入保持阻断，未采用的探索不能移除阻断。可用 `op=usb_repair` 加独立的设计输入探索重布。
- 部分领域只有条件筛查。ok=true 表示成功生成一致的审查资料，任一物理保证、实物证据、制造许可均需额外审查。留意 sheet_held、evidence_gaps、功率条件和详细源结果。

## 文件契约

|文件|用途|
|---|---|
|request.json|原始 brief 的规范 JSON，保留使用者的输入约束|
|source.json|装配、布局与原始路由结果。保留候选和不确定条件|
|review.json|测试点、终端分区、供电筛查与候选路由，含原板键和最终板键|
|design.json|以加入测试点后的 board 和 routes 为准，配套逻辑图、探针及工况，供修改及重新验证|
|schematic.json、page-*.svg|按最终板端子和器件上的真实网络生成，包含逐页摘要|
|cam/|同一板生成的制造文件及独立清单|
|receipt.json|最后写入，含执行输入、原需求和选中配置、策略摘要、旧失败尝试、全部其他文件摘要、修订号和工程状态|

生成前再次编译最终板、全局冷查铜图、逐端子绑定、对照制造清单摘要。物理源与派生设计分开，加入探针后重新生成图页。应用可把 design.json 作为 fabrication_review 的 design，并用 files 传入 cam 目录的所有文本精确回比。摘要覆盖 UTF-8 原始字节。revision 为 request.json、design.json、schematic.json、cam/manifest.json 的四个十六进制 SHA-256 依此次序编码成紧凑 JSON 数组后再作 SHA-256。耗时等观测量保存在来源材料，整包 receipt_sha256 可因这些量变化。哈希不提供外部签名和设计授权。

输出遇到写盘中断可能保留不完整目录。缺少索引或逐文件验证失败时拒绝使用。独立核验 [package_046.py](../experiments/package_046.py) 重读图纸、网表、端子、封装、额定条件和 CAM，比较重算与冷启动，另重签修改过的样本检验漏检。覆盖范围见验证报告。
