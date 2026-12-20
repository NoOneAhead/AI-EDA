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
