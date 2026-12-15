# 从分板需求发现实际接口

[三板请求](../examples/acceptance/system-brief.json) · [结构化接口和边界](interconnect-044.md) · [线束库](harness-parts-044.md)

CLI 与现有 MCP 的 hdi 分派共用 `op=system_brief`。输入 2 或 3 块板，各有唯一 id、受控中文 text、层数 layers 和宽高 size_mm。links 给出线束 id、控制板 controller、端点板 device、协议 protocol、速率 rate_hz 和长度 length_mm。只接受分板独立供电的 BGA 控制板与 CAN/RS-485 或传感器采集板。UART 连接收发器逻辑侧，携带方向控制。SPI 包含片选和数据就绪。每条线束自带地，不经信号排针供电。

```powershell
dist/aieda.exe hdi examples/acceptance/system-brief.json
```

## 两阶段约束

1. 先对全部需求执行 hardware_brief 编译，检查板框、层数、主从方向、归属、额定速率与链路数量。禁止不识别的字段、悬空板、空接口、强行改速和未标明的推断电源。SPI 仅显式指定 `allow_prescaler=true` 后才允许分频，仍须满足实际设备端限制。术语和数值单位沿用各板规则。
2. 依次生成详细设计。由真实调压器输入端反找唯一供电座，以器件额定偏差及板级压降预算构成逻辑电源区间。解析外接排针连接的实际功能引脚和 MCU 复用配置。每组总线必须来自完整信号排针，控制脚从独立 GPIO 插壳中选第一枚符合条件的针。不同插壳都参与搜索。同一插壳被一条线束整组占用，暂不枚举同壳内其余等价 GPIO。
3. 交给 interconnect 的占用约束、回溯与电气校验。generation_budget 约束板级生成尝试上界，budget 是分配搜索预算，默认 12000。失败不能据此推断电路在物理上无解。已生成的电路直接用于端口发现和核验，无需重新布局。
4. 默认只返回选中端口、数量、工作量、各板摘要和阻断原因。detail=true 输出 materialized、具体端子、接线及供电区间。详细请求可再交给 interconnect 冷核验。逻辑设计连通、线束端接、电源极值、封装配合、通信时序与实测分别管理。

[复算](../experiments/system_045.py)将输入及结果绑定到源摘要，独立核对连接器接点、线长、插壳冲突和引脚方向。还重排卡片及改变长度，保留两卡、三卡、不可行条件、非法字段和小预算反例。独立逻辑电源极值可能超接收侧表征范围。原板的热筛查失败也继续阻断。没有验证外部共模、开机过程、触点压接、信号波形和线束 EMC。
