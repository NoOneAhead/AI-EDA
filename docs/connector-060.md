# 双排 M20 压接线束候选

本轮检查同一铜板的第二种配合方式。保留 876 排针，候选仅在外部线束侧变化。原有 787 刚性板间插座档和应用证据保持原样。新候选没有写入 PCB BOM，没有给 M02 增加通过项。实际配套线束、联合工作额定、交付和实物验证均为 UNKNOWN。

## 可直接复核的新增证据

| 板端 | 双排压接壳体 | 本板位置 | 壳体最大外廓 |
|---|---|---|---|
| [M20-8760242](https://www.harwin.com/products/M20-8760242) | [M20-1070200](https://www.harwin.com/products/M20-1070200) | J1、J3、J4、J5 | 5.38 × 5.30 × 14.20 mm |
| [M20-8760342](https://www.harwin.com/products/M20-8760342) | [M20-1070300](https://www.harwin.com/products/M20-1070300) | J2 | 7.92 × 5.30 × 14.20 mm |

厂商四份页面快照中均存在对方为 `matings` 的结构化记录。两种壳体均明确引用 [镀金卷装 M20-1160042](https://www.harwin.com/products/M20-1160042)。已锁定互引页摘要。按 [107 图 issue 8](https://content.harwin.com/asset/b4f1d83e-6b34-4617-ba41-3cc2c2450892/DRG-00377-Technical-Drawing-Datasheet-M20-107-pdf.pdf) 注 1 至 5，壳体有 1 脚三角记号，配 116 或 118 系列，允许插针长度为 5.50–6.30 mm。[876 图 issue 22](https://content.harwin.com/asset/58514218-c0a5-4d91-b39d-5a41b3e99943/DRG-00406-Technical-Drawing-Datasheet-M20-876-pdf.pdf) 对应外露针长 5.80±0.20 mm。按独立公差取最坏值，短端余量 100 µm，长端余量 300 µm。若额外轴向分离一比一减少有效插入长度，最短针仅允许额外 100 µm 分离。该值不证明擦程或接触可靠性。

[107 图](https://content.harwin.com/asset/b4f1d83e-6b34-4617-ba41-3cc2c2450892/DRG-00377-Technical-Drawing-Datasheet-M20-107-pdf.pdf) 的行向长度为列数乘以 2.54 mm、另加减 0.30 mm。跨行为 5.10 mm，高度 14.00 mm，均按图框 X.XX 加减 0.20 mm。原板五只壳体同时理想居中，无需假设线束板间距。相对已有板端占用体，沿行和跨行两个方向单侧余量仅 25 / 1550 µm。对每只连接器取板端占用体与候选壳体包络的逐轴较大值，加上现有封装公差，按实际旋转投影，对全部顶面邻件同时检查。五只最小板边 750 µm，最近 J2 和 R3 距离 475 µm。25 µm 仅表示仍完全包含在原占用体内的轴向平移余量。未获得壳体入口、侧偏、角偏、对中、焊层或线缆应力约束。条件高度以板端标称 9.93 mm 减外露针长 5.80 mm 再加壳体 14.00 mm，得到 18.13 mm。以库卡占用高度、最短插针和最长壳体合算 19.156 mm，不含出线及弯曲半径。

[116 图 issue 13](https://content.harwin.com/asset/c59b673f-5a4c-4b37-a69f-92a18780211f/DRG-00378-Technical-Drawing-Datasheet-M20-116-pdf.pdf) 注 2、4–6、9 支持采用现有库内 [Alpha Wire 3050](https://www.alphawire.com/products/wire/hook-up-wire/premium/3050?popup=pdf) 的 24 AWG、7/32 镀锡绞线做尺寸筛选。线皮外径 1.3716–1.4732 mm，距 0.90–1.60 mm 下上界 471.6 / 126.8 µm。116 图给出剥线 3–4 mm、24 AWG 导体压接高度 0.83–0.89 mm。未以可接受线径代替实际压接质量。

[C00120 第 3 页 §2.4](https://content.harwin.com/asset/92486137-0a45-4017-9b78-1edaa8709008/C001-C001XX-Component-Specification-M20-Series-2-54mm-pitch-PCB-connectors.pdf) 给出 116/8 插入力上限 1.2 N/触点、拔出力下限 0.8 N/触点、接触件保持力至少 7.84 N、24 AWG 压接拉脱力至少 29 N。按占用触点数汇总规格值，原板 J1 为 4.8/3.2 N，J2 为 6.0/4.0 N，J3–J5 各 3.6/2.4 N。串阻支路对 J2 的 6 个位置全装，规格和为 7.2/4.8 N。拔出力下限的和没有考虑不同接触件到达峰值的时差，不能视作组件保证值。原板和串阻支路均 22 腔，分别有 18、19 只压接触点。每一非 NC 端子只引一根独立线。J2.1 调试参考与 J2.6 启动控制的外部切换或分支连接仍需独立设计，不能将两根线塞在同一压接端子获证。

## 尚未闭合的额定问题

* 107 壳体额定 −25 至 +85 °C。若触点满足既定 30 K 温升，0 至 45 °C 环境对应检查区间 0 至 75 °C，尚有 10 K 热端目录余量。这个条件没有证明实际温升。每触点 3 A 上限不证明同时载流、外部驱动和高温组合的能力。
* 107 图写明 250 VAC 上限，另给出耐压 1000 VAC 一分钟。C00120 的线缆端系列耐压为 800 VAC 一分钟。保留两者，不换算配套工作 VDC。另核厂商列为可配的 [783 图](https://content.harwin.com/asset/d6e23765-84b2-4c9c-8c92-6f718b2b03f9/DRG-00386-Technical-Drawing-Datasheet-M20-783-pdf.pdf)、[788 图](https://content.harwin.com/asset/6cf58e40-bf83-49f3-bc68-e7696f2c9dfa/DRG-00395-Technical-Drawing-Datasheet-M20-788-pdf.pdf)、[792R 图](https://content.harwin.com/asset/329b33e0-c659-44bb-96f0-1d1a2178afd8/DRG-02614-Technical-Drawing-Datasheet-M20-792R-pdf.pdf)，其中 1000 VAC 也是耐压试验，均未填补工作 VDC 证据。
* 软件按实板 P1 约定输出针位与焊盘分离的映射。候选坐标使用从线束后方观察的本地轴，配合时须对准三角记号和板端 P1。壳体缺少唯一极化结构，仍有误插和反接风险。铭牌及逐针映射不能阻止实物误插。
* `application_058.header` 比对已登记的配套件料号。新方案须经独立注册、线束验证和联合温升/工作额定检查后方可作为已采用方案。脚本不会替换 787 名称、伪造工作 VDC、改变压力模型或提高评分。

## 复算

在仓库根目录执行以下命令，选择空的输出路径。使用 [第 2 题原始输入](../output/v0.60.0/project60/cold/initial/input.json) 与同次计算的 [选择结果](../output/v0.60.0/project60/physical/control_search.json)。程序按归档信息复算几何和参数。可选 `--raw` 与 `--plug-raw` 需同时提供，用于校验原厂资料哈希和双方产品页的配合关系。扫描图的数值为人工核图记录。包中不含原厂文件。

~~~powershell
$p = "output/v0.60.0/project60"
$h = (Get-FileHash -Algorithm SHA256 "$p/cold/initial/package/receipt.json").Hash.ToLowerInvariant()
$branch = (Get-Content -Raw -Encoding utf8 "$p/physical/control_search.json" | ConvertFrom-Json).decision.preferred
python -B experiments/crimp_candidate_060.py "$p/cold/initial/package" "$p/cold/initial/input.json" $h build/crimp060.json --branch "$p/physical/controls/branches/$branch"
~~~

12 份原厂资料已核对哈希。原板 21 个、串阻候选 20 个变异均被拒绝。只验证来源、尺寸、条件应用与篡改检测。
