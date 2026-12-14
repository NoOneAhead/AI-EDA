# 实验室 CLI、MCP 和数据接入

在仓库或便携包根目录运行。命令支持 `aieda experiment <OP> <JSON 或文件或 ->`，也可把 `op` 放在 JSON 中。MCP 复用 `inspect`，不增加工具数量。默认返回摘要，`view:"full"` 按需返回明细。输出必须指定新目录，保留已有记录。

~~~json
{"name":"inspect","arguments":{"topic":"experiment","query":{"op":"next","dut":"examples/experiment/edge.json","observations":{"gain":-2.12,"bias":1.665},"budget":4,"available":["dmm","scope"],"blocked":[]}}}
~~~

## 从七探针测试计划到复核

~~~powershell
$eda = ".\dist\aieda.exe"
& $eda experiment plan examples/experiment/plan.json
& $eda experiment fixture examples/experiment/fixture.json
& $eda experiment instrument examples/experiment/instrument.json
& $eda experiment simulate examples/experiment/simulate.json
& $eda experiment import examples/experiment/import.json
& $eda experiment report examples/experiment/report.json
& $eda experiment diagnose examples/experiment/diagnose.json
& $eda experiment replay '{"record":"build/lab/samples"}'
& $eda experiment validate examples/experiment/validate.json
~~~

合成 CSV 会触发 `deviation`，报告写入 `build/lab/report/review.html`。`diagnose` 根据通道网络读取直流统计，返回待复核的基准漂移假设。`validate` 单独重放随包提供的合成频扫校准记录。两次实验用途独立，禁止将偏置超限记录作为正常器件校准集。再次运行可改用新路径，或直接回读发行时附带的样本。

~~~powershell
& $eda experiment replay '{"record":"output/v0.15.0/capture"}'
& $eda experiment inspect '{"record":"output/v0.15.0/capture","start":8,"count":4}'
& $eda experiment inspect '{"record":"output/v0.15.0/plan","view":"full"}'
& $eda experiment instrument '{}'
& $eda experiment instrument '{"mode":"replay","record":"build/lab/meter"}'
~~~

## 接入本地仪器导出文件

1. 将 [采集模板](../examples/experiment/capture-template.json) 复制到私有工作目录。以 `plan` 完整输出核对 `provenance.dut`、job、装配描述、板修订、测试点和具体 pin。把虚拟样板标识换成真实的序号、批次、变体。替换模板中的 null，占位值不代表测量。
2. 记录 `instrument.id`、厂商、型号、校准证书摘要和有效期、采样率、带宽、触发方式、带时区的采集时间和运行编号。留存仪器的原始导出文件。导入器不验证证书真实性，不会将文件标为实物通过。
3. 为每个通道写入唯一 id、物理 net、pin、单位、标准不确定度 `sigma`、低高电平、倍率和量程。`attenuation` 乘以原始读数得到工程值，已补偿的文件填 1。阈值、量程与 sigma 都按补偿后的工程单位给出。`external:true` 只用于无 DFT 触点的明确外部通道。不能以此证明通道可达。
4. `conditions` 保留激励、源阻抗、负载、参考地、温度、探头负载、分析窗口和模型范围。`window_s` 是首尾采样时间。非理想电阻探头在预测端还要指定 `probe_net / probe_ohm`，可带 `probe_f`。温漂敏感度使用 `assumed_tc_per_k`，必须在原器件 TCR 界内。未声明时不自动选取正负方向。
5. 设置 `file` 和 `out` 后执行 `experiment import`。用 `replay` 检查原件与索引，再选择 `inspect / spectrum / compare`。记录外的源文件和实物资料由工程方独立保管，禁止自动上传。

