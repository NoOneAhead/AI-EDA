# 0.53 复验与四层 MCU 第 3 轮

[合同](acceptance-v1.md) · [起始登记](first-board-050.md) · [上轮](validation-052.md) · [本版计分](../output/v0.53.0/current_public.json) · [发布索引](../output/v0.53.0/validation.json)

## 结论和分母

公开原题完整通过数仍为 0/10。十题保留[历史入口](../output/v0.53.0/briefs/matrix.json)的失败与未知，另以同一原题的新设计整行重评第 2 题。封存的五题未揭盲。软件、离线仿真、制造、实物测试与认证分列，后三项未验证。

[同版门槛](../output/v0.53.0/project53/contract.json) · [跨进程冷启动](../output/v0.53.0/project53/cold/cold.json) · [交付回执](../output/v0.53.0/project53/cold/initial/package/receipt.json) · [分支回滚](../output/v0.53.0/project53/branch/summary.json)

|类别|期初|解决|转入|转出|新编号|剩余|
|---|---:|---:|---:|---:|---:|---:|
|硬失败|1|0|0|1|0|0|
|证据不足|7|0|1|0|0|8|
|未支持|0|0|0|0|0|0|
|合计|8|0|1|1|0|8|

M07 由旧设计硬失败转为新设计证据不足。旧版失败照录，当前候选的零边沿上限也保留。没有关闭 M07，也没有新增或回退已通过的项目。六组依次为 PASS、UNKNOWN、UNKNOWN、UNKNOWN、PASS、PASS。

## 公共第 2 题

从 54 × 40 mm、四层、5 V ±5% 输入、3.3 V ±3% 且可外供 80 mA 的中文要求出发。两次原生进程各限 8 逻辑处理器、8192 MiB 和 1800 秒。人工补线、手填坐标、外部模型调用均为零。修订 `5a4a39aa4c5cbbdb3f651b68b894a503e4fdc55dd4f6484e92c5bdd4087e1d01`。

|Windows x64|墙时 s|CPU s|采样峰值 B|请求 / 回复 B|离线估计 Token|
|---|---:|---:|---:|---:|---:|
|首进程|156.723|150.594|137150464|934 / 141152|306 / 49836|
|第二进程|121.640|118.000|136982528|934 / 141152|306 / 49836|

两次回复除耗时外一致。详细回复包含完整诊断，代价较高。独立复核在生成结束后单计，不占用原题求解预算。ARM64 离线重建只用于可移植性对照，24 个文件散列全部相同。早期未选时钟选项有两个末位差别，绝对差小于 1.14 × 10⁻¹³ ns。[跨平台记录](../output/v0.53.0/independent/portable.json)列出每一处偏差。

- **M01、M10、M11、M12、M13、M14**。自动产出 STM32F072C8T6 方案，37 件、138 端子、29 NC、20/20 网络。独立回读装配图中全部端子和 5 个排针，四路电源及地同时探测的最小几何余量 55 µm。修改仅涉及 GND 和 NRST，18 网不变。比较预览、提交、冷重放、撤销及旁路清单。探测几何未覆盖夹具受力和接触电阻。
- **M02、M03**。最终铜、实际引脚、原理图、BOM 和 CAM 独立关联。排针对配及同时通流降额、主控应用条件仍待补证。每端口 8 mA 的静态测试或芯片应力极限不能限定同时运行的耗流。
- **M04**。七个声明工况的最小稳压输出裕量 47.12 mV。500、400 µm 两档提取的 VDDA−VDD 最小值为 +3.324、+3.309 µV。固定总流只改分配仍有负值，允许独立分配的压力下约 −430 µV。还缺实际分流、全温稳压准确度、有效电容和上电顺序。
- **M05**。声明工况、附加网格及不同热源分配分开判定。详见下表。全板环境换热与封装热阻未证实。
- **M06、M07**。对七类介质假设执行 2174340 次试函数搜索，裸板互容上界最高 2.17446 pF。反馈电阻至少 200 kΩ、无额外互容、跨导 10 mS 时，条件负阻比下界 6.69546。跨导上限改为 20 mS 时下界降到 4.84364。反馈下界、封装互容、起振与驱动电平未知。I²C 额定计数 400000 Hz，零边沿正偏 400022 Hz，考虑被动上升的条件上界 393196 Hz，不能证明主机提供实际 400 kHz 服务。120 pF 下上升时间计算裕量 79.55 ns，下降沿有[额外模型风险](clock-domain-053.md)。
- **M08、M09**。启动、复位、对端及调试条件未闭合。[工艺名义检查](mcu-process-053.md)和独立铜图回读通过。排针公差与顺应性、对称层铜面积分母、刀径与成品孔径的处理仍缺证据。150 µm 名义间距几乎无余量。

