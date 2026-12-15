# 封装依据补审与独立替代试验

### 便携版入口

在 `qualify_parts` 请求中加入 `"coverage":true`。Rust 在内存中加载经摘要绑定的增补文件，支持仅提供上界或下界的尺寸条件。单边范围不自动生成修订。四端 Kelvin 的局部尺寸没有完整位移与引脚依据，仍归入未知。默认不开启以便回放早期记录。仅核对焊盘、安装类别、已声明的参数等单项，不据几何结果放行器件额定、可采购性或过程能力。

`integrate_031.py` 将原件与独立替代的最终候选再次送入此入口。与下方开发用兼容投影相比，各补充核对了 1 个 SMBJ 单侧限制，最终分别为 170/177 与 174/177 项几何符合。

### 开发用双边投影和独立尺寸复算

从 [v0.30 的双板焊盘修订](device-030.md) 重新生成基准，177 行中 25 行尚无几何判定。保留全部原件时，原生几何筛查从 152 行通过提升到 169 行。独立审查另确认 1 行符合单边限制。3 行四端器件只有部分尺寸得到确认，4 行仍缺原厂精确料号依据。两条分支均无整板额定放行。

## 证据和边界

[补充档案](../library/coverage/lands.json) 以 SHA-256 绑定 [原审查书](../library/qualification/parts.json)。读入前同时校验两个文件各自的摘要。档案中的 `manufacturer_family` 是原厂系列图纸对已核对料号的尺寸依据，`manufacturer_mpn` 是替代件的原厂具体型号页，`secondary` 仅为追查线索。尺寸单位为 µm，双端依次审核内间隙、单焊盘轴向长度、横向宽度，并另查本体平面包络。

|原件或系列|行数|原始结果与本轮依据|
|---|---:|---|
|KEMET 商业级 [C0G](https://content.kemet.com/datasheets/kem_c1003_c0g_smd.pdf#page=12) 和 [X7R](https://content.kemet.com/datasheets/KEM_C1002_X7R_SMD.pdf#page=12)|12|表 3 的 0805 密度 B 标称值为 900、1150、1450。10 行一致。CX0、CX1 为 800、1200、1400，改为 B。保留其他密度选项，不将选定的 B 当作唯一可制造条件。|
|Murata [GRM32](https://www.murata.com/-/media/webrenewal/support/faqs/products/capacitor/ceramiccapacitor/cncap.ashx?la=en-us#page=21)|3|回流表 2，CIN0 至 CIN2 从 1800、1300、2800 改到 2000、1200、2300。本体尺寸另用 [GRM32ER71H475KA88L](https://www.murata.com/en-eu/api/pdfdownloadapi?cate=luCeramicCapacitorsSMD&partno=GRM32ER71H475KA88L) 核对。|
|Murata [NCP18](https://www.murata.com/-/media/webrenewal/products/thermistor/ntc/ncp/ncp18.ashx?cvid=20231225010000000000&la=en#page=20)|1|RD61 由 800、800、900 改到 900、700、800。按第 7 页公差把本体包络增到 1750 × 950。未采用波峰焊条件。|
|Abracon [ABM7](https://abracon.com/Resonators/ABM7.pdf#page=3)|1|核对 X1 的 2400、1900、2600 和本体包络。起振和负载尚待电气验证。|
|Littelfuse [SMBJ26A](https://www.littelfuse.com/assetdocs/tvs-diodes-smbj-series-datasheet?assetguid=ba555e99-a12d-4f72-a0b6-86b06c67171e#page=5)|1|DTV 的 2100、2300、2400 满足 K ≤ 2740、J/L ≥ 2160、I ≥ 2260。单边未定义的一侧为 null，无法写入 v0.30 双边范围，仅在独立检查通过。极性和钳位未验证。|
|Vishay [WSK2512](https://www.vishay.com/docs/30108/wsk2512.pdf#page=2)|3|RS0 至 RS2 的 10 mΩ 落入 0.005 至 0.2 Ω 档。四焊盘分别计算 a、b、c、d、e、l 得 2290、3300、760、510、1700、3680，且左右镜向与图示一致。感测焊盘的精确纵向偏移和物理针号绑定没有独立证明，均保留 PARTIAL。|
|TDK C2012X7R1C105K125AB|4|CDRV、IREG、CAV、CJENC 保留 UNKNOWN。|

[2023-03-02 目录镜像第 53 页](https://datasheet.lcsc.com/datasheet/pdf/7afe59ef512a15e6ed2849227536902e.pdf?productCode=C2182695#page=53) 的 16 V 列确实出现 1C105K125AB。尚未获得原厂站点同尾码记录。[原厂 AA 页](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R1C105K125AA) 仅证明 AA，且其替代建议明确没有互换保证。独立试验选用原书已收录的 [1E105K125AB](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R1E105K125AB)，原厂标称 1 µF、±10%、25 VDC、X7R。四行换料后原焊盘均不符，按其 PA、PB、PC 回流范围改为 1100、900、1200。直流偏置、容值随温度变化、稳压器适配、瞬态及寿命仍须另审。候选身份通过仅属于新料号。

## 可重复检查

在仓库根目录使用现有 v0.30 或兼容 PE、Python 及 v0.30 CAM 依赖运行，运行时不访问网络。

```powershell
$env:AIEDA_EXE = (Resolve-Path target/release/aieda.exe).Path
$env:AIEDA_LIBRARY = (Resolve-Path library).Path
python experiments/evidence_031.py --system --out build/s31/catalog/cam
```

[脚本](../experiments/evidence_031.py) 在输出目录创建 `overlay/qualification`，仅投影能无损表达的双端范围。通过子进程环境指向独立书和原索引，原书、原选型、旧索引均不改写。保留全板 83 个标称参数合同。脚本独立解析双端及四端 DSL，内建 C0805 使用冻结的 [几何定义](../src/footprint.rs)。注入 16 种四端单坐标或单尺寸偏差、镜像、单边界内外值。核对分支前后源摘要、未受影响器件及二次运行无新增修订。省略 `--system` 只做资料、几何及合同复核。

|范围|原生几何通过 / 失败 / 未知|25 行独立通过 / 失败 / 部分 / 未知|
|---|---|---|
|保留原件，补审前的焊盘|163 / 6 / 8|12 / 6 / 3 / 4|
|保留原件，改 6 行焊盘|169 / 0 / 8|18 / 0 / 3 / 4|
|独立替代，改焊盘前|163 / 10 / 4|12 / 10 / 3 / 0|
|独立替代，改 10 行焊盘|173 / 0 / 4|22 / 0 / 3 / 0|

`summary.json` 分列两分支。各自目录保存 `before.json`、`after.json`、`*-independent.json`、`candidate.json` 和启用系统复核时的 `hardware.json`、`readback.json`。两分支各重算 629 个必连端子、17 个 NC、20 对板间连接，独立回读铜、钻孔、阻焊、钢网与贴装。开发 PE 实测保留原件的功率板和控制板钻孔分别为 287、189，独立替代分支为 287、187。布线版本变化时应以对应回读结果为准。

原件身份 173 行有依据，替代试验 177 行有依据。两分支均有 94 行未给独立参数合同、177 行无完整应力合同、73 行旧索引投影受阻。未重做动态、电热、制造资格、采购核验或实物试验。
