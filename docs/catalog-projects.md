# 在一个工程里混用器件和模块

[后续的额定模式复核](standard-dissipation.md)已核实 4.7 kΩ 等十只器件标准与扩展额定值的来源。当前模块电气声明按标准模式 P70 检查。下文保留各次实验当时的冲突、范围与结果。


AI 在 `hardware_project.brief.instances` 中给每个模块或器件分配唯一的 `id`，用相同的网名连接端口。模块仍指定 `module` 和 `requires`。器件指定本地器件库的 `mpn`，直接使用 `id` 作为位号。两者都经过层级网表、可编辑原理图、BOM、PCB、制造输出和独立复核。

```json
[
  {"id":"io","module":"header","requires":"=1.0.0","bind":{"P":"IN","Q":"OUT","GND":"GND"}},
  {"id":"R1","mpn":"CRCW080510K0FKEA","bind":{"1":"IN","2":"MID"}},
  {"id":"R2","mpn":"CRCW08051K00FKEA","bind":{"A":"MID","B":"OUT"}},
  {"id":"C1","mpn":"C0805C103F5GACTU","bind":{"1":"MID","2":"GND"}},
  {"id":"R3","mpn":"CRCW08054K70FKEA","bind":{"1":"OUT","2":"GND"}}
]
```

- 每个焊盘须绑定一次，可用引脚名或从 1 开始的焊盘号。未接脚显式写 `"-"`，仍受引脚角色限制。复用控制器用原有 `mux` 成组分配，待分配的 GPIO 在 `bind` 中留为 `"-"`。重名实例、位号冲突、遗漏引脚、同一焊盘两种写法和内联坐标均拒绝。
- 外部供电、公共回流和外部信号驱动可在有源输入侧的通孔连接器上用 `roles` 指定，见[双运放级联](../examples/composition/cascade.json)。去耦电容用 `bypass` 指向电源脚，例如 `"U1.VDD"` 或 `"U1.8"`。内核校对容值、端点、电压、回流、摆放距离与走线长度。
- 实例总数 2 至 128，最多 16 个版本化模块。独立模块板展开后最多 128 个器件。这是输入和求解边界，库中有引脚表的器件还需要封装、外形、角色与适用工艺证据。带采集控制器的 `mixed_capture` 仍要求显式外设复用、负载和电平模型。缺少模型时报告阻断。
- 用 `review_open` 建立分支后，在原有 `review_move.step.changes` 中用 `{"op":"set","id":"R2","param":"mpn","value":"CRCW080510K0FKEA"}` 更换料号。用 `bind` 改一个端点，用 `add`、`remove` 增减器件。整组操作以当前修订为基础，预览通过后沿用响应中的 `next` 确认。撤销恢复父修订，`review_replay` 从原始声明冷算。修改不能直接提交坐标、图形或缓存的铜线。

将 `$exe` 设为本轮开发程序的路径，用[完整输入](../examples/composition/ladder.json)生成工程。简报列出可用文件、待复核状态、风险和下一步。独立验证应在项目根目录使用配置好依赖的验证环境运行。

```powershell
Get-Content -Raw -Encoding utf8 examples/composition/ladder.json | & $exe hdi - --out build/ladder-demo
python -B experiments/composition.py --audit build/ladder-demo
```

## 冻结开发实验

[原始记录](../output/composition-modules/catalog/freeze.json)锁定一个 Windows 程序和 347 个 JSON 文件。程序 SHA-256 为 `13bc29e2d239718d98f4020316748367ee930b936cca91e6d6678a0620e97fe8`。沿用原预算和版本化数据，未改库。基线 `8189f2c4` 对同一批声明在入口[全部拒绝](../output/composition-modules/catalog/before.json)。本次[九份工程](../output/composition-modules/catalog/summary.json)都生成交付包，八份通过 M09、M10、M11、L2、几何和 CAM 六项独立检查。第九份保留缺口。

