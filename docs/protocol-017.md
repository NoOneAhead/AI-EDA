# 模块、产品族和增量会话接口

在源码根目录使用 `target/release/aieda.exe`。Windows ZIP 从解压根目录使用 `dist/aieda.exe`，无需联网。`family` 接收内联 JSON、文件名或标准输入 `-`。以下命令在 PowerShell 7 运行。

```powershell
$exe = './dist/aieda.exe'
& $exe family examples/family/filterbank.json
& $exe family examples/family/products.json
& $exe family examples/family/gateway.json
& $exe family examples/family/independent.json
& $exe family examples/family/cluster.json
& $exe manufacturing_verify output/v0.17.0/cluster/cam
```

[三路 RC 组合示例](../examples/family/filterbank.json)使用 3 个并列实例，共 6 个器件、5 条网络、4 个实例节点。它只做结构展开。需要板级求解时参考[接口控制器](../examples/family/gateway.json)，补齐板框、约束、资源与驱动关系。以下命令写入不存在的新目录，手动再次运行时改用另一目录。`search` 记录每个失败试次和最终采用的策略。

```powershell
$q = Get-Content -Raw examples/family/gateway.json | ConvertFrom-Json -AsHashtable
$q['out'] = 'build/new-interface'
$q['assembly'] = $true
$q | ConvertTo-Json -Depth 80 -Compress | & $exe family -
& $exe manufacturing_verify build/new-interface/cam
```

## 声明约定

- 本地文件位于 `library/modules/<id>/<x.y.z>.json`。可通过 `AIEDA_LIBRARY` 指定独立库根，或将声明放在 `definitions` 对象中作隔离试验。根字段为 `module`、`requires`、`params`、`bind`。模块必有 `id/version/ports/parts`，无器件的组合模块也保留空数组。
- `ports` 支持 `rail, ground, analog, in, out, io`。只有根模块可以声明 `globals`。子模块通过 `bind` 逐一绑定父作用域，`local` 为每个实例建立私有网络。`buses` 按名称和 count 展开。禁止越级读取另一个实例的私有网络。数字电平、模拟精度和功耗需另有实际模型支持。通用模块不会自动证明电平兼容。
- `parts` 声明 ref、可选稳定 id、mpn、按器件库引脚顺序的 pins、zone 等。明确 NC 用 `-`。`instances` 声明 id、module、requires、bind、可选 params、when、count、prefix、owner 和 box。box 用父级区域内的归一化最小与最大坐标。显示前缀与稳定路径分离。覆盖前缀后仍需保证位号唯一。
- 参数由 default 确定类型，范围 min/max，离散集 choices。`$name` 传递参数，`{i}` 展开当前下标。表达式如 `{"op":"add","a":2,"b":3}`，支持 eq、add、sub、mul、div。带单位量写为 `{"value":4000,"unit":"um"}`。加减必须同单位，乘除的右操作数为无量纲数。尺寸参数可用声明单位下的裸数。仅支持有界求值。递归、重复身份、未绑定参数、错误类型、越界或冲突直接失败。每次重复及总线宽度 1 到 4096，活动深度最多 40，实例最多 16384，元件最多 32768，仍受具体板级预算限制。
- `verify/source/scope/constraints/power_w/firmware` 记录结构预期、资料、适用范围和需求。机器执行的规则来自绑定、器件 ERC、区域、routes、特定电气预算和制造配置。自然语言备注本身不会生成约束。测试和供电需求要在顶层映射。未知功耗保留 null。

## 锁定与产品派生

以 `{"op":"catalog","module":"rc","requires":"^1.0.0"}` 查库。版本支持三段数字、精确值、等号和脱字符范围。首次按最高匹配版解析，同一工程后续约束必须兼容，冲突返回错误。没有全局回溯解析或预发行版本语法。`view:"full"` 展开的 `hierarchy.lock` 保存每个模块的版本、规范 JSON 摘要及弃用标记。将完整映射放入下一次请求的 `lock` 字段可离线复现。历史版本文件需随项目保存。`compare` 传入 a、b 两份定义，返回逻辑、电气、引脚、封装、机械、固件和测试差异。null 表示未获证明，true 仅适用于直接字段对照，升级还要重建并核验依赖。

`derive` 以 [products.json](../examples/family/products.json) 的公共 base 和 models 中的 JSON Pointer 替换已有字段。板框、功能、工艺、料号选择与装配是不同维度。`variant` 接受同板 pcb、有效 product 和 out，检查端子兼容并按 DNP 输出。`cluster` 接受单节点 product、nodes 和可选 out，当前为 2 至 4 节点、两列平移和共享平面。`migrate` 的 record 是完整历史 system.json。`system` 继续支持历史产品的综合、预算、求解和验证。

## 增量 MCP

启动 `aieda mcp`，通过已有 `inspect` 工具传递 `{"topic":"family","query":...}`。下表的动作对应 query.op。单次 CLI 进程不保留上次会话，长会话和局部编辑应使用 MCP。MCP 的 rev 是 family 内容摘要，session_rev 是旧板级会话序号，二者不可互换。

|动作|关键字段|结果和约束|
|---|---|---|
|compile|module、params、definitions、field|默认结构计数和锁摘要，按需读取完整展开|
|build|design、base、edit、preview、cold、local、physical|设计为 product 包装或模块板声明。返回 rev、geometry、changed、hits、executed、reused、pi 和开销|
|query|base、kind、id、children、cursor、limit 或 field|按零基游标分页，默认 4 个，最多 128 个。JSON Pointer 读取保留原值类型并置于 value|
|diff、impact|base 和 other，或 module|比较阶段摘要，或列出内存中引用模块的版本。跨项目完整表见 engineering.json|
|checkpoint、resume|file|新建检查点，恢复时以冷启动重建并验证摘要|
|undo|base|回到缓存中的父版本，父版本已淘汰则拒绝|
|search、export|design、out、assembly|尝试有限布局策略或导出到新目录，装配按需生成|

示例中每行都是一条独立 query。先发送 [gateway.json](../examples/family/gateway.json) 的完整内容求解接口板，再依次发送以下查询。

```json
{"op":"query","kind":"part","id":"U1"}
{"op":"query","kind":"net","id":"VCC"}
{"op":"query","kind":"instance","cursor":0,"limit":2}
{"op":"query","kind":"stage","id":"pi"}
{"op":"query","field":"/geometry_hash"}
{"op":"build","edit":{"/case_um":12000},"preview":true}
{"op":"impact","module":"ldo"}
```

kind 还可取 module 和 pin。pin 以器件为索引返回该器件的引脚集合。查询网络可取跨模块关系。edit 只替换已存在字段。若初始声明没有 case_um，需在 design 中先显式提供。预览不会推进会话，显式传入旧 base 可分支。几何摘要相同不等于电气或装配合格。status 为 qualification_required 时需重新证明变化的电气模型。review_required 仍有工程审查，详细原因应读取相应报告。
