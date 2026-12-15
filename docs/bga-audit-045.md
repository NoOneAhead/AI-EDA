# 八层 MCU 工程的封装修订与约束证据

本次重放使用公开第 9 类原输入。保留 [旧版逐件账本](../output/v0.42.0/delivery/ledger-003.json)，另建可选的 DBV0005A-01 修订。设计输入不带坐标和预制走线。38 件、11 种料号、38 网，原生求解另生成两个方案。两版 38/38 网和 162 孔、1294678 µm，逐段导体及孔等同，制造读回分别得到 17 个文件、1254 个铜岛和 251 个端子及探点。旧版全部文件摘要吻合历史。新板重新产生了 Mask1.gbr、Paste1.gbr 与 process.json，板键也随之变化。工程总判定保持 `UNKNOWN`。

## 选择机制

`bga_controller` 的可选输入为 `"package_revisions":{"TLV75533PDBVR":"DBV0005A-01"}`。默认读取原 HDI 库。修订只能选自 [独立登记表](../library/hdi/revisions.json)。内核先验证原卡与旧封装的端子和铜一致性，再校验旧库条目、证据摘要、生成后完整 Package 的 SHA-256，以及原库机械包络。完整 Package 的摘要使用按键排序、紧凑 UTF-8 JSON，含 `source.footprint_revision`、引脚功能及角色、钢网、阻焊、位置和机械参数。器件自身的 `source.revision` 仍用于数据手册版本。未选中、无登记、未匹配 BOM、旧库改动和匿名覆盖分别拒绝。登记库和摘要同属本地受控版本，摘要校验不认证第三方签名。

## UR 与装配边界