| 设计 | 器件 / 网 | 简报调用秒 | 独立复核秒 | 结果 |
| --- | ---: | ---: | ---: | --- |
| 排针和分立 RC 网络 | 5 / 4 | 0.203 | 0.205 | 六项通过 |
| R2 从 1 kΩ 换为 10 kΩ | 5 / 4 | 0.060 | 0.089 | 走线相同，六项通过 |
| 双运放级联 | 5 / 6 | 0.101 | 0.127 | 全部用器件声明，六项通过 |
| 第二级加反馈分压 | 7 / 7 | 0.236 | 0.157 | 新增 FB 并改变 OUT、GND，六项通过 |
| 收发器和方向控制 | 6 / 7 | 0.141 | 0.181 | 六项通过 |
| 换收发器并加 120 Ω 终端 | 7 / 7 | 0.073 | 0.196 | 改变两根差分信号，六项通过 |
| 直接指定 48 脚 MCU 及去耦 | 20 / 12 | 0.440 | 0.648 | 六项通过 |
| 再加 PA0 输入及 RC | 23 / 14 | 0.681 | 0.825 | [顶面 GND 空腔](../output/composition-modules/catalog/direct_io/independent.json)导致 M09 UNKNOWN，另五项通过 |
| 四层 MCU、双 ADC、CAN 和按引脚接入的 RS-485 | 54 / 36 | 17.707 | 2.554 | 201 个端子，六项通过 |

九次 CLI 调用输入合计 14,788 字节、5,635 Token。旧版每次响应 162 字节、36 Token，约 0.01 至 0.023 秒即拒绝。新版响应合计 9,852 字节、3,264 Token，用时 19.642 秒。详细复核另用 4.981 秒。Token 使用 `o200k_base`。每次修改实跑六次 MCP 调用，含打开、预览、确认、读差异、撤销和关闭。三组分别用时 118、347、208 ms。另用 CLI 冷算，分别用时 114、329、222 ms。三个目标工程各 20 个物理文件与独立冷算逐字节一致。分支收据包含修改历史。撤销恢复父修订。每次修改前后输入、文件摘要和费用见同目录下的 `edit/session.json`。单次耗时受机器负载影响。

[九个拒绝反例](../output/composition-modules/catalog/refusals.json)覆盖超压、单端悬空、驱动冲突、缺去耦、别名冲突、漏脚、注入位置、伪造角色和主动输出 NC。另一次[错误预览](../output/composition-modules/catalog/guard.json)把输出接到供电网，拒绝后重新检查父工程。

### 证据边界

- 两层工程在这里证明拓扑、封装绑定和限定制造复核。增益、滤波响应、器件额定功耗与温升不从通断结果推定。4.7 kΩ 电阻的 `R0805` 与 `0805` 通过实际焊盘、引脚、角色和本体尺寸复核。其电气记录的 0.25 W 和装配记录的 0.125 W 仍有差异。
- 四层组合沿用 `attached.json` 的 4.25 V、80 mA 条件，条件温升 22.534 K，保留收发器负载、外部终端、EMC 等风险。原 5 V 下的超温结果不变。没有实物试验或认证。
- 本轮从现有模块还原控制器和外设的完整引脚声明，另用新增输入检查拓扑改变。开发声明均未计入冻结十题。公开 L3 仍为 6/10，具有完整 M12 修改回滚证据的仍为两块。保留封存盲题、USB、BGA、综合板制造缺证和 DDR 连通缺口。
- 相对 `8189f2c4`，含测试的通用 Rust 修改 +407/−52 行，专用板型分支新增 0 行，Python 复核和试验编排 +391/−43 行。Rust 回归 794 通过、1 项已有忽略。

