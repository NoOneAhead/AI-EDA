# 供电支路的分叉和桥接

开发实验，沿用 [串联网络](series-networks.md) 的 `hardware_project.brief.instances`。证据在 [branched-rails](../output/composition-modules/branched-rails/freeze.json)。不改冻结题、预算或盲测分数。

## 从失败重放

程序 `912040614f2bbdfc506b6925e43960c960fc6df7c0f59d9f5cc5cdc1fb47bd08` 要求每个串联节点正好两个焊盘。原 [tap 拒绝](../output/composition-modules/series/refused/tap-direct.json) 的声明摘要 `6368245d1685a46f6c1a33a73f00f78d14a4588eed8335338a2be73a71d3c672`、错误和首个实验 `fork` 的旧程序复现相同。新程序 `13475ab1aeec8a749f237279b252473454bfaf2bc4975a01e712d9535c7adea2` 冻结后只变声明。两边使用相同的 353 个 JSON，集合摘要 `a5cfd743db1be0f3114cf6ad55254a95506828151d8e415852bf4b1accf9546a`。旧程序逐个拒绝全部七项。

以 [balanced 的输入](../output/composition-modules/branched-rails/balanced/input.json) 为例，控制器和采集模块以外只要给五只电阻指定料号和两个节点。下面的声明把桥接在 Z、W 之间。交换两个节点也会交换电流的参考方向。

```json
{"id":"cross","mpn":"CRCW08051K00FKEA","bind":{"1":"Z","2":"W"}}
```

|输入|变化|件数 / 布线网络|分叉组直流角点数|电阻额外供电 mA|
|---|---|---:|---:|---:|
|fork|原三端分叉，MCU 和双 ADC|49 / 30|8|1.881731|
|balanced|两个支路，五只 1 kΩ 电阻组成桥|51 / 31|32|3.433333|
|interface|CAN、RS-485 及非平衡桥，左侧改 4.7 kΩ|59 / 38|32|2.474591|
|return_arm|在 fork 增加从供电到中点的支路|50 / 30|16|2.270631|
|unbalance|在 balanced 改一只料号|51 / 31|32|2.474591|
|reverse|在 interface 交换上臂阻值|59 / 38|32|2.474591|
|separate|在 fork 增加独立串联支路|51 / 31|8|2.505973|

电流列对应 3.399 V 和电阻全低角。平衡桥的 `cross.1` 至 `cross.2` 电流为零，而容差内的最大耗散仍达 0.288859 µW。两个非平衡桥电流为 +0.479371 mA，交换后为 −0.479371 mA。后四行各有独立修改、全新构建比对和回滚。两次只换同封装电阻均保留原走线，另外两次改拓扑会重布。

## 计算与边界

* 由实际焊盘构图，沿用直接并联、无分支串联的既有算法。分叉组限 12 只带标准 P70 来源的电阻，须连到 VCC 和 GND。内部节点私有，不接信号或第二电源。
* 沿用电路求解器的容差扫描。总供电电流在全低阻时最大。逐件压降用角点，逐件耗散还检查本件阻值区间内的极值。独立读回从网络重新求节点电位及戴维宁等效，核对符号、电流分配、额定值、热源和供电路径。逐件热上界不保证同时出现。
* 供电正端、地端按各自焊盘电流配对，保留每个物理焊盘的总注入量。对私有节点施加带符号电流并计入铜损，核对供电与回流压降及私有网络电位跨度。28 份私有网络方程的独立重算最大 KCL 残差 9.62×10⁻¹⁷ A，最大端口电位误差 8.57×10⁻¹⁶ V。方程抽查不含供电平面。铜路只算全低阻工况，其他容差组合的铜损和压降、膜温、脉冲、电阻漂移及实物均未验证。
* 7 个直接交付和 4 个修改交付各通过 L2、几何、CAM、M09、M10、M11，177 个详细冷算文件一致。5 项反例分别经 CLI 和 MCP 拒绝，覆盖悬空、无模型、过载、接 VIN 和缺地。过载见证为 0.157170 W 超出 0.125 W。91 次篡改被独立检查拦截。旧的 series、series-values、rail-shunts、rail-copper 存档复验通过，另用新程序重建 6 个旧项目，154 个文件逐字节相同。

## 成本与复验

`o200k_base`，字节与 Token 均计输入加输出。并发环境有其他求解任务，分开记录不同工作量。旧程序的拒绝用时不能作为新程序交付的速度基准。

|步骤|调用|字节|Token|墙钟秒|
|---|---:|---:|---:|---:|
|旧程序原声明拒绝|7|13354|4481|0.118|
|新程序 CLI 简报|7|22584|7540|277.570|
|MCP 修改全过程|24|62608|20355|299.496|
|详细冷算|7|231768|90252|191.913|
|修改冷重建|4|12588|4542|338.283|
|反例 CLI|5|7675|2558|0.165|
|反例 MCP|20|37265|12487|192.806|
|私有铜路方程|28|2640646|1053769|213.801|

直接交付和修改后的独立复核分别另计 29.996 和 15.987 秒。扩展混合采集及接口组合，复用现有模块、电路容差、铜路、制造和回读路径。共用 Rust +399/−13，测试 +107，板型特例 0，Python +481/−6。格式、Clippy 和 902 项 Rust 测试通过，1 项忽略。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/branched-rails
python -B -c "import sys;sys.path.insert(0,'experiments');from pathlib import Path as P;import composition as api,module_networks as n;print(n.study(P('build/test-branched-rails'),api,P('target/release/aieda.exe'),P('build/prior/aieda.exe')))"
```
