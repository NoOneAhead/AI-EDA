# 安装孔与混合采集板

同一份 `hardware_project` 可把已有的 `mount` 实例与 MCU、ADC、CAN 相连的电路放在一起。孔的 x、y 参数以 µm 为单位，留空电气绑定。沿用模块库中的 3200 µm 非金属化孔、7000 µm 保护范围，两面禁止器件本体进入，孔壁到铜保留 1900 µm。几何约束直接参与摆放和布线。旧流程在编译数模组合前拒绝所有这类机械实例。

## 冻结与验收

[对照](../output/composition-modules/capture-mounts/before.json) `1eaa6aa70b74b7e5dd67c9ef086e14c59086c106bc19e4e2f350b7f4b6880cd2` 六次均报未绑定的物理模块。[新程序](../output/composition-modules/capture-mounts/freeze.json) `ff8ece6700ad336094e1c524d7d93906275d967b5dd48df296b0193358def07e` 使用相同的 354 份库文件。以下估算均为模型最大温升。

| 设计 | 层 | 孔 | 器件 | 网络 | 过孔 | 温升 K |
|---|---:|---:|---:|---:|---:|---:|
| [标准](../output/composition-modules/capture-mounts/standard/input.json) | 4 | 2 | 46 | 29 | 86 | 15.697 |
| 标准加孔 | 4 | 4 | 46 | 29 | 86 | 15.705 |
| [轻载](../output/composition-modules/capture-mounts/light/input.json) | 2 | 2 | 46 | 29 | 84 | 23.855 |
| 轻载加孔 | 2 | 4 | 46 | 29 | 84 | 23.855 |
| [CAN](../output/composition-modules/capture-mounts/plane/input.json) | 4 | 2 | 50 | 33 | 94 | 17.419 |
| CAN 外铜 70 µm | 4 | 2 | 50 | 33 | 85 | 14.308 |

- [六份直调与三次修改](../output/composition-modules/capture-mounts/summary.json) 的 L2、几何、CAM、M09、M10 和 M11 共 54 项通过。两次加孔只改变机械声明，铜线和电气原理图保持一致。改变外铜后重新布线。三次修改各自完成独立重建和回滚。[冷算](../output/composition-modules/capture-mounts/cold.json) 重现含收据的 153 份文件。
- 复用装配孔独立回读，比较库、展开后的实例、两面的禁止区、PCB 和钻孔文件。漏孔与误镀皆拒绝。另检验 7 项篡改。靠边和缩板导致孔越界的两项修改在直调、预览均拒绝。
- 仍保留驱动、电平、参考、噪声、时序、装配和实测缺口。所有数据只属开发实验，未调整冻结十题与既有失败。

## 铜厚和摆放的反例

[二层带 CAN](../output/composition-modules/capture-mounts/blocked/base/input.json) 在 35 µm 下网络连通，4 个工况的最高温升为 90.323 K。去孔、加孔和移动成对安装孔后实际铜线保持一致，最大温升相同。在同一铜图上固定孔、负载和总板厚，分别将双面铜改为 70 和 105 µm，四次 `rail_audit` 的最高温升为 79.755 和 75.957 K，均超过 30 K。仅作模型灵敏度分析，工艺仍为 UNKNOWN。

实际按二层 70 µm [重新布线](../output/composition-modules/capture-mounts/blocked/thick/reply.json) 时 CTX、NRST、VCC 未连通，不能给出温升。四层 70 µm 的结果也含重新布线的影响。另有[四通道加孔](../output/composition-modules/capture-mounts/blocked/quad/reply.json) 在当前搜索的六次摆放中均卡在 AJ1，不推断不存在可行解。五个失败设计均无交付，独立复核为 UNKNOWN。

## 成本

| 工作 | 调用 | 双向字节 | o200k_base Token | 秒 |
|---|---:|---:|---:|---:|
| 原程序拒绝 | 6 | 9176 | 3124 | 0.060 |
| 日常直调 | 6 | 16410 | 5594 | 122.260 |
| 详细冷算 | 6 | 153448 | 55729 | 118.382 |
| MCP 编辑与回滚 | 18 | 39096 | 13695 | 198.392 |
| 修改独立重建 | 3 | 8236 | 3052 | 147.437 |
| 越界直调 | 2 | 3293 | 1122 | 0.028 |
| 越界 MCP | 8 | 13163 | 4706 | 31.892 |
| 详细失败对照 | 5 | 2632147 | 1023622 | 156.848 |
| 固定铜图敏感性 | 4 | 361607 | 145019 | 1.288 |

直调和修改的独立复验另耗 14.512 与 10.512 秒。通用 Rust +47/−15，测试 +25，专用板型分支增量 0。Python 复核与实验 +336/−35。fmt、Clippy 通过，调试测试 917 项通过、1 项默认忽略。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/capture-mounts
```

重新生成使用 [module_mounts.capture_study](../experiments/module_mounts.py)，依次传入新目录、composition 模块、新程序和 `9526b522` 对照程序。
