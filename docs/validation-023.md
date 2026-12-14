# v0.23 工程、证据与边界

[离线审查页](../output/v0.23.0/index.html) · [自动化验收](../output/v0.23.0/acceptance.json) · [算法](architecture-023.md) · [量化对照](performance-023.md) · [接口](protocol-023.md)

## 六组验证

|工程源|器件|铜层|球位逃出|离开阵列包络的网络|端到端|过孔 / 激光|独立 CAM 孔数含 NPTH|
|---|---:|---:|---:|---:|---:|---:|---:|
|[A 人工压力结构](../examples/route23/A.json)|1|12|400/400|400|400/400|585 / 0|[587](../output/v0.23.0/A/verified.json)|
|[B STM32F103VBH6](../examples/route23/B.json)|22|8|99/99|86|86/86|178 / 0|[180](../output/v0.23.0/B/verified.json)|
|[C 双 TCA6416AZQSR](../examples/route23/C.json)|12|10|48/48|23|23/23|94 / 31|[96](../output/v0.23.0/C/verified.json)|
|[D 两类收发器](../examples/route23/D.json)|7|4|—|—|11/11|22 / 0|[24](../output/v0.23.0/D/verified.json)|
|[E 低压混合信号控制板](../examples/route23/E.json)|31|8|—|—|21/21|77 / 0|[79](../output/v0.23.0/E/verified.json)|
|[F 冻结后四点测温](../examples/route23/F.json)|12|6|—|—|5/5|52 / 0|[54](../output/v0.23.0/F/verified.json)|

A 沿用历史压力输入和可选位置的暴露测试端点。B 至 F 共 146 个必连网络，全部绑定到固定的实际焊盘，零个自由探针。球位逃出指有铜离开该焊盘或存在与它连接的分层孔，只统计有网络的球位。离开包络指至少一段线的端点在相应器件包络外。连通另由几何图重建，包含真实孔跨层。未用脚和 NC 仍保留焊盘。以上六板均通过实现范围内的 ERC、几何规则和独立 CAM 连通检查。

### B 和 C

B 保留百球 MCU 的 NC。电源输入、各方向固定针序的 1.27 mm 板边接触带、PA13/PA14 调试引脚、外接晶体、两只负载电容、复位与启动偏置、供电去耦都具备指定物理端点。板边接触带为工程定义的配套连接器接口，未确认量产配对件。晶体为 8 MHz 双端器件包络，具体料号、负载、电气启动裕量和装配尚待验证。平面负载按每个电源端子 5 mA，热源按每点 15 mW 施加。[场计算](../output/v0.23.0/B/field.json)的最大正向平面压降 0.101 mV，地侧 0.096 mV。

C 的两个器件有 16 条逐一绑定的 I/O 回环、不同地址、公共 I²C、复位和独立中断。禁止双方争用需另在系统层保证。保留相同针序、板框及线宽净距。八层同面起点 [17/23](../output/v0.23.0/C/trial-0.json)，提高预算 [20/23](../output/v0.23.0/C/trial-1.json)，改变顺序 [20/23](../output/v0.23.0/C/trial-2.json)，对面安装 [20/23](../output/v0.23.0/C/trial-3.json)，十层对面 [23/23](../output/v0.23.0/C/trial-4.json)。C 是独立工程搜索，不计入 A 的同预算分母。[场计算](../output/v0.23.0/C/field.json)采用每个电源引脚 5 mA、每个封装 12 mW，正向及回流最差平面压降分别 0.049、0.053 mV。双面装配和局部去耦回路仍需工程复审。

### D