在[原验证环境](composition-modules.md)用第一条命令复核归档。第二条在新目录重做试验，末尾旧程序参数可省略。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/catalog
python -B -c "from pathlib import Path as P; import composition as a, module_catalog as c; print(c.study(P('build/leaves/repeat'),a,P('build/leaves/pads.exe').resolve(),P('build/guarded/rails.exe').resolve()))"
```

## 多根补线修复同网封闭空腔

[新程序摘要](../output/composition-modules/bands/freeze.json)锁定同一份库和全部九份输入。前一轮 PA0 输入板的 M09 留有一个面积约 12,350 µm² 的空腔。原算法已找到它，但单根补线无法清除。现有补线搜索在单根方案耗尽后，允许使用覆盖整个候选框的重叠线段，每根须能接到原铜的中心线。共用 128 次检查和 16 次修改上限。保护网络、硬间距与连通检查保留。

本次只给 GND 增加两根平行线和一段连接线，原 117 段线与所有过孔保留。[独立回读](../output/composition-modules/bands/direct_io/independent.json)查得空腔数为零，最小线宽和间距均为 150 µm。M09、M10、M11、L2、几何和 CAM 全部通过。1 次 CLI 的输入保持 3,021 字节、1,205 Token。回复从 1,053 字节、354 Token 变为 1,051 字节、348 Token，用时从 0.681 变为 0.730 秒。其余八个工程共 174 个文件含收据逐字节一致，沿用原归档。

另将同一个输入复用到四个 GPIO 和四种板框，共 16 份开发声明。[旧程序对照](../output/composition-modules/bands/pins/before.json)中的 9 份已连通板均有封闭空腔，7 份仍有开路。[新程序结果](../output/composition-modules/bands/pins/summary.json)中 9 份通过六项检查，7 份开路设计与对照的详细设计完全相同，未写出制造包。对失败设计按层独立重建端点连通图，保留 GND、RX、SENSE 的真实断点。两组各 16 次 CLI 调用，输入均为 48,336 字节、19,280 Token，输出从 12,354 字节、3,914 Token 变为 12,561 字节、3,956 Token，计时分别为 12.261 和 11.908 秒。失败详情和独立复核费用另存，单轮时间差不足以证明加速。

```powershell
python -B -c "from pathlib import Path as P; import composition as a, module_catalog as c; p=P('output/composition-modules/bands'); print(c.rerun(p,a),c.pins(p/'pins',a))"
```

将两个函数的首个参数换成不同的新目录，第三个参数传开发程序的绝对路径，即可重新生成。通用 Rust 铜形修复和测试 +114 行，专用板型分支新增 0 行，Python 验证 +136/−2 行。全量回归 796 通过，原有忽略 1 项。开发实验保持独立，公开成绩未变。

## 两层多端网络的布线复核

[程序和输入摘要](../output/composition-modules/tree/freeze.json)锁定 SHA-256 为 `7f9986725c7ba1f89bcf50a078cad5e17b322fe7a8161e4f12e85686cc296498` 的 Windows 程序，沿用同一份 347 文件库。在原两次优先布线仍有开路时，多端网可以从已连接端子和已有铜线的完整端点继续生长。后续优先集合吸收新断开的网络。最多三轮，共用原 350,000 次搜索上限。去耦距离、几何、线宽和制造约束不变。

[首批 16 个变体](../output/composition-modules/tree/summary.json)原有 9 个完整交付包复用上一轮文件。其余 7 个此前耗尽预算，现于 109,586 至 211,774 次间完成。[另 12 个变体](../output/composition-modules/tree/extra/summary.json)使用 PA5、PA11、PB6、PB12 和 56×40、58×41、66×48 mm 板框，分别用两份程序重跑。[对照](../output/composition-modules/tree/extra/before/summary.json)中 PA11 三种板框均有地网开路，现于 133,785 至 141,787 次间完成。10 个修复案例逐一核对了原板布局和前两次实搜记录。首批冷算复跑 352 个文件含收据逐字节一致。所有 28 个变体各自通过六项独立回读。它们属于同一类控制器接口板，不能外推到其他拓扑或累计为公开题数。

| 组别 | 每程序调用数 | 输入字节 / Token | 回复字节 / Token | CLI 秒 | 独立回读秒 | 六项通过 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 首批对照 | 16 | 48,336 / 19,280 | 12,561 / 3,956 | 11.908 | 7.534 | 9 |
| 首批本轮 | 16 | 48,336 / 19,280 | 16,617 / 5,614 | 11.512 | 13.663 | 16 |
| 追加对照 | 12 | 36,258 / 14,460 | 10,611 / 3,491 | 8.409 | 7.275 | 9 |
| 追加本轮 | 12 | 36,258 / 14,460 | 12,654 / 4,236 | 8.203 | 9.705 | 12 |

独立回读列只含写出包的复核。两批对照失败详情另有 7 和 3 次调用，响应 711,661 和 319,853 字节、282,891 和 127,332 Token，用时 5.453 和 2.052 秒。各用时均为单次观测。本轮复用现有扇出和试验编排，通用 Rust 含测试 +63/−17 行，Python +65/−11 行，板型专用分支新增 0 行。回归 797 项通过，保留原忽略 1 项。未改变电气资格和实物状态。

```powershell
python -B -c "from pathlib import Path as P; import composition as a, module_catalog as c; p=P('output/composition-modules/tree'); print(c.rerun(p,a,routed=True),c.check_extension(p/'extra',a))"
python -B -c "from pathlib import Path as P; import composition as a, module_catalog as c; e=P('build/tree/fanout.exe').resolve(); print(c.rerun(P('build/tree/replay'),a,e,routed=True),c.pins(P('build/tree/expand'),a,e,extended=True))"
```

## 同一工程的直流和交流约束

[公开冻结十题](validation-071.md)的 L3 仍为 6/10，定向通过待复验 0。以下七份工程是开发试验。它们通过条件计算和制造数据独立复验，未计入原题。USB、BGA、综合板的制造缺证和 DDR 连通缺口保持原记录。

对 `hardware_project.brief.instances` 展开的 `module_assembly`，可在 `brief` 加入下列可选字段。[完整输入](../output/composition-modules/transfer/ladder/input.json)包含排针、三个电阻、一个电容和实际板框。

```json
{
  "electrical": {
    "input": "IN",
    "output": "OUT",
    "bias_v": 1.0,
    "source_ohm": 50,
    "load_ohm": 100000,
    "dc_v": [0.18, 0.30],
    "ac": [
      {"hz": 100, "gain_db": [-15, -10]},
      {"hz": 1000, "gain_db": [-16, -10]},
      {"hz": 10000, "gain_db": [-27, -18]}
    ]
  }
}
```

输入、输出和 GND 必须在连接器上。以带串联源阻抗的理想电压源驱动输入，输出负载接地。其余无驱动的外接端子悬空。电源由连接器角色给出。直流窗口必填，交流为可选的至多 16 个严格递增频点。小信号增益以串联电阻前的源电压为参考。限值均包含端点。频率之间没有建立连续保证。

程序从同一份展开网表和有摘要的器件模型构造支路，复用 Rust 电路求解器。修改预览和确认重验相同的依赖。不能从声明传入计算结果、仿真支路或器件额定替代值。缺模型、超出支持范围或端口错误返回 `E_MODULE_MODEL`，超出额定或声明窗口返回 `E_MODULE_LIMIT`。错误在写出工程前拦截。简报 `transfer` 提供直流、逐频点增益和相位以及额定冲突数，详细依据在 `design.json` 的 `source.transfer` 中。独立复核前状态为 UNKNOWN。

### 固定程序复验

[冻结记录](../output/composition-modules/transfer/freeze.json)中的 Windows 程序 SHA-256 为 `5badd5036a4d7eb3ffb5e0751aa5e20caefc49d9d2ff3cc3e140072c160e2824`。复用 347 文件库。七份设计均使用 1 V 偏置、50 Ω 信号源和 100 kΩ 负载。[独立复核器](../experiments/module_transfer.py)按经核对的实物料号、焊盘和网络重构模型摘要，使用诺顿等效和消元后的复数节点方程求解。直流、三个频点的增益及相位分别比对，七例的最大直流差小于 5×10⁻¹⁶ V，最大增益差小于 8×10⁻¹⁵ dB。这是同一模型下的数值一致性。

| 设计 | 器件 / 网 | 直流 V | 1 kHz dB | 10 kHz dB | 相对父工程的修改 |
| --- | ---: | ---: | ---: | ---: | --- |
| [分立 RC](../output/composition-modules/transfer/ladder/independent.json) | 5 / 4 | 0.288887 | −10.996 | −18.549 | 原始 |
| [换阻值](../output/composition-modules/transfer/value/edit/session.json) | 5 / 4 | 0.182934 | −15.319 | −26.486 | R2 从 1 kΩ 到 10 kΩ，走线相同 |
| [双运放级联](../output/composition-modules/transfer/cascade/independent.json) | 5 / 6 | 0.999980 | −0.363 | −9.877 | 原始 |
| [二级反馈](../output/composition-modules/transfer/gain/edit/session.json) | 7 / 7 | 1.999940 | 5.657 | −3.857 | 加两个反馈电阻并改接负输入，重新布线 |
| [两级 RC](../output/composition-modules/transfer/two/input.json) | 5 / 4 | 0.900495 | −2.383 | −18.326 | 只用排针和两个 RC 模块 |
| [三级 RC](../output/composition-modules/transfer/three/edit/session.json) | 7 / 5 | 0.826105 | −6.985 | −34.876 | 断开旧输出并加一级，重新布线 |
| [三级改参数](../output/composition-modules/transfer/tune/edit/session.json) | 7 / 5 | 0.892459 | −2.830 | −22.886 | 中间级改成 1 kΩ，走线相同 |

[七份工程与四次修改](../output/composition-modules/transfer/summary.json)都通过 M09、M10、M11、L2、几何和 CAM 六项独立复核。另一次冷算对齐七份包的 147 个文件。四个修改各自与直算的 20 个交付文件一致，撤销恢复原修订。保留[九个拒绝反例](../output/composition-modules/transfer/refusals.json)及[超限修改](../output/composition-modules/transfer/guard.json)。复核另在三个工程分别篡改负载、模型或电路摘要、直流、增益和相位，18 次均被检出。

仅覆盖 25 °C 标称线性 R、C 和现有静态运放等效支路。TLV9002IDR 在此限定 3.3 V，模型没有带宽、噪声、压摆率或输出电流到供电的传递。4.7 kΩ 的 0.125 W 与 0.25 W 冲突仍保留，限值取较小值。未验证容差、寄生、热角点、实物或认证。外部额定、应用和供电风险仍须单独复核。

### 调用与重放

- 旧程序对同一组声明[七次均拒绝](../output/composition-modules/transfer/before.json)，合计 0.103 秒，返回 1,176 字节、259 Token。新程序七次输入合计 9,129 字节、3,362 Token，返回 9,636 字节、3,301 Token，用时 0.770 秒。独立复核 0.832 秒。
- [关闭电气约束的同程序对照](../output/composition-modules/transfer/without.json)七次输入 7,646 字节、2,711 Token，返回 7,210 字节、2,406 Token，用时 0.645 秒。独立复核 0.778 秒。收据内仅请求、设计和源文件的摘要变化。
- 四次编辑共 24 次 MCP 请求，输入 11,745 字节、4,392 Token，输出 45,332 字节、16,140 Token，用时 1.030 秒。四次独立 CLI 冷算另用 0.846 秒。Token 使用 `o200k_base`。单次时差仅反映本机运行。
- 相对 `5af42e59`，通用 Rust 含测试 +422/−20 行，板型专用分支新增 0 行。复用模块试验编排与独立引脚回读，Python +491/−8 行。全量回归 800 项通过，保留原忽略 1 项。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/transfer
python -B -c "from pathlib import Path as P; import composition as a, module_catalog as c; print(c.study(P('build/transfer/repeat'),a,P('build/transfer/bias.exe').resolve(),transfer=True))"
```

