# 供应链覆盖与数据出处

记录日为 2026-12-13。[公开观测快照](../library/supply/market.json) 版本 2026-12-13.1，评价时间 1797168660，SHA-256 为 `cc9a207a22f25cfa8b588bef3a2deeac68281880f20a72b9e985ba8174529295`。有 44 个可匹配的工程目录项，其中 36 个有商品记录。两渠道合计 58 条，包含剪带、卷盘、散装、托盘及贴片物料。所有可参与本批计算的报价都是历史估价，正式有效报价数为零。

| 层次 | 本次计数 | 边界 |
| --- | ---: | --- |
| 商品索引 | 610,272 | 本地镜像行，610,270 条可读首档价 |
| 有制造商的目录行 | 409,182 | 制造商为空的行不计入下项 |
| 制造商品牌与完整料号组合 | 408,402 | 按非空原字段去重，未消除品牌别名，未逐条核原厂 |
| 知识系统记录 | 56 | v0.9 证据库，51 项具选择能力，另有独立 REF 原厂模型 |
| 可运行模型或限定夹具 | 63 | 基础 21、知识库 45 和基准源按型号取并集，各自能力不同 |
| 可绑定 PCB 目录 | 44 | 原有 30、已审新增阻容 13、可选基准 1。综合还受角色、连接、封装和工作条件限制 |

不把批量索引与报价快照重复相加。各层分母不同。没有把 408,402 个字符串组合当作等量工程模型。见[索引记录](../output/v0.10.0/catalog.json)和[器件资格口径](component-090.md)。

## 来源与假设

- 通过 [CDFER 项目](https://github.com/CDFER/jlcpcb-parts-database) 的[公开 SQLite 文件](https://cdfer.github.io/jlcpcb-parts-database/jlcpcb-components.sqlite3) 实读 513,626,112 字节，SHA-256 为 `e7d6d5496ffb42c61b842ebfd058d57ec3bd0bc6d4c7ff508420b96939e03370`。仅在本机建派生索引，耗时 17.45 s，大小 240,537,600 字节。[项目许可](../library/supply/LICENSE.txt) 随附。原始数据库和大索引不进入 Git 或便携包。链接会更新，摘要变化时应创建新版证据。
- 25 个经过型号和封装映射的 JLCPCB 商品，保留 C 编号、原始封装、采集时间、库存、阶梯及贴装损耗字段。可对照[嘉立创物料页](https://jlcpcb.com/partdetail/TexasInstruments-TLV75533PDBVR/C404027)。时间来自第三方镜像的 fetched_at，最早为 2026-09-17。起订量取已提供的最低数量字段最大值，未明确的倍数按 1 进行条件估算。装配渠道的损耗未自动叠加到通用策略，实际加工前须复核。
- 33 条 DigiKey 美国公开商品页观测，逐条附原 URL，例见 [TLV9002IDR](https://www.digikey.com/en/products/detail/texas-instruments/TLV9002IDR/8111069)、[TSW 接插件](https://www.digikey.com/en/products/detail/samtec-inc/TSW-102-07-G-D/1101275)、[精密电阻](https://www.digikey.com/en/products/detail/panasonic-industry/ERA-6AEB104V/1465797)。quoted 为观察缓存页面的时间，网页采集年龄见 crawl_age，无法确定正式报价时刻。剪切与卷盘共用页面库存池。raw_sha256 针对归一化摘录，未封存整个网页。TDK 三个型号的 NRND 来自分销页面，保留来源和更新时间，建议再向原厂核对。
- [立创开放平台](https://www.lcsc.com/docs/openapi/index.html)与[嘉立创接口说明](https://www.jlc.com/portal/q7i64392.html)作为接入调研。未使用账号、密钥、登录或自动下单。没有实时 LCSC、Mouser、Arrow、Farnell 或 ERP 连接。快照中无企业真实库存或历史成交记录。

美元按可见阶梯估算。跨日期、美国分销和中国贴片渠道合并计算是假定可代采或供料的比较场景。运费、税、进口、转运及贴装服务未计入公开物料金额，零输入表示该项未纳入。重新报价、确认库存、交期、包装、供料方式与生命周期后才可作采购决策。默认禁止把这些估算作为 confirmed 价格使用。
