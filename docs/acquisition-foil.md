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
