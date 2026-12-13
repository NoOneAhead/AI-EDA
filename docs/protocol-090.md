# 离线查询、替代与版本管理

## Rust CLI 与 MCP

以下命令在 PowerShell 7 的解压目录运行。使用旧版命令行时要保证 JSON 作为一个完整参数传递。MCP 沿用 `inspect`，参数为 `{"topic":"component","query":{"mpn":"ERA6AEB104V"}}`，query 和 CLI 的 JSON 一致。没有分散新增工具。文档导入、写入索引和切换快照只在显式的本地工具执行。

```powershell
$exe = './dist/aieda.exe'
& $exe component '{"mpn":"ERA6AEB104V"}'
& $exe component '{"op":"catalog_search","category":"amplifier","supply_v":3.3,"common_mode_v":[0.1,3.2],"ranges":{"channels":[2,2],"vos_max":[0,0.002]}}'
& $exe component '{"op":"explain_parameter","mpn":"TLV9002IDR","field":"vos_max"}'
& $exe component '{"op":"validate_component","mpn":"TLV9062IDR"}'
& $exe component '{"op":"extract_pins","mpn":"TLV9002IDR"}'
& $exe component '{"op":"extract_package","mpn":"C0805C103F5GACTU"}'
& $exe component '{"op":"find_alternative","mpn":"ERA6AEB104V","capability":"layout"}'
& $exe component '{"op":"compare_parts","mpn":"ERA6AEB104V","other":"ERA6AEB473V"}'
```

- `get` 默认按 MPN 读一份摘要，`detail:true` 请求完整记录。查询 `status / capabilities / missing / test` 判断能做什么、缺什么。`validate_component` 检查数据连接及适用的旧格式投影，重新运行夹具使用下方的 qualify_component。
- `catalog_search` 支持 mpn、prefix、family、category、manufacturer、package、lifecycle、status、capability、数值范围 ranges。闭区间按 SI，缺失值排除。指定 common_mode_v 必须同时给 supply_v。默认最多 6 项，上限 100。`screening_only` 只说明筛选条件命中，不能把 5 V 下的失调保证转成 3.3 V 保证。
- `explain_parameter` 指定 field。要找保证限值，增加 `guaranteed:true` 与完整 conditions，后者直接复制自原观测。只回传命中的观测、来源和文档索引。无匹配返回 unknown。以 TLV9002IDR 为例，电压改为 3.3 V 后不能通过该保证检查。
- `find_alternative` 限同类别并排除自身。`compare_parts` 返回字段首值差异、共用焊盘和脚号证据。same_mpn 表示料号相同，same_family_packaging 表示同族且可核对的包装差异，pin_and_land_match 仅指几何与端子匹配，recalculate 要重算参数，pcb_redesign 涉及板改，not_substitutable 为类别不符，insufficient_evidence 为证据不足。条件或多值差异用 `detail` 复核。当前不提供无条件电气等价结论。
- 替代结果始终 `approved:false`。结合原工程中的位号、网络和外围约束，在候选分支重算引脚、额定条件、ERC、仿真、容差、布局布线、DRC、物理分析和 CAM。未实现任意工程位号的一键批准或自动覆盖。`design` 可用 `{"op":"explain","target":"R3"}` 取选型依据。

## 本地编译与复核

`python -X utf8 knowledge 操作 JSON` 也可以将 JSON 替换为 `-` 使用标准输入。`out_json` 只写入新文件。失败返回结构化 unknown 和非零退出码。把 exe 换成源码构建产物即可在开发目录运行。

```powershell
python -X utf8 knowledge decode '{"mpn":"ERA6AEB104V"}'
python -X utf8 knowledge build_component '{"mpn":"TLV9062IDR","out_json":"build/new.circuit"}'
python -X utf8 knowledge qualify_component '{"mpn":"ERA6AEB104V","exe":"dist/aieda.exe"}'
python -X utf8 knowledge build_library '{"raw":"build/raw","cache":"build/documents","exe":"dist/aieda.exe","out":"build/next/knowledge"}'
```

`decode` 永远不确认订货。`build_component` 生成适用的最小测试电路。`qualify_component` 对已编译条目再构建、比对夹具、运行仿真，不会提升权限。`build_library` 使用 [锁定来源](../knowledge/sources.json)，按 [复现说明](accuracy-090.md) 备齐资料，输出目录必须尚不存在。添加同族器件先用 `parse_component` 检查原文，再在来源清单中声明新文档及适用页，补齐审查依据和独立测试。不同格式需增加厂商规则。所有变更先在新目录审核。

## 批量索引和版本锁

```powershell
python -X utf8 knowledge index '{"db":"build/parts.db"}'
python -X utf8 knowledge catalog_search '{"db":"build/parts.db","query":{"ranges":{"nominal":[47000,100000]},"category":"resistor"}}'
python -X utf8 knowledge lock '{"db":"build/parts.db","design":"output/v0.9.0/sensor/search.json"}'
python -X utf8 knowledge lock '{"db":"build/parts.db","design":"output/v0.9.0/sensor_gain/search.json"}'
python -X utf8 knowledge impact '{"db":"build/parts.db","mpn":"C0805C103F5GACTU"}'
python -X utf8 knowledge update_component '{"db":"build/parts.db","old":"library/knowledge","new":"build/next/knowledge"}'
```

SQLite 中 model 保存版本与分类，parameter 以字段和 MPN 为主键，按 category、package、mpn 顺序搜索并逐条检查范围。支持前缀、等值、范围、能力筛选。索引更新扫描摘要，事务内只重建变化行并删除撤回行。SQLite 库用于批量检索，不能充当设计授权凭据。小规模 Rust 路径直接读取索引和必要的单件记录。

lock 读取 search.json，按设计文件内容摘要锁定额外投影的记录版本，旧器件的 device 与 model 摘要仍在原设计中。impact 查询已登记工程。update_component 返回字段、结构、记录摘要和受影响工程以及需重新运行的检查，无自动替换。只有已登记的依赖才能检出。

`activate` 与 `rollback` 均接受 `root / name / sha256`。目录约定为 `root/name/knowledge/index.json`，同级须备好完整基础库。按事先审查的索引 SHA-256 核验所有记录、夹具和投影后，原子写入 root/active.json，返回上一个名称和选定的 AIEDA_LIBRARY 路径。将该路径显式传给新进程，先对锁定版本运行 `designcheck`，新版本另行 `generate` 后再复核。切回时传原名称和原摘要。注册文件不会改变已运行进程或修改原输出。

[资料与局部截图](document-090.md) · [准入与模型](component-090.md) · [工程命令](boards-090.md)
