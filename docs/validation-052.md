# 0.52 复验与四层 MCU 第 2 轮

[冻结合同](acceptance-v1.md) · [基线缺口](first-board-050.md) · [上轮](validation-051.md) · [原入口重跑](../output/v0.52.0/briefs/matrix.json) · [本版逐题](../output/v0.52.0/current_public.json) · [发布索引](../output/v0.52.0/validation.json)

公开组 0/10。原入口 6 项 FAIL、4 项 UNKNOWN。按本次新设计和独立证据整行重判第 2 题后为 7 项 FAIL、3 项 UNKNOWN。变化来自检出了时钟超限。没有把两种结果拼成一份通过记录。5 个独立盲题仅核验承诺和合成反例，没有揭盲。

## 同一修订的证据

[原始请求](../output/v0.52.0/project52/cold/initial/input.json) · [回执](../output/v0.52.0/project52/cold/initial/package/receipt.json) · [两次冷启动](../output/v0.52.0/project52/cold/cold.json) · [分支及回滚](../output/v0.52.0/project52/branch/summary.json) · [逐项门槛](../output/v0.52.0/project52/contract.json)

设计键 `4514ec31`，修订 `2b59e6a5c12f948d2a329cc9c314e4577f7ec2953fe2efacf04795f4f85b4313`。36 件、136 个端子、28 个未接端、21/21 网、80 个孔。两次独立进程各限 8 个逻辑处理器、8192 MiB、1800 秒和零人工修改。实际墙时 81.655 / 61.093 秒，CPU 75.047 / 56.094 秒，采样内存峰值 131543040 / 131395584 字节。第一轮详细证据输入 / 输出 934 / 55641 字节，离线分词估计 306 / 20093 Token，详单含完整回执。生成阶段不调用外部模型。

|类别|期初|解决|新增|期末|
|---|---:|---|---:|---:|
|硬失败|2|M10 装配方向与极性|0|1|
|证据不足|9|M11 同时探测，M14 旁路用料和接入点|0|7|
|未支持|2|M01 自动入口，M13 同预算冷启动复验|0|0|
|合计|13|5|0|8|

六组依次为自动交付 PASS、器件及网表 UNKNOWN、电气 FAIL、制造装配 UNKNOWN、修改回滚 PASS、预算追踪 PASS。第 2 题的软件端到端判定为 FAIL。下列结果均来自软件和离线计算。生产、实物通电及认证无证据。

### 已闭合及中途退化

- M01 从中文原题和公共条件生成，未提供摆放、走线、恢复开关或候选序号。7 个供电方案参与初筛，4 个进入排序。选择两个独立 TPS7A2033PDBVR 供稳压器下游的本地 VCC 和外部 VEXT，分开考察负载和回流。M13 只计同版完整生成的进程预算。另行运行的审查、交叉验证与负例也需资源。
- M10 复核方向和极性标志。M14 重接 VDD3 的 4.7 µF，修正 VDDA 的 10 nF。11 处旁路关联全部匹配。[端子审查](mcu-erc-052.md) · [装配图](../output/v0.52.0/project52/cold/initial/package/assembly.svg)
- M11 从供电角色、每个负载的供电及回流端、测试接触表与独立读出的铜和开窗复核 VIN、VEXT、VCC、GND。考虑探针径向误差 60 µm，最小针尖铜面裕量 65 µm，22 项变异全部拒绝。[探针窗口](fixture-window-052.md) · [同版复核](../output/v0.52.0/project52/fixture.json)。只覆盖指定夹具的板上几何可达性。另列针床受力、板弯和实际接触状态。
- M12 在开发中一度退化。分支重读十进制物理参数产生二次舍入，重放不一致。保留原始数值并校验文件后重放。M09 曾检出 35.50 µm 同网细缝，修正短接段宽度后重新出图。两项中途失败不从期末账本重复加减。此前还遇到模拟地逃线失败、双路外供标识不一致和开关未限流等问题。仅最终修订的制造回读和电气记录参与判定。

### 剩余阻断

