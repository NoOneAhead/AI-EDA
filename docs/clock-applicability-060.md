# 实装晶体的工作范围核验

## 判定变化

过去，任何正的 `load_pf` 与看似合格的频率、增益、功耗放在同一条受审记录内就能跨过 M06 的负载检查。这不能证明后面三项适用于该负载。新检查要求三项各自覆盖完整的实装负载，同时验证整条记录所用的晶体、电容、工作温度、供电及器件参数。准入只适用于现有的等标称双电容模型。左右电容可分别有不同的适用范围。其他拓扑需要单独审查。

仍使用编译时固定的 [ClockSources/1](../library/timing/fitted_clock.json) 和 Python 固定摘要。每条记录须绑定同一板、走线、晶体、主控、两颗电容、条件、器件卡版本及计数器。受审类型限 `manufacturer_guarantee` 和 `validated_interval_model`，范围为 `installed_pvt_self_clocked`。同一绑定不得有多条记录，不得拼接来源。来源要列出网址、定位和摘要。自动检查能验证已审核内容的身份与数值覆盖，原文真实性、模型物理有效性和误差预算仍需要在登记前审核。输入请求或结果自报没有登记权限。

## 受审字段

沿用 `bounds` 下的三个数值 `[下界, 上界, 绝对误差]`。实装输出的区间向外扩张。来源适用域向内收缩为 `[下界+误差, 上界−误差]`。Rust 用 TwoSum 残差向保守方向取整，Python 对读入的二进制浮点值做精确有理数比较。边界误差再小也不能由舍入消失。资料录入还应把十进制转换误差计入预算。区间颠倒、非有限数、负误差拒收。适用域收缩为空或不能覆盖时保留 UNKNOWN。温度可为负，其余适用域不得包含负物理量。

| 字段 | 复核方法 |
|---|---|
| `rated_load_pf` | 唯一额定负载点，要求两端均等于该晶体卡的 CL，误差为零。仅标识选型基准，不从中推断允许偏差 |
| `pvt_ambient_c`、`pvt_rail_v` | 覆盖条件中的温度及电源区间，工作温度还须落在晶体额定范围内 |
| `pvt_input_shunt_pf`、`pvt_output_shunt_pf` | 输入、输出两侧分别覆盖实装电容在选型参考条件下的原始公差及温漂范围。Python 用已绑定的物料卡重算并核对实装行 |
| `pvt_esr_ohm`、`pvt_c0_pf` | 目前只知原厂给出的上界，覆盖从非负极限到该上界，不假设存在更有利的下界 |
| `load_pf`、`mounted_hz`、`startup_gain`、`drive_uw` | 受审的实装负载、频率、大信号起振增益、晶体耗散区间。频率须在原有筛查范围内，增益下限严格大于原阈值，耗散非负且上限为正、不得超过原厂上限 |
| `frequency_load_pf`、`startup_load_pf`、`drive_load_pf` | 频率、启动、耗散各自适用的 CL 范围，三个收缩后区间都须包含向外扩张后的实装 `load_pf` |
| `startup_hz`、`drive_hz` | 启动及耗散适用的工作频率，各自覆盖扩张后的 `mounted_hz` |

所有适用域均表示同一组合下的联合保证。若保证仅在特定典型温度、单一电压或标称负载下成立，不能外推。实装负载须来自受审资料，需考虑实际频率、偏置、引脚、互容、杂散和器差。程序没有据此求得实装负载，也不把 Level 1 电容估值当作合格区间。

缺证分别写入 `oscillator_pvt_context`、`frequency_load_domain`、`startup_load_frequency_domain`、`drive_load_frequency_domain`。缺少驱动适用域时不能给出正向的 `drive_limit_verified`。已经发现的超耗散、低增益仍保留 FAIL。原计数器和引脚服务判据全部保留，M06 未决时 M07 不得获得保证频率。空登记表不增加字段或缺项，实测状态仍独立为 UNKNOWN。

## 公开第 2 题的证据

以下为受信 v0.58 公开归档和 v0.59 回归冷包的同一修订 `85b73d59`。用本地固定版本的 [晶体与电容卡](../library/hse/parts.json) 及 [主控卡](../library/timing/STM32F072C8T6.json) 核查。

- [Abracon ABM7-8.000MHZ-D2Y-T](https://abracon.com/parametric/crystals/ABM7-8.000MHZ-D2Y-T) 额定 8 MHz、CL 18 pF、ESR 上限 100 Ω、温度 −40 至 85 °C。[ABM7 Rev T](https://abracon.com/Resonators/ABM7.pdf) 系列卡给出 C0 上限 7 pF、驱动上限 100 µW。±20 ppm 初始、±30 ppm 温稳及首年 ±5 ppm 的相加值只沿用为筛查压力，老化条件为 25±3 °C。没有据此证明任意实装负载和整个工作温度的频率。
- [ST DS9826 Rev 6](https://www.st.com/resource/en/datasheet/stm32f072c8.pdf) 主控 HSE 额定范围 4 至 32 MHz，最小跨导 10 mA/V。标称等负载近似增益约 15.83，2 ms 为典型启动时间。主控启动供电电流不能给出晶体支路的稳态耗散。
- [KEMET C0805C150F5GACTU](https://search.kemet.com/component-documentation/download/specsheet/C0805C150F5GACTU) 两侧均为 15 pF、±1%、30 ppm/K。按选型参考条件和 0 至 75 °C 复算约 14.827725 至 15.172725 pF。温漂数据参考 1 MHz、0 V DC、1 Vrms，仍缺实装 8 MHz 下的证据。板上供电条件为 3.201 至 3.399 V。
- 板级相对锚点模型给出约 18.220932 至 18.393433 pF 的条件估算。该区间不能替代实装保证，也不能据此判定设计硬失败。登记表为空，M06、M07、硬件实测保持 UNKNOWN。

## 复验

从仓库根目录运行，回执摘要应由受信生成流程独立取得。更换包时同时更换路径和受信摘要。测试不写登记表。

```powershell
$p = 'output/v0.58.0/project58/cold/initial/package'
$h = 'eadc427243572b709357873d0afee3127aaa7b24e1399ba2212e51424b4aab39'
python -B experiments/test_clock_applicability_060.py --package $p --expect-receipt $h
python -B experiments/test_clock_joint_060.py --package $p --expect-receipt $h
python -B experiments/clock_fitted_055.py --package $p --mutate
```

新测试在内存中构造数值样例，覆盖项逐一删除、边界误差、不同工况、资料拼接、伪造报告和独立硬失败。正例的工作范围只用于检验比较方向，不是本板或任何在售物料的保证。实际状态由原包、冻结登记表及独立复算确定。
