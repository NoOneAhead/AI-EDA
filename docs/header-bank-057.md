# 公开 MCU 板的 2.54 mm 排针替换筛查

本实验只对同一份 source.json 做离线比较。读取原排针、原理图网络、NC、板上焊盘、供电工况和既有放置约束。未改动现板，未在原评分中采用替代方案。

## 原厂证据与边界

现板 Harwin [M20-8760242](https://www.harwin.com/products/M20-8760242) 与 [M20-8760342](https://www.harwin.com/products/M20-8760342) 的 [C00120](https://content.harwin.com/asset/92486137-0a45-4017-9b78-1edaa8709008/C001-C001XX-Component-Specification-M20-Series-2-54mm-pitch-PCB-connectors.pdf) 系列资料和专用图见 docs/m20-interface-056.md。单触点 3 A、初始 20 mΩ 和调理后 30 mΩ 分列。未找到这组 M20-876 与 M20-787 在目标环境中整排同时工作的曲线。[C039](https://www.harwin.com/api/download?document=https%3A%2F%2Fcontent.harwin.com%2Fm%2F57a2663820a5748e%2Foriginal%2FC039-C039XX-Component-Specification-PC-104-and-PC-104-Plus-Connectors.pdf#page=3) 的整排记录适用 PC/104，不能移植到此对接组。

候选来自 HARTING [09241206922 公头](https://www.harting.com/en-SG/p/DIN-Signal-3B020MS-30C1-2-09241206922) 与 [09242206824 母座](https://www.harting.com/en-KR/p/DIN-Signal-3B020FS-29C1-2-09242206824)。两者为 2.54 mm 直立双排 DIN 41612 Type 3B，20 位，a、b 各十位，公母侧均列 ≤20 mΩ。两端均禁止热插拔。产品表将额定电流 2 A 标为 20℃ 取值。[原厂板距表第 15 页](https://b2b.harting.com/files/livebooks/en/PRD0200000100124/downloads/livebook.pdf#page=15) 同行列出这对料号，板距区间 18.3–20.0 mm，旧表写 THT。公头现产品页选用 THR，最高回流温度 240℃ 持续 15 s。母座为波峰焊。不能直接沿用现板贴片回流工艺。

[DIN Signal 第 2 页](https://b2b.harting.com/files/livebooks/en/PRD0200000100182/downloads/livebook.pdf#page=2) 明确包括 3B 型，曲线定义为所有触点同时、连续载流。图上环境温度从 20℃ 起，到 75℃ 仍高于 1 A。程序只取这一区间的 1 A 保守图读下界，未做曲线内插或用某个针数的试验代替另一针数。卡中保留两产品页同一组原始作图点，其横坐标随电流递增，不能直接作为环境温度。原厂公开的材料温区 −55 至 125℃ 允许做环境筛查，不能补出 0 至 20℃ 处的同时载流数据，也未给出 30 K 局部温升或接触电阻在全寿命全温内的保证。1 kV 试验耐压不得移作工作电压。

[公头图第 10 页](https://b2b.harting.com/files/livebooks/en/PRD0200000100182/downloads/livebook.pdf#page=10) 与[母座图第 11 页](https://b2b.harting.com/files/livebooks/en/PRD0200000100182/downloads/livebook.pdf#page=11) 核对排列、料号和公头包络，暂不生成工程封装。须再核查直立件的法兰、孔位基准、配合板镜像、共面容差及工艺。对板仅为建议的配对关系，未列入现板 BOM。

## 复算记录

公开 v0.56.0 的冷启动源 SHA256 为 bc86dd5fe6f52e3e028499ebb99ab6ad6ec84e680dab6d36f95ddc9c5bc7d4d3。源数据与本次原型使用的输入相同。

- 现有 5 座共 22 位，去除 4 个 NC 后保留 18 个有效端子，含 6 根地端。按原功能顺序重新分配到 20 位并留两位 NC。这是逻辑针序建议，最终装配图仍需核对极性、参考地和连接器正反面。
- 旧五个放置窗口的交集为空，不能把五座直接换成一座。额外仅查板框，通过 125 µm 网格、38.7×8.5 mm 公头投影、原板边距、间隙、其余器件及焊盘包络，横置有 2223 个中心，纵置 180 个。旧器件标称本体总面积 249.396 mm²，新筛查矩形 328.95 mm²。未通过原约束的点不计作可用布局。若作为全新连接器拓扑编译，须按功能重新生成放置约束，重映射外供端与稳压器的 16.5 mm 邻近约束，继续验证 20 个接触孔、两个固定孔、反焊盘、极性、阻焊、布线、探针、装配和供电。
- 只用原工况中输入支路之和 I = 0.216302 A、外供 O = 0.080 A。允许两个回流各自落在 R = I + O 的保守包络。此时单回流 0.296302 A，距图读 1 A 还有 0.703698 A。未加入信号驱动、接口倒灌或 SWD 参考负载。实际工作上界仍缺失。
- 单路径接触电阻取 r mΩ，附加输入和外供压降分别按 r(I+R)、r(O+R) mV，触点损耗按 r(I²+O²+2R²) mW。r 取 20 和 40 只作敏感度对照。两档分别为 10.252 / 7.526 mV、4.576 mW 和 20.504 / 15.052 mV、9.151 mW。若须保住输入焊盘 4.75 V，压力下上游相应需 4.76025 或 4.77050 V。这是附加连接器压降，不能自行提高题设电压或把原设计余量直接搬入候选。热阻预算是假设相邻温升为零的极限，未叠加或重复分配温升额度。

## 调用

复核文件为 header_bank_057.py、harting_3b_057.json、test_header_bank_057.py。默认 Python 标准库离线执行。示例从仓库根目录运行。

```powershell
$source = "output/v0.57.0/project57/cold/initial/package/source.json"
$public = "examples/acceptance/public.json"
python -B experiments/header_bank_057.py $source $public --out report.json
python -B experiments/header_bank_057.py $source $public --check report.json
python -B experiments/test_header_bank_057.py $source $public
```

本地还以 --raw raw 复读原厂网页和 PDF。该模式需 PyMuPDF 和同摘要的四个原始文件。它核对原件 SHA256、网页结构化料号与电气字段、作图点、目录及对接表文本。曲线保守值和尺寸来自人工读图，未声称程序独立识别图形。网页变化时拒绝旧摘要，须另行审查。原件不入便携包。--check 使用同一模式重建完整报告。9 组回归涵盖供电账本和分支不一致、把压力误当工作上限、错误配对、漏标 NC、伪造额定、删掉未知项、调整温区、篡改证据卡、丢失输入支路和板框不足。

## 其他淘汰路线

[3M 2500 TS-0770](https://multimedia.3m.com/mws/media/330367O/3m-four-wall-header-2500-series-ts-0770.pdf) 给出全触点载流和温升取值，但 [3000 系列试验](https://multimedia.3m.com/mws/media/661018O/3m-tm-three-wall-and-four-wall-headers-series-3xxx.pdf) 中变化量不能代作目标料号绝对接触电阻。[Samtec TSW/SSW](https://suddendocs.samtec.com/productspecs/tsw-ssw.pdf#page=2) 仅一针每排额定，LLCR 也是变化量。Phoenix Contact [1821575](https://www.phoenixcontact.com/en-us/products/pcb-header-mcv-05-5-g-254-smd-r44-1821575)、[1821122](https://www.phoenixcontact.com/en-us/products/pcb-plug-fmc-05-5-st-254-1821122) 需区分试验测值和全工况保证上限。[HARTING SEK-19 六针](https://www.harting.com/en-UY/p/SEK-19-SV-HT-MA-LP-STR29-06P-PL2-09195066324) 的[系列样例曲线](https://b2b.harting.com/files/livebooks/en/PRD0200000100166/downloads/livebook.pdf#page=4) 标注 50 针，不能据此确定六针的额定。以上均未提升现板 M02 结论。

[Molex KK 2.54 PS-47053-001 第 2–3 页](https://www.molex.com/content/dam/molex/molex-dot-com/products/automated/en-us/productspecificationpdf/470/47053/PS-47053-001-001.pdf#page=2) 给出 10 mΩ 初始接触上界与 30 K 温升条件，但明确限定单通道。[3M 891 第 4 页](https://multimedia.3m.com/mws/media/787866O/3m-tm-idc-ribbon-cable-socket-891-series.pdf?fn=78-5102-0022-0_R2.pdf#page=4) 整排取值随线径而变，10 mΩ 项限定接触电阻变化量，均不足以替代现板证据。