|格式|约定|
|---|---|
|csv|UTF-8、逗号分隔的纯数字，首行 `time_s,IN,OUT`，列顺序严格匹配。支持 BOM。遇空行、非法值、缺失字段即拒绝|
|json|有限大小的数值二维数组，每行首项为坐标|
|f64le|小端双精度交错行。默认每行首项为秒，`implicit_time:true` 时只含通道列，用 `start_s+i/rate_hz` 生成时间。文件尾不得截断|
|频率轴|`axis:"frequency_hz"`，显式首列改为频率，CSV 首字段同名。工况另带 `frequency_hz:[起点,终点]`，保留采样工况。禁止当时间波形做 FFT|
|SCPI|`experiment scpi` 解析已保存的单条查询头、ASCII 逗号字段或定长二进制块。`bytes` 为 0 至 255 整数数组，`view:"full"` 返回 payload。按 [Keysight 定长块说明](https://helpfiles.keysight.com/csg/d9300a/Help/Infiniium-PG/Content/Topics/SCPI_Introduction/binary_block_data.htm) 读取长度位数和精确字节数。不执行输入，不猜测具体型号的数据类型或标度|

## 操作和判读

|操作|关键输入和结果|
|---|---|
|plan / fixture|`dut` 为 JSON 对象或本地描述文件。`probe` 的 diameter、length、gap、travel 均为 µm。`barrels_um` 最多 16 个，`free_um` 控制裸露杆长。输出坐标接线表、装配体和逐针路径|
|instrument|查询能力。`mode:"simulated"` 时需要 class、actions、limits。`set` 另要求 `allow_output:true`，仅影响虚拟状态。`off / readback / measure / estop / abort / disconnect` 均可回放|
|import / append|新段需要 `previous` 和 `previous_sha256`，原段与新段须身份、通道、仪器、来源和工况兼容，时间严格前进。使用新的 out|
|inspect / replay|`record` 为记录目录。`channel` 选择摘要，`start / count` 选择局部，`step_s / shift_s` 显式线性重采样和时间平移。一次窗口最多一百万个标量|
|spectrum|`channel / reference / fft / window / remove_mean`。fft 为 8 到 1048576 的 2 次幂，窗口为 hann 或 rect。返回主峰、分辨率、相对相位、增益和混叠风险。明细包括 PSD、逐频点和谐波|
|simulate|缺省为调理板 DC 和 AC，`analysis` 透传电路查询，例如 `{"op":"tran","out":"OUT","method":"trap","step":0.00001,"stop":0.025,"waveform":true}`。独立 `physics` 使用已有 PCB 物理请求，不能混用负载覆盖|
|compare / report|`prediction / observation / unit` 与 `pairs`。标量使用通道统计和预测指标，任意结果路径可用 JSON Pointer。序列用 `channel / column` 及可选 `series`。轴不匹配、不确定单位或条件不同返回 `incomparable`。`report` 另写 HTML|
|cohort / response|同设计同条件同通道按 serial、lot 或 variant 分组。频扫行带 hz、input、output、sigma_in、sigma_out，基于低频首点求第一个 −3 dB 交点|
|assess|`results` 按 bias、gain、cutoff 提供 `{value,sigma}`，也能从同条件 capture 取得直流偏置。2σ 区间全部在目标内为 inside，分离为 outside，缺项或部分相交为 inconclusive|
|diagnose / next|使用 `dut + capture` 的静态通道或显式 `observations`。`sigma / available / blocked / budget / cost` 控制不确定度、能力、不可达点、单步成本上限和项目成本。批量通道的一致性判断另见 [工程脚本](../experiments/boards_015.py)|
|calibrate / validate|模型、初值、边界、独立集合和分组字段。`validate` 用归档请求重新拟合和复验。`simulate` 通过 `overlay / overlay_sha256` 显式选用同一样板的条件性模型|
|mechanical / repair / recheck|尺寸表按 [模板](../examples/experiment/dimensions-template.json) 填写，dut 使用完整身份。`repair` 需 evidence 目录和 evidence_sha256。仅 design 或 fixture 可生成候选。`recheck` 基于原 job 重新运行完整工程，使用新输出目录|

参阅 [架构与证据](architecture-015.md)、[模型和判据](models-015.md)、[已知限制](limits-015.md)。
