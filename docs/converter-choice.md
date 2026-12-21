# 双 MCP 选型、实物料和按需回读

沿用[首轮台架采集需求](dual-mcp.md)。用户授权模型自选实验对象。此次继续使用两路慢信号、5 V 输入、3.3 V 逻辑、每路 24 kS/s、35 mA 外部负载、250 kbit/s CAN、SWD 和 UART。模型决定芯片、参数和取舍，两个服务独立运行。测试没有使用 CLI 生成电路，没有使用模型预选脚本。CLI 仅作离线复核。

## 先确定约束

- [Atlas 的 11 次真实请求](../output/composition-modules/converter-choice/calls/K2.json)中，AD7476 和 ADS7866 均为零命中。改查至少 12 位的单端 SPI 输入和 MCU 直连分组，随后读取 [openPressure](https://github.com/Protocentral/openPressure/tree/b4a9e0c8c2a93d0cb76946e1ee4ea48021348e83/hardware) 的 U$9 和 [Explorer](https://github.com/anyshake/explorer/tree/06af9ce624a38d983aa0003b914648917022a42e/hardware) 的 U20。前者 ADS1220 的 1、2、14、15、16 脚，后者 ADS1262 的 11、10、14、13、12 脚分别对应时钟、选择、就绪、读、写。两组图板覆盖率 99% 和 92%，两张卡都标记局部，许可线索未知。仅参考信号分工。所选 SAR 不接 MOSI 和 DRDY，使用两个互斥片选共用时钟与读线。原板不能证明新板启动时无总线争用。保留四次查询参数错误。
- [AI-EDA 模块和工艺查询](../output/composition-modules/converter-choice/calls/E5.json)返回两个有本地来源记录的候选。`sar_pair 1.1.0` 增加 `adc_choice`，默认 `auto`。旧 1.0.0 保留。指定型号只搜索该器件可用的分频。器件额定上限、数据手册测试电流和板级能力分开。
- `module_catalog.process` 使用与编译器相同的材料、线宽、间距、钻孔和细网格预算。两层铜厚从 35 增至 70 µm，线宽和间距下限均从 150 增至 180 µm。四层 86 × 56 mm 仅可额外计算 400 µm 网格。84 × 54 mm 可用 300 和 400 µm。考虑前轮热失败和本次布线密度，模型采用后者及四层 35 µm。未据此推断制造商合格或热收敛。
- 先尝试有更高标称采样上限的 AD7476A，再考虑低电平裕量和测试电流，选择 ADS7866 作为后续台架候选。按 [AD7476A Rev G 表 1、表 4 和图 24](https://www.analog.com/media/en/technical-documentation/data-sheets/AD7476A_7477A_7478A.pdf#page=8)核对同沿读取、首位和末位保持。按 [ADS7866 SLAS465 图 1、表 1 和移位说明](https://www.ti.com/lit/ds/symlink/ads7866.pdf#page=20)核对另一组边沿。两种模型分别使用各自的电气数据。3.6 V 为本次 AD 数字域筛选上限。绝对最大值不能当作工作范围。

## 同程序、同库、单参数对照

[程序指纹与数据库身份](../output/composition-modules/converter-choice/freeze.json)记录首个失败版本及修复版本。修复后 E7、E8、E9、R2 使用同一 Windows 程序 `b3c1a0575c64a1baa8d83a5ddb0c009bc2e091115f129ed5ae8630769a0eaf9c`，库中 354 个 JSON 的集合摘要与修复前相同。E7 和 E8 的 `hardware_project` 参数只在 `Sensing.params.adc_choice` 上不同。

| 实际输出 | [AD7476ABRMZ](../output/composition-modules/converter-choice/explicitAD/package/) | [ADS7866IDBVR](../output/composition-modules/converter-choice/explicitTI/package/) |
|---|---|---|
| 封装和不连接脚 | RM-8，4、5 | DBV0006A，无 |
| 读、时钟、片选脚 | 2、6、3 | 5、4、6 |
| 每颗去耦 | C2012X7R1E105K125AB | C0805C104K5RACTU |
| 时钟和有效采样边沿 | 10 MHz，下降沿 5 至 16 | 2.5 MHz，上升沿 4 至 15 |
| 主机输出低电平静态裕量 | **0 V** | 0.4 V |
| 板前建立 / 保持时间裕量 | 22.995 / 4.5 ns | 14.983 / 161.983 ns |
| 端子 / 线段 / 过孔 | 187 / 383 / 81 | 183 / 397 / 81 |
| 热筛选细网格最高温升 | 20.738 K | 21.630 K |

每套包含三页可编辑原理图 `schematic.json`、`design.json` 中的 `schematic.nets`、`board` 和 `routes`、装配图以及 14 个 CAM 目录文件，含物料、贴片、Gerber、钻孔、工艺和清单。49 个器件、31 网、0 开路。原理图保留 `held`。独立回读从文件验证 M09 至 M11、L2、几何和 CAM，每套拒绝 24 个制造篡改。另对声明、实物料、NC、封装焊盘、电平和时序分别拒绝 20 和 19 种篡改。热结果只核对输入、记录与一致性，未独立求解。

## 事故、变更与回滚

1. [首个 AD 包](../output/composition-modules/converter-choice/missing-index/) 的生成器返回 `review_only`，独立检查缺 `version`，M09、几何和 CAM 失败，M10、M11 未知。显式选基础件曾跳过索引。生成端补回版本和 SHA-256，独立门槛不变。重新生成后，只有 `design.json`、`source.json` 和收据变化，14 个 CAM 文件完全相同。旧包仍失败。TI 对照组前后 25 个文件相同。
2. [E9](../output/composition-modules/converter-choice/calls/E9.json) 打开 AD 项目，发送一个 `set`，预览后按预期修订提交。ACD1、ACD2、AU1、AU2 换料，7 条网络端子变化，22 份文件变化。自由布局只有 12/49 个器件位置和旋转保留，31 条网的布线记录都不同。严格 `keep_placement` 在 ACD1 换料时拒绝，未修改项目。
3. [独立回放](../output/composition-modules/converter-choice/calls/R2.json)在全新进程按相同父声明和步骤得到同一分支修订和收据。[分支的独立验收](../output/composition-modules/converter-choice/explicitTI/edit/independent.json)通过，除携带历史的收据外，24 个文件与直接求解相同。撤销后全部 25 个文件恢复，拒绝过期收据、错位摘要、未知位号和不完整料号。14 位与 250 kS/s 两个超限反例均无产物。
4. 开发证据不并入公开十题。主机边沿测试上限 8 ns，器件测试条件 5 ns。负载、驱动、启动、串扰、模拟回冲与噪声、CAN 外置终端、EMC 和温升均须工程复核。下一步在器件实测前先验证局部换料能否约束布局，再检查共享总线时序及回流。无实物和认证结论。

## 计量与复核

[成本](../output/composition-modules/converter-choice/cost.json)使用 o200k_base 计算紧凑工具参数和结构化结果，单独保留 RPC 传输量。两个程序阶段合计，检索与日常模型调用 30 次，输入 15,093 字节 / 5,311 Token，输出 75,087 字节 / 27,469 Token，服务时间合计 339.914 s。另有同输入基线 1 次、反例 7 次、详细审查 4 次、冷重放 1 次、下载 284 次。总计 327 次 `tools/call`。下载输出 2,753,450 Token 由客户端自动重组，不送入日常模型上下文。不同进程重叠，时间为请求耗时求和，不含模型思考、编译、分词和离线验收。没有模型账单测量。

按需读同一修订、四个器件、五条网络和五个文件摘要。只读 `select` 同时要求修订与收据，单组最多 8 项，长列表返回省略数。结果不替代独立复核。

| 读法 | 次数 | 输入字节 / Token | 输出字节 / Token | 服务耗时 |
|---|---:|---:|---:|---:|
| E7 完整收据与设计 | 6 | 1,700 / 686 | 189,676 / 69,084 | 4.11 ms |
| E7 按需 | 1 | 441 / 162 | 2,524 / 1,002 | 3.26 ms |
| E8 完整收据与设计 | 6 | 1,700 / 680 | 188,215 / 68,755 | 4.89 ms |
| E8 按需 | 1 | 441 / 161 | 2,513 / 995 | 2.03 ms |

按需结果字段只是完整文件的子集。原 CAN 板相同输入对照，前一程序和本轮修复前程序均为 602 / 688 Token，49.271 s 和 33.057 s。单次结果受调度影响，未认定加速。该修订的完整读取为 71,461 Token，初次按需读取为 978 Token，后续增加 NC 省略数。

```powershell
$root = "output/composition-modules/converter-choice"
python -B experiments/test_module_converter.py
python -B experiments/composition.py --audit "$root/explicitAD/package"
python -B experiments/composition.py --audit "$root/explicitTI/package"
python -B experiments/composition.py --audit-edit "$root/explicitTI"
python -B experiments/composition.py --audit "$root/missing-index/package"
```

最后一条应报告原始失败。逐份查看返回的 `checks`，不能只看命令退出码。原始 RPC 按会话本机留存，[提交的调用记录](../output/composition-modules/converter-choice/calls/)保存模型请求、受限来源证据和工具结果，[计量](../output/composition-modules/converter-choice/meters/)保留全部请求与响应摘要。生成时未导入参考板坐标、铜图形或外部 EDA 后端。