[TI TLV755P SBVS320D](https://www.ti.com/lit/ds/symlink/tlv755p.pdf#page=45) 第 3、44–46 页与两库引用的原厂文件摘要一致。DBV0005A 图号 4214839/K。焊盘均为 1100 × 600 µm，中心坐标和管脚不变。1 输入，2 地，3 使能上接输入，4 悬空，5 输出。旧版采用电源网别名 VIN、V33，EN 是 signal。修订版采用原厂名 IN、OUT，EN 明确为 input。下表尺寸均为 µm。

| 项目 | 历史 DBV5 | 登记 DBV0005A-01 |
| --- | --- | --- |
| 本体含引脚 | 3100 × 3100 | 3000 × 3050 |
| 庭院及位置偏差后的占用 | 3900 × 3900 | 3900 × 3950 |
| 阻焊开窗 | 1170 × 670 | 1200 × 700 |
| 同排最小阻焊桥 | 280 | 250 |
| 钢网矩形开孔 | 1080 × 580 | 1100 × 600 |
| 125 厚度的开孔面积比 | 1.509 | 1.553 |

TI 非阻焊定义图示为每边最大 70。ML 工艺声明最小阻焊桥 80，对位 20，蚀刻 1。修订版标称每边扩 50，阻焊桥余量 170，若将 20 的对位限值用于阻焊即达到厂图上限，余量为零。叠加独立单侧 1 的蚀刻偏差，范围变成 29–71，上限超 1，作为条件失败保留。不能把对位规格直接当作板厂承诺的阻焊偏移，实际工艺窗口未核准。

TI 第 46 页钢网为 125 厚示例，ST UFBGA144 推荐 100–125，候选共同厚度 125。圆形球盘孔径 400，按面积与侧壁面积之比计算为 0.80。TI R50 为典型圆角，当前 Gerber 铜和钢网均按矩形。修订版每个钢网开口面积比 R50 圆角大约 0.3262%，未模拟膏体转移、印刷偏移和回流。封装一致性与生产装配能力分列。

## 器件身份与适用条件

[独立证据表](../experiments/bga_evidence_045.json) 给出逐项原始出处和定位，原始 PDF 不并入发包内容。公开原厂文件在线核查与本地字节摘要分开报告。复核的六份本地原件来自 ST 两份 XML、TI 手册、Vishay 手册及 Samtec 两份图册。ST 新版手册、KEMET 规格、TDK 特性表和等效模型仅用公开原厂页交叉核对，没有本地 PDF 摘要。

| 物料 | 数量 | 已核与未闭合事项 |
| --- | --- | --- |
| STM32F413ZHJ6 | 1 | [ST DS11581 Rev 8](https://www.st.com/resource/en/datasheet/stm32f413mh.pdf) 表 111–112 与第 8 节对应 144 球、800 µm、1536 KiB Flash。旧卡保留 Rev 7 记录。独立坐标逐球对照 [ST XML](https://github.com/STMicroelectronics/STM32_open_pin_data/blob/45c04599e2e0a788c5ed9b6218dc5a28a36041f7/mcu/STM32F413Z%28G-H%29Jx.xml)。|
| TLV75533PDBVR | 1 | 原厂 DBV5，500 mA。额定电流不能替代热限校核。|
| C0805C104K5RACTU | 16 | [KEMET 精确规格](https://search.kemet.com/component-documentation/download/specsheet/C0805C104K5RACTU) 为 X7R、100 nF ±10%、50 V，1 kHz、1 Vrms。|
| C2012X7R1C225K125AB | 2 | [TDK 2.2 µF](https://product.tdk.com/system/files/dam/doc/product/capacitor/ceramic/mlcc/charasheet/c2012x7r1c225k125ab.pdf)，16 V，VCAP 专用。|
| C2012X7R1E105K125AB | 3 | [TDK 1 µF](https://product.tdk.com/system/files/dam/doc/product/capacitor/ceramic/mlcc/charasheet/c2012x7r1e105k125ab.pdf)，25 V。|
| C2012X7R1E475K125AB | 3 | [TDK 4.7 µF](https://product.tdk.com/system/files/dam/doc/product/capacitor/ceramic/mlcc/charasheet/c2012x7r1e475k125ab.pdf)，25 V。|
| CRCW08054K70FKEA | 4 | [Vishay 20035](https://www.vishay.com/docs/20035/dcrcwe3.pdf) 系列订货码的 4.7 kΩ、±1%、100 ppm/K，70 °C 为 125 mW。未据此推定实际库存。|
| TSM-10x-01-L-SV | 1、2、3、2 | 分别 2、3、5、9 位。[焊脚图](https://suddendocs.samtec.com/prints/tsm-1xx-xx-xx-sv-xx-xxx-xx-footprint.pdf) 与 [系列目录](https://suddendocs.samtec.com/catalog_english/tsm.pdf) 核对。额定仅限原配对条件，插接方向和实物配合待确认。|

V33 对地标称合计 13.9 µF，不含输入、复位与 VCAP。按 +10% 制造容差及 +15% 温变乘积的敏感值为 17.5835 µF。4.7 µF 按反向乘积为 3.5955 µF，叠加偏压、频率及老化后要保持 1 µF 还需至少约 27.81% 剩余比例，欠缺全条件保底数据。[TDK 简单模型](https://product.tdk.com/system/files/dam/technicalsupport/tvcl/pdf/capacitor_mlcc_com_general_c2012_ecm.pdf#page=8) 2026-02-27 第 8–9 页，2.2 µF 的 R1 为 4.9 mΩ，L1 为 0.480 nH，理论串联谐振约 4.898 MHz。该值不能保证 ST 表 19 的 ESR < 2 Ω。两条 VCAP 球至电容路径约 6.903、9.369 mm，各经两孔，测点附加开路支线 6.0、2.5 mm。无外部供电，未验证接触测量和动态稳定性。

## 约束核查

- 80 × 60 mm，八层、18 µm 铜，二层地、七层 3.3 V。线宽与间距各 120 µm，对 100 µm 下限余 20。成孔 200 µm 对最小值余零。五个电源与参考地测点按几何核对，未验证真实夹具、叠层、ENIG 或产线偏差。
- 原理图 246 个端子，84 个 NC。MCU 61 个球已接，83 个未用。双 SPI、双 UART、SWD 和 16 个 GPIO 复用互不占球。20 处去耦逐项核对。尚需确认启动外部负载、未用 GPIO 的运行状态和时序。
- 5 V ±5% 输入。按更严的 2% 压降，输入低端扣除 100 mV 后为 4.65 V。按输出上偏 1.5%、500 mA 时 238 mV 压差筛查，余 1.0625 V。3.3 V 端条件区间为 3.1845–3.3495 V。输出精度在标称输出加 0.5 V、1 mA 等条件规定。线性与负载调整率典型，带载地电流上界未知。不能由此证明所有工作状态。
- HSI 标称 16 MHz，PLL M10 N200 P4，APB2 80 MHz 四分频与 APB1 40 MHz 二分频均为 20 MHz。ST 表 45 的 ±4% 为特定条件表征，传播至 PLL 后仅作 19.2–20.8 MHz 敏感性。若 20 MHz 是硬下限，低侧欠 0.8 MHz。表 67 在 30 pF、相应供电与驱动设置下的主机上限为 50 和 25 MHz。最快半周期理想 24.038 ns，扣除 2.5 ns 建立后仅余 21.538 ns 往返预算。保持需 5 ns。负载与时钟占空比、UART 波特率、线缆及端接未知。SPI 原有 63 段投影中断和 14 处较远回流仍保留。

## VDDUSB 与电热复核

ST 表 17 注 5 的 PA11、PA12 由 VDDUSB 供电。本板 C12、B12 球分别为 GPIO15、GPIO16，经 JG2.7、JG2.8 引出。额外高侧源电流由 C11 球进入，板外负载回 JG2.9。按表 60 每脚 8 mA 的 VOH 试验条件，取每脚最多 0.4 V 驱动压降作热敏感性。4 mA 档也沿用 0.4 V 假设。板外负载热与板上驱动热分开，额外稳压热分配至四个实际连接的引脚，外接导线、GPIO 信号线压降和实际静态电流仍未知。本轮用既有引擎对历史铜重新求解，修订版冷启动后逐段铜完全相同。输出将记录真实求解的板键与可执行文件摘要。

| 工况 | 75 °C 静态 2% 最小裕量 mV | 45 °C 环境下的板温升 K | 30 K 裕量 K |
| --- | ---: | ---: | ---: |
| 旧版排除 VDDUSB 电流的基线 | 64.5774 | 22.502 | 7.498 |
| GPIO 每脚向板外供 4 mA | 64.4514 | 22.726 | 7.274 |
| GPIO 每脚向板外供 8 mA | 64.3253 | 22.950 | 7.050 |
| 旧版 25 mA 绝对极限集中热源 | 64.0090 | 54.151 | −24.151 |

500 µm 平面网格局部四倍细化，8 mA 档改为五倍的裕量为 64.3344 mV。额外电热反馈和固定铜温的端口分配包络是两项独立计算。TI 表中 DBV 热阻在特定 EVM、JEDEC 板分别为 100.8、231.1 K/W，8 mA 档的稳压功耗代入得到 12.87、29.52 K 两个参考值。两者均不能用作本板结温。未测量热边界、没有实物校准，热限与网格独立性仍待复核。25 mA 只作为压力失败记录，不能声明是可持续工作点。

## 重放

以 `examples/acceptance/bga.json` 为原输入，添加 `detail=true` 取得两份完整响应。第二份另按本文加入 package_revisions 选择。各自对其 solution.board 和 solution.routes 运行冷验证和 CAM 导出，目录分别记为 legacy、revised。Python 脚本复用现有离线脚本及独立 CAM 依赖，不在运行时下载资料。路径参数均指向本地文件或目录。

```powershell
python experiments/bga_loads_045.py --assembly revised.json --exe $env:AIEDA_EXE --out loads.json
python experiments/bga_audit_045.py --legacy legacy.json --legacy-cam legacy --revised revised.json --revised-cam revised --loads loads.json --faults --out audit.json
```

可用 `--vendor` 提供六份原件，文件名见证据表。未提供时仅核对归档索引。5 个 Rust BGA 定向测试通过，旧版和新版分别复用 21 个历史板级异常注入。另有 19 个独立反例覆盖错误版号、私自更改阻焊与钢网、供电极性与引脚映射、漏掉过温、漏算 GPIO、错误回流、伪造裕量、能量不守恒及未收敛。核验成功只表示证据一致。
