# 0.55 复验与四层 MCU 第 5 轮

[冻结合同](acceptance-v1.md) · [上轮复验](validation-054.md) · [本轮算法](project-055.md) · [十题](../output/v0.55.0/current_public.json) · [本轮合同](../output/v0.55.0/project55/contract.json)

## 计分

首板本轮只有 M09 从 UNKNOWN 转为 PASS。14 项中 7 项 PASS，7 项 UNKNOWN，0 项 FAIL、0 项 UNSUPPORTED。期初 8 项证据不足，关闭 1 项，新增 0 项，剩余 M02–M08。合同第 1、4、5、6 组通过，第 2、3 组证据不足。整题 UNKNOWN。公开十题仍为 0 PASS、6 FAIL、4 UNKNOWN，五题独立封存未揭盲。[历史交付](../output/v0.55.0/contract.json)固定修订仍是 FAIL，单独列示。

[两次冷启动](../output/v0.55.0/project55/cold/cold.json) · [输入](../output/v0.55.0/project55/cold/initial/input.json) · [板源](../output/v0.55.0/project55/cold/initial/package/source.json) · [回执](../output/v0.55.0/project55/cold/initial/package/receipt.json) · [装配图](../output/v0.55.0/project55/cold/initial/package/assembly.svg)

Windows x64 两次独立进程从相同 934 字节需求启动，用时 192.249 和 172.647 秒，采样工作集峰值分别为 144990208 和 146325504 字节。均限制为 8 个逻辑核，低于 8192 MiB 和 1800 秒预算，手工修改 0 次。两个进程的回执、修订、实际文件相同。完整响应含计时信息，哈希有差异。板键 `b325c28c…`，修订 `4c6de24f…`，走线摘要 `7be5193b…`，37 件、138 端子、20/20 网、277 段、71 孔。

## 单板实证

- M01、M02、M14。原题的调试、双串口、开漏总线、独立供电、外供与参考地全部保留。计入 32 个 NC，其中三个是 UART 和 I²C 端口原先额外引出的供电脚。逐件核验物料、终端、去耦与 NC。五个插座配合及多触点性能、主控应用条件仍缺额定证据。外部线束若按错误方向插到四针电源口，有把 VIN 接至 GND 或 VEXT 的风险。配合对照中的插座仅为候选。
- M03、M04。缺少额定上界的输出支路从 15 降至 12，涉及 10 个电容、SWD 参考和主控。两个供电网格的声明样本最小端差约 +54.107 和 +54.211 µV，较上一版退化约 12 µV。控制节点仍为必经点，无反灌条件下的独立分流下界为 0。压力条件没有替代实际额定工作电流、稳压器全工况保证或矩阵绝对误差。见 [500 µm](../output/v0.55.0/project55/500/report.json)、[400 µm](../output/v0.55.0/project55/400/report.json)、[工作负载](../output/v0.55.0/project55/loads.json)。
- M05。200 µm、7 W/(m²·K) 分层温升由 31.600 降至 29.157，均铜后为 29.140 K。250 µm 下 29.529 K，最小观测余量 0.471 K。常规换热条件的点模型 250/200 µm 温差 2.714 K，且热点从稳压器切换至 MCU。按全部实算网格、热源和细化压力条件的敏感度抵扣约 2.931 K，余量不足，实际功耗上界仍缺。在相同工作假设和换热系数下，用点热源、焊盘面积热源加中心判铜、焊盘面积热源加分片铜复验三个网格。后两者使用相同热源。面积热源加中心判铜的 500 与 250 µm 温升分别为 31.421 与 31.297 K，均超限。完整保留[九次重放及失败位置](../output/v0.55.0/project55/projections/survey.json)。上述均为指定压力下的板面模型，未覆盖实际应用范围。见[原始热重放](../output/v0.55.0/project55/heat/summary.json)、[弱换热](../output/v0.55.0/project55/exposure/summary.json)与[输出热分配](../output/v0.55.0/project55/exposure/export.json)。
- M06–M08。外置晶体保留，装配后的寄生、跨导与耗散尚无联合保证。400 kHz 计数器、约 393196 Hz 的有限释放上界及 324350–376669 Hz 的条件时序区间分别记录。不能确认 400 kHz 实际服务率。开关温度、地电位、对端条件和动态边界仍需证据。
- M09–M11。早期开发修订 `1362958d` 的 VIN 探针与钻刀余量为 −17.195 µm，外层铜相对差约 84%。先预留受控焊盘出口，首次尝试仍有地网未通。重试后从真实铜和钻孔重新核验。刀径 ±75 µm、成孔 ±76 µm、各轴 ±50 µm、每侧蚀刻 15 µm，最小孔径 274 µm，焊环余量 1.789 µm，VIN 余量 38.419 µm，外层铜相对差 0.000971%。按已给工艺窗口核验。焊尾的全宽覆盖、线宽间距的额外蚀刻余量及实际工厂公差仍需工程确认。见[工艺回读](../output/v0.55.0/project55/audit/fabrication.json)、[窗口](../output/v0.55.0/project55/audit/window.json)与[钻孔对照](../output/v0.55.0/project55/audit/mcu_factory.json)。
- M12、M13。[局部修改](../output/v0.55.0/project55/branch/summary.json)记录四次候选拒绝。选定修改只影响 GND、VCC，保留 18 网和 274/277 段，新增 6 段，没有移动过孔。局部计算 3514 µs，含校验的提交用时 23.134 秒，跨进程从头重放 217.359 秒。验证了无效修改拒绝及回滚。

