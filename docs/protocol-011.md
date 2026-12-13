# AI 制造接口、修复、拼板与成本

在工作区根目录使用正式编译的 aieda.exe 或便携包 dist/aieda.exe。程序使用本地器件库与工艺配置。PowerShell 7 支持以下调用。

```powershell
$exe = '.\dist\aieda.exe'
& $exe manufacture examples/industrial.board '{"profile":"economy","finish":"ENIG"}'
& $exe manufacture examples/sense.board '{"op":"dft","detail":true}'
& $exe manufacture examples/industrial.board '{"op":"manufacturing_compare","quantity":1000,"compare":[{"profile":"economy","panel":{"max":[180000,140000]}},{"profile":"conservative","panel":{"method":"vcut","cols":3,"rows":2}}]}'
& $exe manufacture examples/industrial.board '{"op":"manufacturing_repair","profile":"conservative","route_trial":{"freeze_nets":["OUT"]}}'
& $exe manufacture examples/industrial.board '{"op":"manufacturing_package","finish":"ENIG","quantity":100,"panel":{"method":"route","rows":2,"cols":2,"alternate":true}}' --out build/review-100
& $exe manufacturing_verify build/review-100
python experiments/verify_011.py build/review-100
```

`manufacture FILE JSON` 也接受查询文件或 `-`。`--out` 只写新目录。`manufacturing_verify DIR` 在 Rust 端重建并逐字节检查文件。最后一个命令是独立验证，需具备 [Python 开发环境](verification-011.md)。向 MCP `eval` 提交设计后，通过已有 `inspect` 工具传入 `{"topic":"manufacturing","query":{"op":"dfm","filter":{"net":"VCC","diff":true}}}`。MCP 查询不写文件。

| op | 数据 |
|---|---|
| manufacturing_check、dfm、dfa | 总览、分级计数、最差裕量、首个问题、成本、探测、运算时间 |
| fab_profile | 展开配置，便于审查来源和固定版本 |
| assembly、stencil | 位姿、装配属性或实际钢网图元 |
| dft、testpoint、testplan | 可达率与缺失网络，detail 展开候选和计划 |
| panelize | 板数、几何、利用率及投产数量 |
| manufacturing_compare | 最多 32 项配置与批量组合。逐个保留拒绝和费用 |
| manufacturing_repair | 隔离的工艺层修复，选配 route_trial 获取独立重布提案 |
| manufacturing_package | 使用 --out 生成文件及证据 |

`filter` 可选 rule、object、net、layer、severity，diff 与本会话上一次成功查询的问题集合做差分。`detail:true` 返回完整问题与成本。默认短摘要避免发送矩阵、波形和图元。显式清单、比较、修复源代码和详细查询可能超过 2 KiB。

## 修复事务

按问题尝试默认阻焊扩展、钢网面积、显式标记位移和铣槽走廊修复，保持逐焊盘例外。只有错误减少、没有新增错误或不支持项、未失去要求的探测覆盖时才返回改进候选。原文件与工艺限制不变。`repair.json` 记录工艺层修复前后证据或拒绝原因。不会改动原有铜和电气模型。

传入 `route_trial` 时，原位姿锁定，复制配置并传播限制，尝试提高过孔直径、成品孔径和线宽间距，重建整板并检查端子、连通、冻结网络和违规数量。可指定 `physical:[{"query":{...},"metric":"max_drop_v","max":0.01}]` 等物理条件，对原板和候选分别运行现有求解器。通过的源在 `route_trial.source`，需另建文件复算和回读。这一分支不会覆盖 --out 中的工艺层候选。脚本 [boards_011.py](../experiments/boards_011.py) 中 followup 执行了导出、独立解码、PI、热和负载 AC 比较。尚未通用化全部高速约束、局部移动、任意孔修复或多变量最优搜索。

## 阵列与分板

`panel` 接受 max、smt_max、rows、cols、max_count、rotation、alternate、rail、gap、method、bridge。尺寸、刀径、间距和横纵坐标均为 µm。搜索取设备与工艺可用空间的交集，尝试 90° 整数倍和同型号阵列。优先满足计分线条件，再按所需面板数、总加工面积、单面板数量排序。默认最多 64 单元，硬上限 256 单元及 60 万个复制图元。每个实例保存独立 ID，网络和位号的作用域包含实例，禁止跨单元合并。局部基准点与子板同步复制，附加全局基准点及定位孔。

- route 生成矩形毛坯的 NPTH 铣削中心线和实体连接桥。默认 2 mm 走廊、4 mm 桥，`mouse_bites` 的 diameter 与 pitch 可增加排孔。需复核排孔和分板应力。异形轮廓最终轮廓铣切未实现，保留 unsupported。
- vcut 仅允许无缝矩形拼板。贯通线单独输出，检查最小尺寸、厚度和铜净距。两种方法都保留真正的面板外形以及单元轮廓说明层。尚不支持异型号混拼、非网格套裁或真实夹具三维模型。
- 面板数向上取整，实际投产按整张面板计，多余板同步进入每一条采购需求。利用率为所有有效单板面积与面板包络面积之比。

## 费用边界

`supply` 可指定 `{"snapshot":"market","as_of":1797168660,"policy":{"allow_estimates":true}}` 使用 [v0.10 供应数据](../library/supply/market.json)。实际位号减 DNP 和测试铜后传入 Supply IR。缺失料号和缺报价独立列出，不能补零计算总价。`cost.json` 输出采购覆盖、采购现金和加工分项。板加工用工艺库每面板的假设美元价。`rates.setup`、`rates.stencil` 分别按项目和实际 SMT 面计美元。`smt`、`tht`、`test`、`contact` 分别按贴片、插件、每块测试、针床接触点计微美元。总加工费用的微美元整数除以实际投产数量得到摊销价，除法舍去不足一微美元的部分。该金额不含器件采购。额外工艺、报废、税费、物流和分板成本不完整。没有将风险折算为良率，没有获取实时报价。
