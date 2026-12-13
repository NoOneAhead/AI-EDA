# 0.4.0 器件、约束与 AI 操作协议

## 按料号查询和添加器件

运行位置为便携包根目录。源码树中用 `target/release/aieda.exe` 代替 `dist/aieda.exe`。不传参数的 `catalog` 保留 0.3 的 ATtiny412-SSN 查询入口。

```powershell
.\dist\aieda.exe catalog list
.\dist\aieda.exe catalog STM32F103C8T6 pin.PA6
.\dist\aieda.exe catalog STM32F103C8T6 pin.16
.\dist\aieda.exe catalog TLV75533PDBVR constraints
.\dist\aieda.exe catalog ABM7-8.000MHZ-18 parameters
```

`list` 只枚举文件名。单条查询只打开命中的 UTF-8 JSON 文件和同名 `.sha256`，可取一个顶层字段、引脚名或脚号。文件最多 128 KiB。默认在可执行文件所在目录及其上三级目录中找 `library`。开发环境优先查看 `CARGO_MANIFEST_DIR/library`。显式指定 `AIEDA_LIBRARY` 时只读该目录，适合并存多个库版本。

新增型号时参考 [TLV75533PDBVR.json](../library/TLV75533PDBVR.json)、[STM32F103C8T6.json](../library/STM32F103C8T6.json) 或 [CRCW080510K0FKEA.json](../library/CRCW080510K0FKEA.json)。文件名为 `<mpn>.json`。仅接受 1～40 个 ASCII 字母、数字及 `._-+`，首字符为字母或数字。

| 字段 | 语义 |
|---|---|
| format、mpn、manufacturer、revision | 格式号 1、与文件名相同的订货号、厂商、模型版本字符串 |
| sources | 非空来源字符串数组，建议写原厂 URL、图号、页码及文档修订号 |
| package、geometry | 封装标识符和生成参数。相同封装名允许各型号使用不同的原厂焊盘 |
| pins | 按物理脚号从 1 连续排列。每项包含 number、唯一 name 和 role，中心焊盘也占一个脚号 |
| functions、recommended | 可选的引脚名到功能文字映射、推荐外围说明。作为给设计者的上下文，不自动转化为布线约束 |
| parameters | 工作参数。具名 R0805、C0805 需要 value 字符串。其他说明性参数不触发电气检查 |
| supply_mv | 含 power_in 的型号需要提供两个整数，表示可接受的标称电压上下限，单位 mV。当前同一器件的输入脚共用范围 |
| constraints | 必填对象。无规则时写 `{}`。tie 是需同网的两个脚名组成的数组的列表。bypass 的每条记录含 pin、return、value、center_um 和 trace_um |

`role` 可取 `gpio`、`nc`、`power_in`、`ground_in`、`source(3.3V)` 等[电气角色](../README.md)。分清芯片可复用功能和项目当前用途，板级 `pin` 为可配置端子设置角色。检查模型、来源和引脚顺序，更新 revision 后执行 `aieda catalog seal 料号`。命令先校验模型结构，再写入原始文件的 SHA-256。请把两个文件一起纳入版本管理。不要给来源不明的修改自动重签摘要。校验失败时检查 `E_DIGEST`，换行和编码变化也会改变摘要。新建器件无需重编译。会话中已载入的快照保持原版本，切换库后应新开会话，历史设计的回读需要相应版本的器件库。

## 封装预检

```powershell
.\dist\aieda.exe footprint 'lqfp(48,0.50mm,8.50mm,1.20mm,0.30mm)' 90
.\dist\aieda.exe footprint 'qfn(16,0.50mm,3.00mm,0.80mm,0.25mm,1.60mm)'
.\dist\aieda.exe footprint 'chip(3.40mm,0.80mm,1.70mm,4mm,2.5mm) reverse'
.\dist\aieda.exe footprint 'header(2,3,2.54mm,1.80mm,1.02mm)'
```

- `dual/soic/tssop`、`quad/lqfp/qfn` 和 `sot` 依次给外圈引脚总数、节距、两排中心距、焊盘径向长度和切向宽度。尺寸采用偶数微米，旋转支持 0、90、180、270 度。零度左上为一脚，沿左边向下编号。
- `qfn` 或 `quad` 可加第六个参数作为中心方形裸露焊盘边长。新 `qfn` 会生成 2×2 钢网窗口，边长至少 0.8 mm 且为 8 µm 的整数倍，窗口间隔 0.2 mm。旧 `quad` 保留整面开口。
- `chip` 输入两焊盘中心距、焊盘宽和高，可另加本体宽和高。零度一脚在左。`header` 输入行数、列数、节距、铜盘外径和通孔直径，逐列由上到下编号。末尾可加空格和 `reverse` 反转外圈脚号，中心焊盘保持最后一个编号。
- 输出 `courtyard` 为占位框的左下及右上坐标，`copper/mask/paste` 以中心 x、y、宽、高描述每个开口，单位 µm。通孔排针没有钢网开口。使用 `footprint 名称 = 生成参数` 可以在板内定义封装。具体料号仍须按各自原厂图纸复核，通用几何测试不代表已验证同族所有器件。

