# 持续研发记录

## 第 2 轮 · 0.30.0

2026-12-15。上游基线 8b6e966，模块提交 dddf4a6、22a8218、7dc8500、f852b39。合并提交由注释标签 `v0.30.0^{}` 定位。主 Agent 执行交叉验证和唯一发布。复现命令见[本轮报告](validation-030.md)，[汇总](../output/v0.30.0/validation.json)保留详细数据和局限。

|职责与所有权|实际结果|剩余问题和下一批任务|
|---|---|---|
|A · hdi/route/endpoints|指定端点 10/11、344/345，历史 35 板两档全通，反例拒绝|六层双阵列 IO55 未布通。转入 E 方向提取 RC 铜阻和回流，随后做高速差分逃逸|
|B · place/feedback|10 板中 8 板改进。G26 两板减长 229.195 mm，少 14 孔|基线须已布通，重新完整布线。转入 C 方向开发 MCU 接口、电气约束与热反馈|
|D · pulse/qualify_parts 与 qualification|修订 27 个封装，152/177 几何通过，629 必连复核通过|4 项身份、62 项映射、25 项几何与 177 项工作应力未知。补查原始数据及替代件，随后建 USB 器件数据|
|主 Agent · G/H/F、design/brief|三种中文需求 3/3 经独立矩阵复算和制造文件回读。Debug 与 Release 各 245 项通过，另跑 1 项门限实验。1585 项历史断言均满足|连续两轮仍仅 266/1080 条采样联合通过。当前算法聚焦布线，未解决采样误差，后续应拆分观察窗、共模和动态误差预算。新增 MCU 需求编译、读回和原始条件核验|

本轮方案与封装均未取得量产资格。独立保留题原样封存。公开十类仍无达到冻结合同全部要求的端到端通过证据。工程输入未覆盖项及缺少的实物证据分别记为不支持或未知。下一批由独立目录预集成 v0.31，未并入当前版本。

## 第 1 轮 · 0.29.0 已发布

私有 GitHub 注释标签及 main 核对到 8b6e966673aed82343b316f953242a9fe07dc939。Windows x64 回下载 SHA-256 为 `abe123e28696faf53e1202ed331f4245c77156c312901ae222a53d21f37e2fc2`。

2026-12-15，main 从 v0.28.0 的 e688a1f4ca2a7b82a748e2addc3ef84ec8b31627 开始。正式版本由 Cargo.toml、git rev-parse HEAD 与同名注释标签的剥离提交交叉核验。验收合同见 [v1.0](acceptance-v1.md)。[公开组](../examples/acceptance/public.json) 登记 10 类，7、8、10、13、14 五类由独立验收方保管。揭盲前均 UNKNOWN。公开组的完整自然语言自动交付入口仍未支持，逐类暂记 UNSUPPORTED。没有 v1.0 盲测成功率。

|负责人|本轮文件与集成边界|已核实的进展|
|---|---|---|
|A 布线|hdi/route 和 routing_029|单焊球到可互换探点的多层通道协商。历史 35 板高预算从 28 板 6021 网增至 35 板 6220 网，开发版额外变形测试 7/8，球距修正后 8/8|
|B 布局|place、规则解析与语义哈希、placement_029|网络图引导及自动重排，原 bank4 的 CBUS4 无位置问题消除。图模式对部分小板代价更大|
|C/D 电路和器件|pulse/catalog、library/selection、catalog_029|F 修订板原 77 行外发现 6 行，83 项名义候选，94 项保留，换焊盘重布后 629 必连通过，电气额定未知，OREG 孔距失败。无源两端口图搜索与容差筛选|
|主集成 G/H/F|hdi 会话、design/passive、命令入口、独立验收、CAM 与发布|冻结 1486 份文件与 70 输入。独立重建连通及间距。G26 双板 635 必连、17 NC、20 对接，CAM 回读一致。回放旧 1585 项断言，原故障失败保留|

使用严格文件分区，唯一集成与正式发布由主 Agent 执行。16 个逻辑 CPU，31.8 GiB 内存。A/B/C 早期开发构建分别限制 5/4/3 线程，独立临时目录。集成时收回构建任务，正式测试只跑一套，性能数据使用同机配对。

已完成不规则阵列、推荐焊盘重算、两端口自动选板及拒绝反例复验。H 组完成五项盲题的本地封存，见[操作规程](holdout-029.md)。首轮模块提交为 94e5b3e、8930218、5e5342c、e5b6394、e6b3651、77ecfd0。下一批推进指定远端、布局反馈、自然语言约束、器件独立审核与 OREG 孔距纠正。连续两轮未改善时重新评估算法。端到端人工干预、AI 调用量与 Token 尚无完整测量。未采购、未送厂、未上电、无认证。

从仓库根目录运行，旧 PE 放在 build/s29/base.exe，新 PE 路径在 AIEDA_EXE，器件库路径在 AIEDA_LIBRARY。Python 3.11+、NumPy、Shapely 2、psutil 仅供开发复验。

```powershell
python experiments/acceptance_029.py inject base new
python experiments/transfer_029.py
python experiments/session_029.py base new
python experiments/cam_029.py
python experiments/history_029.py
python experiments/placement_029.py --before build/s29/base.exe --after $env:AIEDA_EXE --out build/s29/acceptance/placement.json
```
