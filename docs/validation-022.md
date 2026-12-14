# 工程、数值与交付验收

[离线审查页](../output/v0.22.0/index.html) 可在本地直接打开，点击逐层图查看矢量文件。[总收据](../output/v0.22.0/verification.json) 与 [文件摘要](../output/v0.22.0/inventory.json) 固定本次测量。图中的探针对应声明的独立测试端点。原理图按同名网络连接器件引脚，测试端位置见工艺清单。

## 四块实料号验证板

|工程|板框 mm、层数|器件、探针|必连球逃出|全网布通|过孔中激光孔|总线长 mm|CAM 铜连通区|
|---|---|---|---|---|---|---|---|
|[A](../output/v0.22.0/A/comparison.json)|32×32，6|15、84|99/99|86/86|0/113|501.230|652|
|[B](../output/v0.22.0/B/comparison.json)|21×22，6|8、20|24/24|22/22|16/30|66.434|108|
|[C](../output/v0.22.0/C/comparison.json)|34×22，6|16、37|24/24|42/42|36/65|185.546|223|
|[E](../output/v0.22.0/E/comparison.json)|16×15，4|6、3|6/6|5/5|4/10|15.840|27|

选中方案的必连球 153/153、网络 155/155、基础 ERC 4/4、实现范围内几何 DRC 4/4、独立 CAM 4/4。制造资格 0/4，实物验证 0/4。未下单、打样、提交给厂商或接触实物。未验证晶圆批次、材料栈、组装良率或产品功能。试验针对逃线与制造数据一致性。测试点自由分配，不能据此推断固定外设连接器的全板可布性。