## ARM64 独立工程对照

[分组证据](../output/v0.55.0/independent/secondary.json) · [交付逐项比较](../output/v0.55.0/independent/portable.json)

单个构建使用 443.556 秒，公开第 2 题独立生成 151.803 秒。原题进程限制 8 核，其他分组复用该构建，CPU 亲和集合互斥，合计最多 24 核，保留 6 核。核对快照、程序、板、铜与回传文件。固定 v0.52 板供电单测 12 项、18 组压降和 7 组温升复核。此次额外做了 400 µm 四分矩阵、250 µm 二分和 400 µm 五分的电压摘要，以及 5 组分层与 3 组点热源对照。摘要没有独立矩阵证据。额外的 6 W/(m²·K) 温升为 31.919 K，比上轮高约 0.154 K，超过限值。7 W/(m²·K) 点模型 500、250 和 200 µm 分别为 25.914、26.680 和 29.344 K。Windows 验收不计入这些结果。

8 个独立作业共用一次 ARM64 release 构建，指定的公开题只重建一次。编译 443.556 秒，重建 151.803 秒。并发阶段固定板回放用 8 核，电源矩阵 4 核，热传导 6 核，点热源 4 核，额外两档电气摘要 2 核，合计上限 24 核。后续的粗网格与焊盘面积热源计算复用已释放的核，未并发编译。固定 0.52 板重放通过 12 项单测、18 组压降和 7 组温升复核。

本轮 Windows 与 ARM64 回执同为 `38baa44d…`，24 项内容 SHA-256 均相同。[相同边界下的九组热响应](../output/v0.55.0/independent/projections.json)逐字段对照，包含两项超限。Windows 会把请求摘要追加到 basis，两侧分别验算 basis 后核对其余字段。ARM64 的另一个弱换热条件 6 W/(m²·K) 下 200 µm 分片铜温升 31.919 K，超出 30 K。以上仅作独立工程复核，未并入 Windows 验收和计时。

## 性能与回归

[配对的 420 次测量](../output/v0.55.0/paired.json)。每档每轮 35 板，交替跑三轮。表中为搜索合计和冷跑合计的中位数，单位秒。单进程采样工作集峰值单位 B。

