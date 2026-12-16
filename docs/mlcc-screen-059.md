# 十只直挂输出 MLCC 的高温绝缘证据

本次软件复核使用 0.58 公开题原包。实装型号保持不变。VCC 的 9 只和 VEXT 的 1 只电容仍缺运行漏电上限。MCU、SWD 参考端仍分别缺证，M03 继续有 12 个未知。下述候选只用于选型审查，未替换物料、未做实物测试，未据此认定稳压、热、装配或采购通过。

## 复核方法

程序复用 mcu_leakage_056 和 mcu_demand_054，按板上的器件、供电引脚、接地、正网、旁路表及分路账本逐一比对。从源确认位置，未固定电容编号。独立校验源摘要，正式使用时应从已审核的归档获取摘要。输入包改变需重新核实。

```powershell
$env:PYTHONPATH="experiments"
$env:MLCC_PACKAGE="output/v0.58.0/project58/cold/initial/package"
$env:MLCC_SOURCE="bc86dd5fe6f52e3e028499ebb99ab6ad6ec84e680dab6d36f95ddc9c5bc7d4d3"
python -B experiments/mlcc_screen_059.py $env:MLCC_PACKAGE --expect-source $env:MLCC_SOURCE --out comparison.json
python -B experiments/test_mlcc_screen_059.py -v
```

