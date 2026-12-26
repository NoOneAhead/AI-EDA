<div align="center">

# AI-EDA

**AI 原生 · 离线确定性 · 零幻觉约束驱动的 Rust 原理图 / PCB / CAM / 3D 全栈电子设计引擎**

*Offline, deterministic, constraint-driven schematic, PCB, CAM, and 3D design engine built in Rust for AI agents and hardware engineers.*

[![Release v1.0.0](https://img.shields.io/badge/release-v1.0.0-2563eb?style=flat-square)](https://github.com/NoOneAhead/AI-EDA/releases/tag/v1.0.0)
[![License: MIT](https://img.shields.io/badge/license-MIT-16a34a?style=flat-square)](LICENSE)
[![Rust 1.88+](https://img.shields.io/badge/rust-1.88%2B-ea580c?style=flat-square&logo=rust&logoColor=white)](Cargo.toml)
[![MCP Native](https://img.shields.io/badge/MCP-Native_stdio-7c3aed?style=flat-square)](https://modelcontextprotocol.io/)
[![KiCad 10 Verified](https://img.shields.io/badge/KiCad_10-DRC_%2F_ERC_Verified-0891b2?style=flat-square)](experiments/export_kicad.py)

[快速上手](#-30-秒快速上手) · [三仓生态](#-全栈硬件协同生态) · [实测验收](#-双标杆与公开十题实测验收) · [工程边界](#-工程诚实声明) · [文档索引](#-文档与历史档案) · [更新日志](CHANGELOG.md)

</div>

---

AI-EDA 是面向 AI 智能体与硬件工程团队的**离线 Rust 电子设计内核**。AI 只需以声明式 JSON（`hardware_project`）表达电路拓扑、认证料号、接口边约束与电气条件，Rust 内核即完成网表展开、电气检查、布局布线、差分等长、制造文件导出、离线 L4 审查与 3D 机械实体生成，并对全部产物绑定 SHA-256 哈希回执。**运行时无需图形界面、无需 LLM API 密钥、无需 GPU，也不依赖任何外部 EDA 商业后端。**

## 🌐 全栈硬件协同生态

AI-EDA 作为硬件系统的单一电气与几何真值源（Single Source of Truth），通过带 SHA-256 戳记的 `design.json`、`schematic.json` 与 `thermal_power_budget.json` 与下游机械外壳与固件工程无缝闭环：

```mermaid
flowchart LR
    Agent["AI Agent / 硬件工程师<br/>声明式 hardware_project JSON"] --> Core

    subgraph Core["AI-EDA v1.0.0 (Offline Rust + Python Exporters)"]
        direction TB
        Kernel["Rust 确定性内核<br/>布局 · 8向45°耦合差分 · 平面 · CAM · 回读"]
        Cert["137 颗 SHA-256 认证器件库<br/>95.62% LCSC 核验覆盖"]
        Exp["商用交付与审查管线<br/>KiCad 10 · EasyEDA · 嘉立创 · L4 6项审查 · STEP/GLB"]
        Cert --> Kernel --> Exp
    end

    OptAtlas["可选本地电路知识中间件<br/>OPENHARDWARE_ATLAS_ROOT（缺省优雅降级）"] -.-> Core

    Core -->|"design.json + schematic.json<br/>thermal_power_budget.json (SHA-256)"| MCAD["AI-MCAD<br/>3D 参数化外壳 · 开窗对齐 · B-Rep 干涉检查"]
    Core -->|"design.json + schematic.json (SHA-256)"| FW["AI-FW<br/>MCU 引脚契约审计 · 固件代码生成与编译验证"]
    Core -->|"Gerber ZIP · SMT BOM · 校准 CPL"| FAB["板厂 / PCBA 审签<br/>JLCPCB · KiCad · EasyEDA Pro/Std"]
```

- **机械协同**：[`AI-MCAD`](https://github.com/NoOneAhead/AI-MCAD) 直接消费 `design.json` 中的板框、安装孔、外伸端口包络与 `actuation_axis` 作动轴契约，自动生成参数化 3D 外壳并做全实体干涉验证。
- **固件协同**：[`AI-FW`](https://github.com/NoOneAhead/AI-FW) 直接消费同源 `design.json` 与 `schematic.json` 提取引脚映射契约，保障电路连接与固件外设初始化零漂移。

## ✨ 核心特性

| 能力域 | 核心实现 |
| :--- | :--- |
| **声明式工程内核** | 统一 `hardware_project` JSON 入口，一次确定性生成 `source.json`、`schematic.json`、`design.json`、完整 `cam/` 及逐文件 `receipt.json` SHA-256 校验清单。 |
| **高密布线与耦合差分** | 多层网格 A* 与 8 方向 45° 耦合差分对求解器，支持蛇形等长（meander）与多层回流参考检查；支持自由/限定/固定板框与局部 `review_move` 编辑/撤销。 |
| **机电对齐契约** | 支持 `layout.banks.overhang_um` / `layout.overhang` 实现板边接口齐平外伸与安全净距控制；Rust 物理层严格校验并透传 `actuation_axis`（`±x / ±y / ±z`）至 `design.json`。 |
| **137 颗认证器件库** | [`library/certified/devices/`](library/certified/devices/) 全部 137 颗器件绑定官方数据手册来源与 `.sha256` 封印，[`audit_certified_library.py`](experiments/audit_certified_library.py) 实测 LCSC 核验映射率 **`131/137 (95.62%)`**（57 Basic + 74 Extended，绝不猜造未知料号）；未认证/闭源芯片严格隔离为 `provisional`。 |
| **多平台商用交付** | Pad-aware 自动避让丝印（`gerbonara` 回读验证）、嘉立创打样 Gerber ZIP + SMT BOM + 校准 CPL、可编辑 KiCad 8/9/10（`.kicad_pro`/`.kicad_pcb`/`.kicad_sch`/`.net` + `kicad-cli` 实跑 DRC/ERC）、零爬虫 EasyEDA Pro & Standard 导出。 |
| **L4 六项离线电气审查** | [`l4_electrical_audit.py`](experiments/l4_electrical_audit.py) 覆盖直流压降、器件功耗降额、热估算、参考平面回流、引脚额定核对，以及 **Check 6（AC PDN 去耦回路电感估算 & 高速差分换层 GND 缝合过孔覆盖审查）**。 |
| **原生 STEP / GLB 3D 导出** | [`export_3d.py`](experiments/export_3d.py) 原生输出封闭流形 STEP AP214 与 glTF 2.0 GLB + 离线 WebGL HTML：支持六壁 45° 倒角梯形 HDMI / Micro-HDMI、跑道圆角 USB-C、卧式侧按轻触开关与卧式 JST-XH 建模，严格受控于器件包络（`max_overhang_mm == 0.0`）并经 CadQuery / OpenCASCADE 实体有效性实证。 |
| **MCP 原生与 3D 实时预览** | 内置零依赖 MCP `stdio` 服务与按需简报机制，提供离线 [PCB 3D 现场与修订回放](docs/pcb-preview.md)。 |

## 📊 双标杆与公开十题实测验收

所有数据均为本机实跑工具链的原始输出（含真实警告与边界，无手工修图或事后改写）：

| 验收维度 | `stm32-industrial-can-rs485-usbc-4L`<br/>（100% 认证 4 层工业商用标杆） | `raspberry-pi-5-8L`<br/>（8 层高密旗舰 SBC 标杆） |
| :--- | :--- | :--- |
| **板框与叠层** | `80 × 56 × 1.60 mm`，4 层（2 信号 + 内层 GND/PWR） | `85 × 56 × 1.60 mm`，8 层高密高速叠层 |
| **器件认证与 LCSC 覆盖** | **45 / 45（100%）认证非临时件** · **45 / 45（100%）LCSC 映射**（33 Basic + 12 Extended） | 77 器件（60 认证 + 17 诚实标注 `provisional`） |
| **布线连通与差分等长** | 38 网 **`0` 开路** · 3 / 3 差分对 PASS（最大偏斜 `362.2 µm`） | 109 网 **`0` 开路** · 16 / 16 差分对 PASS（最大偏斜 `417.2 µm` / `3.48 ps`，20 处蛇形等长） |
| **板边接口与机电契约** | `J_USBC` `xmin=-1.20 mm` · `J_BUS` `xmin=-1.90 mm`（西侧净距 `4.90 mm`）· `J_DAQ` (`S4B-XH-A`) `xmax=82.10 mm` · `J_SWD` 1×4 2.54 mm | 东/南/西 7 接口齐平外伸 · `SW_PWR` 卧式侧按（`TACT_BTN_RA_SMD`, `actuation_axis: "-x"`, `xmin=0.55 mm`） |
| **KiCad 10.0.6 DRC / ERC** | PCB DRC **`0` 错 / `0` 未连**（52 警告）· Sch ERC **`0` 错**（90 警告） | PCB DRC **`0` 错 / `0` 未连**（84 警告）· Sch ERC **`0` 错**（154 警告） |
| **丝印与铜平衡** | Pad / Drill / Edge **`0 / 0 / 0` 重叠** · 外层残铜差 `0.007%` | Pad / Drill / Edge **`0 / 0 / 0` 重叠** · 外层残铜差 `9.998%` |
| **L4 六项离线电气审查** | **`0` 失败 · `0` 未知 MPN** · Check 6 `PASS`（PDN 11/11 `<= 3.801 mm` / `5.681 nH`，差分缝合 2/2 `<= 1.852 mm`） | **`0` 失败**（`UNKNOWN`，诚实保留 14 个临时器件与 Check 6 差分缝合提示：PDN 20/20 `<= 4.952 mm`，差分缝合 9/14） |
| **原生 3D STEP / GLB** | **181 / 181** CadQuery 有效实体 · `envelope_check.ok = true`（`max_overhang_mm = 0.0`） | **261 / 261** CadQuery 有效实体 · `envelope_check.ok = true`（`max_overhang_mm = 0.0`） |
| **构建入口** | [`experiments/verify_commercial_4l.py`](experiments/verify_commercial_4l.py) | [`experiments/build_rpi5_sbc.py`](experiments/build_rpi5_sbc.py) |

- **公开十题分级验收基线（v0.74.0 冻结档案）**：**L1 `10/10` · L2 `10/10` · L3 `10/10` · L4 `0/10`**（含 BGA、DDR3L、USB、混合接口板等 10 题同修订制造与独立回读证据，完整保留 USB 温升与综合板满量程误差超限记录）。详见 [v0.74.0 公开十题与成本](docs/validation-074.md)、[完整归档工程](output/v0.74.0/project74) 与 [分级验收规则](docs/acceptance-stages-060.md)。

## 🚀 30 秒快速上手

### 1. 使用 Windows x64 便携包（免编译）

从 [Releases](https://github.com/NoOneAhead/AI-EDA/releases) 下载 `AI-EDA-v1.0.0-windows-x64.zip` 并解压，在解压目录直接运行：

```powershell
# 查看版本
.\dist\aieda.exe -V

# 从声明式工程生成完整原理图、PCB 与制造文件（每次输出到新目录）
.\dist\aieda.exe hdi examples/composition/ladder.json --out demo-ladder
.\dist\aieda.exe hdi examples/composition/controller.json --out demo-controller
.\dist\aieda.exe hdi examples/composition/attached.json --out demo-capture

# 自由板框 + 工业接线与 1x4 SWD 布局示例
.\dist\aieda.exe hdi examples/composition/layout/serial-free.json --out demo-serial
.\dist\aieda.exe hdi examples/composition/layout/controller-swd.json --out demo-swd
```

### 2. 从源码构建与运行测试

需要 Rust `1.88+`（Windows 下使用 MSVC `x86_64-pc-windows-msvc` 工具链）及 Python `3.11+`：

```powershell
# 编译 Release 二进制（产出 target/release/aieda.exe）
cargo build --release

# 运行 Rust 单元测试
cargo test --profile dev-opt --bin aieda

# 运行核心 Python 回归测试（L4 审查 / 3D STEP&GLB / 认证库审计 / 商用导出管线）
python experiments/l4_electrical_audit.py --self-test
python -m unittest discover -s experiments -p "test_export_3d.py" -v
python experiments/audit_certified_library.py --self-test
python -m unittest discover -s experiments -p "test_commercial_pipeline.py" -v

# 构建并隔离冒烟验证 Windows x64 便携包
python experiments/portable.py
```

### 3. 接入 MCP 客户端（Claude / Cursor / Antigravity / 自定义 Agent）

在支持 MCP `stdio` 的客户端配置中添加：

```json
{
  "mcpServers": {
    "aieda": {
      "command": "/path/to/AI-EDA/target/release/aieda.exe",
      "args": ["mcp"],
      "cwd": "/path/to/AI-EDA"
    }
  }
}
```

#### 常用 CLI 子命令与 MCP 工具

| 入口 | 名称 | 用途 |
| :--- | :--- | :--- |
| **CLI** | `aieda hdi <request.json> --out <dir>` | 运行 `hardware_project`、`hardware_brief`、电热求解或器件核验并导出完整工程与 `receipt.json` |
| **CLI** | `aieda eval <file.board>` | 经典 DSL 布局布线与几何/连通性求值 |
| **CLI** | `aieda verify <dir>` | 从导出铜层、钻孔与制造文件独立回读连通性、间距与 SHA-256 清单 |
| **CLI** | `aieda component '{"op":"audit"}'` | 审计本地元件索引与认证器件库完整性 |
| **MCP** | `inspect` · `erc` · `explore` · `tx` · `export` · `eval` | 会话内查阅工程/器件简报、逻辑 ERC、候选探索、增量修改/撤销（`review_open` / `review_move`）与导出 |

## 🛡️ 工程诚实声明

> [!IMPORTANT]
> **AI-EDA 的全部自动交付物默认标记为 `status: "review_only"`、`measured: false`、`qualified: false`、`production: false`。**
>
> - **已离线实证范围**：确定性几何/连通性 DRC、Gerber/钻孔/丝印回读、KiCad 10 DRC/ERC 交叉复核、原生 STEP/GLB 包络与 CadQuery 实体有效性检查、基于数据手册的集总直流压降 / 降额 / 热估算 / PDN 去耦回路估算与差分换层缝合过孔距离检查。
> - **尚未涵盖范围**：本引擎**不包含** 3D 全波电磁场 SI/PI/EMC 仿真、SPICE 瞬态波形签核、板厂联合压合公差签核、实物贴片回流焊实测与安规认证。任何工程在投板量产前，**必须经过具备资质的硬件工程师人工审签、板厂工程确认（EQ）与实机带电测试**。
> - **器件诚实原则**：未获得官方数据手册核验的器件或闭源主控芯片绝不伪造为认证件，始终显式标注 `provisional` 或 `UNKNOWN`；未核实的 LCSC 料号严格留空，绝不猜测编造。

## 📚 文档与历史档案

- **版本与架构**：[CHANGELOG.md](CHANGELOG.md) · [0.x 完整历史演进与经典文档档案（v0.28–v0.74）](docs/release-history-0x.md) · [研发记录](docs/development.md)
- **验收与规范**：[分级验收规则](docs/acceptance-stages-060.md) · [v0.74.0 公开十题与成本](docs/validation-074.md) · [v1.0 验收合同](docs/acceptance-v1.md)
- **声明式工程与工具**：[自由板框与工业接线布局](docs/layout-quality.md) · [器件与模块混用](docs/catalog-projects.md) · [结构化组合原理](docs/composition.md) · [MCP 修改成本与按需读取](docs/review-cost.md) · [PCB 3D 现场与修订回放](docs/pcb-preview.md) · [失败诊断示例](docs/composition-diagnostics.md)
- **双仓/多仓实验记录**：[双 MCP 现场设计与独立回读](docs/dual-mcp.md) · [从开源图板选择电路再生成新板](docs/atlas-link.md) · [AI-EDA 架构摘要](AI-EDA.md)

## 🤝 参与贡献与开源协议

欢迎提交 Issue 与 Pull Request，请先阅读 [CONTRIBUTING.md](CONTRIBUTING.md) 了解构建、测试与工程诚实规范。

本项目基于 [MIT License](LICENSE) 开源。
