# 器件证据审查与独立封装修订

## 审查边界

`qualify_parts` 按实际料号读取[独立复核库](../library/qualification/parts.json)。每个条目包含厂家、网址、资料定位和已有证据，归档 PDF 有原始字节摘要。库文件另有 SHA-256。加载时核对摘要和模式。程序仅读取本地资料，不查询库存，不回写 Component IR，不解除任何旧投影限制。

输出逐行区分五项。

| 维度 | 核对内容 | 不包含 |
| --- | --- | --- |
| identity | 精确订货编码或手册编码表的明确支持 | 在产、库存、采购合规 |
| parameters | 调用方要求的每一项标称参数与独立记录是否一致 | 未申报的精度和温漂 |
| ratings | 逐项工作应力与文件范围。电阻按容差下限额外核对 V²/R | 浪涌、SOA、降额曲线和连续工况推断 |
| mapping | 位号、针号、实际网络、指定的引脚功能、已录入的同电位组 | 单凭网络名猜脚义，芯片全部复用功能 |
| geometry | 焊盘数、安装方式、单列各相邻脚距，其他封装首对相邻脚距，或两端器件回流焊盘范围。FR 另查体积投影和标称线径 | 全部焊盘图形、装配公差、公母配合及板外空间 |

缺乏完整合同或资料时保留 UNKNOWN，未录入料号为 UNSUPPORTED，已证实矛盾为 FAIL。总状态取最差维度。`ok` 仅表示输入集合本轮适用检查全部 PASS，`qualified` 恒为 false。新分支的结果必须重查。回流焊盘偏差只说明与选定的参考工艺不符，不能由此断定不可制造。

## 输入和输出

```json
{
  "op":"qualify_parts",
  "detail":true,
  "items":[{
    "id":"C1","mpn":"EEUFR1E470",
    "geometry":"header(1,2,5mm,1.8mm,1mm)",
    "parameters":{"c_f":0.000047},
    "stress":{"voltage_v":10},
    "pin_functions":{"1":"+","2":"-"}
  }]
}
```

此例会指出原孔距与占位冲突。输入可只有 `id` 和 `mpn`。每项包含的 SI 参数、允许应力键与引脚标签可从 `evidence[mpn]` 按需读取。引脚 1 正、2 负是径向电容的设计约定，仍须核对装配标识。缺少极性合同不可判定方向。

板级模式将 `items` 替换为 `boards[{id,text,bom?,expected?,audit?}]`。可直接使用 `hardware_system` 数据，`audit` 按位号给出 `parameters`、`stress`、`pin_functions`，不接受未知位号。提供 `bom` 或 `expected` 时对全部位号和端点做一致性校验。默认只查看摘要，`detail=true` 可取得 `rows`、`legacy`、`evidence` 和 `branches`。

- `repair_pitch=true` 对具有直脚尺寸证据的两端径向器件提出新封装。保持钻孔和焊盘直径，仅调整标称脚距及含公差的本体占位。若原孔小于等于标称线径，拒绝代替设计者决定新孔径。
- `repair_lands=true` 对有厂家范围和最大本体尺寸的对称无极性矩形焊盘，将轴向长度、内隙、横向宽度约束在参考范围，优先保持焊盘中心距。尺寸随新图形复核。两种策略均不改变器件型号、旋转、布置约束或网络。
- 只有直接声明的 `part` 可自动改写，`device` 保留原模型。分支记录修订前后源文件摘要，重新解析并对照引脚及网络。控制板和功率板仍须重新求解，不沿用旧制造文件。

## 资料核查

