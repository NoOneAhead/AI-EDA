# 供电端口方向与预载电流复核

本复核只处理同一正供电铜网络中 VDDA 相对两个 VDD 的直流电位差。对公开四层板，全部 22 个正线受电端均列入，含备份电源、SWD 参考、9 只直接跨接的 MLCC 和预载。另一颗输出 MLCC 在独立的 VEXT 正线上，远端压差、共同回流和输入侧仍必须另行求解。无固件、现场或实物操作。

## 从公开包重放

在源码仓库根目录运行，沿用 sheet_review 和 mcu_leakage_056 的依赖。Python 入口为 `rail_sign_058.verify(project, sheets, continuum, expected_sha256)`，前三个参数为 Path。命令示例使用项目输出的 project58 与 independent 子目录。依赖已审查的库卡和原组件目录。

```powershell
$env:OPENBLAS_NUM_THREADS="1"
$env:OMP_NUM_THREADS="1"
$env:MKL_NUM_THREADS="1"
$env:PYTHONPATH="experiments"
$root="output/v0.58.0"
$env:RAIL_SIGN_PROJECT="$root/project58"
python -B experiments/test_rail_sign_058.py -v
python -B experiments/rail_sign_058.py "$root/project58" "$root/independent/sheets" "$root/independent/continuum.json" --expect-sha256 f72a0041dea00aaf58cfc13d6ed3b71fe5d42a27702ba846da84542a6612edd9
```

本次外部固定摘要属于已复核的 0.58 continuum.json。新一轮须从独立可信的验证记录取得摘要。切勿先从待检目录自行算摘要再传入程序。若程序返回非零则没有本次有效复核结果，返回零仅表示算完，仍需看各方向的 status 和原工程阻断项。八组测试依赖 RAIL_SIGN_PROJECT 的两组实际板测试，未设置时这两组会明确跳过。

最低文件集为以下相对路径，若归档压缩须先原样解压。生成程序不读取本机 build 目录，也不访问服务器。

- project58/cold/initial/package/{receipt,source}.json 与 project58/loads.json。
- project58/{500,400}/{request,answer}.json 与 independent/sheets/{500,400}/{request,answer}.json。
- independent/sheets/mesh-{96,128}.json 和 independent/continuum.json。

先验证 continuum 摘要，再验证源包、设计、加载矩阵、片阻矩阵和对应请求的原始字节摘要。再检查网名、真实供电端、器件引脚角色、板上铜和网表、每一端子所属的负载、电容型号后缀及封装来源、温度、网格和证书字段，拒绝同名替换。程序独立重组端口和求解矩阵，直接验证离散矩阵的 KCL。它依赖原片阻能量证书的外部可信绑定，不重新生成每个有限元。若只提供一组自称可信的陌生网格，不能据此建立证据。重复 JSON 键、错向、缺端、负导纳、带电孤岛、换后缀、删除证书和篡改文件均有负控。

## 计算方法

定义端口 s 为共同稳压源，k 为任一受电端，h 是 VDDA，l 是某一 VDD。以流入铜网为正，1 A 的激励为 e_s−e_k，观测为 e_h−e_l。把电压差除以激励所得的欧姆数乘 1000，即得到 µV/mA。各支路按吸取电流大于等于零叠加。若某端反灌，须把该端电流按负值计入。

