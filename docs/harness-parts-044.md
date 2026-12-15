# 线束器件证据与独立核验

`library/harness/parts.json` 使用 `HarnessParts/1`。三方外部线材和端接组件仅作为电气、尺寸候选。板端封装复用 analog、can485 与 bga 的六个 TSM 档案。没有新开板端 BOM，也无装配、载流或实测结论。

## 厂商资料和配对边界

- [Samtec TSM 系列目录](https://suddendocs.samtec.com/catalog_english/tsm.pdf) 及卡片中逐件产品页给出 TSM-10x-01-L-SV。单排 2、3、4、5、6、9 位，节距 2.54 mm，柱长 5.84 mm。卡片的每个焊盘与相应原库按针号逐一对照。局部针柱中心坐标为 `[(n+1-2*i)×1270,0]` µm，错排焊脚的 y 坐标为 ±1460 µm。核验器给出变换到板坐标后的两者，朝底面时先反射再旋转。
- [Harwin M20-106 系列壳体图](https://content.harwin.com/asset/b9496f9a-d89f-420f-aea9-abb4534be02f/DRG-00376-Technical-Drawing-Datasheet-M20-106-pdf.pdf) 和 [M20-118 端子图](https://content.harwin.com/asset/d742d022-1905-41c8-b996-8feb2ed262c8/DRG-00379-Technical-Drawing-Datasheet-M20-118-pdf.pdf) 覆盖位数、配套端子、针长、线规和绝缘外径。壳体三角标识按板端 1 脚约定，空腔也需逐位列出。壳体不防反插。针长对 5.5–6.3 mm 窗口标称余量为 0.34 / 0.46 mm。0.025 英寸方柱换算 635 µm，相对 640 µm 标称配合端差 −5 µm。跨厂插合公差、压接、空间和邻接净空待确认。Harwin 3 A、初始 20 mΩ 和 Samtec 与 SSW 配合的 4.7 A 均不能外推到该候选。
- [Alpha Wire 3050](https://www.alphawire.com/products/wire/hook-up-wire/premium/3050?popup=pdf) 是 24 AWG、镀锡铜绞线 7/32、PVC 外径 0.056±0.002 英寸，折算 1371.6–1473.2 µm，位于 M20-1180042 允许的 900–1600 µm 内。20 °C 标称直流电阻 25 Ω/1000 ft，单根 100 mm 标称 8.2021 mΩ。未给出线色、采购包装、裁切余量、接点最大电阻和整束允许电流。

## 独立复算

脚本只读本地 JSON，通过器件库摘要、原始证据索引和独立常量交叉检查。输入与输出需为 `detail=true` 的展开对象。嵌套板请求另附同条件下逐板生成的实体解输入。脚本校验排序紧凑 JSON 的请求和走线 SHA-256、原理与板端逐针绑定、NC、针号几何、接触方向、每根导线的驱动和负载、固定端子、壳体独占及空腔。它不会重做路由或遍历所有候选，铜网络实体与制造读回由各单板独立核验。请求和走线摘要提供关联检查，不能证明输出由某个特定二进制生成。

```powershell
python experiments/harness_parts_044.py --faults
python experiments/harness_parts_044.py --input run/nested.source.json --materialized run/active.source.json --response run/nested.json --faults --out run/audit.json
python experiments/harness_parts_044.py --input run/switched.source.json --response run/switched.json --faults
```

`--book` 可指定配有同名 .sha256 的候选档案。`--vendor` 可指定已按卡片下载的三份 PDF 本地目录。默认不联网，也不分发 PDF。缺少原件时报告 `source_files=UNKNOWN`。输出文件以新建方式写入。`review=MATCH` 表示证据一致，`system_status` 单独保留电气阻断。任何物料、导线或数字不一致使进程返回非零。旧板外部输入保留 `upstream_unreplayed`。仅在生成记录、实体解与原请求匹配时附记重新执行的板级状态。

- MCU [DS11581 表 45、59、60](https://www.st.com/resource/en/datasheet/stm32f413mh.pdf) 与 [RM0430 SPI_CR1](https://www.st.com/content/ccc/resource/technical/document/reference_manual/group0/81/ea/88/1f/97/9e/4a/d0/DM00305666/files/DM00305666.pdf/jcr%3Acontent/translations/en.DM00305666.pdf#page=968) 支持普通 GPIO 行和 SPI 分频。逐个焊球核对 AF 与组，禁止特殊低驱动脚参与。HSI ±4% 是 3.3 V、−10–85 °C、PLL 关闭时表征，传到派生时钟仅作灵敏度分析。
- [SN65HVD75](https://www.ti.com/lit/ds/symlink/sn65hvd72.pdf) 的 DIR 同时驱动 RE_N 与 DE，计两路输入。UART 的 TX 定义为控制核到收发器 D，RX 从 R 返回控制核。接收禁用、波特率误差、翻转及起电未获证实。[ADS124S08](https://www.ti.com/lit/ds/symlink/ads124s08.pdf) 模式 1，核对 5 个串联 47 Ω 电阻、DIN/SCLK 下拉、CS 双侧上拉与 DRDY。外设电源上限屏障独立于 VIH/VIL，不能将超出适用范围的行当作受保证条件。
- 最坏端子电流取两侧显式偏置的上界和输入漏电之和，串阻取 +1%，偏置取 −1%，两侧压降均扣除全部信号电流返回同一根地线的标称压降。单独提供电阻温差 100 K、100 ppm/K 灵敏度。线材保持 20 °C 标称 DCR，接点压降、地环流、瞬态、有效线容、供电先后和内部偏置未知。各板单独供电，线束只承载逻辑与回流。
- UART、SPI 本轮有板端资料。I²C 仅提供单域开漏解析对照，依据 [SLVA689A 表 1](https://www.ti.com/lit/an/slva689a/slva689a.pdf) 和 UM10204 §7.1。按 `ln(7/3)×R×C` 核对上升沿，按 0.4 V、3 mA 核算灌电流。100 pF、4.7 kΩ 单拉在快速模式上升约 406.23 ns，两拉并联约 203.12 ns。六拉并联、450 pF 和漏上拉反例保留。未将这些解析条件计为实际 I²C 接口支持。

## 离线测得结果

| 入口 | 对照结果 | 保留项 |
| --- | --- | --- |
| nested 三板 | 10 线，20 端，6 壳，1000 mm 标称导体总长 | 8 路电压适用条件、双总线板原温升失败 |
| active、pinned | 同上。固定线对使 SPI 改走第二组 | 另有三份外部板未重放 |
| switched | 降压器与电感节点按真实针号检查 | 转换器条件待复核，UART 最差输入裕量 −264 mV |
| two-0、reversed-0 | UART 4 线，交换请求两端后驱动方向相同 | 3 路电压条件保留 |
| two-1、reversed-1 | SPI 6 线，交换请求两端后驱动方向相同 | 5 路电压条件保留 |

三板原案 UART 与 SPI 的逻辑回流包络各为 1.446716 与 2.884433 mA。最小逻辑高裕量位于 RX，为 55.338 mV，最低逻辑低裕量位于 MISO 与 DRDY，为 285.379 mV。供电独立取极值时，输入适用边界裕量为 −165 或 −198 mV，保留 `electrical_hold`。20 MHz 原时钟不适合该 ADC。允许重新选分频后 SPI1 的 80 MHz / 64 或 SPI2 的 40 MHz / 32 得到 1.25 MHz。±4% 变化对应 1.20–1.30 MHz，理想 50% 占空比的最短半周期相对 40 ns 余 344.615 ns，最慢 64 个时钟扣除后时隙余 3141.981 µs。尚未核定实际建立保持时间。

嵌套样本可重放 59 个器件异常和 55 个系统异常，涵盖接触件变更、伪造电流额定、漏地、反接、错序、错误 AF、缺失偏置或串阻记录、篡改用电边界、错误分频与删除原失败。全为软件结果。