[Panasonic EEUFR1E470](https://na.industrial.panasonic.com/products/capacitors/aluminum-electrolytic-capacitors/lineup/aluminum-electrolytic-capacitors-radial-lead-type/series/83367/model/83711) 标称 47 µF、25 V，直脚间距 2 mm，直径 5 mm。[EEUFR1H221](https://na.industrial.panasonic.com/products/capacitors/aluminum-electrolytic-capacitors/lineup/aluminum-electrolytic-capacitors-radial-lead-type/series/83367/model/83746) 标称 220 µF、50 V，直脚间距 5 mm，直径 10 mm。[FR 系列第 1 页尺寸图](https://industrial.panasonic.com/cdbs/www-data/pdf/RDF0000/ABA0000C1259.pdf) 给出直径与脚距公差。最大本体投影边长分别为 5.5 mm 与 10.5 mm。原有 AX 同时用于这两个型号。修订保留 1.8 mm 焊盘与 1 mm 钻孔，孔壁镀层、极限公差下插装和高度未完成验证。

[TDK C2012X7R2A104K125AA](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R2A104K125AA)、[C2012X7R1C225K085AB](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R1C225K085AB) 和 [C2012X5R1A106K085AB](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X5R1A106K085AB) 产品页给出回流焊盘尺寸。Vishay CRCW 系列使用 [20035 第 11 页](https://www.vishay.com/docs/20035/dcrcwe3.pdf#page=11) 的回流推荐。对 C2012X7R1C105K125AB，现有直接证据只确认[相近 AA 型号](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R1C105K125AA)。独立资料镜像存在 AB 历史编码，保守保留 CDRV、IREG、CAV、CJENC 四项 UNKNOWN，不自动替换。

## 复现与审查结果

```powershell
cargo test --locked --bin aieda pulse::qualify_parts::
$env:AIEDA_EXE = (Resolve-Path target/release/aieda.exe).Path
python experiments/device_030.py --pitch-only --system --out build/s30/pitch
python experiments/device_030.py --system --out build/s30/lands
```

脚本从 v0.28 F 修订板开始，重跑 v0.29 名义选型和换焊盘，再以单独证据库审查。测试使用既有 Python 依赖和 Shapely 2。负例覆盖过压、错误阻值、连续功耗超限、反极性、缺包络、脚距错误、重复位号和未知料号。加 `--system` 后重新运行系统、提取铜几何、独立回读 Gerber、Excellon、阻焊、钢网和贴装文件。临时 CAM 仅用于复核，保留审查、候选、重算与回读 JSON。

- 177 行中，173 行有对应身份依据。其余 4 行保留 UNKNOWN。94 行旧具名器件中 90 行身份、32 行映射及 52 行几何通过各自限定检查。未提供独立参数或工作应力的轴保留 UNKNOWN。
- 新选 83 行均通过标称参数比较。旧索引检索得到的 42 行电阻缺少已校验的针脚映射和有效的综合合同，独立检查只补足名义值、无极性端点、参考回流焊盘与料号依据。对补充库交叉检索，另发现旧投影阻塞的 KEMET 100 nF 三行与 1 nF 一行。全板共 73 行仍有旧投影阻塞，未擅自变更资格。
- 原始板有一处孔距冲突、两处本体占位不足和 25 处回流推荐偏差，涉及 27 行。仅修脚距和本体后，仍有 25 行回流建议偏差。这两板系统共 629 个必连端点、17 个 NC 和 20 对板间连接。钻孔回读分别测得 OREG 2 mm、CBUS 5 mm。
- 同时开启回流焊盘修订，功率板和控制板分别修改 16 与 11 个封装。几何审查由 125 项通过、27 项失败、25 项未知变为 152 项通过、0 项失败、25 项未知。两板重新布线及铜、钻孔、阻焊、钢网和贴装回读通过，必连端点、NC、板间连接数与仅修脚距分支相同。两板铜几何摘要分别以 `025fd99263`、`39cdde5cc9` 开头。没有工作应力证据的项目仍为 UNKNOWN。

未对本轮板级修订重新做动态、电热、实物或工业认证。未为 177 个元件逐一给定工作应力，仍不能作整板额定通过结论。
