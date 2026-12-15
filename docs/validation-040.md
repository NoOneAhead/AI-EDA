# 0.40 综合接口与器件固定孔

[冻结合同](acceptance-v1.md) · [公开需求](../examples/acceptance/public.json) · [结果总表](../output/v0.40.0/validation.json)。十题全部保留，封存题未运行。所有结果均为软件验证或离线工程审查。未生产、未测量、未作认证。

## 由需求生成综合板

中文需求第 15 类提供 112 × 84 mm 和 8 层条件。接口为带磁性器件的 100BASE-TX、全速 USB 设备、CAN、八路 12 位模拟输入和 SWD。输入不含位置和布线。编译器生成[结构化请求](../examples/acceptance/integrated.json)。可拆开执行 `ether_controller` 的 netlist、place、route 阶段，分别返回网表、自动布局、布线和逐对筛查。route 在工程阻断时也可通过 detail 读取候选和失败。沿用 hdi CLI 和 MCP。

[电路说明](ether-040.md)和[器件来源](ether-parts-040.md)列出电气与机械前提。器件清单使用 STM32F469NIH6、LAN8742AI、磁性插座和 Micro-B，另保留 Micro-AB 对照。编译按器件复用信息分配 26 个球位。独立复查 216 球、全部端子归属、有效及悬空连接。注入 11 个库错误及每种布局 9 个接线错误，全部拒绝。[器件与电气复核](../output/v0.40.0/ether/audit.json) · [布局和工况](../output/v0.40.0/ether/report.json)。

|选用 Micro-B 并将接口靠边|连通|工作量|剩余|
|---|---:|---:|---|
|预留通道|65/67|320959|IN1、REF50_PHY|
|通道排序|66/67|264535|IN1|
|通道与 10 mm 跨度分档|67/67|250840|无|

三次独立预算累计 836334，单网单次上限 30000。131 件、551 个端子，布局试探 525073 次。布线长 2450.558 mm，323 枚布线过孔、10 个插座镀孔、9 个填孔盖铜的散热焊盘孔和 2 个非镀孔。支持局部坐标、背面、旋转和连接器禁布。相同 XY 铜的初始叠层[几何审查输出](../output/v0.40.0/mixed/micro_b-edge/channel10000/CAM/manifest.json)与[原始布线](../output/v0.40.0/mixed/micro_b-edge/channel10000/result.json)对应。独立解析从器件局部数据重建安装孔坐标，逐项比对图形、钻孔、网表和连通。首次脚本只读板级 NPTH，漏计两处跟随插座的定位孔，修正后重验。

[六种布局](../output/v0.40.0/mixed/summary.json)共 18 次，单策略全通各为 3、2、4 次。九个成功方案[独立回读](../output/v0.40.0/mixed/readback.json)，保留另外九次失败。三策略结果并集覆盖六种布局，均源于同一电路。另有 8 至 160 件的[器件组样本及八种异常](../output/v0.40.0/groups/summary.json)。详见[布局与重排](groups-040.md)。

## 阻抗与精度

USB 要求 81 至 99 Ω，收发两对各 90 至 110 Ω。通过 `link.pair_ohm` 按正线名称传入每一对的区间，必须完整且在全局边界内。声明 full_trunk 后逐段核验，未配对段以两倍单端近似。外层铜 18 µm，线宽 110 µm，改变两侧外介质时等量补偿芯层。用 4.1、4.25、3.95 三个相关介电常数与相应厚度倍率和刻蚀量筛查。未覆盖全部公差组合、转角、焊盘、过孔寄生、串扰或协议时序。

[四种叠层](../output/v0.40.0/ether/screen.json)按最大相对越界量比较。外介质从 65 µm 到 58 µm，最坏越界从 9.146% 降到 2.802%。最优 USB 范围 84.46 至 101.17 Ω，以太网两对均为 87.48 至 101.17 Ω。三对均有越界。输出保留原叠层与最佳失败方案，未将初版审查文件冒充候选制造资料。冷启动复算时曾出现 99 和 110 的上界相差一个浮点间隔，改用目标值加减容差绝对量，整份检查结果要求完全相等。另拒绝五类漏报和错报。

模拟输入原始满量程比例误差 1.965%，超过 1%。假设 100 Ω 源阻、按标称分压比解释，64 个静态角点独立复算最大 0.5331%，内核包络 0.5351%。源阻提高到 1 kΩ 后条件包络超过 2.3%。没有证明动态精度。仍缺电源、电热、回流、模拟串扰、EMC、生产工艺与接口互操作验证。

[固定孔对照](../output/v0.40.0/barrel/summary.json)以 40 °C、100 mA 在 4 层试片复核背面旋转 EP 和 PTH。单孔与九孔回流的压降分别为 0.46276 和 0.32559 mV，SciPy 独立稀疏求解和线性规划电流残差小于 1.4e-13 A。独立解析 12 孔，未额外生成布线孔。14 项设计变异及 3 项重写摘要后的制造变异均拒绝。模型将焊盘视为等电位，未计算接触或填料电阻。

## 复现和成本

沿用[上一版环境](validation-039.md)，目录改为 build/s40，AIEDA_039 指向上一版程序。运行 cargo fmt --check、cargo clippy --all-targets --locked -- -D warnings、cargo test --locked、cargo test --release --locked 及隔离 legacy_gate_ablation，保留 test.log、release.log、clippy.log 和 ablation.log。设置 AIEDA_EXE、AIEDA_PACKAGE_EXE 与 AIEDA_LIBRARY，清洁目录执行 `python -B experiments/verify_040.py all`，可按 previous、current、gate 分阶段。最后执行 `python -B experiments/portable.py`。

调试和优化测试各通过 314 项，各跳过的同一慢项单独用优化配置运行通过，耗时 33.84 s。两个原预算 1200、20000 各 35/35、6220/6220，实际展开分别 1851716 和 2665069，搜索累计 1.14 和 1.90 s。固定端点 11/11、345/345。保留伺服 1080 组中 266 组组合满足、四批各 513 个动态故障及历史失败，1585 项历史断言通过。

[第 15 类调用记录](../output/v0.40.0/briefs/15/record.json)中，冷启动 CLI 一次 4.111 s，采样 CPU 4.078 s，峰值工作集采样 28135424 B，完整回复 1029767 B。MCP 一次 4.172 s，请求 469 B，回复 1818 B，以 o200k_base 计 160 / 631 token。自动流程没有人工补线、补坐标或运行时模型调用。计时含本机并发工作负载，仅作单次观察。十个公开输入中 5 UNKNOWN、4 FAIL、1 UNSUPPORTED，完整 PASS 为零。缺少独立实物证据。

本次测试和打包采用同一份 16510464 B 的 Windows 程序。用 `python -B experiments/pe_rebuild.py 第一份.exe 第二份.exe` [比较同源码的两次链接](../output/v0.40.0/rebuild.json)，共 24 字节差异，均位于 COFF 时间戳、调试时间戳或 CodeView 的 PDB GUID。改动偏移 1200 的对照文件被拒。没有实现跨构建字节级复现，第二份摘要不能替代已测程序的摘要。