|预算|0.54 搜索|0.55 搜索|0.54 冷跑|0.55 冷跑|0.54 峰值|0.55 峰值|
|---|---:|---:|---:|---:|---:|---:|
|1200|1.365693|1.420781|2.573686|2.662983|27901952|37797888|
|20000|2.411450|2.474217|3.775280|3.821317|27820032|37732352|

预算 1200 和 20000 下搜索分别慢 4.03% 和 2.60%，采样峰值约增加 9.9 MB。同期还有编译和回归，不能据此判断长期性能趋势。

## 异常注入与重建

- [原理图和回执](../output/v0.55.0/project55/audit/origin.json)拒绝 59 项反例，其中 23 项新增检查针对错误状态、开路、覆盖不全及越权声明。原接口返回的 ok 只说明审查图生成成功，不能单独用来判断设计可交付。
- [装配图](../output/v0.55.0/project55/assembly_controls.json)独立核对 37 个器件、138 个引脚标记、55 个文字标记和 30 行表，拒绝 16 项反例。[制造文件角色](../output/v0.55.0/project55/cam_roles.json)检查二层、四层的 22 项正控与 36 项反例。缺少属性时按原有 ML23 文件集合和工艺记录定层，显式相反的层别、影像极性或孔镀层一律拒绝。另有 52 项制造、32 项工艺窗口、24 项探点与 12 项板厂窗口反例。
- Debug、Release 各 473 通过，默认跳过的长消融测试在隔离目录单跑通过，耗时 293.04 秒。两套的 `reference_legacy_replay` 均通过。32 项本轮 Python 测试通过。两档 35/35 板、6220/6220 网，分别展开 1851716 与 2665069，未合并预算。
- 初次总检查因连接器尺寸的 Python 元组与回读 JSON 数组不等而失败。统一数组后保留原严格比较。对同一批输出重新执行独立审查、篡改验证、合同复算和发布检查。保留历史程序与旧失败，不把旧脚本摘要当成本轮复验。
- [Windows PE 重建](../output/v0.55.0/rebuild.json)相差 24 字节，限于时间戳与调试 GUID。归一化内容和代码段相同。交付程序 SHA-256 为 `ed67e56f38f0c1fe22b68877a759d87832fe4d3f65e6b0ed24863edb290e7623`。

从干净验证目录执行。历史基准需要原版可执行文件、独立数值库及制造文件解析器。按[上一版](validation-054.md)配置历史程序路径、验证变量和 Python 路径，新增 `AIEDA_054` 指向已校验的 0.54 程序，`CHECK29` 使用 `build/s55/replay`，`CHECK31` 和 `ENDPOINTS30_OUT` 使用 `build/s55/results`，`COPPER31_OUT` 使用该目录的 `rc.json`。运行时的便携包无需这些测试依赖。

~~~powershell
cargo fmt --all --check
cargo clippy --all-targets --locked --offline -- -D warnings
New-Item -ItemType Directory -Force build/s55
cargo test --locked --offline *>build/s55/test.log
cargo test --release --locked --offline -j 1 *>build/s55/release.log
cargo build --release --locked --offline -j 1
$env:AIEDA_LIBRARY = (Resolve-Path library).Path
$env:AIEDA_EXE = (Resolve-Path target/release/aieda.exe).Path
$env:AIEDA_PACKAGE_EXE = $env:AIEDA_EXE
python -B -m unittest discover -s experiments -p "test_*055.py"
python -B experiments/holdout_v1.py check
python -B experiments/holdout_v1.py self-test
python -B experiments/release_055.py all
python -B experiments/contract_051.py --results build/s55/results --out build/s55/results/contract.json
python -B experiments/paired_045.py --before $env:AIEDA_054 --current $env:AIEDA_EXE --out build/s55/results/paired.json
cargo build --release --locked --offline -j 1 --target-dir build/s55/rebuilt
python -B experiments/pe_compare_046.py --shipping $env:AIEDA_EXE --rebuild build/s55/rebuilt/release/aieda.exe --out build/s55/results/rebuild.json
python -B experiments/portable.py
~~~
