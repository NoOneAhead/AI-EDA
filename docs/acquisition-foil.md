# 两层 MCU 采集板的组合、复验和工艺选择

开发实验，公开十题和盲测分母不变。对照组与新程序都保留失败记录。使用现有的 `hardware_project`、`review_open` 和 `review_move`。无输入坐标、人工补线、固件或外部 EDA。所有成功包的用途限于设计复核。电气证据、制造数据、实测和投产资格分别判定。

[冻结表](../output/composition-modules/acquisition/freeze.json)中的 Windows 优化开发程序 SHA-256 为 `cbcd21567d0768f6ef0a39acaad916276cec3228afdaf1648de47ed285024335`，350 个库文件合并摘要为 `74020ef161e749f3525c629cb4f8cea716b180a96e36c60c65bd4c342741fd67`。[先前程序](../output/composition-modules/acquisition/before/freeze.json)为 `7475ce8671f79286628db1b3fa849ad8de9882926a7e67a1e78cee0b08907469`，数据相同。两者均为开发构建。公开验收以正式版本的程序及其证据为准。

## 可编辑的设计和拒绝反例

在 88 × 52 mm 板上使用 spi_host 与 sar_pair。输入从 [2 通道](../output/composition-modules/acquisition/load10/input.json)到 [4 通道](../output/composition-modules/acquisition/quad10/input.json)增加一组 ADC、输入网和片选。主控、SPI 速率 2.5 MHz 和每路采样 20 kHz 的声明保持不变。[分开输出](../output/composition-modules/acquisition/split10/input.json)改变数据线拓扑。对照见[原始复验](../output/composition-modules/acquisition/before/summary.json)和[交付复验](../output/composition-modules/acquisition/summary.json)。

|设计|器件 / 网络|原程序同输入|新程序|
|---|---:|---|---|
|双串口 2 路 10 mA|46 / 29|M09 同网铜缝缺证|共享近邻过孔，84 个通孔，M09 通过|
|双串口 2 路 20 mA|46 / 29|供电或热阻断|180 段加宽，名义 31.195 → 20.407 K，细网格最坏 24.289 K|
|双串口 4 路 10 mA|60 / 37|M11 探点间距失败|按阻焊实际开窗复核，M11 通过|
|双串口 4 路 20 mA|60 / 37|未配对|细网格最坏 25.637 K|
|双串口 2 路分开输出 10 mA|50 / 30|BOOT0、BOOT1、CS1、STATUS_N 开路|在原预算内从候选重试，30 网连通|
|单串口 2 路 10、20、30 mA，两种铜厚各一组|45 / 27|10 mA 薄铜有交付|6 组均交付，30 mA 薄铜仍超温|

- [只改铜厚的局部声明](../output/composition-modules/acquisition/heavy10/edit/session.json)以 `{"op":"constrain","copper_um":[70,70]}` 改变工艺。BOM 和速率未变，SPI1 改为 SPI2，CS1、SCLK、SDATA 分别从 U2 的 14、15、16 脚迁到 25、26、27 脚。简报列出角色差异。需在电路之外核对主控配置。编辑允许整板重新编译和布局布线。
- 11 组直接交付和 5 次编辑的 96 项独立回读通过，涵盖连通、几何、CAM、M09、M10、M11。[冷算](../output/composition-modules/acquisition/cold.json)逐字节一致 256 份文件，编辑重放 117 份文件，含收据。修改从父修订预览，复核影响、确认、回滚、独立冷重放。[连续性检查](../output/composition-modules/acquisition/continuity.json)重建铜图，删除必要过孔作反例。这些检查不能单独记为正式 L3。
- [80 mA](../output/composition-modules/acquisition/load80/blocked.json)已布通。名义温升 75.297 K。加宽候选仍有 47.133 K，保留原失败。[增加 CAN](../output/composition-modules/acquisition/can/blocked.json)的 50 件 33 网也布通，名义 90.323 K，候选 86.617 K，均超过 30 K。未生成交付包。需重新设计供电损耗和散热路径，重新审查负载上界。
- [双串口 70 µm](../output/composition-modules/acquisition/heavy_pair/blocked.json)仍有 BOOT1、F2、GND、UART1_RX、UART2_RX 五个开路，不能用单串口成绩代替。双面 105 µm 和两层板填四层铜表均由 [CLI 和编辑预览](../output/composition-modules/acquisition/refused)拒绝。拒绝后保留原修订。

