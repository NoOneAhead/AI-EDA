# 验证与复现 · 0.18

## 分母和独立判据

- 本机 Windows x64，Rust Release 和开发配置各跑 173 项。保留原来的 165 项。新增旧审查修订与策略字段兼容、自动布局出线预留、换层上限、局部继承及断线注入、分支冻结与基线保护、覆层缓存与反求、非法碰撞、长板坐标与刀具边界八项。
- 原始 v0.16 冻结集 154 项及 v0.17 冻结集 198 项分别统计。重新生成 v0.16 的四个可交付工程和 v0.17 的 16 个工程。逐层检查 BOM、装配、测试、网表、清单摘要及 CAM。对比旧 ADC 记录时，用独立复用表给旧记录增加 physical 字段，原有字段和历史输入维持逐项相等。工业需求超出覆盖范围时仍应阻断。另用两个版本对 0.12 的 18 个历史任务逐一生成审查修订，核对所有修订标识。最初的包回放检测到新开关进入默认规则的调试字符串，使原基线被误判为过期。固定旧规则的序列化格式并将可选策略改为显式字段。保留旧修订和过期拒绝校验。
- [新冻结集](../examples/pcb18/gates.json) 固定种子 180017、板文件摘要、输入、预期输出和误差判据。[238 条定向结果](../output/v0.18.0/cases.json) 包含矩形平面 36、并联导体 18、完全切断铜面 18、串联热阻 18、微带线 32、带状线 16、覆盖介质 16、差分奇偶模 16、复杂障碍多端树 12、封闭走廊 12、耗尽预算 12、同步配对过孔 12、禁止过孔 12、非法网格 8。负例要求明确拒绝，进程崩溃不算满足。用例是参数化独立输入，物理模型种类小于案例数。
- [另计的工程检查](../output/v0.18.0/hardware.json) 包括跨模块走线、铜皮复用、事务撤销、DNP、采样秩、DMA 和重新分配物理通道。旧计划中发现引用停装器件的步骤 69 个，涉及不存在网络的步骤 44 个，对停用通道做 DC 检查的步骤 14 个。三类可以重叠。新生成的 15 个计划中这三项均为零。14 份接口输出逐一对照物理焊盘，另将 USART1 资源留出使逻辑通道 0 至 3 对应物理通道 0、1、4、5。原 4 个移动与 14 个扩展试次有重复，不能把各组相加宣称互不相交。
- 数值对照使用 20 °C 铜电阻率 1.724 × 10⁻⁸ Ω·m、全宽等势端与侧边绝缘的矩形片电阻解析解、并联截面求和和串联热阻。无铜厚的微带线采用独立的宽线准静态公式作为近似参照，u = w/h，εeff = (εr+1)/2 + (εr−1)/(2√(1+12/u))，Z = 120π / (√εeff · (u + 1.393 + 0.667 ln(u+1.444)))。只对冻结范围内样本应用 3% 差异判据。差分模式恒等式和覆层方向性仅检验自洽性。材料、接触、封装和实板阻抗未定标。
- 原生 CAM 回读不读取布线器缓存。工程 A 至 C 另用 `verify_011.py` 解码光绘与钻孔、按 Shapely 形状重建连通性、核对独立解析的源引脚。跨区变体复用同一独立读取器。压力板和换层试样用 Gerbonara 独立统计钻孔并匹配上下铜层闪光中心。检查覆盖不同，后者没有独立重建全部网络。回流审查按两端点、信号层、参考层与网络多重集比对所有旧记录，另对历史铜矩形并集量取两端距离。
- 测量属于软件计算和场模型审查。没有发板、上电、探测、采购、认证或生产放行。

## 运行

建议在干净的 Git 检出目录中使用 PowerShell 7。Rust 构建无需 Python，复验脚本另需 Python 3.11 或更新版以及 psutil、Shapely、Gerbonara。版本可查 [hardware.json](../output/v0.18.0/hardware.json) 的 versions。准备从旧版私有 Release 解压的 `dist/aieda.exe`，脚本校验它与旧工程记录的摘要一致。使用全新的目录，避免覆盖历史样本。

```powershell
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked --release --all-targets --no-fail-fast
cargo build --locked --release
$run = "build/recheck-$([guid]::NewGuid().ToString('N'))"
$env:AIEDA_EXE = (Resolve-Path 'target/release/aieda.exe').Path
$env:AIEDA_LIBRARY = (Resolve-Path 'library').Path
$env:AIEDA_PREVIOUS = (Resolve-Path 'build/pcb18/base.exe').Path
$env:AIEDA_OUT = "$run/archive16"
$env:AIEDA_FAMILY_OUT = "$run/archive17"
$env:AIEDA_PCB_WORK = "$run/work"
$env:AIEDA_PCB_OUT = "$run/results"
$PSNativeCommandUseErrorActionPreference = $true
$ErrorActionPreference = 'Stop'
foreach ($name in 'engineer_016','verify_016','regression_016','engineer_017','verify_017','cases_017','increment_017','eco_017','propagate_017','hardware_018') {
    python -u "experiments/$name.py"
}
python -u experiments/common_018.py base
foreach ($name in 'common_018','edits_018','cases_018','engineer_018','report_018') {
    python -u "experiments/$name.py"
}
```

仅执行新冻结集时，设置 AIEDA_EXE、AIEDA_LIBRARY 和 AIEDA_PCB_OUT 后运行 `python experiments/cases_018.py`。普通回归不调用 `--freeze`。结构生成器为 `experiments/structures_018.py`。其生成物已经固定在 examples/pcb18，区域自动布局由 regional 函数从这三份固定板衍生，标准组和预留出线组只差一个布局策略标记，摘要和每个失败试次保存在 stress.json 中。

打包脚本 `python experiments/package_windows.py` 只使用标准库。正式归档要求受检二进制与已签入证据记录的 SHA-256 一致，核对历史清单，解压到临时目录，在仅含 System32 的 PATH 下做离线 smoke test，再替换同版本本地 ZIP。不同编译器或不同发行程序需重新生成匹配证据。
