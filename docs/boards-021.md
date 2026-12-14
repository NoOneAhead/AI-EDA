# v0.21 · 工程 A 至 E

本页数字来自 [离线工程审查](../output/v0.21.0/index.html)、[验证总表](../output/v0.21.0/verification.json) 和 [额外目标复核](../output/v0.21.0/criteria.json)。7 份独立板源均通过 ERC、几何硬约束、电热迭代与 CAM 回读。每份制造检查仍要求工艺审查。软件可复算、满足单个目标、器件资格、工程放行和实物验证分别统计。没有采购、打样、接入仪器或提交板厂。

## A · 24 V 至 5 V p06

[原板重建](../output/v0.21.0/A/p06/report.json) 与 v0.20 板源逐字节相同。12 个实例、6 个网络、13 个过孔、62 mm 走线。9 个不同型号均已进入统一索引。三维检查使用明确声明的平面 100 µm 落座情景与最大本体尺寸，12 个资料未知项剩 J1、J2 两个。该高度假设需要装配工艺确认。

| 器件 | 本次依据与仍需确认项 |
|---|---|
| LMR51420XDDCR | [原厂资料](https://www.ti.com/lit/ds/symlink/lmr51420.pdf) 中的 DDC 引脚、反馈与工作频率。典型导通电阻用于筛查，开关动态和闭环稳定性仍未知 |
| 74437349100 | [原厂资料](https://www.we-online.com/components/products/datasheet/74437349100.pdf) 支持 10 µH、DCR 65/69 mΩ、40 K 温升条件 4.05 A、典型降感 10% 时 5.6 A。无完整偏置、热曲线和磁芯损耗数据 |
| GRM188R71H104KA93D、GRM188R71E104KA01D | [50 V](https://www.mouser.com/datasheet/2/281/1/GRM188R71H104KA93_01-3155748.pdf) 和 [25 V](https://www.mouser.com/catalog/specsheets/grm188r71e104ka01.pdf) 的 100 nF X7R 分开建模 |
| GRM32ER71H475KA88L、GRM31CR71A226KE15L | [输入](https://www.murata.com/en-eu/api/pdfdownloadapi?cate=luCeramicCapacitorsSMD&partno=GRM32ER71H475KA88%23) 与 [输出](https://www.murata.com/en-global/api/pdfdownloadapi?cate=luCeramicCapacitorsSMD&partno=GRM31CR71A226KE15%23) 各存标称值、额定、温度与尺寸。四款 MLCC 的有效容量、ESR 和阻抗曲线均未确认 |
| CRCW0603100KFKEA、CRCW060313K7FKEA | [电阻表](https://www.vishay.com/docs/20035/dcrcwe3.pdf) 和 [评估板 BOM](https://www.ti.com/lit/ug/sluucg9/sluucg9.pdf) 对照，保留历史项目焊盘 |
| TSW-102-07-G-D | [厂商图](https://suddendocs.samtec.com/prints/tsw-xxx-xx-xxx-x-xx-xxx-mkt.pdf) 与工程投影。孔位和针距可用，绝缘体尺寸上界、实际插合和额定工况证据不完整 |

[稳态预算](../output/v0.21.0/A/p06/synthesis.json) 在 24 V、1 A 下得到反馈标称 4.97956 V、范围 4.81945 至 5.14406 V、纹波估算 10.52 mVpp、器件损耗 0.25249 W、外部负载效率 95.17%。[工况](../output/v0.21.0/A/p06/intent.json) 采用 55% 容量情景、输入 5 mΩ 和输出 3 mΩ ESR、16 ns 开关边沿假设。热反馈和铜损耗另算。缺失磁芯损耗、启动、动态损耗和环路响应，不能将预算当作保证值。

| 分支 | 几何可达 | DFM 未知 | DFA 未知 / 警告 | 适用范围 |
|---|---:|---:|---:|---|
| 原板 | 0/6 | 3 | 4 / 1 | 原工艺信息保留 |
| [rails](../output/v0.21.0/A/rails/report.json) | 3/6 | 2 | 4 / 1 | 只给 GND、VIN、VOUT 增加接触点 |
| [sensitive](../output/v0.21.0/A/sensitive/report.json) | 6/6 | 2 | 4 / 1 | 增加 SW、FB、BOOT，功能测试阻断 |

新增分支使用 ENIG 情景，消除表面处理未指定一项。剩余问题包括对位、工艺拓扑、插装、基准点、高度与设备。DFT 只验证探针几何。参见 [敏感节点](../output/v0.21.0/A/probes.json)，用真实端口路径的延迟除以阻抗，再加 1.2 mm 方形接触面平行板近似，整段含共享铜，结果不代表精确增量寄生。额外分析采用 8 ns 的 SW 边沿，与稳态预算分开。无探头时 SW 的情景负载约 1.31 pF，加入 10 pF 探头后约 11.31 pF。FB 在 10 MΩ、10 pF 情景下极点约 1.19 MHz，500 kHz 对应幅值比约 0.9225。BOOT 应以 SW 为差分参考。默认只审查断电通断，缺真实探头与开关环路模型，不能批准带电探测。

## B · 冻结核心后的 9 个新型号

[冻结前](../output/v0.21.0/freeze/before.json)、[生成前](../output/v0.21.0/freeze/pre_board.json) 和 [生成后](../output/v0.21.0/freeze/after.json) 159 个文件的聚合 SHA-256 均为 `53b07f349ca22dd4d1a6fd100efae55c1a00345ae96f5a3aba07d45ab674abad`。冻结包括 src、tests 下的 Rust 源码及 Cargo.toml、Cargo.lock。导入配方、库和外部验证脚本独立迭代。原始留出组由两块自动综合供电板与一块声明式测试板组成。

| 工程 | 电路和复核 | 结论 |
|---|---|---|
| [B/buck](../output/v0.21.0/B/buck/report.json) | [LMR54410DBVR](https://www.ti.com/lit/ds/symlink/lmr54410.pdf)、[IHLP2525CZER100M01](https://www.vishay.com/docs/34104/ihlp-2525cz-01.pdf) 和三款 [Samsung MLCC](https://product.samsungsem.com/resources/file/support/software_library/Samsung_LTSPICE_Static_list_V1.pdf) | 12 V、0.6 A，4.98848 V 标称，预算效率 93.09%，2.04 mVpp 纹波。8 个装配未知项，含缺少 XY 最大尺寸的电容 |
| [B/ldo](../output/v0.21.0/B/ldo/report.json) | [TPS7A2033PDBVR](https://www.ti.com/lit/ds/symlink/tps7a20.pdf)，5 V 至 3.3 V、120 mA，IQ 假设 10 µA | **效率目标失败**。损耗 0.20405 W，效率 65.99%，低于 80%。4.5、5、5.5 V 与 20、120、180 mA 的 9 个组合均失败。2 个装配未知项 |
| [B/fixture](../output/v0.21.0/B/fixture/report.json) | [OPA2376AIDR](https://www.ti.com/lit/ds/symlink/opa2376.pdf) 双跟随器、[SN65HVD72DR](https://www.ti.com/lit/ds/symlink/sn65hvd72.pdf)、[IHLP2525CZER100M11](https://www.vishay.com/docs/34190/ihlp-2525cz-11.pdf) | 按声明式连接自动布局布线。两 IC 的 20、30 mW 为注入情景，5 个装配未知项。低频电感未用于 1.1 MHz Buck。无总线波形或系统功能证明 |
| [B/ldo4](../output/v0.21.0/B/ldo4/report.json) | 单独假设上级提供 4.00 至 4.10 V。原板连接与几何不变，只改 J1.1 激励 | 新输入下 9 个效率点为 80.45% 至 82.50%。维持 80% 门槛。未计上游变换损耗，不能替代原 5 V 验收 |

三款 MLCC 为 CL10B104KB8NNNC、CL32B475KBJNNNE、CL31A226KAHNNNE。9/9 实际进入候选板，原组 3/3 完成板级软件流程，两块电源 2/2 成功生成，只有 1/2 的原工况达到标称效率目标。敏感工况、实际高度、有效容量及热验证仍有缺口。自动生成电源候选不能代替独立门限检查。

## C · C7 的 NRND 与批量 ECO

原 TDK C2012X5R1A106K085AB 与 [Samsung CL21A106KPFNNNE](https://product.samsungsem.com/resources/file/support/software_library/Samsung_LTSPICE_Static_list_V1.pdf)、[KEMET C0805C106K8PACTU](https://search.kemet.com/download/specsheet/C0805C106K8PACTU) 都是 0805、10 µF、±10%、10 V、X5R 情景，温度范围 −55 至 85 °C。两款最大高度分别为 1.35、1.40 mm，超出旧 1.00 mm 包络 350、400 µm。KEMET 的老化模型按 48 h 参考、每十倍时间损失 5% 记录，不能替代偏压与温度的联合下界。两者均需重新审查吸嘴、装配、寿命、库存、3.3 V 有效容量、ESR、启动与瞬态。

[决策记录](../output/v0.21.0/C/decisions.json) 保留原型号。16 个历史产品各生成 2 个可重建隔离变更，32/32 通过 ERC 和布线硬约束，32 个装配检查均有未知项，30 项制造待审。[原 cluster](../output/v0.21.0/controls/C/cluster.json) 与两个候选在 economy 工艺中均因 1570 µm 板厚被阻断。没有证据要求单因封装重新布线，也无直接替换批准。需机械审查 2 款、资料不足 2 款，分类有重叠，明确全面不兼容 0 款。可运行 `python experiments/eco_021.py output/v0.21.0/C/CL21A106KPFNNNE/1ch.json build/c7-review.board` 在新路径恢复一个候选，旧摘要不匹配或目标已存在会拒绝。

## D · 工业候选

[模块证据](../output/v0.21.0/D/modules.json) 保留所有阻断。下表为资料审查范围，未获板级或合规资格。

| 需求 | 已核对 | 阻断 |
|---|---|---|
| 24 V 输入 | [TPS26600PWPR](https://www.ti.com/lit/ds/symlink/tps2660.pdf) 正向 4.2 至 60 V、独立 RTN 与散热焊盘 | 极性、浪涌、保护配合和故障工况未定义 |
| 3.3 V 降压 | 两种 Buck 现有契约只核对 5 V 应用 | 3.3 V 外围、UVLO、动态及降额未核对 |
| 4 至 20 mA | [RCV420KP](https://www.ti.com/lit/ds/symlink/rcv420.pdf) 典型双电源工况、0 至 5 V 转换、ADC 候选 | 缺双电源、负担、保护及校准 |
| 0 至 10 V | [ADS8681IPWR](https://www.ti.com/lit/ds/symlink/ads8681.pdf) 有 0 至 10.24 V 档，另列 OPA2376 | 前端、5 V 模拟域、保护和建立时间未通过 |
| 端子 | [1715721](https://www.phoenixcontact.com/en-us/products/printed-circuit-board-terminal-mkds-15-2-508-1715721?type=pdf) 两位、5.08 mm | 线规、额定、固定和间距条件欠缺 |
| 隔离通信 | [ISO1410DWR](https://www.ti.com/lit/ds/symlink/iso1410.pdf) 两侧供电和双地端点，SN65HVD72 本身无隔离能力 | 工作电压、绝缘环境、隔离电源、CMTI 和合规欠缺 |

## E · 网格与热源

`spread=area` 让导体三角形按与热格交叠面积分配焦耳热，面积拆分需守恒，单元温度再按同一权重回写电阻。器件源按实际焊盘接触轮廓分配，扣除钻孔。`copper_faces=true` 按相邻铜像素共同跨越热格边界的比例计算面内传热，孔壁采用圆周离散接触。`fr4_cross_w_mk` 可显式给出层间等效导热率。细化区域通过 pin、radius_um、factor 确定非均匀网格带，不移动热源。局部热点与全板峰值可能位于不同对象。环境温度 30 °C，固定 2×2 mm 方区和焊盘均温位置始终为 p06 的 U1 与 A 的 N0_U2。预设门槛为三个温度由相邻网格得到的绝对差均不超过 0.5 K，连续两档后另加复核。

| 模型与网格 | 全板最高 °C | 方区均温 °C | 焊盘均温 °C |
|---|---:|---:|---:|
| p06 旧中心 1 / 0.2 mm | 143.598 / E_CONVERGE | — | — |
| p06 旧 pads 1 / 0.2 mm | 43.284 / 47.064 | — | — |
| p06 面积 350 µm ×8，铜 20 µm | 47.804 | 43.689 | 45.343 |
| p06 面积 320 µm ×8，铜 20 µm | 47.881 | 43.707 | 45.376 |
| p06 仅改铜至 16 µm | 48.041 | 43.661 | 45.399 |
| A 旧中心 3 / 1 mm | 52.066 / 149.030 | — | — |
| A 旧 pads 3 / 1 mm | 45.868 / 59.530 | — | — |
| A 面积 1100 µm ×8，铜 50 µm | 66.373 | 41.694 | 48.631 |
| A 面积 1075 µm ×8，铜 50 µm | 66.449 | 41.765 | 48.733 |
| A 面积 1050 µm ×8，铜 50 µm | 66.266 | 41.761 | 48.792 |
| A 仅改铜至 46 µm | 66.269 | 41.820 | 48.927 |

[p06](../output/v0.21.0/thermal/p06-sensitivity.json) 以 CB 附近 3.2 mm 范围覆盖全部引脚，最后 287,508 个单元，新增细化和改变铜栅格均在门槛内。仅围绕 VIN 的早期网格保留在[首轮记录](../output/v0.21.0/thermal/p06.json)。

[32 通道 A](../output/v0.21.0/thermal/A-sensitivity.json) 在 3.3 mm 范围、最后 290,880 个单元时，最后三档网格和铜分辨率变化均在门槛内，1100 µm ×6 到 ×7 曾超限。更窄的 [3.0 mm 范围](../output/v0.21.0/thermal/A-focus.json) 在 1000 µm ×8 达到 30 万单元预算上限，保留失败。与 ×7 对照的[独立复核](../output/v0.21.0/thermal/A-confirm.json) 焊盘温差 0.672、0.831 K，**跨网格尚未稳健收敛**。有限铜栅格、接触面积、各向异性等效参数、封装扩散与对流都是误差源。全部结果为稳态板温估算，器件本体温度和结温保留 null。