- M07 正偏角点 400022 Hz，高出 22 Hz，上轮超出 42 Hz。额定晶体负载下的频偏已经造成失败。总电容 120 pF，按电压中点积分 16384 段得 220.454 ns，条件高低电平时间裕量分别为 12.834 和 66.575 ns。M06 装板投影负载 18.213–18.385 pF，不能直接使用额定 18 pF 下的频差，还缺起振和驱动功率边界。M08 的复位及接口电气筛查未覆盖 BOOT0 漏电、脉冲负荷和外接终端等条件。[时钟](clock-052.md) · [审查](../output/v0.52.0/project52/clock/contract.json) · [极限](../output/v0.52.0/project52/limits.json)
- M02 独立逐针、ERC、DRC、BOM 及连接均核对，但排针实际配对及同时通电降额仍缺依据。[Samtec TSW 目录](https://suddendocs.samtec.com/catalog_english/tsw_th.pdf#page=1) 的 SSW 参考值限于两个位置通电，不能直接扩大到所有针。[电气复核](../output/v0.52.0/project52/erc/electrical.json)
- M03 实际同时工作电流上界、M04 载流地脚电流和电容角点、M05 压降与温升联合裕量仍未知。稳态条件下的端口电压余量约 47.553 mV，主电源组 4×4 正负端组合约束导出同极引脚间差值上界 1.5273 mV。未证明所取需求域包含全部负载。[供电](supply-052.md) · [直流](../output/v0.52.0/project52/dc.json) · [能量核对](mcu-duty-052.md)
- M09 标称叠层、板框、装配和 114 个钢网开口复验通过，但排针最坏插装间隙、成孔与钻刀联合公差、外层残铜平衡分母均未证清。外层覆盖率相差 5.364 个板面积百分点，若以较密层为分母则差 61.02%。[工艺](mcu-fab-052.md) · [窗口](process-window-052.md) · [独立回读](../output/v0.52.0/project52/fab/fabrication.json) · [公差](../output/v0.52.0/project52/process.json)

### 热修订及反例

[网格对照](../output/v0.52.0/project52/heat/summary.json) · [I/O 压力](../output/v0.52.0/project52/modes.json) · [端子分账](../output/v0.52.0/project52/duty.json)

首轮热检查的 500 µm 单点热源得到 38.591 K，超过 30 K。加宽铜线后，在同一压力输入下，500、250、200 µm 的分段模型分别为 21.252、22.610、26.133 K，集中模型为 19.733、21.871、21.635 K。250 µm 分段、换热系数降至 7 W/(m²·K) 得 27.590 K。网格与热源形状的敏感度不容忽视。

200 µm 分段下，附加振荡器和容性输出压力为 26.725 K，三个 8 mA 输出按 CMOS 压降分摊为 27.833 K，反事实地把输出功率全部留在芯片上则为 44.354 K，明确超限。高耗散与低轨混合压力下的负载分摊不能充当同一工作点。单独按低轨端子重建功率平衡。没有将两种模型互换。

下一轮集中处理时钟同步延迟有原厂依据的 MCU 拓扑，比较供电分组、去耦、引脚、连接器和工艺公差。候选必须重新布局及回读。

## 保留的通用算法对照

[多端树](../output/v0.52.0/tree52/summary.json) · [小样本](../output/v0.52.0/coupon52/summary.json) · [通道重分配](../output/v0.52.0/transfer52/summary.json) · [独立检查](../output/v0.52.0/transfer52/aperture.json)

20 个多端布线对照有 19 个走线保持不变。`base/1000` 从 57/58 到 58/58，展开从 463458 降至 251853，代价是过孔 281 → 285，长度 2029698 → 2057055 µm。

DDR 73 个候选共 5872 → 5875 条接通，3 增益、70 持平、0 退化。共多展开 40251，另计 31809 次几何试探。`distributed-73-0` 借用 RAS_N 通道接通 CKE，99 → 100/110，RAS_N 长度 31.823 → 46.595 mm。供电和参考共同满足仍为 2 个，联合门槛仍为 1 个，完整通过仍为 0 个。另 16 个小样本多展开 56，全部持平。没有把连通增益换算成电气时序或整板通过。

## 回归与开销

[与 0.51 交替运行](../output/v0.52.0/paired.json) · [独立重建](../output/v0.52.0/rebuild.json) · [完整调度](../output/v0.52.0/release_schedule.json)

两个预算每版各跑三轮，时间为 35 板之和的中位数，工作集为采样峰值。并行编译和其他回归会影响测量，不能据此推断确定性加速。

|每网预算|搜索秒，旧 → 新|冷启动秒，旧 → 新|工作集字节，旧 → 新|
|---|---|---|---|
|1200|0.886 → 0.939|2.578 → 2.410|27889664 → 39743488|
|20000|1.698 → 1.672|3.048 → 3.022|27869184 → 39731200|

两档各 35/35 板、6220/6220 网。1200 档展开 1851716，线长 39773102 µm，过孔 6236。20000 档展开 2665069，线长 39516822 µm，过孔 6248。保留历史采样与动态故障失败。调试和发布各通过 420 项，另跑慢测 1 项通过。首次慢测及并发编译中途主机中断，恢复后用单作业重建。首次发布汇总因读到未完成的慢测日志而停止。分开留存中断和重跑日志，以完整重跑结果重新汇总。六路回归从首项启动到末项结束 1707.359 秒，不含汇总、编译及打包。两套构建的 Windows x64 程序均为 21188096 字节，逐字节一致，SHA-256 为 `e30d8e74f37abfa45fb284cdbd3d75555048342d3179e8825b916bafa0475c02`。

## 复跑

沿用 [0.51](validation-051.md) 环境，新增 AIEDA_051 指向 0.51 发行程序。AIEDA_EXE 与 AIEDA_PACKAGE_EXE 指向本次 Windows x64 程序。调度总并发 6，矩阵并发 4。使用未占用的输出目录。开发环境需独立制造回读与数值检查依赖。[单题命令](project-052.md)

~~~powershell
python -B experiments/release_052.py all
python -B experiments/contract_051.py --results build/s52/results --out build/s52/results/contract.json
python -B experiments/paired_045.py --before $env:AIEDA_051 --current $env:AIEDA_EXE --out build/s52/results/paired.json
python -B experiments/pe_compare_046.py --shipping $env:AIEDA_EXE --rebuild build/s52/test-rebuild.exe --out build/s52/results/rebuild.json
python -B experiments/portable.py
~~~

先运行 cargo fmt --check、cargo clippy --all-targets --locked -- -D warnings、cargo test --locked、cargo test --release --locked 和 cargo test --locked legacy_gate_ablation -- --ignored。便携包的解压运行和隔离库检查另计。
