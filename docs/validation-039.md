# 0.39 受约束的存储接口

[冻结合同](acceptance-v1.md) · [十题记录](../output/v0.39.0/briefs/matrix.json) · [验证总表](../output/v0.39.0/validation.json)。完整工程、删减负载的试片、人工合成几何各自计数。未打开独立封存题，未下单、生产、上电、实测或认证。

## 供电、匹配与真实连接

[公开存储需求](../examples/acceptance/memory.json)从 5 V 生成 8 层控制器候选，主控和存储器共 420 球。[器件](ddr-parts-039.md)和[电路](ddr-039.md)给出原厂依据。四种组合分别核对引脚、元件、供电和钢网，分别注入至少 24 个错误。分流加精密 ZQ 版本共 173 件、110 网，保留时钟正偏触发的 MPU 和内存周期两项硬错误。400 MHz 上浮 20 ppm 时周期约 2.49995 ns，不能证实满足 2.5 ns 最短周期。需重新选择允许的时钟和时序，核实受控工作点。未自动降低 800 MT/s 需求。

[八组整板](../output/v0.39.0/memory/summary.json)依次为 37、37、44、44、45、45、45、45 网闭合。开发时仅约束 18 项的记录最高 53。补齐字节内 72 项两两匹配后，最终版本按 90 项复核，部分铜有几何证据仍判为开路。首次逃逸耗尽涉及 U1.F3。[完整输入](../output/v0.39.0/memory/buffered-precision.source.json) · [器件复查](../output/v0.39.0/memory/buffered-precision-audit.json) · [失败铜](../output/v0.39.0/memory/route-result.json) · [冷检查](../output/v0.39.0/memory/route-check.json)。完整板禁止导出。

## 总线试片

[九组端点](../output/v0.39.0/sync/summary.json)原算法 0/9，优先、预留与匹配三种方法分别 5、6、7 组成功，另有 12 个拒绝用例。见[算法与限制](bus-039.md)。

[控制器投影搜索](../output/v0.39.0/search/summary.json)每个候选最多展开 150 万次，分别计入失败搜索。使用真实球位，只保留所声明的端子和网络。成功代表指定条件下的筛查结果。

|试片|尝试/上限|累计展开|最多闭合|独立回读钻孔|
|---|---:|---:|---:|---:|
|单组|1/2|2269|8/8|16|
|总线|26/32|8646535|50/50|96|
|方向分散|27/48|9340013|50/50|97|
|含供电结构|12/12|4395037|45/50|未导出|

[请求](../output/v0.39.0/search/bus/request.json) · [候选历史](../output/v0.39.0/search/bus/result.json) · [试片制造审查文件](../output/v0.39.0/search/bus/CAM/manifest.json)。最先连通的两组时差各 33.66 和 32.31 ps，均超过 25 ps。第 26 次时差 21.79 ps，单端 47.34 至 54.01 Ω，全干线差分 92.57 至 107.42 Ω。另一方向搜索为 23.76 ps。三组相关介质与蚀刻条件仅供敏感度筛查。以字节内 DQ 和 DM 相对 DQS 正线为准，按分段中心线、截面和传播距离估算。端点路径用独立最短路及 LC 延迟再算。地址时序、回波、眼图、器件和封装动态未覆盖，模型未定标。

[层叠和并流](../output/v0.39.0/flight/summary.json)中初版单端达 85.83 Ω，另两种通过截面筛查。同网多平面要求接通所有铜层。60 °C、100 mA 指定端口的供电与地压降为双面并流 3.699 mV、上层 3.750 mV、下层 4.134 mV。SciPy 稀疏 LU 和线性规划复算最大电流残差低于 6.3e-13 A。仅验证给定电阻网络。

## 开销与复验

[公开题 11 的前端](../output/v0.39.0/briefs/11/record.json)在时钟检查处阻断。CLI 明细 367 B / 198434 B，36.3 ms，采样峰值 16175104 B。MCP 简报 465 B / 931 B，o200k_base 计 148 / 295 Token，冷调用 38.6 ms。单次记录不含试片搜索、对话成本和增量加速。七组等值输入要求同一摘要。十题中 5 UNKNOWN，3 FAIL，2 UNSUPPORTED，完整 PASS 为零。

沿用 [0.38 环境和历史程序](validation-038.md)，输出切换到 build/s39，AIEDA_038 指向上版。执行 cargo fmt --check、cargo clippy --locked --all-targets -- -D warnings、cargo test --locked、cargo test --release --locked 和隔离 legacy_gate_ablation，日志名沿用上一版。清洁目录运行 `python -B experiments/verify_039.py all` 或分 previous、components、routes、search、gate。首次 search 的独立脚本漏传走线，修复后重跑此阶段及总门禁。最后 `python -B experiments/portable.py`。

调试和发布各通过 305 项，隔离消融另过 1 项。35 板两档各 6220/6220，累计搜索时间 0.734、1.290 秒，峰值采样 28413952、28393472 B。旧伺服 1080 条件联合 266，四组 513 个故障与历史失败保留。
