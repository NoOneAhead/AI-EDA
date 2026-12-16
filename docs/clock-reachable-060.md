# 历史时钟证据与当前实装审查

## 两条审查路径

[时钟回放](../experiments/clock_replay_057.py) 的无参数 `run()` 继续重放 v0.50 至 v0.56 的公开历史。各版的 validation.json 摘要、原题、失败、缺项和旧包检查不变。v0.56 的实装登记表为空，归档路径按原报告中的器件卡摘要重建当时登记表的精确字节，再比对登记表和整份源数据的固定摘要。只允许该历史输入使用这个分支。当前登记表将来增加资料时不会改写旧版结果。

`run(package, expected_receipt)` 按当前受审资料重算，即使传入的板号或源文件恰与历史归档相同。正式复核沿用 [controller_056.py](../experiments/controller_056.py) 从独立冷启动记录获取预期回执摘要的做法。回执覆盖包清单和源码数据。组件审查还要核对实际装配、CAM BOM、引脚、走线、供电、PVT、计数配置、器件摘要及绑定到该组合的唯一登记记录。这里的回执校验依赖调用方独立提供可信摘要，不提供数字签名或供应商身份认证。

有受审资料时，结果附来源、绑定摘要、区间摘要及登记表摘要。未提供预期回执时仍可单独检查，输出 `receipt_pinned=false`，不作为正式合同输入。当前分析只返回已复核的 M06、M07 和剩余项，不继承归档的整板成绩。

## 改动及边界

| 位置 | 检查 |
|---|---|
| [clock_semantics_057.py](../experiments/clock_semantics_057.py)、[clock_topology_057.py](../experiments/clock_topology_057.py) | 仅冻结历史记录要求为空且未决。当前包使用独立服务复核的实装状态、缺项、违规和来源，再读包验证身份一致 |
| [xtal_envelope_057.py](../experiments/xtal_envelope_057.py) | 读取已核实的 M06，晶体备选矩阵仍为条件估算，不能产生实装保证 |
| [clock_fitted_055.py](../experiments/clock_fitted_055.py) | 逐字段比对复算报告。M07 通过须有受审来源、M06 通过、目标服务率一致、零有限边沿短缺、无缺项或违规。FAIL 和 UNKNOWN 不得携带保证频率 |
| [clock_service_056.py](../experiments/clock_service_056.py)、[clock_replay_057.py](../experiments/clock_replay_057.py) | 区分缺失证据和已证违规，二者按顺序合并为板级未决列表。真实违规保留。篡改对照随原值选择不同值，支持原状态已通过、残差为零及列表为空 |

当前 F072 的原生计数、有限边沿、绝对周期及服务保证判据不变。外部主机的条件窗口、晶体额定值、典型启动时间及板级寄生压力仍不能证明安装后保证。详见[晶体适用域](clock-applicability-060.md)及[同步计数复核](clock-joint-060.md)。

## 复验

从仓库根目录运行。示例使用与 v0.59 回归冷包同一回执的 v0.58 公开包。选择其他工作包时同步提供对应的受信回执摘要。测试不会修改包、登记表或历史数据。

```powershell
$p = 'output/v0.58.0/project58/cold/initial/package'
$h = 'eadc427243572b709357873d0afee3127aaa7b24e1399ba2212e51424b4aab39'
python -B experiments/test_clock_reachable_060.py --package $p --expect-receipt $h
python -B experiments/test_clock_applicability_060.py --package $p --expect-receipt $h
```

[test_clock_reachable_060.py](../experiments/test_clock_reachable_060.py) 仅在测试进程的内存中替换受审输入字节及相应测试摘要，执行原有独立重算、状态投影与回放。测试覆盖资料不全、晶体资料完整、晶体耗散越界、总线时序违规四种合成输入。每种重放均经过 25 项集成控制和 22 项服务控制，另核对 24 项负控。合成记录不能进入工程或供应商资料库。M07 的通过分支仅做无板件的投影函数单元测试，没有构造本板的合格时钟。结束时再用未替换的真实输入重放并逐字段比对。

真实冷包修订 `85b73d59` 的登记表为空，M06、M07 和实物验证均为 UNKNOWN。有限边沿模型距目标约 23,331.16 Hz。该差额只说明当前模型的覆盖缺口。
