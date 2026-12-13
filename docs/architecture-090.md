# 从器件资料到板源

## v0.8.0 审查基线

基线为 `8b3628b1dc143c8f3fec103495893cb8912ff079`。旧目录含 30 份器件和 21 份电气记录。已通过摘要关联板源、网络、封装与仿真，需求编译器能展开功能图、搜索有限拓扑、选型、重算电路并输出制造候选。物理端复用已布线铜网络、层叠和端口。主要缺口是选型只看有限料表，模型里的供应商链接难以定位到某行条件，标称合格的调理板仍能带着角点越界进入候选。

用原二进制和原库核对 B1、B2，重现 20/32 和 24/32 越界。历史 [工程](boards-080.md)、[性能](performance-080.md)、[限制](limits-080.md) 保留。v0.9 的改动集中在数据入口、器件绑定和容差筛选，沿用原电路、几何和物理求解器。

## 两个独立入口

| 阶段 | 代码 | 输入与持久结果 |
|---|---|---|
| 本地导入 | [sheet.py](../knowledge/sheet.py) | 文件按内容去重，生成按页可读的 Document IR。只有读 PDF 才加载 PyMuPDF |
| 族规则 | [parts.py](../knowledge/parts.py)、[build.py](../knowledge/build.py) | 对指定页面和表列取证，完整料号逐项展开，保留条件、冲突、未决项和证据边 |
| 资格 | [qualify.py](../knowledge/qualify.py) | 独立公式与 Rust 仿真核对。检查器件端子、焊盘和方向。仅授权记录生成旧目录兼容投影 |
| 冷存储 | [发布快照](../library/knowledge/index.json) | 文档索引和料号摘要，按需加载 records、fixtures、devices、electrical、views 和 curves |
| 运行时 | [knowledge.rs](../src/knowledge.rs)、[catalog.rs](../src/catalog.rs)、[board.rs](../src/electric/board.rs) | CLI 与 MCP 同路径。核对摘要、资格和投影值。原目录优先，新增件经受控回退加载 |
| 设计 | [library.rs](../src/design/library.rs)、[search.rs](../src/design/search.rs)、[evidence.rs](../src/design/evidence.rs) | 显式开启扩充域，将实际模型传给既有仿真、布线和验证，输出带依赖摘要的设计证据 |
| 批处理 | [store.py](../knowledge/store.py) | 可选 SQLite 参数索引、依赖锁、版本差异与回滚记录 |

运行 `aieda` 时没有 Python 子进程、数据库服务、PDF、网络、模型密钥或 OCR 依赖。Rust 直接依赖仍为 serde_json 和 sha2。资料导入与性能测量由独立 Python 命令按需启动。文档解析失败不会改写设计库。

## 设计复用与历史回放

- 默认选型域与 v0.8 相同。`catalog=qualified` 将通过门禁的新增件并入适用角色，`corners=true` 对调理电路启用严格容差筛选。输入仍用原 Design Intent。将常见拓扑的传递函数与器件域分开，候选由参数搜索产生。
- 分压参考、源阻、反馈时间常数和电阻比参与评分。完整仿真枚举五个独立容差轴。估算剪枝、束宽与送往 PCB 的候选数都有预算，有限搜索不能证明全局最优。原始意图、搜索参数、候选、未试项、器件摘要和制造文件均可核对。
- `designcheck` 对旧版生成物保留其引擎版本标识，重新生成相应清单和非计时证据并校验摘要。历史产物仍依赖匹配的旧器件版本。需要长期冻结时保存完整 library 与相应标签，勿将多个版本的投影混装。
- 批量替换先比较版本、判断能力和影响范围，在新目录复算，保留旧版本。未知项只影响依赖它的用途。器件记录、仿真通过、PCB 资格和硬件证据是独立维度。

[器件格式](component-090.md) · [文档解析](document-090.md) · [接口及更新](protocol-090.md) · [独立核查](accuracy-090.md) · [工程报告](boards-090.md) · [性能](performance-090.md) · [边界](limits-090.md)
