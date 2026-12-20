# 直流端口、电源损耗与双层铜厚

历史公开成绩仍为 L3 6/10，原始十题、盲题承诺与限额不变。这次用同一开发程序生成 18 个设计，完成 12 次成功修改和撤销，保留 4 次工程阻断及 11 个非法请求。它们单列为开发试验。原公开第 1 题另有一项工艺勘误，见下文。

## 操作与证据

从 [负载方向](../examples/composition/load-direction.json) 的 `hardware_project` 输入开始。用 `hdi` 直接交付，或按[现有会话流程](short-confirm.md)提交修改。双层板在 `brief.copper_um` 选择 `[35,35]` 或 `[70,70]`，缺省 35 µm。以下每个修改都从原始示例独立发起。

|目的|放入 `step.changes` 的一项|
|---|---|
|让 R3 改接地|`{"op":"bind","id":"R3","port":"A","net":"GND"}`|
|两面各 70 µm|`{"op":"constrain","copper_um":[70,70]}`|
|把外部电源负载升至 20 mA|`{"op":"constrain","electrical":{"rail_load_ma":{"V33":20}}}`|
|用相同负载评估四层|`{"op":"constrain","layers":4,"electrical":{"rail_load_ma":{"V33":20}}}`|

```powershell
./target/release/aieda.exe hdi examples/composition/load-direction.json --out build/direction
python -B experiments/composition.py --audit build/direction
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/dc-ports
```

[直接交付](../output/composition-modules/dc-ports/sink/package)包含可编辑原理图、网表、BOM、布局布线、CAM、装配图和收据。[修改记录](../output/composition-modules/dc-ports/source/edit/session.json)只有一次端口改接。BOM 相同，IN 与 GND 的管脚集合改变，走线改变，buffer_U.7 从吸收 0.924 mA 转为提供 1.450 mA。另一个[三输出组合](../output/composition-modules/dc-ports/triple/input.json)同时接入 3 个负载和远端电源。更改一个输出的负载或电源负载会重算电流和损耗。12 次成功修改中 6 次走线字节内容不变，6 次改变。全部经过预览、确认、读取差异、撤销、关闭和独立冷回放。走线相同本身不证明跳过了计算。

`written` 和 `artifacts` 标识实际文件。`independent_review` 在调用时保持 `UNKNOWN`，独立复核按同修订另存。`risk`、`holds` 和 `rail_screen` 区分应用待验证、超限、未收敛及网格尚未确认。直接生成可带工程阻断交付结构资料。预览遇到超限保持父修订，按 [next 指令](../output/composition-modules/dc-ports/refused/wide_fine.json)可取每个工况的温升、热点、压降和裕量。诊断校验失败会拒绝读取。这些文件均不得据此放行投产。

## 同一 48 × 36 mm 电路，20 mA 外部负载

固定名义激励、回流端口、封装和板框，环境 45 °C，换热系数假设为 12 W/(m²·K)。每格列出板上最高温升，单位 K。改变铜厚或层数会共同改变叠层、工艺规则和布线。表中差额包括这些因素。

|声明与制造回读|1000 µm|500 µm|250 µm|200 µm|30 K 筛选|
|---|---:|---:|---:|---:|---|
|[双层 35 µm](../output/composition-modules/dc-ports/hot_fine/independent.json)|35.08|36.28|44.78|38.72|FAIL|
|[双层 70 µm](../output/composition-modules/dc-ports/wide_fine/independent.json)|31.10|23.82|29.99|32.52|FAIL|
|[四层 35 µm](../output/composition-modules/dc-ports/planes_fine/independent.json)|4.27|4.43|9.13|8.34|条件内|

两面加厚降低了四档温升，仍有两档超过 30 K。70 µm、1 mm 网格在每轴铜覆盖采样从 8 提到 32 后由 31.10 降到 23.60 K，越过判定线。200 µm 网格每轴 16 点时仍为 32.40 K。保留所有工况的最坏值。温升对网格、栅格相位、器件注热面积及板外边界敏感。网格未定级，缺少封装结温、实物散热、对流校准及工厂铜厚偏差保证。

从原理图和本地模型重建直流节点电位，再由各支路恢复每个端子的电流。正输出加到运放供电，吸收电流计入返回路径和器件耗散。负载和电阻损耗进入同一分析。电源设定点取名义值，未把压降反复反馈到器件工作点。暂未验证动态稳定性、交流热损耗、所有容差与瞬态组合。

- [电气复算](../output/composition-modules/dc-ports/currents)在 12 个设计的 500 µm 条件下重建有符号注入向量，覆盖 81 个导体网络、89,638 个矩阵节点。用 SciPy 稀疏直接法解内核导出的电导支路，最大电流残差 5.12×10⁻¹⁵ A 以内，端口电压差 1.11×10⁻¹³ V 以内。导体几何离散仍由内核提供。
- [热复算](../output/composition-modules/dc-ports/loss)从实际 Gerber、钻孔和端子重建导热与器件热源，使用导出的焦耳热空间分布，以电流与端口电位差复核总损耗。18 个工况同离散下热点单元一致，最大温升差小于 9.22×10⁻⁷ K，含改变铜覆盖采样共 48 次直接解。这个吻合度只描述同一模型的数值复核。
- 额外反例改变注入方向、端口电压、热功率及全部偏置电流，在三个设计上共 12 次均被检出。拒绝项含伪造激励、回流端接错、超过模型电流极限及缺数据的双面 105 µm 工艺。

## 制造规则与历史差异

