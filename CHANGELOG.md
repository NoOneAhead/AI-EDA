# 版本记录

## v0.4.0 · 2026-12-13

- 增加常驻进程内的批量语义编辑、局部走线重连、依赖失效、扩大重算、扫描行复用和全板复查。支持事务预检、命名分支、差异、恢复与成本查询。
- 将 19 个可单独校验和查询的器件模型移入独立文件。增加 SOIC、TSSOP、QFN、LQFP、SOT、两端贴片件及排针参数生成、编号控制和裸焊盘分窗。
- 增加网络类别、独立宽度和净距、顶层限制、匹配、差分几何检查、禁区、硬约束和加权偏好。balanced 策略提供拥塞分析、多网协商和局部择优，保留传统输入和策略。
- 新增 [STM32 工程报告](docs/stm32.md)、[原厂依据及器件库](library/)、[协议](docs/protocol-040.md)、[架构](docs/architecture-040.md)、[性能报告](docs/performance-040.md)与[九组导出和原始数据](output/v0.4.0/)。没有增加运行时依赖。使用 device 的工程需要保留便携包中的 library。
- 32 项 Rust 测试通过，六组旧示例和三组 STM32 样本完成独立 CAM 检查。STM32 五种调整的局部及完整求解都通过所检硬条件。小板性能对照低于 10 倍。仅完成软件和资料核对，电气仿真、板厂 DFM 与实物测试仍待完成。

## [v0.3.0](https://github.com/NoOneAhead/AI-EDA/releases/tag/v0.3.0)

引入引脚语义、模块化电路、ERC、ATtiny412-SSN 控制板及去耦路径回读。

## [v0.2.0](https://github.com/NoOneAhead/AI-EDA/releases/tag/v0.2.0)

引入参数化封装、区域布局、45° 布线、覆铜和并行方案比较。

## [v0.1.0](https://github.com/NoOneAhead/AI-EDA/releases/tag/v0.1.0)

建立独立 Rust PCB 内核、MCP 工具和三组可复验样例。
