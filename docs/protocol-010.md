# v0.10 CLI、DSL 与 MCP

以下从便携包根目录执行，使用 PowerShell 7。源码目录改用 `.\target\release\aieda.exe`。历史估价必须主动允许，示例时间是快照的回放时刻。运行没有下单动作。

```powershell
$exe = '.\dist\aieda.exe'
& $exe supply '{"op":"stock_check","snapshot":"market","mpn":"TLV9002IDR","as_of":1797168660}'
& $exe supply '{"op":"procurement","snapshot":"market","as_of":1797168660,"boards":100,"policy":{"allow_estimates":true},"items":[{"ref":"U2","mpn":"TLV9002IDR"}]}'
& $exe designcheck output/v0.10.0/optimization/3
```

`supply` 接收 JSON、文件名或 `-` 标准输入，上限 32 MiB。MCP 沿用 `inspect`，arguments 为 `{"topic":"supply","query":{...}}`，只读，不接收任意本地文件路径。`price_lookup,stock_check,offer_search` 按 MPN 返回商品、首阶和排除原因，`detail:true` 展开报价。`bom,bom_cost,procurement,supply_risk` 共享同一计划。`snapshot` 是内置名称 market 或完整锁定对象，`expected` 可传独立摘要。报价版本、评价时间、覆盖、缺口、现金上下界、成本、风险和建议默认返回，完整行和订单按需读取。

策略字段如下。

- `allow_estimates,allow_stale,inventory,approved_only` 为布尔值。前两项默认关闭，库存优先默认开启。
- `vendors,blocked,lifecycle` 为允许的供应商、禁用料号、允许的生命周期列表。`region` 指报价地区，`max_days,min_sources,max_unique,max_suppliers` 分别约束交期、可供渠道数、料号种数和供应商数。渠道数并不等于独立厂家数。
- `max_cash,max_unit` 是结算币十进制字符串，分别限制整单现金、单板理论材料费。`loss_ppm,feeder,spare` 为损耗，`line_budget,nodes` 为搜索预算，`risk_weights` 按[规则标签](../src/supply/plan.rs)给非负整数。
- `objective` 取 cash、material、vendors、lead_time、risk、surplus、approved、local 或 inventory。库存按策略优先消耗，inventory 还在不同 BOM 间比较未覆盖件数。未知交期排后，设了交期硬限制则排除。

## 电路综合

`sourcing` 可写在需求 JSON 或本次查询内，两处冲突拒绝。模拟电路启用 `corners:true` 并使用完整 E 级。可选 `reference` 通过资格模型接入独立参考源。价格不参与原有未开启供给查询的搜索。

```powershell
$q = '{"catalog":"qualified","corners":true,"reference":"REF3433IDBVR","budget":{"parameters":5000000,"candidates":1,"beam":6},"sourcing":{"snapshot":"market","as_of":1797168660,"boards":100,"policy":{"allow_estimates":true,"max_cash":"500"}}}'
& $exe design examples/intent/sensor_gain.intent $q
& $exe generate examples/intent/sensor_gain.intent $q --out build/private/board
& $exe designcheck build/private/board
```

也可用 `design FILE -`、`generate FILE - --out NEW_DIR` 读取查询，沿用 128 KiB 上限。MCP 为 `inspect` 的 `topic=design`，加 intent 对象。通用成本目标不包含 B2 特定的联合压力附加试验。

## 本地导入、查询、工程计算

Python 3.11+。`python -X utf8 supply 操作 请求文件`，也可传 JSON 或 `-`，可选 `--exe`。以全新目标目录导出。以下第一项为实际 B2 整板，第二项回放采购证据，第三项比较数量，第四项保持原需求另开候选。

```powershell
python -X utf8 supply production_cost '{"snapshot":"market","as_of":1797168660,"policy":{"allow_estimates":true},"projects":[{"name":"B2","folder":"output/v0.9.0/sensor_gain/3863d5e6ca9ceba0212e","quantity":100}],"rules":"supply/estimate.json","out":"build/private/basket"}'
python -X utf8 supply replay '{"file":"build/private/basket/replay.json"}'
python -X utf8 supply compare_sourcing '{"snapshot":"market","as_of":1797168660,"policy":{"allow_estimates":true},"items":[{"ref":"J","mpn":"TSW-102-07-G-D","qty":2}],"scenarios":[{"name":"trial","boards":100},{"name":"volume","boards":10000}]}'
python -X utf8 supply repair_supply '{"snapshot":"market","as_of":1797168660,"base":"output/v0.9.0/sensor_gain","boards":100,"policy":{"allow_estimates":true,"blocked":["ERA6AEB473V"]},"rules":"supply/estimate.json","out":"build/private/repair"}'
```

- `projects` 不与 items 或 boards 混用。`batches` 是按顺序覆盖批量或工程清单的数组，使用模拟结转。`xlsx:true` 需 openpyxl。`rules` 是 JSON 或[费率文件](../supply/estimate.json)路径。project 可附 `process` 的 finish、special 和 controlled_impedance。`historical_quote` 绑定上一轮 basis、date、source 和 total。
- `cost_optimize,repair_supply` 默认比较原板和重综合，可传 `branches:[{"keep":true},{"objective":"risk"},{"reference":"REF3433IDBVR","exclude":["C0805C104J5RACTU"]}]`。`allow_substitution:false,min_margin,saving_ppm,max_production` 是候选筛选项，15% 节省用 150000。`alternate` 以 mpn 复用知识工具。受控工程复算见 [engineering_010.py](../experiments/engineering_010.py)。
- `supplier_import,inventory_import,enterprise_import` 接收[适配器参数](ir-010.md)。如 `{"base":"library/supply/market.json","inventory":"build/private/lots.csv","as_of":1797168660,"out":"build/private/next.json"}`。`supplier_snapshot` 接收 snapshot、可选 other，或 root 和 sha256 用于本地版本选择。
- `index` 接收 db 和 snapshot。`jlc_index` 接收只读镜像 file 和新 SQLite 路径 out。`jlc_snapshot` 接收 file、expected_source、base、as_of、out。`lookup` 只读查询，精确和前缀大小写敏感，contains 至少三个字符，按 fields 投影，limit ≤ 100。金额范围用百万分之一币种单位。`expected` 可锁定索引证据。

```powershell
python -X utf8 supply index '{"db":"build/private/market.db","snapshot":"market"}'
python -X utf8 supply lookup '{"db":"build/private/market.db","filter":{"prefix":"ERA","currency":"USD","ranges":{"stock":[1,99999999]},"limit":3}}'
```

操作标签 `planned` 仅为给定约束下的计划，`estimate` 含非正式价格，`blocked` 有不可满足条件，`budget` 搜索不足。错误通过非零退出码和 JSON 返回。`review` 需要人工审查，`unknown` 不证明数学无解。所有文件型操作均在本地执行，不要求 MCP 提供写盘权限。