后续[初始容差、反例与约束修改](initial-tolerance.md)在同一入口扩展 R/C 端点和连续区间复核，保留本节标称归档。

## 用引脚名或引脚号改接实际器件

在已有项目的 `changes` 中将引脚接到另一网络，程序先解析器件库，再按物理焊盘找到原来的键。例如 C1 以 `"1":"MID"` 建图时，下面的第一步也能用 `A` 指向 1 号脚。原声明仍保留键 `1`，冷算和撤销都能直接对照。多脚可在同一个 `bind` 中提交，每个键独立占用 16 步预算。模块端口仍按模块定义绑定。

```json
[
  {"op":"bind","id":"C1","port":"A","net":"OUT"},
  {"op":"set","id":"R2","param":"mpn","value":"ERA6AEB472V"}
]
```

[双缓冲级互换](../output/composition-modules/terminals/cascade_ba/edit/session.json)用一条修改重新指派六个物理引脚。

```json
{"op":"bind","id":"U1","ports":{"1":"OUT","2":"OUT","3":"FILTERED","5":"VIN","6":"BUFFER","7":"BUFFER"}}
```

[冻结记录](../output/composition-modules/terminals/freeze.json)中的 Windows 开发程序 SHA-256 为 `229f6d800ddfa08f9ca5547a773e4964f7279d66d165fd707e34cb768ec7b121`，本地库 353 份 JSON。复用已有端口、器件、布局、分支、制造和独立回读。未给定坐标或走线。[六份声明与三次修改](../output/composition-modules/terminals/summary.json)均通过连通与几何、CAM、L2、M09、M10、M11 六类检查。直接冷算逐字节复核 126 份文件，每种编辑写法另比对 63 份冷算文件，回滚恢复父修订。两种写法保留各自修订，物理修订、执行输入和文件清单相同。改接仍会重编译，局部命令不保证布线局部不变。