[AISLER 35 µm](https://community.aisler.net/t/2-layer-1-6mm-35-m-enig-design-rules/3732) 和 [70 µm](https://community.aisler.net/t/2-layer-1-6mm-70-m-enig-design-rules/5465) 两种 ENIG 工艺都不支持盖油过孔。大于 0.45 mm 的元件安装孔由制造方补偿镀铜。新输出中 `finished_leads` 表示元件孔写成品口径，布线过孔写钻刀径。设计内仍保留物理刀径和镀层。示例实际钻孔文件为 0.390 与 1.020 mm，物理估算分别为 0.390 与 1.060 mm。元件最小孔环按 200 和 300 µm 分别检查。普通双层沿用旧材料文件字节，补充的 0.5 到 5.6 mm 和 200 µm 限值来自同一 35 µm 规则页。

[厚铜材料记录](../library/laminate/two_layer_heavy.json)依据[标称 1.6 mm 叠层](https://community.aisler.net/t/2-layers-1-6mm-70-m-stackup/5525)，以 1460 µm 表示等效芯材。FR-4 材料会变，阻抗未定级。先按 175 µm 线距、线宽下限向上取整到 180 µm，再布局布线，禁止借用普通板的较小规则。两层均采用 390/350/740 µm 刀径、估计孔径与焊盘直径。按本项目的套准和孔径扰动，在两面各开直径 650 µm 的窗。仅有元件安装孔时，必须逐孔匹配安装孔和实际钻带，不要求额外过孔。

初次厚铜设计有 170 µm 的长缝和封闭小孔。复用了同网表面铜修补与独立并集检查。平行走线检查整个重叠区，封闭空腔按对应工艺口径筛查。追加铜必须接入原导体并通过整板检查，保留 16 次动作和 128 次检查上限。先前只读设计声明的工艺核查漏掉了盖油约束。旧版公开第 1 题 26 个过孔均无双面窗，新复核报告 `UNSUPPORTED_TENTED_VIA`。当前开发程序按原输入重算后，修订 `28a6320f51f68763a297fd8d225de7d2d0fd612adf61594960d1e5382897735a` 的 24 个过孔逐一读到双面窗，M09、M10、M11 通过。历史分数不回写。

开发期间还保留过独立重解时约 7×10⁻¹³ K 的浮点差。内核改为先按落盘激励值求解，复查要求独立调用和原始解字段相等。首次试跑把超限提交误列入成功组，接口按规则拒绝，后续将其纳入保留父修订的反例。初跑 23 个组合示例中仅有安装孔的 6 块被误判缺过孔。复核器现把过孔和元件孔分开比对，所有 23 份输入共 500 份文件通过回读，新增缺孔和多孔测试。仅改拒绝文字的校验也扩大为按焊盘、层号、坐标、实测间距和限制值独立复算，旧记录仍按原字段核查。

[多输出旧实验](loaded-outputs.md)按 `bf748ba77964d67090376d1cf825b2243d2e778c` 的程序与脚本重放。直接对旧包运行当前工艺判据会报告与原证据不符。旧版的 17 个输入、13 次修改和 21 项反例在新程序下重新生成复验通过，363 份冷算文件一致。旧存档保持原状。

## 复验和开销

[程序、库和输入摘要](../output/composition-modules/dc-ports/freeze.json)中，开发程序 SHA-256 为 `7475ce8671f79286628db1b3fa849ad8de9882926a7e67a1e78cee0b08907469`，本地库 350 份 JSON。编译清单使用 0.72.0，开发 release 关闭 LTO，优化等级 2，64 个代码生成单元，开启增量构建。此处不作为正式发布包。沿用 `module_ranges`、`module_screen`、`module_trials`、`rails_033` 和制造复核器。在已准备依赖的源码根目录，使用独立的新目录和旧版短确认程序作对照。

```powershell
python -B -c "import sys,pathlib,composition as api,module_bias as m
root,exe,before=map(pathlib.Path,sys.argv[1:])
print(m.study(root,api,exe,before))" output/composition-modules/dc-ports-new $exe $before
```

[汇总](../output/composition-modules/dc-ports/summary.json)中的 18 次直接交付和 12 次编辑共 180 个结构与制造判据通过。[详细冷算](../output/composition-modules/dc-ports/cold.json)比对 392 份文件，编辑冷回放比对 252 个交付条目，另核对分支收据和父修订。直接交付的制造回读含 509 个扰动检查。历史示例及公开题定向试跑不计入此表。

|实测用途|调用|收发总字节|o200k_base Token|进程或会话耗时 s|
|---|---:|---:|---:|---:|
|默认简报|18|74,130|27,130|13.818|
|成功编辑 MCP，含打开至关闭|72|276,698|101,089|16.343|
|详细冷算|18|740,947|290,709|17.012|
|编辑冷回放|12|50,746|19,808|16.137|
|详细电气导出|12|6,029,989|3,042,060|2.062|
|焦耳热图导出|18|6,696,247|4,487,253|13.908|

默认调用峰值 RSS 采样最大为 169,807,872 字节。直接及编辑独立回读计 15.793 s。48 次热复算另计 28.396 s。上表不含拒绝测试、采样器和复验脚本的其他开销。原始计数在各个 `build.json`、`session.json` 及矩阵和热图索引中。

[相同四层输入、相同 CLI](../output/composition-modules/dc-ports/cost.json)每组各跑两次，旧程序和新程序分别收发 10,680 和 10,680 字节、4,082 和 4,083 Token、0.596 和 0.598 s，交付文件相同。另加端口和热筛选时两次共 11,802 字节、4,473 Token、1.020 s。仅为小样本，使用同机共享负载。两层 CAM 工艺有实质变化，未将它和不变输入组混算。

相对上一个开发提交，通用 Rust 实现 +437/−57 行，内嵌测试 +250/−25，板型专用代码 0。Python 复核和实验 +700/−71。增加一个声明和一个材料文件。计数只定位维护范围。