可选的原件复核使用 PyMuPDF。将 [Knowles MD 09/23 专册](https://info.knowlescapacitors.com/hubfs/KPD_Hi%20Rel%20Medical_09%2023.pdf) 和 [Knowles MLCC 1/24 R11 目录](https://www.knowlescapacitors.com/getmedia/092ca658-af19-46bf-82db-149c2edc538a/KNO_MLCC_Catalog_1-24_R11_sm.pdf) 分别保存在同一目录下，命名为 knowles-md.pdf 和 knowles-mlcc.pdf。原件不随程序分发。程序校验两个 PDF 的 SHA-256，校验器和 comparison.json 均有固定摘要。原厂更新后应重新审查。未传 --raw 时只使用已核对的选型条目。两种复核方式的归档字节完全相同，原件审核应另留命令和测试输出。

```powershell
$env:MLCC_RAW="本地原件目录"
python -B experiments/mlcc_screen_059.py $env:MLCC_PACKAGE --expect-source $env:MLCC_SOURCE --raw $env:MLCC_RAW --check comparison.json
python -B experiments/test_mlcc_screen_059.py -v
```

接口 `verify(pkg, expected_source_sha256, raw=None)` 接受包目录或 source.json。默认审查数据只含 4 个 X7R 规格组及目录列出的可选电压和筛选后缀。报告中的分数为精确有理数。用 `Fraction(text)` 读取，避免将比值字符串误当浮点数。

## 原板仍缺哪些保证

[TDK GC11010030 表 1 第 2 项](https://product.tdk.com/en/system/files/dam/doc/product/capacitor/ceramic/mlcc/specification/mlccspec_commercial_general_midvoltage_en.pdf#page=7) 将 IR 读数绑定于额定电压、60 秒。[第 12–13 页第 15、16 项](https://product.tdk.com/en/system/files/dam/doc/product/capacitor/ceramic/mlcc/specification/mlccspec_commercial_general_midvoltage_en.pdf#page=12) 规定 Class 2 经环境恢复 24±2 小时后测量，IR 判据须另取。第 13 页下方的去老化仅涉及另列的初测项目。[FAQ 0015](https://product.tdk.com/en/contact/faq/capacitors-0015.html) 与 [FAQ 0016](https://product.tdk.com/en/contact/faq/capacitors-0016.html) 解释测法和 CR 计算，未提供装板后的全温偏压联合最小值。原件逐只初测换算见已有 mcu-leakage-056 文档。VIN 上两只输入电容、NRST 上串限流元件的电容和振荡端电容均不混入这十个位置。

新查资料中，[NIC NMC X7R 第 1 页](https://www.niccomp.com/wp-content/uploads/catalog/nmc2.pdf#page=1) 的最小 IR 随温度曲线在典型特性区，规范表只列 25℃。[三星电机 MLCC FAQ](https://www.samsungsem.com/kr/support/contact-us/faq.do?category=PRODUCT&category2=Component&category3=MLCC) 以额定电压 60–120 秒为例。[Exxelia 211 高压部分第 47 页](https://exxelia.com/storage/exxelia-assets-prod/medias/Catalogs_-_Brochures_-_Docs/Catalog/Capacitors/CERAMIC_Catalog_211_SD_12-24.pdf#page=47) 为介质变化示意，无法据此得到本组选型的联合保证。

## 可逐只高温筛选的真实替代系列

原厂 [MD 专册第 1、3 页](https://info.knowlescapacitors.com/hubfs/KPD_Hi%20Rel%20Medical_09%2023.pdf#page=3) 与 [总目录第 78、80 页](https://www.knowlescapacitors.com/getmedia/092ca658-af19-46bf-82db-149c2edc538a/KNO_MLCC_Catalog_1-24_R11_sm.pdf#page=80) 共同列出这些电压、容量和 EIA 尺寸。程序分别提取两个文件的行列坐标，核对各尺寸下 6.3、10、16、25、50、100、200 V 的实际格值。抽稀表格不能从扁平文字推断空白位置。特别是 4.7 µF 0805 的 X7R 只到 10 V，16 V 格属于另页的 X5R，25 V 格不在所核对的 0805 X7R 选区。

下表取相同尺寸、同标称容量的已核对电压中最高一档，±10%、镍屏障镀锡、编带、-SA。列出的订货串由原厂规则推导，尚未确认在售或供货。125℃ 的列只作额定电压热筛的标称容量口径参照。

|已装料号|只数|候选订货串|容量|原额定 → 备选额定 V|125℃ IR 参照 MΩ|相应电流 µA|
|---|---:|---|---:|---:|---:|---:|
|C1005X7R1H103K050BB|1|MD0402B103K250NHT-SA|10 nF|50 → 25|10,000|0.0025|
|C2012X7R2A104K125AA|4|MD0805B104K250NHT-SA|100 nF|100 → 25|1,000|0.025|
|C2012X7R1E105K125AB|1|MD0805BB105K250NHT-SA|1 µF|25 → 25|10|2.5|
|C2012X7R1E475K125AB|4|MD0805BB475K100NHT-SA|4.7 µF|25 → 10|100/47|4.7|

[专册第 5 页](https://info.knowlescapacitors.com/hubfs/KPD_Hi%20Rel%20Medical_09%2023.pdf#page=5) 与 [总目录第 82 页](https://www.knowlescapacitors.com/getmedia/092ca658-af19-46bf-82db-149c2edc538a/KNO_MLCC_Catalog_1-24_R11_sm.pdf#page=82) 中 -SA 至 -SD 为逐只高温 IR 测试，-BA 至 -BC 为按批抽检，-EM 无此项。-SC 和 -SD 附带的寿命抽检不等于每颗服役过程均有连续保证。BB 出现在介质代码中是贱金属电极 X7R，出现在连字符后的 -BB 则是抽检档。

[专册第 6 页](https://info.knowlescapacitors.com/hubfs/KPD_Hi%20Rel%20Medical_09%2023.pdf#page=6) 的高温 IR 条件为额定电压下的 125℃。贵金属电极 B 取 min(10 GΩ, 100 Ω·F / C)，贱金属电极 BB 取 min(1 GΩ, 10 Ω·F / C)。25℃ 的两项均为相应热态值的 10 倍。计算使用标称 C 作为归一化参照，不推定在偏压、温度和老化下测得的 C 与标称相同。X7R 的 ±15% 温度特性只对应零偏压。另需逐一复算容差、本体、焊端、焊盘、镀层和回流条件、ESR、有效容量和 LDO 稳定性，保留原板验收。

## 剩余联合证据的可计算边界

假设实装电容在 0–75℃，这仍依赖原 0–45℃ 环境和不超过 30 K 的温升。用 3.201–3.399 V 复算原有负载账本，选型时外加 50 mV 地参考余量，即额定电压预筛至少 3.449 V。额外余量只用于电容初筛，不改变已核验电阻的工作范围。外供支路仍按 80 mA。已知分路各自向上整至整数 µA 后从 300 mA 减去。若改为候选系列，令 K 为连续装板漏电总量与表中热态电流之和的比值上界，并令 U 为其余未知电流之和。须另行证明

- VCC 上 16.7025 K + U ≤ 280597 µA，其中 U 包含 MCU 和 SWD 参考负载。
- VEXT 上 4.7 K ≤ 218430 µA。

两轨允许不同的 K。若有逐只联合保证，则可直接以各自保证的最大电流相加替换左侧的乘积，免除公共倍数假设。两个阈值只给出额定电流的保守充分条件。启动、温升、回流、压降、板外附加电流和掉电顺序均要另审。未将上限分配量当成实际取流。

[Novacap 技术资料第 13–16 页](https://www.knowlescapacitors.com/getmedia/341043ef-5f2f-4411-8fe1-dad1c4157fa8/tech_brochure.pdf#page=15) 和[第 31 页](https://www.knowlescapacitors.com/getmedia/341043ef-5f2f-4411-8fe1-dad1c4157fa8/tech_brochure.pdf#page=31) 给出体漏电对电压、温度的一般变化机理，另指出表面水分、杂质及缺陷等因素。这支持设计阶段考虑单调模型，未说明此系列所有成品实装后在持续偏压、湿度及服役范围内均由热筛单点支配。测试中构造了出厂与装板状态各自对电压及温度均单调、出厂两点合格而装板表面并联电导使工作电流越过参照的数学例子。该反例不代表元件实际漏电。当前报告不设 K=1，缺证继续输出 null。

## 结果

在本地审核过的两份原件与 0.58 公开原包上，15 项测试通过，其中 3 项依赖原厂原件，6 项依赖公开包。覆盖表格移列、错额定、抽检误升格、单点误升格、假封装、移除旁路、热条件漂移及摘要变更。未改变工程输入与任一既有通过项。