|设计修改|实际变化|电气复核|
|---|---|---|
|RC 梯形网络|C1 从 MID 改接 OUT，R2 从 1 kΩ 换为 4.7 kΩ|10 kHz 从 −18.549 到 −20.181 dB|
|双缓冲级换接|BUFFER、FILTERED、OUT、VIN 的物理引脚变化|BOM 不变，标称直流和各频点增益保持|
|带反馈的放大级换接|除上述四个网络还改变 FB|BOM 不变，标称直流和各频点增益保持|

* [旧程序](../output/composition-modules/terminals/refused/prior.json)把 C1.A 当作新增的重复绑定。直接设计若同时声明两个键仍拒绝。同次编辑混用两种别名、混用两种命令格式、未知脚位、超出预算及输出接到输入激励也有[拒绝回放](../output/composition-modules/terminals/refused)。[只改 C1 的反例](../output/composition-modules/terminals/refused/response-direct.json)在 10 kHz 为 −17.795 dB，超出 −18 dB 上限，独立重建网络再求解。
* 同一 RC 修改在[补铜前](../output/composition-modules/terminals/unfilled/audit.json)有 15、60 µm 两条同网窄缝，M09 为 UNKNOWN。对于普通同网、同层且彼此相对的窄缝，可在现有试探上限内合并检查。只接受两处都消失、其余缺口没有新增且几何通过的候选。[本次修复](../output/composition-modules/terminals/output/package/source.json)在 OUT 增加两段铜，核对原几何和其余源数据不变，M09 独立复核为 PASS。仍需工厂工艺确认。
* 标称模型、器件额定冲突及应用验证范围沿用前文。无实物、认证或公开题增分。