## 增加铜厚的收益和风险

[35 µm](https://community.aisler.net/t/2-layer-1-6mm-35-m-enig-design-rules/3732) 与 [70 µm](https://community.aisler.net/t/2-layer-1-6mm-70-m-enig-design-rules/5465) 的 1.6 mm 工艺分开选择。按各自规则取 150 和 180 µm 净距值。见 [70 µm 名义叠层](https://community.aisler.net/t/2-layers-1-6mm-70-m-stackup/5525)。各方案须经同网开口、异网间距、旁路和功率路径复查。工艺建模范围外不外推。

单串口双路 30 mA，2 通道 × 2 工况，环境温度 0 和 45 °C。表中各列取该网格的最坏温升，单位 K。

|铜图与模型|200 µm|250 µm|400 µm|500 µm|
|---|---:|---:|---:|---:|
|[35 µm 原板](../output/composition-modules/acquisition/lite30/mesh-200.json)|31.924|31.832|28.396|26.706|
|[原铜图换 70 µm](../output/composition-modules/acquisition/lite30/foil)|24.768|24.614|21.260|20.362|
|原铜图换 105 µm|21.390|21.347|18.604|17.486|
|[70 µm 独立布局布线](../output/composition-modules/acquisition/heavy30/mesh-200.json)|24.002|29.416|17.343|17.259|

同铜图只改铜厚和补偿后的介质厚度，重算铜损与导热。两项换铜敏感度的制造状态均为 UNKNOWN。实际换工艺会改变间距、布局、线形和复用脚。新板最坏余量只有 0.584 K。原 35 µm 板名义网格未发现超限，默认细网格和额外 200 µm 复算都失败。默认细网格仅覆盖名义最热工况，表中另跑所有工况。

[独立热求解](../output/composition-modules/acquisition/loss)从 CAM 重建铜分布，用相同的输入功率和内核铜损图重建薄板方程。两块板各取 200 和 250 µm 的最坏工况，8 倍面积采样下峰值误差小于 0.000001 K。保持热网格、将面积采样提高到 16 与 32 倍时，70 µm 板 250 µm 的峰值变为 25.776 和 25.630 K。离散化敏感，未独立确认电流损耗模型，未证明网格收敛。无实物验证。

## 调用成本与复现

|用途|调用|收发字节|o200k_base Token|耗时 s|
|---|---:|---:|---:|---:|
|相同五输入原程序|5|10,758|3,528|195.989|
|相同五输入新程序|5|12,867|4,292|192.571|
|全部交付简报|11|28,973|9,663|572.147|
|详细冷算|11|518,133|191,481|513.206|
|详细编辑|30|69,415|24,076|399.580|
|编辑重放|5|12,205|4,562|363.929|
|[两次日常 MCP 修改](../output/composition-modules/acquisition/wire.json)|10|16,190|5,456|142.077|
|相同修改每次请求详情|10|21,048|7,434|133.063|
|两种错误铜表直接调用 / 编辑|2 / 8|2,707 / 12,559|851 / 4,439|0.052 / 41.228|
|三块无包的设计|3|5,150|1,657|107.162|
|额外四网格全工况|32|2,613,937|1,052,944|142.293|
|同铜图敏感度|16|1,304,912|525,011|355.036|

独立回读另计直接 35.228 s、编辑 12.050 s。11 次直接交付 CPU 采样合计 593.281 s、最高采样 RSS 93,618,176 字节。配对编辑为增加 ADC 和换铜，简报少用 26.6% Token，实测耗时较长，未证明提速。对照五组与全组有交集，不累加。通用工艺、路由、探点和工程接口 Rust +328/−62，测试 +162/−3，按样题分支增量为 0。Python 验证 +431/−11，复用既有热复算、独立回读、修改和计费流程。

在相同库版本和有验收依赖的开发环境运行，重算使用新目录。运行前核对程序摘要，重编译的字节和计时可能不同。

```powershell
$env:PYTHONPATH = "build/gerberparser;build/em19/independent;experiments"
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/acquisition
./target/release/aieda.exe hdi output/composition-modules/acquisition/heavy10/input.json --out build/demo-heavy
python -B experiments/composition.py --audit build/demo-heavy
python -B -c "from pathlib import Path; import composition as api, module_capture as test; print(test.study(Path('build/test-capture'), api, Path('target/release/aieda.exe')))"
```

## 在窄处保留线宽，在有空间的区段扩铜

[这批开发实验](../output/composition-modules/thermal-copper/freeze.json)沿用相同的两层设计入口，冻结 Windows 程序 `5516621f42e5e2a8926245dbac7c22c976cd82943c404d43664a9f7c44d290de` 和 350 份库数据。程序先用实际叠层线距和铜边界限制扩宽范围。整段加宽仍超限时，按周边净距把长段分开，局部扩铜。保留中心线和过孔，重做测试接入、制造复核和电热计算。细网格先查名义最热工况，遇到超限即可拒绝，通过则要求每个通道、两个输入电压角点都查完。

[前一程序](../output/composition-modules/thermal-copper/before/freeze.json)对四通道 25 mA 板只报 28.979 K。回放交付的旧铜版，200 µm 网格得到 [30.961 K](../output/composition-modules/thermal-copper/before/quad25/mesh-200.json)，超过 30 K。下表为每个网格在全部工况中的最大温升。旧值为原程序交付铜版上四档的最大值，空格表示没有配对测量。单位为 K。

|声明|通道数|外部负载 mA|铜厚 µm|旧值|200 µm|250 µm|400 µm|500 µm|
|---|---:|---:|---:|---:|---:|---:|---:|---:|
|[单串口](../output/composition-modules/thermal-copper/lite30/input.json)|2|30|35|31.924|27.154|25.544|23.740|21.447|
|[单串口厚铜](../output/composition-modules/thermal-copper/heavy30/input.json)|2|30|70||24.003|29.416|17.343|17.259|
|[双串口](../output/composition-modules/thermal-copper/load25/input.json)|2|25|35||26.197|27.021|22.806|22.632|
|[增加两通道](../output/composition-modules/thermal-copper/quad25/input.json)|4|25|35|30.961|26.397|24.179|20.035|19.539|
|[增加负载](../output/composition-modules/thermal-copper/quad30/input.json)|4|30|35|34.525|29.389|26.909|22.249|21.692|
|[厚铜加负载](../output/composition-modules/thermal-copper/heavy35/input.json)|2|35|70|45.296|26.017|26.205|19.008|19.119|
|[外部独立供电](../output/composition-modules/thermal-copper/split30/input.json)|2|30|35||27.942|24.952|22.371|23.328|

四组配对各对 48 段供电线做局部扩宽，逆向恢复后与原接入测试前的走线逐项相同。接入测试后 VIN 探点分别移动 25、50、50、91 µm。每板 200 与 250 µm 各取最热一例，从 [CAM 和钻孔独立建立热方程](../output/composition-modules/thermal-copper/loss)，铜损分布取自内核。8 倍面积采样的最大峰值差小于 0.000001 K，16、32 倍面积采样仍观察到差异。14 组共 42 次独立求解，均低于限值。以相同的单串口 35 µm 铜图换 70、105 µm 并补偿介质厚度，四档最大温升为 21.152、18.370 K。此处换厚只做[敏感度](../output/composition-modules/thermal-copper/lite30/foil)，工艺可用性 UNKNOWN。重新选用 70 µm 工艺会改变线距和铜图，实际候选只余 0.584 K。导体损耗、材料、换热、温度网格收敛和实物均未获独立确认。

[失败样本](../output/composition-modules/thermal-copper/lite40/blocked.json)把 35 µm 单串口板负载提高到 40 mA。原铜图为 46.786 K，整段加宽后仍为 31.746 K。局部扩铜后名义网格为 29.901 K，250、400、200 µm 分别为 37.605、31.848、37.162 K。CLI 无交付包，MCP 拒绝预览且保留父修订。

[7 次交付和 4 次修改](../output/composition-modules/thermal-copper/summary.json)各自通过连通、几何、制造文件和 M09 至 M11 六项独立复核。[7 次详细冷算](../output/composition-modules/thermal-copper/cold.json)的 164 份文件含收据逐字节相同。增至四通道新增 14 个器件，改变 12 条网的端子集合。四通道 25 至 30 mA 原走线不变，换 70 µm 铜以及厚铜升至 35 mA 都改变走线。四次提交均复用已验证预览，撤销恢复父修订。独立复验另有 22 个篡改反例。这些实验不加入冻结公开题或盲题，未取得整板电气放行。

### 本批调用成本

|用途|调用|收发字节|o200k_base Token|耗时 s|
|---|---:|---:|---:|---:|
|四组配对原程序|4|10,785|3,611|223.629|
|四组配对新程序|4|11,339|3,793|736.160|
|七次交付简报|7|19,721|6,584|1,006.659|
|详细冷算|7|355,212|131,528|687.783|
|详细 MCP 修改|24|54,411|18,896|1,036.469|
|修改重放|4|10,061|3,758|962.838|
|[四通道修改简报](../output/composition-modules/thermal-copper/wire.json)|5|8,449|2,832|199.661|
|同一修改详细调用|5|11,152|3,913|257.054|
|超限简报和详情 / MCP 含诊断|2 / 8|415,698 / 10,512|161,729 / 3,607|147.964 / 282.910|
|交付后四网格全工况|144|14,748,747|5,992,263|645.202|
|旧图四网格全工况|96|9,712,836|3,918,751|700.049|
|导出铜损供独立复算，新图 / 旧图|14 / 1|12,429,152 / 1,082,395|11,291,598 / 983,355|130.805 / 11.721|
|固定铜图换厚敏感度|16|1,453,095|593,331|376.670|

运行期间有并发任务。相同四输入多做细网格与备选铜图复算，计时增加，不代表单次线性求解的倍率。简报在同一修改上减少 27.6% Token。交付 CPU 采样合计 1,610.31 秒，最高采样 RSS 353,226,752 字节。直接回读和修改回读另用 24.046 和 11.273 秒，新图独立热求解共 162.533 秒。计时集合重叠，不累加。复用既有采集芯片、工艺、网表、制造与回读路径，通用热修复、简报和接口 Rust +264/−57，测试 +49，按题名分支增量 0。Python 验证 +615/−60。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/thermal-copper
python -B -c "from pathlib import Path; import composition as api, module_capture as test; print(test.thermal_study(Path('build/test-thermal'), api, Path('target/release/aieda.exe'), Path('build/prior/aieda.exe')))"
```

第二条命令要求同库的前版程序，省略最后一个参数可跳过配对。归档可直接独立复验。计时和本机构建摘要允许不同。

## 给双通道采集板增加电阻，再换铜厚

[复验目录](../output/composition-modules/rail-copper)保留同一份器件库的两次实验。对照程序 `4741a6c8be4fbaf89f2d08b30339078d95b1b510e9380efa5a56f4acc9eecb52` 在 [35 µm 加载板](../output/composition-modules/rail-copper/before/loaded/independent.json)上留下两处制造缺证。第一层 NRST 铜间隙约 109.72 µm，另有约 72.60 µm² 的封闭小孔。M09 为 UNKNOWN。重放对照程序仍须能识别两项，不能把新旧修订拼成一次通过。

开发程序 `76cee6165d836aa339b61ab85bfb8fe32809bd45a6f1782e7a2c949c47e49c32` 冻结后不再改代码和 353 份库数据。基础设计复用两层 MCU 加双通道 ADC，第一次修改在 VCC 和 GND 间增加一只 1 kΩ 电阻，第二次只改 `copper_um`。布局与走线均由内核选择。高电压和低初始阻值给出 3.4333 mA 和 11.670 mW。CLI 和 MCP 都拒绝同位置 33 Ω 的过功率方案，保留父修订。

|声明|元件 / 网络|自动端口|筛查最高温升 K|独立回读|
|---|---:|---|---:|---|
|[基础](../output/composition-modules/rail-copper/base/input.json)|45 / 27|SPI1|24.699|六项 PASS|
|[加负载](../output/composition-modules/rail-copper/loaded/input.json)|46 / 27|SPI1|29.269|六项 PASS|
|[双面 70 µm](../output/composition-modules/rail-copper/thick/input.json)|46 / 27|SPI2|27.804|六项 PASS|

六项为 L2、几何、CAM、M09、M10 和 M11。两个编辑版本同样通过，预览、提交和撤销均核对父子修订与支路电流。三次详细冷算共 69 个文件一致。两次修改各有 22 个清单条目与重算吻合，另核对回执。两次均触发布线，不能据此宣称已实现局部增量加速。第二次更换了 CS1、SCLK、SDATA 的端子，PA4 至 PA6 分别改用 PB12 至 PB14。原理图和 PCB 对同一变更保持一致。

工艺搜索复用原来的开口检测、过孔合并和全板检查。搜索另一面的同网过孔分支，最多再走三个拐点，遇到焊盘、过孔或分叉即停。只接受更短、保持连通的候选。加宽铜线时须覆盖整个待消除的缝隙采样单元。沿用 384 次回放上限。相对对照板，加载板元件、放置与逻辑网表一致，仅 NRST 和 VCC 铜图变化，NRST 减少一个过孔。重新读取最终 CAM，先前的两项缺证都已消除。

### 保持铜图和重新布线的结果

以下给出每种网格在两个通道、两个工况中的最高温升，单位 K。固定铜图只同步调整介质厚度以保持总厚 1.6 mm，过孔和铜面轮廓不动。70 µm 重新设计一行另有实际新 PCB 和 CAM。

|铜厚与操作|200 µm|250 µm|400 µm|500 µm|
|---|---:|---:|---:|---:|
|35 µm 加载板|29.269|28.294|25.223|27.874|
|70 µm 固定铜图|23.987|21.231|20.263|23.692|
|105 µm 固定铜图|22.282|18.270|18.497|21.824|
|70 µm 重新设计|23.235|27.804|23.265|20.234|

[固定铜图](../output/composition-modules/rail-copper/loaded/foil)的两种厚度仅为敏感度计算。换厚后的库存、蚀刻及制造状态为 UNKNOWN。两张真实输出铜图另用独立稀疏求解器复算 200 和 250 µm 的高温点，同一离散模型的最大差不超过 0.0000015 K。网格之间的结果仍有明显差异。环境换热、底材、器件膜温、瞬态、实测与认证未决。

[回归记录](../output/composition-modules/rail-copper/regression/summary.json)另含 23 个声明样例、7 个热实验和 4 个四层支路变体。34 次构建的六项独立检查均通过。767 个文件中有 751 个逐字节相同。留存三个变化样本，审计时重读其产物。load25 仅源记录与回执有变化。heavy30 和 heavy35 都只调整 CS2、VCC 和 VIN 的走线，底层铜图有变化，BOM、位置和电气工况保持。补做四网格复算，最高温升分别为 29.229 和 26.306 K。三个对照包已用旧程序按当前库重算，均和原热实验交付包相同。其余 31 次仅存比对摘要。

### 本次复验成本

|操作|调用|双向字节|o200k_base Token|秒|
|---|---:|---:|---:|---:|
|三次简报，对照 / 改进|3 / 3|8,081 / 8,015|2,696 / 2,674|139.289 / 98.539|
|三次详细冷算，改进|3|152,163|56,794|147.983|
|两次详细 MCP 修改，对照 / 改进|12 / 12|29,970 / 29,964|10,291 / 10,311|174.335 / 199.554|
|改进后编辑重算|2|5,170|1,929|192.351|
|拒绝 CLI / MCP|1 / 4|1,592 / 7,158|532 / 2,568|0.014 / 28.767|
|加载板与换厚板四网格|32|2,620,355|1,052,949|148.057|
|导出铜损用于复算|4|3,455,665|3,186,028|49.076|
|固定铜图换厚|16|1,314,212|527,728|261.822|
|其他回归 / 重做变化样本对照|34 / 3|98,286 / 8,304|34,232 / 2,771|1,287.204 / 303.532|
|两份回归铜图四网格 / 导出铜损|32 / 4|2,728,488 / 3,472,026|1,104,339 / 3,193,434|109.221 / 30.031|

简报和编辑计时均有并发任务，简报的输出目录长度不同。对照简报归档时仅把下一步命令中的三个本机绝对目录换成归档位置，[原始与归档摘要](../output/composition-modules/rail-copper/portable.json)保留，费用仍按原调用。独立读取改进后三份交付和两次编辑分别另用 6.033 和 5.449 秒，34 份回归与三个重做对照分别另用 52.272 和 7.621 秒，两组独立热复算共用 64.904 和 36.826 秒。三份新交付采样 CPU 合计 164.42 秒，最高 RSS 254,181,376 字节。通用工艺搜索 Rust +54/−22，测试 +60，专用板型分支增量 0，Python 复验 +283/−2。调试测试 889 项通过，另有 1 项默认忽略。开发实验单列，不改冻结验收成绩。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/rail-copper
python -B -c "from pathlib import Path as P; import composition as api, module_capture as c; print(c.bridge_study(P('build/test-rail-copper'), api, P('target/release/aieda.exe'), P('build/prior/aieda.exe')))"
```

第二条命令需要与本实验相同源代码和库的两份程序，目标为新建目录，重建三份设计、修改与拒绝、热复算及对照组。首条命令另复核归档的三个变化样本。
