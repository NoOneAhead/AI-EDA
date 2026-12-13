# AI-EDA 0.2.0

供 AI 本地调用的实验性双层 PCB 设计引擎。外部模型提交一份 `.board` 文本，Rust 程序求解位置、走线与过孔，检查连接关系并返回 JSON。查看原理图、PCB 或导出制造样本时才生成文件。运行无需 KiCad、图形桌面、网络、模型密钥或 Rust 开发环境。

**验收范围限定在示例和已实现的几何规则。** 输出标记为 `candidate`。封装是演示尺寸，尚未核对实际料号、电气功能、热设计、信号完整性和板厂工艺，也没有实物验证。请勿直接投产。

新版本支持参数化 IC 封装、按区域自动布局、45° 走线和单层整板覆铜。用 `explore` 在一次调用中比较最多 8 个候选，再用 `eval` 选中已验证的布局和走线。

## 第一次运行

从 [GitHub Releases](https://github.com/NoOneAhead/AI-EDA/releases) 下载 Windows x64 便携包，解压后在包的根目录打开 PowerShell。如果使用 Git 克隆源码，请先按文末说明构建，再将下列命令的 `dist` 换成 `target\release`。

```powershell
.\dist\aieda.exe eval .\examples\filter4.board
.\dist\aieda.exe inspect .\examples\filter4.board C1
.\dist\aieda.exe inspect .\examples\filter4.board OUT1
.\dist\aieda.exe export .\examples\filter4.board --out .\build\run1 --views
.\dist\aieda.exe verify .\build\run1
```

四路示例应得到 14 个对象、9 个网络、190800 µm 走线和 0 个过孔。打开 `build\run1\board.svg` 查看布线，打开 `schematic.svg` 查看按网络标签连接的原理图。重复导出需选用新目录，已存在时返回 `E_EXISTS`。

| 输入 | 验证重点 |
|---|---|
| [analog.board](examples/analog.board) | 自定义 8 脚双列封装、区域放置、非网格焊盘和底层 GND 覆铜 |
| [quad.board](examples/quad.board) | QFP32、72 个焊盘和 26 个网络，保留已选方案 4，方案 0 可复现 A4 阻塞 |
| [filter.board](examples/filter.board) | 两路 RC、显式空脚、邻近放置、多端地网 |
| [filter4.board](examples/filter4.board) | 四路 RC、移动 R1 时复用其他走线 |
| [crossing.board](examples/crossing.board) | 顶层交叉的两组端点，换层用两个过孔。将 `vias=on` 改为 `vias=off` 可复现求解失败 |

`spec` 打印完整的两路示例，`spec analog` 输出 8 脚设计。`eval`、`inspect` 和 `export` 都可用 `-` 从标准输入读取。求值和检查失败时退出码非零，标准输出含 `status` 和 `error`。CLI 每次从头求解，反复改板优先用 MCP 常驻会话。

## 比较候选并重现布局

```powershell
.\dist\aieda.exe explore .\examples\quad.board
.\dist\aieda.exe inspect .\examples\quad.board U1 --variant 4
.\dist\aieda.exe export .\examples\quad.board --variant 4 --out .\build\quad4 --views
.\dist\aieda.exe verify .\build\quad4
```

`explore FILE [COUNT [VIA_COST_UM]]` 从编号 0 开始，默认比较 8 个策略。排序分数是走线长度加上过孔数乘以过孔代价，越低越优。代价默认 4000 µm，可设为 0 至 1000000 的整数。线长按每段中心线四舍五入至微米，不计覆铜和垂直孔长。这个分数用于比较候选，不代表电气性能。

| 八脚示例的命令 | 选中编号 | 走线长度 | 过孔 |
|---|---:|---:|---:|
| `explore examples/analog.board` | 0 | 103.159 mm | 1 |
| `explore examples/analog.board 8 0` | 4 | 102.971 mm | 2 |

- 编号 0 至 3 依次采用第一个具有多个可行朝向的自动布局器件的第 1 至第 4 优朝向，不足 4 种时循环。编号 4 至 7 复用相应布局并反转初始布线顺序。并行工作线程最多 4 个，排序和编号与线程完成顺序无关。
- `best` 指向排名第一的编号。`candidates` 折叠物理结果相同的方案，`equivalent` 列出别名。`route_solves` 是实际布线任务数，单个任务可能重试。`failures` 按编号记录受阻原因。搜索本身成功但没有可行解时，`status=no_candidate` 且 `best=null`，此时不要导出。
- `eval`、`inspect` 和 `export` 都接受 `--variant N`，导出源码含所选的 `variant = N`。在相同版本、相同输入下重算。命令行的 `explore` 不会修改源文件。

## AI 如何连续改板

有 Python 3 的环境可直接运行 `python .\examples\edit_session.py`。该脚本用标准库模拟客户端，依次移动 R1、回读四路板、比较另一块八脚板的候选、选用缓存结果并恢复初始设计。演示结束自动清理临时输出。

以 `aieda.exe mcp` 启动 stdio 服务，每行一条 JSON-RPC 消息。进程内保留一份设计，退出时释放。下方是支持 `mcpServers` 的客户端配置示例，按实际解压位置调整路径。导出目录相对于服务工作目录，启动时选用可写目录。

```json
{
  "mcpServers": {
    "aieda": {
      "command": "E:/Project/AI-EDA/dist/aieda.exe",
      "args": ["mcp"]
    }
  }
}
```

完成 MCP 初始化后，用 `tools/list` 获取工具描述。下表每行是一次 `tools/call` 的工具名和 `arguments`。将首行的占位文字替换为文件全文，或先用 `inspect` 和 `{"topic":"example"}` 取得两路示例。工具返回的 JSON 文本位于 `result.content[0].text`，失败时 `result.isError` 为真。

| 工具 | 参数 | 四路示例结果 |
|---|---|---|
| `eval` | `{"code":"<filter4.board 全文>"}` | 创建版本 1 |
| `tx` | `{"base":1,"action":"checkpoint","tag":"original"}` | 保存快照，版本不变 |
| `eval` | `{"base":1,"patch":{"R1":"part(\"R0805\", \"1k\") \| at(14mm, 18mm)"}}` | 版本 2，复用 7 条网络，只改动 IN1、OUT1 的走线 |
| `inspect` | `{"target":"R1"}` | 一脚中心变为 `[13000,18000]` µm |
| `export` | `{"base":2,"dir":"filter_run1","views":true}` | 导出修改后的设计 |
| `tx` | `{"base":2,"action":"rollback","tag":"original"}` | 恢复原设计，版本升至 3 |

- 始终使用上次返回的 `rev` 作为写操作的 `base`。过期请求返回 `E_STALE`。失败的修改不改变设计或版本，完全相同的源码返回 `unchanged`。
- `patch` 用赋值左侧名称定位对象，替换等号右侧整行。每次最多 128 项。新增或删除对象、调整规则时发送完整 `code`。通过 `inspect` 的 `{"topic":"source"}` 读取当前文本，空参数取得索引。
- `tx` 支持最多 16 个命名快照和单步 `undo`。导出只接受新的一级目录名，可用 ASCII 字母、数字、下划线和短横线。
- 修改时重新解析和放置，在板框、规则、端点及当前障碍允许时复用走线，随后复查全板。增量会话可保留历史路径，单独重算源码可能得到不同的合法路径。留存选定结果时请保存整个导出目录。

### 在 MCP 中选用方案

`inspect` 的 `{"topic":"analog"}` 可取得新示例。在新会话中调用 `explore`，参数为 `{"code":"<analog.board 全文>","count":8,"via_cost_um":0}`。有当前设计时可以省略 `code`，传入 `base` 校验版本。搜索不会更改当前设计或 `rev`。

如果返回 `rev=0, batch=1, best=4`，调用 `eval` 并传入 `{"base":0,"batch":1,"variant":4}`。返回的 `from_explore=true` 表示直接使用已检查的布局和走线。每个会话只保留最近一批，下一次搜索、成功改板、回滚或撤销会使旧批次失效。过期批次或不可用的编号返回 `E_BATCH`。使用批次号时不能同时提交 `code` 或 `patch`。若要从当前源码重新选择策略，可传 `{"base":1,"variant":0}`。

## 设计文本

一行一条语句，`#` 引入注释。长度用 `mm`，最多三位小数，内核以整数微米计算。坐标原点在板框左下角，X 向右、Y 向上。示例中的 `rules` 行也是默认值。

```text
board pair = rect(20mm, 10mm) | layers(2)
rules grid=0.2mm width=0.2mm gap=0.2mm edge=0.4mm via=0.6mm drill=0.3mm vias=on
J1 = part("HDR2") | at(3mm, 6mm)
R1 = part("R0805", "1k") | at(10mm, 6mm)
TP1 = part("TP") | at(17mm, 6mm)
net IN = [J1.1, R1.1]
net OUT = [R1.2, TP1.1]
nc = [J1.2]
require distance(TP1.1, R1.2) <= 6mm
```

- 名称以 ASCII 字母开始，后面可用字母、数字、下划线。每个引脚必须且只能出现一次，每个网络至少两个引脚。闲置脚显式放入 `nc`。
- `at` 固定位置，`rotate(90)` 逆时针旋转，支持 0、90、180、270 度。`near(J2.1, max=3mm)` 在半径内寻找最近的合法位置，比较本器件一脚与目标脚中心。按固定件、自动布局件、邻近件三个阶段放置，同阶段按源码顺序处理，半径最大 10 mm。`require distance` 检查中心直线距离。
- `R0805`、`C0805` 需填值，参考点在中心，未旋转时一、二脚分别偏移 −1、+1 mm，焊盘为 1.2 × 1.4 mm。`TP` 是直径 1.2 mm 的顶层测试点。`HDR2/3/4/5/6/8` 分别表示对应脚数的单排连接器，一脚在参考点，其余脚默认向下排列，间距 2 mm，焊盘直径 1.4 mm，孔径 0.8 mm。
- 仅支持每边 4 至 200 mm 的双层矩形板，每层最多 40 万个网格点，最多 96 个对象、256 个焊盘。网格可用 0.1、0.125、0.2、0.25、0.5 mm。器件参考点须落在网格上。IC 的物理焊盘中心保留原始偏移，检查引脚时 `at_um` 为实际中心，`entry_um` 为焊盘内部的网格接入点。找不到接入点时返回 `E_GRID`，请减小 `grid`。
- 布线采用双层网格 A*，默认 `angles=90` 保持正交，`angles=45` 增加四个斜向移动方向。弯折、换层有额外代价，受阻时有限次调整顺序。`E_ROUTE` 表示当前搜索失败。`vias=off` 禁止新增过孔，保留通孔连接器。

### 参数化封装、区域和覆铜

下面是 [analog.board](examples/analog.board) 中的关键语句，完整输入包含板框、连接器和网络。

```text
footprint Device8 = dual(8, 1.27mm, 5.4mm, 1.6mm, 0.6mm)
U1 = part("Device8", "Demo8") | auto(7mm, 4mm, 23mm, 16mm)
C1 = part("C0805", "100nF") | rotate(90) | near(U1.8, max=4mm)
pour GND = bottom
```

- 封装先声明再引用。参数依次为外圈脚数、同侧脚距、两排焊盘中心线间距、焊盘径向长度和切向宽度。使用偶数微米尺寸。双列 `dual` 支持 4 至 64 个偶数脚，四边 `quad` 支持 8 至 128 个脚且脚数为 4 的倍数，`sot` 支持 3、5 或 6 脚。零度时一脚位于左上角，沿左边向下逆时针编号。三脚右侧单脚居中，五脚右侧两脚与左侧外端对齐。
- `quad` 可用第六个参数给出中心方形焊盘的边长。该焊盘有独立脚号，必须加入网络或 `nc`。内置示例为 `SOIC8`、`SOIC14`、`SOIC16`、`SOT23`、`SOT23_5`、`SOT23_6`、`QFP32`、`QFN16`。其中 `QFN16` 的中心焊盘为 17 脚。钢网按焊盘整面开口，不会自动给中心焊盘分窗。
- `auto()` 使用全板，`auto(xmin,ymin,xmax,ymax)` 要求整个器件占位框在区域内。默认试四个朝向，添加 `rotate` 可锁定角度。引擎由粗到细搜索，按各引脚到同网已放引脚的最近距离平方和排序，同时检查间距和已知距离约束。它不保证全局最优。把某个器件从 `auto` 改为 `at` 会改变放置顺序，其他自动布局器件可能连带移动。
- 每板可用一条 `pour NET = top` 或 `pour NET = bottom`。布线结束后从整板裁去异网和板边禁区，以半线宽为行距生成相互重叠的圆头铜线，丢弃未连到目标网络的孤岛。指定层须有该网络的铜，不能凭空建立跨层连接。覆铜随修改重建，最多 100 万个采样格，全部铜图元合计上限 4096 个。当前不支持局部多边形、热焊盘、多区域覆铜、差分对或电路仿真。

## 导出和回读

`export` 写入两层铜、两层阻焊、顶层钢网、板框共六个 Gerber 文件和 `PTH.drl` 钻孔文件。附带源码、`routes.json`、`bom.csv`、`placement.csv` 和校验清单 `manifest.json`。BOM 排除测试点，坐标表只列顶层贴片件。走线段按 `[x1,y1,x2,y2,layer]` 排列，单位 µm，层号 1 为顶层，2 为底层。`routes.json` 的可选 `pour` 字段记录覆铜网络、层、线宽及每行端点。`--views` 另加两张 SVG。

`verify` 在本程序支持的格式子集内，从铜和孔重建连接，检查断路、短路、浮铜、间距、板边、孔环、板框及阻焊和钢网开口，并核对文件 SHA-256。`scope=cam_subset` 限定通过范围。摘要用于发现意外改动，不提供签名认证。参考 [Gerber 格式](https://www.ucamco.com/files/downloads/file_en/554/gerber-layer-format-specification-revision-2026-05_en.pdf)、[XNC 格式](https://www.ucamco.com/files/downloads/file_en/452/xnc-format-specification-revision-2021-11_en.pdf) 和 [MCP 工具协议](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)。

## 源码构建与复测

在源码目录使用 Rust 1.88 或更新版本，Windows x64 使用 MSVC 和 Windows SDK。构建产物在 `target\release\aieda.exe`。直接依赖仅有 `serde_json` 和 `sha2`。

```powershell
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --release --locked
cargo build --release --locked
python -I -S .\experiments\bench_engine.py .\target\release\aieda.exe
python -I -S .\experiments\bench_explore.py .\target\release\aieda.exe
```

`src/lang.rs` 和 `model.rs` 定义输入与几何，`footprint.rs` 生成焊盘，`place.rs` 求解位置。`route.rs` 求解走线，`fill.rs` 生成覆铜，`check.rs` 提取物理连通关系。`explore.rs` 负责候选去重、并行计算和排名。`engine.rs` 和 `mcp.rs` 管理查询与版本。`fab.rs`、`readback.rs` 和 `view.rs` 负责导出、回读和可选视图。`tests/cli.rs` 从进程外测试，包含故意损坏铜、孔和其他文件的反例。

源码目录中的 `output/v0.2.0` 保存五组输出和本机基准，上一版样本保留在 `output/v0.1.0`。`bench_engine.py` 测量 30 次 CLI 进程求值、预热后各 100 次会话改板与查询。`bench_explore.py` 每种板型预热 2 轮、测 12 轮，分别测量 8 个候选的整批比较、从缓存选用、在同一 MCP 进程重新求解的往返用时。计时不含模型推理和渲染。QFP32 示例在本机的三项中位数为 357.36、0.21、25.93 ms，完整结果见 `bench-explore.json`。

运行 `uv run --with gerbonara==1.6.3 python experiments/check_exports.py` 可用另一套解析器复核五组示例文件的板框角点、孔数、钢网图元数、双面孔位和铜线端点、层号、线宽。程序运行时不加载该库。
