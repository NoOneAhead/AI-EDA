# 可替换数据与双层采集板

## 从原始需求生成工程

解压 Windows 便携包后，在包根目录运行以下命令。输出目录必须是新目录。请求是从公开需求和通用工艺约束生成的，脚本会核对内容。没有指定料号、位置、布线路径或补救参数。

```powershell
dist/aieda.exe hdi examples/adc_data/request.json --out build/capture
```

读取 `receipt.json` 的 `entries` 可以核对每个文件的 SHA-256。检查同一份板时，至少对照回执摘要、物理修订号、板键和 CAM 清单。两个物料库可能选中相同方案，得到相同物理修订号。这时决策依据仍可能不同，回执摘要可以区分两次求解。

|文件|用途|
|---|---|
|`request.json`、`receipt.json`|原始文本，通用约束，编译后的设计，工艺，摘要和未决条件|
|`source.json`|自动选型、候选尝试、RC 角点、器件来源、条件电气模型和布线历史|
|`design.json`、`schematic.json`|可编辑板图、引脚、网络、数值、探点和工作条件|
|`review.json`|最终探点铜版的连通性、供电和误差筛查|
|`page-*.svg`、`assembly.svg`|原理图和装配方向复核|
|`cam/`|物料、坐标、制板图层、钻孔和逐文件校验码|

默认只返回状态、风险、板键、修订和证据入口。完整回执可通过请求的 `detail:true` 获取。MCP 使用已有会话发 `hardware_project`，将 `evidence.read` 原样发回即可读取回执。把其中的 `file` 换成 `cam/BOM.csv`、`source.json` 等成员名即可分块读取。默认每次 4096 字节，可设 `limit` 为 4 至 32768 字节。重复调用使用上次的 `next_offset`，直到返回 null。偏移按 UTF-8 字节计算，不能从字符中间读。只保留一份最多 512 个文件、合计不超过 4,000,000 字节的只读结果。修订和回执摘要必须同时匹配。不接受任意磁盘路径。超出容量会报告未存储和 CLI 导出方式。

`review_only` 表示工程已生成，仍有需要审查的应用条件。`structure_only` 和 `ok:false` 保留上游失败，几何可以复查，禁止当作已获批准的制造包。独立分级另从原始证据计算。生产、实物和认证状态分开记录。

## 用数据增加候选

运行时库根由 `AIEDA_LIBRARY` 或便携包自带的 `library` 提供。不要在已发布库上直接试验。复制一份库，加入 `examples/adc_data/adc_extended`，将登记行加入副本的 `analog/converters.json` 的 `alternatives`。每本库的 `parts.sha256`、登记表的 `converters.sha256` 都是对应 JSON 原始文件字节的 SHA-256。摘要能发现文件变化，不能证明器件资料正确。下面的登记行只说明字段含义。要复现完全相同的文件，请使用文末脚本和同一版本的 `library`、`examples`。键顺序、换行及空格都会改变摘要。精简试验归档未复制完整器件库。

```json
{"book":"adc_extended","schema":"AnalogParts/1","version":1,"mpn":"AD7476AYRMZ","package":"RM-8"}
```

- 主库沿用 `AnalogParts/1`。索引 `ConverterSources/1` 引用至多 16 个独立器件数据文件夹。每项只引入 `interfaces.adc` 和它指向的一个器件。每个候选从相同的主库生成，其余器件和拓扑没有被备选库替换。
- 当前适配两种 16 时钟、12 位、VDD 参考、三态共享输出的串行时序。校验物理脚号、功能、角色、必悬空端、封装名、旁路值、电压与温度范围、时序和试验条件。资料不足或不兼容时保留拒绝原因。明确指定器件时错误直接返回。旧的单器件请求继续使用原始主库。
- 自动模式先比较条件筛查、几何完整性，再比较四档最高温升和试验电流。相同结果保留登记顺序。试验电流无法证明实际工作电流上界。独立整板 ERC 目前只覆盖本轮有完整复核模型的获选转换器，其他引脚架构不能凭注册成功获分。
- `selection.knowledge` 保存主库格式与文件摘要、登记表版本与摘要、器件资料位置、各来源版本及摘要。原始资料没有提供文件码的地方保留 null。离线重放还需对应的数据文件，完整工程回执绑定 `source.json`，单独保存网表不够。换件复验根据项目库、登记表及增量卡重建三组数据，不从归档记录的路径读取本机资料。
- `examples/adc_data/filter.json` 只给出已有库内的 R 和 C 两条记录。复现脚本将它们加入模拟器件库的原有候选数组，重新搜索所有组合。滤波器沿用一阶 RC 和线性跟随器近似，通带引入增益带宽极点，阻带按无该极点的较小衰减筛查。独立程序检查组合次序、R/C 容差温漂、时间常数、最小裕量和交流模型。

