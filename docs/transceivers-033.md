# CAN 与 RS-485 器件和独立电气复核

[公开工程 6](../examples/acceptance/public.json) 要求 66 × 40 mm 四层板、5 V ±5% 输入、两路独立 3.3 V 逻辑、经典 CAN 与半双工 RS-485 各 1 Mbit/s。两对总线各有一个可独立拆装的 120 Ω 端接。逻辑端、现场端及电源共地，未做隔离。**旧 SN65HVD72DR 最高 250 kbit/s，保留其速率失败。新选 SN65HVD75DR 的器件额定覆盖需求，板级时序仍待验证。**

[Can485Parts/1](../library/can485/parts.json) 含 10 个上板型号及 1 种独立跳帽附件。沿用 [USB 资料约定](usb-parts-032.md) 的顶视图坐标、单位、引脚与铜面字段。板端编号从 1 起。原厂额定、典型值、计算场景与未知值分开记录。`interfaces` 给出连接约定，`parts` 按料号索引，`accessories` 中的跳帽无 PCB 焊盘。运行时离线查表。

## 收发器与方向控制

| 料号及来源 | 逐脚功能 | 约束与适用范围 |
|---|---|---|
| [TCAN332DR，SLLSEQ7F](https://www.ti.com/lit/ds/symlink/tcan332.pdf) 第 1、4 至 8、29 至 30 页 | TXD、GND、VCC、RXD、NC、CANL、CANH、NC | 非 G 型，1 Mbit/s。TXD 拉高释放总线，接收器保持开启。正常显性、开路电容负载条件下 60 Ω 时电流最大 55 mA，50 Ω 时最大 60 mA，50 Ω 隐性最大 3.5 mA |
| [SN65HVD75DR，SLLSE11H](https://www.ti.com/lit/ds/symlink/sn65hvd72.pdf) 第 4 至 8、15 至 17、25 页 | R、低有效 RE、DE、D、GND、A、B、VCC | 同册 75 型最高 20 Mbit/s，A 同相、B 反相。无负载只收最大 0.8 mA、只发最大 0.5 mA。带线缆和端接时的动态电流上限未知 |

两款均要求 3.0 至 3.6 V。控制器输出应满足高电平至少 2.0 V、低电平至多 0.8 V，另核上限和过冲。CAN RXD 在 ±2 mA 下 VOH 至少为 0.8 × VCC，VOL 至多 0.4 V。RS-485 R 在 ±8 mA 下 VOH 至少 2.4 V，VOL 至多 0.4 V。对端输入阈值、驱动能力和外部泄漏未提供，仅凭标称 3.3 V 不能保证互通。

两 TX 各用 [Vishay CRCW08054K70FKEA](https://www.vishay.com/docs/20035/dcrcwe3.pdf) 4.7 kΩ 上拉，DIR 用同值下拉。阻值 ±1%，温漂 ±100 ppm/K，P70 为 0.125 W。RS-485 的 2、3 并接 DIR。低电平使接收开启、驱动关闭，高电平使驱动开启、接收关闭。单独浮置两个引脚会使两条路径均关闭。内部偏置阻值未知。

默认接收成立的条件是稳压已建立、控制器端高阻。两个使能输入各按最大 2 µA 同向注入计算，25 °C 初始容差下 `4 µA × 4747 Ω = 18.988 mV`。取 75 K 温差上界，DIR 约 19.13 mV，留给外部正向泄漏的预算小于 163.27 µA。外部再注入 200 µA 的反例会被拒绝。此处未覆盖上电斜坡、掉电反灌、控制器复位驱动及半双工换向时序。

## 电源与去耦

[TLV75533PDBVR，SBVS320D](https://www.ti.com/lit/ds/symlink/tlv755p.pdf) 第 3 至 6、15 页给出 DBV 脚位和稳压条件。1 IN、3 EN 同接输入，2 接地，4 悬空，5 输出 3.3 V。输入范围 1.45 至 5.5 V，标称输出电流上限 500 mA，满载全结温范围下该电压档最大压差 238 mV。±1.5% 精度使用手册规定测试点。线性调整与负载调整仅有典型值，不能把这项精度推广到所有工作条件。

- 5 V 和 3.3 V 各按标称值预留 3% 压降，5 V 最低到达输入脚约 4.60 V。相对 3.3495 V 输出及 0.238 V 压差的余量约 1.0125 V。下游供电筛查区间 3.1515 至 3.3495 V，落在两个收发器的建议范围。此处使用预算，实际走线压降需另算。
- LDO 输入及输出各放 [TDK C2012X7R1E475K125AB](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R1E475K125AB)，4.7 µF ±10%、25 V。若再按仅保留 50% 容值计算，仍有 2.115 µF。按推荐每侧 1 µF 筛查，输出稳定下限 0.47 µF，推荐输出上限 200 µF。实际直流偏压、频率、老化和温度下的容值未证实。
- 每个收发器配 [KEMET C0805C104K5RACTU](https://search.kemet.com/component-documentation/download/specsheet/C0805C104K5RACTU) 100 nF ±10%、50 V。两份 TI 布局建议均包括缩短旁路回路及多过孔连接。网表核对只证明器件和网络存在，未逐项证明这些布局建议。
- 500 mA 是器件额定，实际带载总电流、热降额、最大结温及输出稳定性仍待核实。无负载的地电流或收发器静态值不能直接当作动态负载上限。

## 端子与终端

采用 Samtec 2.54 mm 单排表贴 [TSM-102-01-L-SV](https://www.samtec.com/products/tsm-102-01-l-sv)、[TSM-103-01-L-SV](https://www.samtec.com/products/tsm-103-01-l-sv) 和 [TSM-104-01-L-SV](https://www.samtec.com/products/tsm-104-01-l-sv)。[焊盘图 D 图 1](https://suddendocs.samtec.com/prints/tsm-1xx-xx-xx-sv-xx-xxx-xx-footprint.pdf) 的 1 脚在右下，沿 −X 方向逐脚上下交替。未选定位柱。输入端的电源和地是唯一外部电源角色，测试口不向外供电。

| 接口 | 按 1 脚起的顺序 |
|---|---|
| 供电、测试 | 5 V / GND，3.3 V 测试 / GND |
| CAN 逻辑、现场 | GND / TXD / RXD，CANH / CANL / GND |
| RS-485 逻辑、现场 | GND / D / R / DIR，A / B / GND |
| 各路跳针 | 1 接电阻下端，2 接各自负线。电阻上端接该路正线 |

每路使用 [SNT-100-BK-G](https://www.samtec.com/products/snt-100-bk-g) 可拆跳帽。[原厂目录](https://suddendocs.samtec.com/catalog_english/snt.pdf) 将 TSM 列为兼容系列。0.64 mm 方柱、最小插入深度 4.32 mm 与 5.84 mm 标称针长相符。SNT 配 TSW 的额定电流未移用于本组合。开、开和单独接入任一路、两路同时接入共四种状态。每路独立，实际接入取决于电缆拓扑及外部终端。接触阻值、装配后高度、可操作空间、抗拔力未验证。

[原厂 28758](https://www.vishay.com/docs/28758/tnpw_e3.pdf) 2026-04-10 修订版第 1、3、4、15 页给出 TNPW1206 额定、E 系列、订货规则及外形。公开资料文件 SHA-256 为 `6f0508c568cb355aaf2accd33fe3a780d3ea5ef207c4c9a71839a8acadc33a5`。按 `120R / B / E / EA` 推导 `TNPW1206120RBEEA`，120 Ω ±0.1%、±25 ppm/K，P70 为 0.52 W。未核库存。按 [28950 第 1 页](https://www.vishay.com/docs/28950/recsoldpaddims-drabeyresfus.pdf) 选回流焊盘，间隙 1.75 mm，每盘 1.15 × 1.80 mm。

按 0 至 45 °C 环境、30 °C 允许温升，取区间内任意两温度差不超过 75 K。合并初差与温漂，阻值范围约 119.6552 至 120.3452 Ω。若支路两端差分电压不超过 3.6 V，功耗上界约 108.31 mW。外部过压、瞬态、寿命漂移及电阻膜温度未覆盖。相对 121.2 Ω 上限，留给铜面、焊点、排针和跳帽的总串联预算约 854.78 mΩ。

## 独立验证与复现

Python 3.10 以上，在仓库根运行。脚本调用本次构建的 `footprint`，可用 `AIEDA_EXE` 指定路径。输入须保存为 UTF-8，命令示例使用 PowerShell 7。

```powershell
python experiments/transceivers_033.py --out build/s33/catalog/parts.json
$req = '{"op":"can485_design","size_um":[66000,40000],"layers":4,"supply_v":5,"input_tolerance":0.05,"logic_v":3.3,"can_bps":1000000,"rs485_bps":1000000,"termination_ohm":120,"termination_tolerance":0.01,"detail":true}'
$req | & .\target\release\aieda.exe hdi - | Set-Content -Encoding utf8NoBOM build/s33/catalog/response.json
python experiments/transceivers_033.py --assembly build/s33/catalog/response.json --out build/s33/catalog/audit.json
```

[独立脚本](../experiments/transceivers_033.py) 读取原生响应的 `schematic` 与 `solution.board`，按料号和连接关系找端口。档案检查拦截 13 项反例，完整响应拦截 34 项，含低速型号误用、方向分离、断开使能、总线反相、误接电源、搭接终端、丢失状态、错误角色、异常阻焊和删除支路。开发复核为 20 件、60 端、14 网、3 未接，另列两只附件。

端接铜阻使用[材料库](../library/materials/standard.json)的铜电阻率与温度系数，假定铜温 75 °C。按各层标称线宽与铜厚计算 `ρL/(wt)`，通孔按 `ρL/[πt(d+t)]` 计算。仅支持本轮正交外层走线、全板通孔和焊盘中心线相连条件。脚本独立还原旋转后的端子，按交点和分支切分同层线段、合并重叠段，检查三条相关网络的中心线连通，逐路求接口到电阻、跳针再回接口的最小电阻路径。另记录未经去重的全网总和。两者均未计焊盘扩散、接触电阻和制造公差。

| 开发样本 | CAN 三网总长 / 重叠 | RS-485 三网总长 / 重叠 | RS-485 底层未接线过孔 |
|---|---|---|---|
| 初始布线 | 33.620 / 0.190 mm | 29.555 / 1.355 mm | 1 |
| 去重后 | 33.430 / 0 mm | 28.200 / 0 mm | 0 |

实际端接路径铜阻估值前后不变，CAN 约 80.71 mΩ，RS-485 约 79.67 mΩ，剩余串联预算约 774.06 和 775.10 mΩ。跳帽接触上限未知，不能判定装配后总阻值。样本未声明同步差分布线约束。上述结果不能推断电缆匹配、瞬态防护、EMC 或协议认证。

TCAN332DR 和 TLV75533PDBVR 复用 [HDI 历史档案](../library/hdi/parts23.json) 的引脚与铜面。TI D0008A 和 DBV0005A 推荐 NSMD 外扩上限 70 µm，历史值为 35 µm，新内联包选 50 µm。圆角仍用矩形包络。旧 CAN 包络为 6000 × 5000 × 1750 µm，按图纸英制尺寸向上取整后保守包络为 6200 × 5010 × 1760 µm。400 µm 占位边距覆盖平面增量，Z 向未闭合。审查器保留 `qualified=false`，退出码 0 仅表示限定项目检查完成。
