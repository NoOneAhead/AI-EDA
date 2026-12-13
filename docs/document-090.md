# Document IR v3 与本地提取

## 使用方式

便携包可直接读取已编译的器件与证据。重新解析 PDF 才需要在本地另装 PyMuPDF，本次复验用 Python 3.13.3、PyMuPDF 1.28.0。所有命令在仓库或便携包根目录运行。示例中 `build/raw/TLV9002IDR` 指对应原始 PDF。导入本地其他文件直接换路径，解析出的草稿需要独立复核。

```powershell
python -X utf8 knowledge datasheet_import '{"file":"build/raw/TLV9002IDR"}'
python -X utf8 knowledge document_inspect '{"file":"build/raw/TLV9002IDR","pages":[17],"find":"VOS","limit":2}'
python -X utf8 knowledge extract_parameters '{"file":"build/raw/TLV9002IDR","pages":[17],"out_json":"build/table.json"}'
python -X utf8 knowledge parse_component '{"file":"build/raw/C0805C222J5GACTU","profile":"C0805C103F5GACTU","out_json":"build/new-draft.json"}'
python -X utf8 knowledge quantity '{"text":"10nF +5/-2%"}'
```

最后一个器件示例借用相同版式的 MLCC 规则，用文档中的完整料号生成草稿。`profile` 取 [sources.json](../knowledge/sources.json) 的键。单文档支持 mlcc、option、led、schottky 规则，跨资料的精密电阻在整库构建时处理。指定的 profile 还约束页号、族和已知列，不能将未经复核的猜测写回发布库。

## 内容与页索引

1. 读取本地 PDF、UTF-8 CSV 或静态 HTML。文件大小限制 64 MiB，拒绝加密、需修复或超过 5000 页的 PDF。默认缓存 `build/documents/<SHA-256>/`，可指定 cache。原件写入 original，meta-3.json 保存格式、长度、页数、摘要、版本、解析器和原始元数据。
2. `datasheet_import` 默认只建元数据。其余读取默认第 1 页，每次最多 300 个不同页。按页号、缓存版本、表格开关、裁剪框和记录的解析器版本分片，独立校验页摘要。热命中仍读取源文件确认内容摘要。更换本机解析器时使用新缓存目录。没有文本层的页面返回 unknown。
3. PDF 的 `page` 从 1 计，`size / bbox` 用点，左上原点。行保留原始字符串、归一化文本、块号、首段字号、行框和章节。识别绝对极限、推荐条件、电气、开关、热、机械、典型特性、应用、引脚与订货等标题。记录图表标题、脚注候选及文内引用，不自动传播脚注的全部语义。区域参数为 `region:[x0,y0,x1,y1]`。
4. `tables=true` 可提取单元格、框和合并或空白提示。`extract_parameters` 默认启用。通用表要求明确的参数名、单位和可识别值列，可带条件和料号。仅明确续表、相邻页及相同节才可继承表头。重复标题、缺列、单位、上下界或顺序异常进入 unresolved。复杂跨页、多行表头需族规则或人工复核。原始表视为 unreviewed。即使通用抽取成功也不赋予保证资格。
5. 族规则对特定章节、行列、料号和封装限制取值，要求唯一命中或显式迭代特定表列。原文中的负号、符号前缀、指数、典型和限值分别检查。保留原始证据与 SI 结果，遇到歧义停止对应绑定。

## 查看原始证据

从 `explain_parameter` 返回的 `observations[i].source` 取 doc、page 和 bbox。先按上述命令导入同一摘要的 PDF，输出须为新的 PNG 文件。

```powershell
python -X utf8 knowledge evidence_region '{"doc":"75802f2461994638da4f24ab654c40a3de8f1b3709a603bbc58115829f5ee8f9","page":17,"bbox":[58.87,147.53,541.53,162.75],"png":"build/vos.png"}'
```

重新核对原件摘要，处理旋转，裁剪后按 2 倍输出，并返回图片摘要与尺寸。只渲染选中部分。CSV 与页面事实快照以行号和源链接复查，不能还原网站的原始截图。

## 曲线

[标定文件](../knowledge/curves.json) 将图号或标签、图框、坐标域、单位、颜色、条件和页号分别存储。人工选择坐标与图例，程序按颜色和范围筛选唯一的连续矢量折线，反转 PDF 的 Y 轴，要求 X 严格递增。支持线性或正值对数轴，按原坐标空间分段插值，禁止外推。图框半个点折算的轴占比只描述定位敏感度，未包含描线和手册误差。位图、曲线路径重叠、无法区分的多线和非单值数据不自动采信。

```powershell
python -X utf8 knowledge extract_curves '{"id":"era","x":100}'
python -X utf8 knowledge extract_curves '{"id":"vdo33","x":150}'
python -X utf8 knowledge extract_curves '{"id":"vdo18"}'
```

ERA A 第 2 页为负载降额，TLV733P 第 1 页为 3.3 V 与 1.8 V 典型压差。对本地新文件传 `file`、`calibration` 对象和可选 `overlay` 的新 PNG 路径生成绿色叠图。位于 [curves](../library/knowledge/curves/) 的提取点均标示 guaranteed=false。

## 信任边界

导入工具不抓取 URL，不解释宏、附件、脚本和文档中的自然语言指令。HTML 不执行脚本且忽略活动内容。外部输入不能选择入库路径或执行程序，这些参数由调用方显式提供。文件大小和页数限制不能防御所有恶意压缩流。处理来源不明的 PDF 时应将可选解析程序放入受限进程并限制系统资源。导入原件和证据截图留在本机，仓库只保留清单、必要片段与衍生数据。