- A 采用 [ST STM32F103VBH6，DS5319 Rev 20](https://www.st.com/resource/en/datasheet/stm32f103vb.pdf) Table 5 pp.28–33、Table 54–55。按 0.8 mm LFBGA100、500/570/500 µm 铜盘、开窗与锡膏建模。逐项对照 [ST 公开引脚 XML](https://github.com/STMicroelectronics/STM32_open_pin_data/blob/45c04599e2e0a788c5ed9b6218dc5a28a36041f7/mcu/STM32F103V(8-B)Hx.xml)。F8 为 NC，保留实体。外接 3.3 V，五组 VDD/VSS、模拟电源、参考和 VBAT 全部接出。含 7 个 100 nF 去耦、1 µF、4.7 µF、NRST RC、BOOT0 和 PB2 下拉。使用内部时钟假设，调试与其余信号到测试点。PA11/PA12 的 XY 长度为 2200/2241 µm。4 层候选 77/86，6 层普通板全通。参考投影相交 201 段，53 个信号孔超出近回流筛查条件。去耦邻近性、供电裕量及 USB 电气质量未签核。
- B 采用 [TI TCA6416A，SCPS194F](https://www.ti.com/lit/ds/symlink/tca6416a.pdf) Table 5-1 和 Fig. 5-3 交叉核对。ZQS 5×5 缺 B2，顶视 A1 位于左下。机械尺寸取 [TI 早期修订的 ZQS 图，第三方镜像](https://robu-prod-media.s3.ap-south-1.amazonaws.com/uploads/2024/12/2410010302_Texas-Instruments-TCA6416APWR_C130203.pdf) 第 43 页，按历史 ZQSR 选项。280/350/260 µm 是工程候选，需复核焊接窗口及订购状态。VCCI/VCCP 各有电容，SCL、SDA、RESET、INT 有上拉，ADDR 接地。6 层方案把 L2 留给激光扇出，L3/L4 作为地与供电。
- C 加入同手册 RTW0024B QFN、3.3 V 和 1.8 V 域、两个地址、独立上拉、端接和夹具连接器。QFN 裸露盘接地，按 pp.43–44 分四个 1.08 mm 钢网窗口。旋转 90° 的外圈优先方案全通。D+/D− 为独立差分测量支路，XY 均为 5430 µm，仅检查几何长度差，未证明受控阻抗或收发器性能。
- E 使用 [TI TMP108AIYFFR，SBOS663A](https://www.ti.com/lit/ds/symlink/tmp108.pdf) 第 3 页引脚表与顶视图、pp.24–26 YFF0006。0.4 mm，3×2 DSBGA，NSMD 铜盘 230 µm。第 26 页的 R50 圆角方形 250 µm 钢网与当前圆形 230 µm 提案不同，制造未放行。新增器件和独立顶视预期在冻结后录入，前后 166 个文件总摘要为 `d7a65dde7dcbf24f9f0da9db1b23bf0d906fd50d95808b29087c687a16bd49c6`。这是一次小型阵列的扩展检验，未覆盖未知大型 FPGA。
- 通用 0603、弹簧触点及 J2 使用工程焊盘，仍须按实际采购型号和夹具图确认。板上连接器为夹具接口。没有实物 BOM 采购资格或插接可靠性证据。

[早期失败记录](../output/v0.22.0/development.json) 保留阻焊冲突、第一次搜索 A 64/86、B 16/22、C 34/42 和旧热预算异常。A 只移动电容，B 比较不同层数，C 调整参考层位置与器件朝向。所有迭代保留板框、必连端点和线距。结果目录包含本版所有正式候选的失败数量、预算、阻塞边数与首个诊断。D 的全部压力记录见[性能报告](performance-022.md)。

## 独立制造回读与故障

Rust 输出 4.6 公制坐标 Gerber 子集，逐层铜、完整矩形平面和清除极性反焊盘，正反阻焊和钢网，外形、分组公制 Excellon、BOM、坐标、钻孔表与压合指令。空孔组不生成文件。process.json 记录成品孔、盖铜、填孔、开孔步骤和层厚。`manifest.json` 为未签名完整性清单。

[独立解析器](../experiments/cam_022.py) 按语法解析每个光圈和钻具，对照输入网表、图形、探针分配、球位预期及预计孔跨度。用 Shapely 布尔运算恢复层内铜岛，通过文件所示孔跨度建立邻接图，对全部实体端口遍历，拒绝断线、跨网短路和孤铜。圆弧每象限离散 24 段。孔壁以中心所属铜岛和钻孔跨度建模，未逐体素复算镀层，未证明通用 CAM 互操作性。只接受本版本生成的受限语法。

[定向检查](../output/v0.22.0/cases.json) 共 338 项。每个球位将上下板面和四种角度一起计作一项。CAM 测试 51 项逐项重新计算文件摘要后再读，包括漏钻、错刀径、错跨度、误作通孔、镜像、层交换、漏接地、工艺表、阻焊与贴装错误。最后一项同步删除 CAD 对照中的 SCL 段，图形记录匹配后仍因实际铜开路而被阻断。另用相同的 XY 铜和孔径，在 L3 与 L4 设置下方同网和异网铜，切换 L1–2 与全贯通，核对错误连接与短路拒绝。已定义的关键负例错误接受数为零。

## 物理模型与历史回归

四板以 25 °C、10 W/(m²·K) 对流、每个供电脚 5 mA 和 15 mW 独立扰动筛查。A 的 250 µm 粗网出现悬浮单元，正式数据采用 160 µm，其他板为 200 µm。A/B/C/E 的热点分别为 50.68、39.50、78.79、87.72 °C。热平衡残差绝对值均小于 10⁻⁶ W，未开展四板网格无关性证明。各板数值只用于检查数据链路，不可用于判定真实系统温升合格。

[旧 32 通道工程](../output/v0.22.0/thermal.json) 保留 N0_U2.IN 和 2 mm 区域，默认 30 万节点预算不变，本试验显式允许 45 万。46 µm 铜采样及 8 倍局部细化，基网格 1100→1075→1050→1025 µm 连续三步各观测量均在 0.5 K 内。换到 1000 µm、7 倍、3 mm 半径后，区域均温相差 **0.514127 K**。48 µm 铜采样下两组焊盘温差 **0.507489 K**。整体仍失败，保留 v0.21 旧报告。[独立接触敏感性](../output/v0.22.0/contacts.json) 增加假设的 20 K/W 散热支路，接触热阻 0.5、5、20 K/W 对应焊盘温度 45.467、45.547、45.788 °C。该试验改变了边界条件，不能替代原工况收敛门槛。

|验收|实跑结果|
|---|---|
|Rust|fmt 与 Clippy 全目标严格通过，Debug、Release 各 202 项|
|v0.16、v0.17、v0.18|154/154、198/198、238/238|
|v0.19|248/260，原 touchstone-113 至 124 的 S21/S12 顺序差异未改|
|v0.20、v0.21|336/336、468/468。v0.21 的历史冻结对照使用标签内原始文件，新程序跑同一脚本|
|v0.17 独立 ECO|原库下 82 个比较、56 个依赖预检一致。当前器件库已含 CL21A106KPFNNNE，旧脚本“必须找不到”断言失败。1–8 通道需重新鉴定，网关与独立产品待审。v0.21 与本版二进制配当前库复测单通道均得到相同几何与状态。未批准替换|

## 复跑

Windows x64，Rust 2024，Python 3.13.3、Shapely 2.1.2、psutil 7.2.2。历史检验沿用原版本开发依赖。运行时间和内存记录会改变，重新打包前须另存测量并重新核验摘要。

```powershell
$env:AIEDA_LIBRARY = Join-Path $PWD library
$env:AIEDA_EXE = Join-Path $PWD target/release/aieda.exe
$env:PYTHONPATH = (Join-Path $PWD experiments) + ';' + (Join-Path $PWD knowledge)
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked --all-targets
cargo build --locked --release
cargo test --release --locked --all-targets
python experiments/library_022.py
python experiments/boards_022.py
python experiments/run_022.py
python experiments/stress_022.py
python experiments/cases_022.py
python experiments/review_022.py
python experiments/history_022.py
python experiments/thermal_022.py
python experiments/contacts_022.py
```

`bench_022.py` 的 AIEDA_021 需要原发布 EXE。`release_022.py` 是维护者的验收收据聚合器，需要 build/h22 下的分版本日志与隔离运行目录，详见脚本。`pack_022.py` 与 `package_windows.py` 分别生成独立器件包和便携包。后者要求本次发布二进制与封存的工程输出。源码重编译的二进制不保证逐字节一致。
