# AI-EDA 0.1.0

供 AI 本地调用的实验性双层 PCB 设计引擎。外部模型提交一份 `.board` 文本，Rust 程序求解位置、走线与过孔，检查连接关系并返回 JSON。查看原理图、PCB 或导出制造样本时才生成文件。运行无需 KiCad、图形桌面、网络、模型密钥或 Rust 开发环境。

**验收范围限定在示例和已实现的几何规则。** 输出标记为 `candidate`。封装是演示尺寸，尚未核对实际料号、电气功能、热设计、信号完整性和板厂工艺，也没有实物验证。请勿直接投产。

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
| [filter.board](examples/filter.board) | 两路 RC、显式空脚、邻近放置、多端地网 |
| [filter4.board](examples/filter4.board) | 四路 RC、移动 R1 时复用其他走线 |
| [crossing.board](examples/crossing.board) | 顶层交叉的两组端点，换层用两个过孔。将 `vias=on` 改为 `vias=off` 可复现求解失败 |

`spec` 打印完整的两路示例。`eval`、`inspect` 和 `export` 都可用 `-` 从标准输入读取。求值和检查失败时退出码非零，标准输出含 `status` 和 `error`。CLI 每次从头求解，反复改板优先用 MCP 常驻会话。

## AI 如何连续改板

有 Python 3 的环境可直接运行 `python .\examples\edit_session.py`。该脚本用标准库模拟客户端，依次移动 R1、查看影响、导出到临时目录、回读并恢复初始设计。演示结束自动清理临时输出。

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
- `at` 固定位置，`rotate(90)` 逆时针旋转，支持 0、90、180、270 度。`near(J2.1, max=3mm)` 在半径内寻找最近的合法位置，比较本器件一脚与目标脚中心。先放固定件，再按源码顺序放置邻近件，半径最大 10 mm。`require distance` 检查中心直线距离。
- `R0805`、`C0805` 需填值，参考点在中心，未旋转时一、二脚分别偏移 −1、+1 mm，焊盘为 1.2 × 1.4 mm。`TP` 是直径 1.2 mm 的顶层测试点。`HDR2/3/4/5/6/8` 分别表示对应脚数的单排连接器，一脚在参考点，其余脚默认向下排列，间距 2 mm，焊盘直径 1.4 mm，孔径 0.8 mm。
- 仅支持每边 4 至 200 mm 的双层矩形板，每层最多 40 万个网格点，最多 96 个对象、256 个焊盘。网格可用 0.1、0.125、0.2、0.25、0.5 mm。焊盘中心须落在网格上。
- 布线采用双层正交网格 A*，对弯折、过孔增加代价，受阻时有限次调整顺序。`E_ROUTE` 表示本次搜索失败。`vias=off` 禁止新增过孔，保留通孔连接器。尚未支持复杂 IC、任意外形、覆铜、差分对及电路仿真。

## 导出和回读

`export` 写入两层铜、两层阻焊、顶层钢网、板框共六个 Gerber 文件和 `PTH.drl` 钻孔文件。附带源码、`routes.json`、`bom.csv`、`placement.csv` 和校验清单 `manifest.json`。BOM 排除测试点，坐标表只列顶层贴片件。走线段按 `[x1,y1,x2,y2,layer]` 排列，单位 µm，层号 1 为顶层，2 为底层。`--views` 另加两张 SVG。

`verify` 在本程序支持的格式子集内，从铜和孔重建连接，检查断路、短路、浮铜、间距、板边、孔环、板框及阻焊和钢网开口，并核对文件 SHA-256。`scope=cam_subset` 限定通过范围。摘要用于发现意外改动，不提供签名认证。参考 [Gerber 格式](https://www.ucamco.com/files/downloads/file_en/554/gerber-layer-format-specification-revision-2026-05_en.pdf)、[XNC 格式](https://www.ucamco.com/files/downloads/file_en/452/xnc-format-specification-revision-2021-11_en.pdf) 和 [MCP 工具协议](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)。

## 源码构建与复测

在源码目录使用 Rust 1.88 或更新版本，Windows x64 使用 MSVC 和 Windows SDK。构建产物在 `target\release\aieda.exe`。直接依赖仅有 `serde_json` 和 `sha2`。

```powershell
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --release --locked
cargo build --release --locked
python -I -S .\experiments\bench_engine.py .\target\release\aieda.exe
```

`src/lang.rs` 和 `model.rs` 定义输入、器件和几何。`route.rs` 求解走线，`check.rs` 提取物理连通关系。`engine.rs` 和 `mcp.rs` 管理查询与版本。`fab.rs`、`readback.rs` 和 `view.rs` 负责导出、回读和可选视图。`tests/cli.rs` 从进程外测试，包含故意损坏铜、孔和其他文件的反例。

源码目录中的 `output/v0.1.0` 保存三组输出和本机基准。`bench_engine.py` 测量 30 次 CLI 进程求值、预热后各 100 次常驻改板与查询，计时不含模型推理和渲染。若要使用另一套解析器抽查示例文件，运行 `uv run --with gerbonara==1.6.3 python experiments/check_exports.py`。这项可选测试检查板框角点、孔数、钢网图元数量和双面孔位，程序运行时不加载该库。