## 几何和电气检查

两层工艺表见 [two_layer.json](../library/laminate/two_layer.json)，附有[层叠](https://community.aisler.net/t/2-layer-1-6mm-35-m/5571)与[设计规则](https://community.aisler.net/t/2-layer-1-6mm-35-m-enig-design-rules/3732)来源。工艺表区分供应方标称规则和工程敏感度假设。按声明板厚、成品孔、孔壁、环宽、钻偏与余留裕量枚举钻孔和焊盘。不放宽题面 150 µm 线宽线距及成品孔要求。

共用原理图、布局布线、探点、装配、CAM、分支与回滚路径。双层同网铜缝修补只在未锁定网络上增加连接到中心线的短线段。必须通过全板复核并减少局部风险点。局部搜索有预算且可能漏检，独立制造审查从最终 Gerber 和钻孔重建铜形。

电气模型按两个片选和两种热源分配组成四档。对每个供电端子取正线与回流压降绝对值之和，加到条件直流误差上，与输入跨度乘允许误差比较。修改后保留原工况和误差预算，重新求解。所有声明的热工况都须低于或等于温升上限。即使通过，仍缺外部主机、启动竞争、开关采样、缓冲器恢复、器件全温电流、封装热接触、边界条件及网格误差等证据。独立重解只检验给定离散方程及结果一致性。当前压力模型把整份输入功率分配给器件，再加入铜损，因而可能轻微高估热源。计算域内的热量平衡不证明整板输入与所有耗散严格相等。

## 旧工程和分支

`holds` 在早期格式中有两种用途。旧 FPGA 和混合采集模型将尚待证明的应用条件列在这里。完整保留这些条件且明确标为未实测、未认证的成功设计可以输出审查数据，图纸仍显示待审。附加的阻断项、上游失败、任一历史电源工况已明确失败或未知格式都不能借此放行。原始载板的推荐工况和编辑后重新计算的全工况包要分别解读。

分支编辑后按新板键和实际铜线重建配对数据，重新检查几何、探点和声明的工况。独立回读逐文件核对内容并重算物理修订和编辑修订。后者还绑定父修订、修改指令和封装库摘要。不同板型可以使用同一套修改、冷算和回滚复验。

新增的 [AD7476AYRMZ](https://www.analog.com/media/en/technical-documentation/data-sheets/AD7476A_7477A_7478A.pdf) 属同系列不同温度等级，最低串行时钟 20 kHz，上限工作温度 125 ℃。1.7 mA 对应数据手册试验条件。RM-8 焊盘尺寸沿用同厂[封装示例](https://www.analog.com/media/en/technical-documentation/data-sheets/ada4523-1.pdf#page=26)，尚无该料号专用装配批准。库存和采购未验证。

## 三次同程序试验的边界

在原题的默认配置中，主库和登记表合计提供两个 ADC 候选。加入一条 AD7476AYRMZ 后，三个候选都进入求解。新增器件原滤波设置下的单点热源结果为 58.43 K。再加入两条 RC 记录后，滤波器组合从 10 增至 22。两个 AD 型号此时也通过条件筛查，ADS7866IDBVR 仍以较低温升获选。获选者的 0.5 mA 试验条件为 3.6 V、200 kS/s、3.4 MHz，不能用作每通道 20 kS/s、2 MHz 时的耗流上界。三组均只对获选者留有全套四档独立矩阵。未获选器件有尝试与筛查记录，不能据此认定整板通过。

滤波变体改变 R1、R2、C1 和 C2 四项物料。新板条件最高温升由 13.403 降至 7.223 K，但 U1 的去耦回路从 4.170 增至 35.817 mm，压降与直流误差同时增加。同网空隙和封闭空腔使 M09 保持 UNKNOWN。19 个器件的应用额定各有缺项。以上试验与[正式分级](validation-061.md)分开记录。

双层材料和制造窗口取自构建时嵌入的工艺表。改这张表需要重新构建程序。当前验证的运行时数据替换范围是兼容的 ADC 和滤波元件。

## 复验

在源码根目录和项目验收环境中运行。换件试验使用单独目录，对原题计分没有影响。可选的厂商核对目录含对应版本的 `adc.pdf` 和 `rm.pdf`，不会随项目分发。

```powershell
$env:OPENBLAS_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
python -B experiments/adc_grade.py --out build/grade.json
python -B experiments/adc_data_trial.py --exe target/release/aieda.exe --out build/adc-trial
$report = Get-Content -Raw -Encoding utf8 output/v0.61.0/validation.json | ConvertFrom-Json -AsHashtable
python -B experiments/adc_data_trial.py --verify output/v0.61.0/independent/data --engine-sha256 $report.engine
python -B experiments/acceptance_stages.py output/v0.61.0/project61 --detail
```
