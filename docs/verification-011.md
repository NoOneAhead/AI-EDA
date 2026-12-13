# 制造文件与独立验证

## 交付包

`manifest.json` 固定源、模型、工艺版本、程序版本和逐文件摘要。原始输入和解析设置分别在 `source.board` 和 `settings.json`。`ir.json`、`routes.json`、`pins.json`、`stack.json` 与 `profile.json` 支持追溯。保留工程、装配和采购三张 BOM 表、贴片表、插件表、两面装配 SVG、测试点表、候选测试、工艺说明和各门禁报告。生产需求数是物料需求量，实际 MOQ、库存和采购批量在 Supply IR 另算。

| 文件 | 本版可验证子集 |
|---|---|
| `*_Cu.gbr`、`*_Mask.gbr`、`*_Paste.gbr`、`*_Silk.gbr` | Gerber X2 的 FileFunction、FilePolarity，公制绝对 4.6，正图元，圆与矩形闪光、圆端直线。负极性阻焊文件表示开窗。无任意宏、完整网络属性或原生弧输出 |
| `Edge_Cuts.gbr`、`Unit_Outlines.gbr`、`VScore.gbr` | 外形、说明性子板轮廓、贯通分板线分层，说明层不能再次作为实际铣切外形 |
| `job.gbrjob` | 文件功能、极性、层数和厚度字段子集，无完整 Job 规范认证 |
| `PTH.drl`、`NPTH.drl`、`*_Slots.drl`、`NPTH_Route.drl` | XNC 2021.11 命令子集，M48、公制十进制、G05 点钻、G00/M15/G01/M16 直槽、M30。孔型由分文件和注释标识。空层可为空作业，厂商导入前应确认 |
| `placement.csv`、`tht.csv`、`assembly.csv`、`fixture.csv` | UTF-8，明确面、角度、单位、实例和中心。贴装机厂商原生格式和 IPC-D-356 电测网表暂未实现 |

格式资料见 [Ucamco 官方 Gerber 与 Job 下载](https://www.ucamco.com/en/gerber/downloads/) 及 [XNC 2021.11 第 2.7、3 节](https://www.ucamco.com/files/downloads/file_en/452/xnc-format-specification-revision-2021-11_en.pdf)。这是受限子集，不声明完整格式兼容或板厂可直接投产。

## 三种证据

1. Rust `manufacturing_verify` 从板源、配置及器件库冷启动重建输出，逐文件比较内容和文件集合。它使用相同导出代码，仅证明离线重现。
2. [独立 Python 回读](../experiments/verify_011.py) 不调用主程序，逐行解析实际格式并按板层与极性核对。根据单位阵列逆变换逐项对照，按独立局部封装坐标推导脚号、镜像、角度、钻孔、钢网、阻焊，另从路径表重建线宽、区域和覆铜。Shapely 只负责开发期的几何查询。由实际铜图元中心形状之间的距离和半径接触建图，按已解析的 PTH 跨层并查集验证端子连通和异网短接。复核装配、DNP、投产需求与测试坐标。可传第三个命令行参数固定可信源文件 SHA-256。默认摘要不是数字签名，不能证明所有输入被同步替换时的来源真实性。
3. [第二解析器](../experiments/cross_011.py) 使用 Gerbonara 1.6.3 对最终 13 包的 Gerber 和 NC 文件重新解析，比较图元类型、端点、宽高及顺序。[交叉回读](../output/v0.11.0/cross.json) 共 61,284 个对象，差异和警告均为零。初版在工具表后使用 G90 导致解析警告，改为 G05 后重建重验。没有把此前包作为发布物。

开槽机械 PTH 的电气作用、任意多边形并集蚀刻细节以及设备补偿未在连接图中模拟。验证器仍依赖原始设计的管脚表和工艺 IR 作为对照输入。不能由此推出封装本身符合器件手册或硬件已验证。

## 回归与故障注入

Windows x64 上 `cargo test --release --locked` 通过 103 项测试，`cargo clippy --all-targets --locked -- -D warnings` 通过。独立的 [faults.json](../output/v0.11.0/faults.json) 包含 39 条结果和统计，含固定种子 20 次孔径及垫圈位置扰动。13 个篡改包在重算摘要后仍被拒绝，涵盖引脚、错误镜像、旋转、铜侵入、极性丝印丢失、DNP 钢网、PTH 与 NPTH 互换、槽、跨板连铜、实例、探针与投产数。另测开放、自交、零面积、越界、孔距、槽宽、临界孔环 149/150/151 µm、缺参、过期、探针干涉、安装工具、装配冲突、冻结网络和物理限值拒绝。阻焊故障试验 290 条 DFM 错误修复后清零，保留未知。未实现全面形式化验证或覆盖每一种供应商附收费率。

## 离线重跑

源码构建使用 Rust 2024，开发验证另需 Python、NumPy、Shapely 2.1、Gerbonara、psutil。复验使用独立空目录，避免覆盖证据。下面的 `build/v011/base.exe` 为本地保留的 v0.10.0 发布二进制，外部复跑可改为对应历史便携包中的程序。它仅用于体积比较。

```powershell
cargo build --locked --release
cargo test --locked --release
cargo clippy --all-targets --locked -- -D warnings
$exe = '.\target\release\aieda.exe'
$out = 'build\manufacturing-rerun'
python experiments/boards_011.py $exe $out history samples panels followup
python experiments/faults_011.py $exe $out
python experiments/cross_011.py $out
python experiments/bench_011.py $exe build/v011/base.exe $out
python -I -S -X utf8 experiments/package_windows.py
```

`gates.json` 保留每项作用域与证据引用，geometry_checked 只表示几何和连通，electrical_checked 只表示适用 ERC。dfm_checked、dfa_checked 需读取分类计数与剩余问题，dft_planned 只标明几何规划。物理和独立 CAM 结果保存在包外 [review.json](../output/v0.11.0/review.json) 和 [cross.json](../output/v0.11.0/cross.json)，不在生成包时预填通过。工厂审核和打样仍需完成，实物验证为未执行。没有发送工程、询价、采购或进行上电。
