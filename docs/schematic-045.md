# HDI 原理图审查

`schematic_review` 从已放置的 HDI 板和逻辑端子表生成可索引的多页 SVG。全板图按同名网络连接，网络或器件过滤适合读取局部细节。无源信号链视图额外绘制指定端口之间的串联器件、支路负载和返回网络。所有图面按需生成。

## 生成一张端口到 ADC 的图

在项目根目录运行下列命令。示例从[传感器接口输入](../examples/acceptance/sensor.json)重新求解，假设可执行文件在 PATH 中。指定的输出目录必须尚未创建，父目录应存在。

```python
from pathlib import Path
import json, subprocess

def hdi(q, *args):
    p = subprocess.run(["aieda", "hdi", "-", *args],
                       input=json.dumps(q).encode(), stdout=subprocess.PIPE)
    return json.loads(p.stdout)

src = json.loads(Path("examples/acceptance/sensor.json").read_bytes())
board = hdi(src | {"detail": True, "stage": "route"})
view = {"op": "schematic_review", "design": board,
        "books": ["analog", "precision", "ddr", "ether", "can485"]}
print(hdi(view | {"path": {"from": "J2.1", "to": "U1.6",
                          "return_pins": ["J2.2", "U1.1"]}}, "--out", "adc-review"))
print(hdi(view | {"net": "SCLK"}))
print(hdi(view | {"part": "U1"}))
```

打开 `adc-review/page-001.svg`。本例从 J2.1 经 XT2（100 kΩ）和 R2（4.7 kΩ）到 U1.6。XT2 之后的节点 IN2 通过 XB2（49.9 kΩ）回地，AIN2 经 C2（10 nF）回地。J2.2 和 U1.1 为明确指定的返回端。电流通道可指定 J1.1、U1.7 和返回 J1.2、U1.1，可见分流电阻 XS1 和滤波器件。地线表示同一逻辑网络，不表示零压降或实际电流流向。

## 接口与证据

| 字段 | 含义 |
| --- | --- |
| `design` | 详细设计，原理端子表来自 `schematic` 或顶层 `bom/nets/nc`。依次选用 `solution.board`、顶层 `board`、`placement.board`、`request.board`。必须提供可编译的实际放置结果 |
| `net`、`part`、`path` | 三选一，缺省全板。全量核对后才过滤。局部视图的 `coverage.complete=false` |
| `books` | 可选白名单。按指定名称核对器件库 schema、单位和 SHA-256。仅依据 MPN、双端功能名、盘位和尺寸匹配标注 R、C、L 公称值。未识别件保留完整针脚框，不按位号猜器件类型 |
| `detail` | 缺省只返回摘要。置真在响应中附带 `mapping` |
| `preview_page` | 从 1 开始，返回指定页的 `preview_svg`。缺省且未指定 `--out` 时无需绘制 SVG |
| `--out` | 新目录只写 `schematic.json` 和 `page-NNN.svg`。不向制造目录追加文件。摘要含映射 SHA-256，映射的 `pages` 对已绘制页给出 SVG SHA-256 |

白名单包含 `analog`、`precision`、`bga`、`can485`、`ether`、`usb_parts`、`thermal_parts`、`ddr`、`phase`、`phase_control` 和 `fpga`。调用者无需传文件路径。校验摘要可发现数据不一致，不能证明第三方来源的真实性。

`SchematicReview/1` 中的 `schematic` 是可编辑的 BOM、网表与 NC 端子投影。修改后须重新绑定原设计并复核 PCB，编辑投影不会改动原工程。每个实体焊盘包括 NC 在全图恰好出现一次，缺球位不生成假焊盘，板级探点不作为器件引脚。映射的 `terminals` 记录物理坐标与焊盘尺寸（µm）、层号、器件、针号、功能、角色、网络、页码、分块、左右位置和行号。通过 `net_pages` 可按网定位所有相关页。按端数组织主符号，小器件优先放在与其共享低扇出网络、物理距离较近的主符号之后。大封装分块并标记序号，长标签换行，末页平衡栏高。

信号链只搜索已匹配、端子均为无源角色的 R/L 边，排除地和已声明的供电负载网。每条选中边逐一移除再测试可达性，存在多条已知路径则拒绝。电容不作穿越边。直接接地的无源支路与串联边分别列出，其他分叉端子列入 `unmodelled_taps`。忽略 `ether` 库时 XB2.1 会列为未建模，缺失串联器件证据时不产生信号链图。两端必须各给出同器件的不同接地端。最多 4 个串联器件，每个节点至多 2 条直接接地支路。标识过长或拓扑复杂可使用全图或网络查询。这里的路径不表示直流导通证明、传递函数、阻抗、滤波性能或有源器件行为。

## 失败保留

- `Board::compile` 和制造核对共用的端子绑定检查先执行。BOM、NC、网络或端子归属不符时返回 `binding_conflict`，不写文件。摘要中列出前 3 项，详情保留完整差异。
- 有路由数据时重跑原生几何、连通与匹配检查。上游 `open` 与冷复核发现的未通或配长问题取并集，以红色标记。多份报告矛盾、板标识变化、路线无效和上游失败会保留诊断。缺少路线时为 `unrouted`。无效路线或未布线时的零个标记不能解释为全部连通。
- `ok=true` 只表示生成成功。图面 `HOLD` 提醒存在未完成项或不一致，`REVIEW` 也不代表放行。固定 `electrical_pass=null`、`qualified=false`、`measured=false`。板上热筛查、器件额定、信号完整性、实物验证须另审。
- 图面无脚本或外链。动态文字按 XML 转义，禁止控制字符和方向重排符。每页采用 2000 × 1414 坐标，检查文字放置边界与符号分块，最多 384 页、已生成 SVG 总计 32 MiB、写出的映射 16 MiB。独立脚本复核坐标与同一基线文字框；特定查看器的字体可用性和像素级效果仍需查阅。

## 复现与局部验证

```powershell
cargo test --offline hdi::sheet -- --test-threads=1
python experiments/schematic_045.py --exe target/release/aieda.exe --out build/sheet-run
```

脚本对当前的传感器、BGA 和双总线入口重新求解，并读入保存的 v0.39 DDR 和 v0.40 以太网设计。独立从原始封装坐标计算翻面、旋转和焊盘位置，逐页解析可见文字与 NC 标记，同源端子表、物理焊盘和映射三方核对。SVG 篡改反例会同步重算文件哈希，以检验解析器能否发现实际内容错误。结果与单次冷进程耗时保存在 `summary.json`，耗时包括进程启动及读写，不含上游设计求解。

| 隔离副本首轮全板样本 | 器件 | 实体端子 | NC | 网络 | 页 | 保留条件 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 混合传感器 | 39 | 121 | 11 | 24 | 3 | 条件性板级筛查 |
| BGA 控制器 | 38 | 246 | 84 | 38 | 4 | 只核几何 |
| 双总线 | 20 | 60 | 3 | 14 | 2 | 原温升筛查失败 |
| DDR3L | 173 | 825 | 128 | 110 | 13 | 历史布线 73 项未通或配长问题，2 项时钟硬失败 |
| 以太网 | 131 | 551 | 148 | 67 | 9 | 历史样本仅放置 |

上述为软件投影与回读结果。没有硬件操作，不能据此判断制造合格、协议一致性或实物性能。