## 网络和空间规则

以下是独立语句示例，使用前请确保相应网络和器件已在工程中定义。

```text
class rail power width=0.25mm gap=0.2mm = VIN,V33,GND
class data signal width=0.2mm gap=0.25mm = P,N
hard top OSC_IN,OSC_OUT
hard length OSC_IN max=16mm
soft=3 match SCK,SDO,SDI max=8mm
hard diff P,N max=0.25mm spacing=2mm
keepout place 0mm,0mm,5mm,5mm
keepout route 0mm,0mm,5mm,5mm
require distance(U1.PD0,Y1.1) <= 10mm
bypass C1.1 = U1.VDD_1
pose R1 = 14mm,18mm,0
```

同一网络只允许一个类别，异网间执行两者净距的较大值。类别描述走线策略，供电脚和电源来源另由 ERC 建模。线长为各段中心线长度之和，包含支路。match 限制最长与最短网络的长度差，diff 额外检查同层中心距离上限、双端、等宽及过孔数。它不提供阻抗保证。length、match 和 diff 可选择 hard 或 soft，软权重为 1～10000 的整数。禁区、距离、供电和顶层要求为硬条件。pose 指定对象的绝对姿态，仍检查区域、距离及旋转限制。导出增量方案时记录实际放置以便复验。

## 最小 MCP 会话

使用 `aieda mcp` 启动并初始化，完整客户端见 [edit_session.py](../examples/edit_session.py)。以下均为 tools/call 的工具名和 arguments。第一行用真实文件内容替换占位文本。

| 工具 | arguments | 结果 |
|---|---|---|
| inspect | `{"topic":"catalog","mpn":"STM32F103C8T6","field":"pin.PA6"}` | 无需打开设计 |
| eval | `{"code":"<filter4.board 全文>"}` | 首次成功得到 rev 1 |
| tx | `{"base":1,"action":"checkpoint","tag":"start"}` | 保存起点 |
| eval | `{"base":1,"edits":[{"id":"R1","at_um":[14000,18000]}],"preview":true,"delta":true}` | 局部预检，版本不变 |
| eval | `{"base":1,"edits":[{"id":"R1","at_um":[14000,18000]}],"branch":"moved","delta":true}` | 保存候选，当前设计不变 |
| tx | `{"base":1,"action":"compare","tag":"moved"}` | 候选相对当前的差量 |
| tx | `{"base":1,"action":"checkout","tag":"moved"}` | 切换至候选，rev 2 |
| inspect | `{"topic":"work"}` | 重算的网络及实际搜索量 |
| inspect | `{"target":"R1.1"}` | 查一个物理端子 |
| tx | `{"base":2,"action":"rollback","tag":"start"}` | 恢复起点，rev 3 |
| tx | `{"base":3,"action":"drop","tag":"moved"}` | 释放候选 |

- `edits` 为 1～128 个不同对象的原子操作。每项有 id，并指定 at_um、rot、value 中至少一个。坐标采用整数微米，旋转为绝对角度。value 只支持顶层通用 R0805/C0805。具体料号更换使用 patch，避免 BOM 失配。edits 不能同时带 code、patch、variant 或 batch。预检和命名分支互斥。两者均省略时提交成功的变更。
- `inspect` 可单独读取对象、网络、引脚或 topic。用 constraints 读取限长、匹配和差分的测量值，congestion 获取 5 mm 分块热点，footprint 配合 geometry 和 rotation 读取几何。CLI 的 `place FILE` 只放置，`analyze FILE` 返回约束及热点，`profile FILE` 计各阶段耗时。`edit FILE JSON` 可一次性测试一组 edits。
- MCP 工具结果在 `content[0].text`，包含 status、rev 和内核耗时 us。检查 isError 及 status，搜索成功执行也可能返回 no_candidate。错误含 code、error、hint 和可定位时的 location，电气错误列在 issues。遇 E_STALE 先更新当前版本，遇 E_BUDGET 或 E_CONGESTION 检查受阻网络和区域，不应自动降低规则。
- 求解结果包含约束结论和 cost，`delta=true` 需要已有基版。只取修改、删除的对象及网络标识和长度、孔数等变化，进一步细节用 inspect。测量口径和升级重算的边界见[架构说明](architecture-040.md)。命名分支和检查点共享 16 个槽位，标签长 1～64 字节。进程退出后会话释放，需保留的成果应先 export。