- 两组片阻模型由归档的 Loewner 上下界重新装配，条带、过孔和端口求解均按 sheet_review.port_bound 计算。利用 Exact.term 对双线性式外包。余量横跨零时保留 UNKNOWN。只有删除 h 的割点证明确认无激励的 l 侧支路，而且原外包包含零时，才给出精确零。
- 两种原生焊环几何各以 500 和 400 µm 重解。用互易性求解 e_h−e_l 两个右端，读取各 s−k 电位差。对二进制导纳和电位用整数精确重算全图残差 r，包含参考点。由于反向单位激励的电位范围不超过任一 s 到 k 路径的串联电阻，误差至多为 ‖r‖₁ 乘该路径电阻上界。逐边向上取整至 2⁻⁶⁸ Ω，路径使用遍历树。KCL 残差 ≥10⁻⁶ A 时拒绝。割点零另在各自实际铜图上验证。未把某一网格的割点沿用到其他模型。
- 预载按 [Vishay 20035 第 1、3 页](https://www.vishay.com/docs/20035/dcrcwe3.pdf) 和现有卡的 20°C 基准重新计算。CRCW08052K20FKEA 为 2200 Ω、±1%、±100 ppm/K。假定膜温 0–75°C、无长期漂移、该只电阻两焊盘电压已在 3.201–3.399 V 窗口，得 2166.021–2234.221 Ω，电流约 1.432714–1.569237 mA。仅用控制器正线这一只，不把 VEXT 另一只预载重复计入。膜温、目标焊盘电压与温漂模型是前提，不能由预载下界反推出稳压成立。

对本次已绑定设计，6 个模型乘 2 个方向乘 22 端得 264 个响应。216 项严格正，48 项为割点零。六组每个方向的 C2.1、C9.1、C10.1、U2.9 都是割点零。其他非负负载即使没有给定工作上界，在线性定温正线模型中也不会令 VDDA 低于 VDD。该结论不涵盖电压绝对值、温升、地差、瞬态、启动、稳压器反馈以及任意几何误差。

|模型|VDDA−VDD_1 预载保守下界 µV|VDDA−VDD_2 预载保守下界 µV|
|---|---:|---:|
|片阻 96|5.002850|4.798085|
|片阻 128|5.002935|4.798166|
|基线 500|5.019063|4.815577|
|基线 400|5.028158|4.824875|
|圆盘 500|5.010642|4.807710|
|圆盘 400|5.008663|4.805765|

以预载电流下界乘对应系数下界，除以所有系数上界的最大值，得到只对排序成立的反向总电流充分条件。六模型中取最小值，向下截位得 0.969489 mA。限定只有 SWD 参考反向时，同理得 1.435833 mA。这些值不能用作探针额定值或任何允许注入量。以同一模型反算，若 SWD 端反灌 2 mA，VDDA 吸收等量，其他端只有预载，稳压源净流依然为正，而全部 12 组电位差上界都小于 −1.427 µV。这是取消单端方向限制的代数反例，未声称该板实际工作会出现这种电流。

## 工作额定仍未知

[TDK 订货号说明](https://product.tdk.com/en/contact/faq/capacitors-0117.html)要求按实际订货身份核对。程序逐个比对完整型号与来源，不能仅按标称电容和封装匹配。四种原件的独立标称参数如下。

|实际订货型号|数量|额定直流 V|最小 IR MΩ|
|---|---:|---:|---:|
|[C2012X7R1E475K125AB](https://product.tdk.com/de/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R1E475K125AB)|4|25|106|
|[C2012X7R1E105K125AB](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R1E105K125AB)|1|25|500|
|[C2012X7R2A104K125AA](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C2012X7R2A104K125AA)|4|100|5000|
|[C1005X7R1H103K050BB](https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=C1005X7R1H103K050BB)|1|50|10000|

[TDK 通用规格 GC11010030 第 7 页表 1 第 2 项及第 13 页第 15、16 项](https://product.tdk.com/en/system/files/dam/doc/product/capacitor/ceramic/mlcc/specification/mlccspec_commercial_general_midvoltage_en.pdf#page=7) 的绝缘电阻试验和高温试验后恢复条件没有覆盖本板持续偏压、全温及老化。test_ma 表示额定电压施加 60 秒试验点的电流限值计算区间，单位 mA。不能在 3.3 V 运行时直接采用同一 IR。即使 [AB 普通端头等效模型](https://product.tdk.com/system/files/dam/technicalsupport/tvcl/pdf/capacitor_mlcc_com_general_c2012_ecm.pdf#page=9) 和 [AE 软端头等效模型](https://product.tdk.com/system/files/dam/technicalsupport/tvcl/pdf/mlcc_commercial_soft_c2012_ecm.pdf#page=4) 有相似并联电阻，两者的系列和寄生参数仍有区别，模型参数也不能升级为运行保证。

现有材料不足以关闭十项直挂电容漏电、一项 SWD 输入电流和一项 MCU 联合工作负载。M02 与 M03 的额定与负载阻断仍保留。这里增加了与未知负载幅值无关的条件性电位排序证明，以及必须核实电流方向的反例。没有重建主板、改变设计条件或认定实测。