按 [TCAN332](https://www.ti.com/lit/ds/symlink/tcan332.pdf) 和 [SN65HVD72](https://www.ti.com/lit/ds/symlink/sn65hvd72.pdf) 原厂引脚与 SOIC 推荐焊盘建立 CAN 及 RS-485 收发器板。总线终端假设在外部。两组各一次同步换面、两只信号孔及邻近地孔、单轨总长 26.626 mm，投影耦合 20.730 mm，单侧未配对长度 4.664 mm。组内几何差为 0 µm。另有[蛇形补偿测试](../output/v0.23.0/tuning.json)。几何等长不能证明传播延时和接收时序相同。

[TI 设计参考](https://www.ti.com/lit/pdf/tidudm3)中 USB 和 Ethernet 分别采用 90、100 Ω。[CAN 终端说明](https://www.ti.com/lit/ds/symlink/tcan332.pdf)与 [RS-485 设计指南](https://www.ti.com/lit/an/slla272d/slla272d.pdf)中的 120 Ω 指电缆特性阻抗。此处仅以它作为总线过渡截面的设计目标。上述参考值不能替代具体接口的协议规定。

[原截面](../output/v0.23.0/D/sections.json)假设均匀等效介电常数 4.1，上下面距 L2 不同，裸铜计算约为 108.7 Ω 和 206.3 Ω。原板不能据此宣称达到 120 Ω。另以 400/182/200 µm 介质、18 µm 铜构成新叠层，保留中心距 800 µm，扫描可制造宽度并逐板重新路由、正向计算和独立回读。三组目标的结果分别为 570 µm / 90.01 Ω、500 µm / 100.55 Ω 和 380 µm / 120.67 Ω。见[全部扫描和新铜线](../output/v0.23.0/D/rerouted.json)。前两组是借用 D 板端点的截面实验。未搭建 USB 或 Ethernet PHY 板。二维截面没有模拟过孔不连续、L3 局部邻线、损耗、板厂公差、驱动、线缆或接收器。

### E 和 F

E 有 STM32F103C8T6、[ADS1015](https://www.ti.com/lit/ds/symlink/ads1015.pdf)、[TLV9002](https://www.ti.com/lit/ds/symlink/tlv9002.pdf)、[TLV75533](https://www.ti.com/lit/ds/symlink/tlv755p.pdf)、RS-485、四个 [WAGO 固定端子](https://s3.amazonaws.com/snapeda/datasheet/2060-402/998-404_WAGO.pdf)、模拟缓冲及滤波、低压数字输入和调试。按低压台架信号设计，未定义 24 V 容限、浪涌、隔离、ESD 或工业使用资格。端子焊盘、尺寸和节距有图纸依据，本体基准与进线方向需复审。

[自动布局](../output/v0.23.0/E/search.json)执行两轮，每轮最多六个候选。C7 朝 U5 移动两次，共 750 µm。最终步保留 18 网，锁定的接线端子及接口不动，启发式代价从 643345 降至 641095。总铜长均为 428.026 mm，改善来自邻近项。重新做[电热筛查](../output/v0.23.0/E/field-selection.json)、[全冷启动](../output/v0.23.0/E/cold.json)及[独立 CAM 检查](../output/v0.23.0/E/optimized.json)。原板和新板的热点都约为 77.41 °C，不能推断获得可测温降。

F 在[核心冻结](../output/v0.23.0/freeze-before.json)之后引入 [TMP75AIDR](https://www.ti.com/lit/ds/symlink/tmp75.pdf)。按表 5-1 的 5、6、7 脚分别为 A2、A1、A0。四颗器件在各自位置采用不同地址与朝向，带供电、旁路和三路上拉。首次正式布线完成 5/5。[接入记录](../output/v0.23.0/holdout-intake.json)与[冻结后摘要](../output/v0.23.0/freeze-after.json)覆盖 175 个文件。这是一次同库外新器件的泛化试验，样本有限。

## 验证层级与遗留项

- Windows x64 Rust 格式、Clippy 警告即失败、Debug 和 Release 各 206 项。另有 [523 个有独立预期的用例](../output/v0.23.0/cases.json)，含闭区间接触、装配限制、跨面端点、几何与约束故障、事务、冷启动和旧板投影。MCP 实例提供单步回退，不提供多写者合并。
- [独立回读](../experiments/cam_022.py)用 Python 解析器、Shapely 几何和连通图复核本引擎输出子集。部分封装共用器件定义。旧四板 11 份钻孔文件改为头内 G90，其余制造内容逐字节复核。Gerbonara 逐孔比较坐标、钻径与重数，共 226 孔、零警告，见 [G90 证据](../output/v0.23.0/G90.json)。无板厂放行。
- 0.16 至 0.22 对应回归通过数为 154、198、238、248、336、468、338。0.19 原有 260 项中的 Touchstone 113～124 仍存在差异。0.17 用冻结器件库重放 ECO 与依赖检查，另以当前库复核。旧测试要求电容缺料时拒绝，当前库已包含相关物料，8 个产品需资格确认，2 个需审查。当前库运行旧断言仍报错，保留区别。
- 历史 [32 通道记录](../output/v0.22.0/thermal.json) 的 0.514 K 和 0.507 K 保持原样。固定细化区物理边界后，[相同跨网格组合](../output/v0.23.0/thermal-cross.json)最大差 0.768 K，表现更差。进一步固定半径 3300 µm 与细分 8，[单因素扫描](../output/v0.23.0/thermal-fixed.json)在 46 µm 铜采样时最大差 0.331 K，在 48 µm 时仍有 0.586 K。两个轴未同时满足 0.5 K，不能宣布收敛。每层 1600 万像素预算不足以把 200×160 mm 板整体精细到 44 µm。建议后续采用局部铜边界保守积分。
- B、C、E 的电热模型只评估给定激励。平面电流就近映射，未求全路径走线与电源动态，点热源分布对网格敏感。所有结果仅属软件和数值筛查，无采购、打样、送厂、协议认证或实物测试。

## 复跑

在源码根目录使用 Rust、Python 3、psutil、Shapely 和 Gerbonara。历史脚本需原始归档、Git 标签与相应的开发依赖。将 AIEDA_EXE 和 AIEDA_LIBRARY 设为当前绝对路径，将 AIEDA_022 设为原始 v0.22 发布的 aieda.exe。开发时使用 build/s23 作为日志目录。在独立副本中执行这些命令，原发布数据含机器相关计时。

```powershell
cargo fmt --all -- --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked --all-targets
cargo build --release --locked
cargo test --release --locked --all-targets
python experiments/library_023.py
foreach ($mode in 'base','single','guided','matched','quality','flat') { python experiments/stress_023.py $mode }
python experiments/bench_023.py
python experiments/run_023.py
python experiments/research_023.py c sections placement
python experiments/stack_023.py
python experiments/cases_023.py
python experiments/history_023.py
python experiments/review_023.py
$env:CROSS23='1'
python experiments/thermal_023.py
$env:CROSS23='0'
python experiments/thermal_023.py
```

`release_023.py` 汇总维护者的历史运行日志、发行构建、冻结清单和 CAM。`pack_023.py` 生成独立器件包，`package_windows.py` 在隔离目录重放便携包。发行证据与特定二进制配套，重编译本身不保证二进制摘要相同。