## 保留弱对流反例

在 45 °C 环境、限温升 30 K 下，保持供电电流、几何、负载和热源工况一致，比较两种静态分配。外送模型按输出电流及压差核算片内损耗，计入信号线损耗。由原压力包络分至板外的 70.770 mW 只在该假设下成立。电热反馈会改变铜阻，每次以完整供电和回流压降单独核算焦耳热。

|网格 µm / 平面细化|换热 W/(m²·K)|原压力温升 K|条件外送温升 K|
|---|---:|---:|---:|
|200 / 1|7|31.558 超限|28.920|
|200 / 2|7|31.558 超限|28.919|
|200 / 1|8|29.464|27.109|
|200 / 1|9|27.833|25.697|

保留原压力在 250 µm、换热 7 时的 29.583 K 结果。200 µm 时结论翻转，热网格收敛尚未证明。细化铜平面不会自动细化热源覆盖区。复验见[原压力](../output/v0.53.0/project53/exposure/summary.json)和[功率分配对照](../output/v0.53.0/project53/exposure/export.json)。

## 可重复执行

使用仓库根目录、完整离线器件库和此前各版本的 Windows 参考程序。环境准备沿用[上一轮](validation-052.md)，当前版本工作目录为 `build/s53`。输出目录须独立。下列命令分开运行，先完成原生测试和原题回归，再做独立比较。

~~~powershell
cargo fmt --check
cargo clippy --all-targets --offline --locked -- -D warnings
cargo test --offline --locked
cargo test --release --offline --locked
cargo test --offline --locked --bin aieda legacy_gate_ablation -- --ignored
python -B experiments/release_053.py all
python -B experiments/release_053.py gate
python -B experiments/contract_051.py --results build/s53/results --out build/s53/results/contract.json
python -B experiments/paired_045.py --before $env:AIEDA_052 --current $env:AIEDA_EXE --out build/s53/results/paired.json
python -B experiments/pe_compare_046.py --shipping $env:AIEDA_EXE --rebuild build/s53/test-rebuild.exe --out build/s53/results/rebuild.json
python -B experiments/portable.py
~~~

回归曾出现 `reference_legacy_replay` 失败。可选控制器被加入旧版复用表后，旧摘要发生变化。将可选表隔离到 `library/options/mux` 后，原始请求与旧摘要不变，重跑通过。禁止用重写历史数据的方式解除该错误。

## 独立对照与回归边界

Windows 发布程序大小 21517312 B，SHA-256 为 `1bf4e59677eddaff0631cf4d848bb47a5b9a7ffc0258c34b9391b2d0576b3a50`。新目标目录从锁文件离线重新构建，[PE 对照](../output/v0.53.0/rebuild.json)的代码段完全一致，24 字节差异位于 COFF 或调试时间戳和 CodeView GUID。两次非元数据改动均被拒绝。Debug 与 Release 各通过 432 项，默认忽略的慢速布线对照另行执行 1 项。格式和 Clippy 检查通过。

[ARM64 复核摘要](../output/v0.53.0/independent/secondary.json)中 `fresh` 是同题独立重建，`fixed` 是上一版固定包的 8 项供电测试、18 组压降和 7 组温升对照。其他行以 routes 的摘要区分实验铜图。错误回复、超预算与负温升裕量各自保留。外送功率、单孔、多孔、相邻改线、均铜和受控进电实验均在正式计分之外。开发实验只用于确定后续搜索方向。

[材料及电气假设](mcu-load-053.md) · [时钟与接口](clock-feedback-053.md) · [独立时钟模型](../output/v0.53.0/independent/ibis-extra.json) · [外部输入时序窗口](../output/v0.53.0/independent/domain-extra.json)

## 同机性能

用 0.52 和 0.53 对固定 35 板、两档预算交错运行三轮。每格为各轮 35 板合计时间的中位数，单位秒。[原始 420 次](../output/v0.53.0/paired.json)保留每个输入的运行时间和峰值。期间还有后台编译及分支重放，短时差异不足以判断稳定加速。

|单网预算|0.52 搜索|0.53 搜索|0.52 冷跑|0.53 冷跑|0.52 峰值 B|0.53 峰值 B|
|---|---:|---:|---:|---:|---:|---:|
|1200|0.805303|0.829390|1.355973|1.383476|27922432|32055296|
|20000|1.442803|1.390259|1.970498|1.928770|27914240|32051200|

1200 档搜索中位时间上升约 2.99%，20000 档下降约 3.64%。两个预算档的采样峰值各上升约 4.13 MB。每次交错试验比较相同输入的求解输出。连通率和原题验收分别计分。
