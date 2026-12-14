# 实验室架构与证据边界

## 数据流

1. `experiment/project.rs` 通过工程审查模块读取 job 和 CAM。`review::laboratory` 复用历史检查点、清单 SHA-256、源板一致性和器件绑定校验。工程标识包含修订、job 状态、CAM 摘要、板源、BOM、装配描述和 DFT 摘要。加上 `serial / lot / variant` 才能标识一次样板上下文。没有 job 时允许只读 CAM，依赖原始意图的检查可能不可用。
2. 实验计划引用意图、目标区间、可用测试点和引脚、Electrical IR 缺口。先看电源及静态节点，再检查动态响应和环境影响。相同激励和仪器组合共享采集组。成本取各组的最大相对成本之和，未按实际仪器计时。计划中外部传感器、工装、校准都属于待确认条件。
3. `assembly/pcb.rs` 从 CAM 焊盘重建触点、法向探针与同轴套筒。两个扫掠分别检验对板、器件和夹具的路径。同侧同步运动时，两轴横向间距不变，净裕量等于轴距减去套筒直径和规定间隙。反面探针沿相反法向退出。按阻断数、干涉情况和声明顺序选择备选直径。地参考直线距离仅是测量回路的下界。
4. `experiment/instrument.rs` 接收纯数据，解析离线记录，模拟仪器读数及状态转换。`wave.rs` 保留源文件，按行校验，生成带时间或频率列的交错 little-endian f64 索引，每 8192 行一个 SHA-256。CSV 和二进制走流式路径，JSON 矩阵限 64 MiB。局部查询只重验访问的块。完整回放从原文件重建统计和分块摘要，再读回所有缓存。`append` 生成带前驱哈希的新段，旧段不可变，统计范围限当前段。
5. `project::predict` 复用电气求解器的 DC、AC 与瞬态分析。`physics` 可显式请求原有 PCB 场求解器，求解条件单列。`compare.rs` 检查试验合同，按行做误差、相位或标量比较。`assess` 使用原设计区间。`diagnose.rs` 生成可检验的单故障签名与下一步建议。`fit.rs` 拟合小规模参数，满足条件后才提供样板级覆盖记录。
6. 设计变更经 `assembly::board_change`、语义 ECO、job、制造回读和三维冷启动复验。物理修正、模型覆盖和 PCB 分支彼此分离。回滚方法为重新指定原 DUT、不带 overlay 或切回原记录。实验室入口没有覆盖器件库、提交工程或操作硬件的权限。

## experiment/1

`record.json` 的字节摘要保存在 `review.sha256`。输出先写临时目录，再发布到新路径。已存在的输出会拒绝覆盖。校验可以发现文件损坏，不能鉴别伪造的来源。保留原始摘要、归档和相对路径，必要时用独立保管的摘要验证来源。不同版本的浮点实现可能需要重新比较数值。

|字段|含义|
|---|---|
|`kind / schema / engine`|记录类型、实验 IR 版本、创建引擎|
|`provenance`|DUT 及关联记录摘要、项目锁或调用摘要，完整归档按类型保留|
|`evidence_source`|证据来源，严禁根据拟合精度推定来源|
|`validation_scope`|适用工况和已验证范围|
|`uncertainty`|已知标准不确定度、传播方式或未知值|
|`hardware_verified`|本版始终为 false|
|`conditions / channels / instrument`|激励、负载、温度、参考、窗口、通道、设备标识、校准声明|
|`raw_sha256 / index`|采样文件标识、行数、统计、质量标志、块索引|

证据标签与已有模型 Level 0 至 Level 4 相互独立。

|证据|记录方式|
|---|---|
|设计目标、解析计算、数值仿真|`design_target / analytic / numerical_simulation`|
|开发期独立模拟|`independent_simulation`，保留算法和脚本|
|手工来源、合成样本、合成故障|`manual_input / synthetic / synthetic_fault`|
|历史回放、仪器导出文件|`historical_replay / instrument_file`，均为声明的离线来源|
|实际采集、校准测量、独立实物复验|`live_capture / calibrated_measurement / independent_hardware` 作为保留的证据要求。当前导入器拒绝赋予这些等级。尚缺受控采集、证书及独立复验链路|

## 安全与扩展

本版可用模式为 `offline`、`simulated` 和 `replay`。`live_readonly`、`live_control` 一律拒绝。没有串口枚举、USB、TCP、VISA、真实 SCPI 发送或仪器厂商运行时。未来传输适配器应隔离在能力描述与记录边界之外，分别建立身份验证、操作授权、限值、超时、回读和硬件独立急停。模拟联锁仅用于软件测试。只使用可信本地路径与普通文件，文件读取权限来自运行账户，程序不提供沙箱。

运行时仍是原有 Rust 二进制及数据文件。没有新增 Cargo 依赖。实验内部不要求常驻服务，MCP 和 CLI 使用同一调度，跨进程复用不可变文件与索引。