[按相同会话计费](../output/composition-modules/terminals/daily.json)，字节和 `o200k_base` Token 均为收发合计。默认会话各含打开、预览、确认、回滚和关闭。只看两次六脚换接，默认调用同为 10 次，输入从 5,626 降至 5,206 字节，从 2,117 降至 1,973 Token。计时为本机单次观察。

|场景|调用|字节|Token|秒|
|---|---:|---:|---:|---:|
|直接简报|6|17,135|6,232|1.051|
|详细冷算|6|146,137|55,809|0.931|
|默认逐脚编辑|15|23,694|8,351|1.208|
|默认别名及成组编辑|15|23,276|8,194|1.017|
|详细逐脚编辑|18|47,755|17,243|1.081|
|详细别名及成组编辑|18|46,367|16,769|0.984|
|逐脚编辑冷算|3|9,433|3,691|0.998|
|别名及成组编辑冷算|3|9,013|3,540|0.877|
|直接拒绝|4|6,022|2,147|0.074|
|拒绝及父修订复核，含旧程序对照|32|57,871|21,386|0.687|

独立复核另计直接 1.051 秒、成组修改 0.473 秒、逐脚对照 0.496 秒。补铜前对照 1 次，2,696 字节、953 Token、0.167 秒，独立复核 0.253 秒。相对 `6ecde6d5` 通用 Rust +154/−30，测试 +74/−1，板型专用新增 0。Python +327/−6。Debug 回归 878 项通过，1 项按原设置忽略。可用以下命令核查已保存的全部对照，第二条在新目录只复跑现行程序。若保留两个历史程序，可向 `pad_study` 另传 `before` 和 `unfilled` 路径。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/terminals
python -B -c "from pathlib import Path; import composition as api, module_catalog as c; print(c.pad_study(Path('build/test-terminal-edits'),api,Path('target/release/aieda.exe')))"
```

## 跨电源的无源器件要进入每个工况

下面这个实例可以附加在双路采集工程的 `brief.instances` 末尾。两端可用脚号或器件符号名。供电端取实际焊盘，反接会交换热源与支路的端子次序。相同声明也用于 MCP 的 `add` 修改。

```json
{"id":"sense","mpn":"CRCW08051K00FKEA","bind":{"A":"VCC","B":"GND"}}
```

[旧程序反例](../output/composition-modules/rail-shunts/before/missing)把收发器和无关电阻声明在同一层。原先按层级归属处理附件，VCC 到 GND 的电阻已出现在原理图、BOM 和 PCB，电源工况却漏了它。120 Ω 一例的六项几何和制造检查全部通过。[换成有模型的 1 kΩ](../output/composition-modules/rail-shunts/before/loaded)仍漏算。[中间试验](../output/composition-modules/rail-shunts/before/alias)已加入电流，装配检查仍因 R0805 与 0805 来源不一致而失败，M11 为 UNKNOWN。

现在按展开后的物理端子区分已锚定的旁路、方向偏置、总线终端、连接器和电源电阻。共享封装记录从既有装配库导入，器件资料仍须匹配外形、铜面、脚序和功能，独立回读保留冲突检查。偏置和终端各自限用一份，收发器负载仍为条件值。只有两端直接接 VCC 与 GND 的已建模电阻可走本节的直流筛查。任意信号支路、VIN 负载及未锚定旁路没有因此获得通用支持。

[冻结程序](../output/composition-modules/rail-shunts/freeze.json)为 `186deee55807696b1303953af6196f8c0a31784496657e693d2be43d840fad97`，基础库 353 份 JSON。电源电压上界为 3.399 V，用初始公差下的最小电阻求电流及发热，将发热等分给两端，重算稳压器输入电流、损耗以及全部供电角点与采样通道。低压压降和高压发热分别取包络。简报和修改影响保留支路数、电流、功耗与膜温未知状态。

|声明|器件 / 网络|新增支路合计 mA|新增发热 mW|
|---|---:|---:|---:|
|[MCU 与双路 ADC](../output/composition-modules/rail-shunts/host/input.json)|46 / 29|0|0|
|[反向 4.7 kΩ](../output/composition-modules/rail-shunts/flip/input.json)|47 / 29|0.7305|2.4830|
|[直接声明 RS-485 器件](../output/composition-modules/rail-shunts/flat/input.json)|50 / 32|0|0|
|[再加 1 kΩ](../output/composition-modules/rail-shunts/loaded/input.json)|51 / 32|3.4333|11.6699|
|[再并联 4.7 kΩ](../output/composition-modules/rail-shunts/parallel/input.json)|52 / 32|4.1638|14.1529|
|[模块化 CAN 和 RS-485](../output/composition-modules/rail-shunts/module/input.json)|54 / 36|0|0|
|[同板加 1.8 kΩ](../output/composition-modules/rail-shunts/plus/input.json)|55 / 36|1.9074|6.4833|

[七个直接工程和四次编辑](../output/composition-modules/rail-shunts/summary.json)均通过连通、几何、CAM、M09、M10 和 M11。每次编辑只加一个器件，VCC 和 GND 的端子集合改变，需重布线。确认复用预览，重放与直接交付一致，撤销恢复父修订。[七次冷算](../output/composition-modules/rail-shunts/cold.json)含收据共 179 个文件逐字节相同。另有 14 个篡改反例。[六项拒绝](../output/composition-modules/rail-shunts/refused)覆盖缺少模型、33 Ω 的 353.63 mW 超过标准 125 mW、未声明旁路、重复偏置、重复终端和错接。CLI 与 MCP 返回相同位置和诊断，父修订不变。

### 只补数据的原输入复测

[新库试验](../output/composition-modules/rail-shunts/data-test/overlay.json)使用隔离副本，复用 [Vishay 20035 的 D12 资料](https://www.vishay.com/docs/20035/dcrcwe3.pdf#page=2)和[具体订货号](https://www.newark.com/vishay/crcw0805120rfkea/res-120r-1-0-125w-0805-thick-film/dp/24W3326)，增加 120 Ω、1% 的直流模型及原有标准 P70 关联。基础库和拒绝记录不改。程序与[原输入](../output/composition-modules/rail-shunts/data-test/input.json)相同，库增至 354 份 JSON。新增支路 28.611 mA、97.249 mW，原父板收据未变，修改、确认、撤销和独立回读通过。新建目录再跑数据试验，交付、详细冷算与修改重放各 26 个文件分别与前次相同。未证明膜温、高温降额、漂移、脉冲或终端动态发热，独立核对电流和分摊热源不构成独立热场解。所有结果均为开发实验。

|用途|调用|收发字节|o200k_base Token|耗时 s|
|---|---:|---:|---:|---:|
|同库原程序，120 Ω 与 1 kΩ|2|6,094|2,134|71.980|
|同输入新程序，拒绝前者|2|5,255|1,833|20.980|
|七份交付简报|7|20,837|7,140|172.791|
|详细冷算|7|188,774|72,002|171.917|
|详细 MCP 修改|24|51,196|18,085|169.879|
|修改重放|4|11,441|4,334|182.704|
|拒绝 CLI / MCP|6 / 24|11,089 / 37,043|3,785 / 13,416|0.488 / 124.989|
|数据复测父板 / 加载后|1 / 1|2,945 / 3,213|1,023 / 1,124|25.998 / 25.348|
|数据复测详细冷算|1|27,536|10,640|26.298|
|数据复测 MCP / 重放|6 / 1|12,768 / 2,978|4,474 / 1,127|34.741 / 32.977|

成本集合重叠，且拒绝和交付耗时不同，不能按总时差推算加速。七份交付采样 CPU 466.20 秒、最高 RSS 230,313,984 字节，独立复核另用 19.506 秒，四次编辑复核 9.687 秒。数据复测第一次 MCP 缺 Token，按相同操作重测，身份、影响及复核结果相同。相对 `7ef525ac` 通用 Rust +269/−32，测试 +98，按题名分支增量 0，Python 验证 +596/−11。调试回归 880 项通过，历史消融按原设置单列。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/rail-shunts
python -B -c "from pathlib import Path; import composition as api, module_catalog as c; print(c.rail_study(Path('build/test-rail-shunts'), api, Path('target/release/aieda.exe'), Path('build/prior/aieda.exe')))"
```

首条命令复用模块实验的归档入口，本组是四层板。第二条在当前库运行，需要 `7ef525ac` 的前版程序对照，并自动准备数据副本。保留的中间失败仅作历史复核。

[多段电阻支路](series-networks.md)给出双路采集、CAN 与 RS-485 接口板上的声明、局部换值、回滚、工艺修复和拒绝记录。
