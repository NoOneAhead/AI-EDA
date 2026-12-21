# 外接支路与两层板重布

这是预先声明选用规则的开发回归。`experiments/composition.py --atlas` 经 Atlas MCP 读取数据，整板生成与冷算走离线程序，修改走工程 MCP。样本、器件和支路选择在[声明](../examples/composition/key/selection.json)中预设。双 MCP 现场设计另记。历史失败与冻结题成绩保持原样。

## 两种复位端口

同型号 B3U-1000P 的两个参考电路都通过 10 kΩ 接到电源。`siderakb/next-micro` 的按键 2 脚接复位，`migkapa/water-softener-controller` 的 1 脚接 EN，2 脚接地，信号上另有 1 µF。选用过程要求引脚、图纸分组、完整支路、源网名、阻容值和本地目录值一致。目标板重绑到 NRST，3.3 V 来自目标声明中的唯一显式入口。EN、复位语义和源板供电能力不能由网名推断。上电复位时间、开关抖动、漏电和串行链路仍需工程复核。

|两层版本|器件|网络|开路|独立几何、CAM、M09 至 M11|
|---|---:|---:|---:|---|
|面板|5|3|0|通过|
|控制器和差分接口|19|12|0|通过|
|交换开关引脚并增加滤波|20|12|0|通过|
|另加偏置|22|12|0|通过|

[重绑及平移记录](../output/atlas-link/ports/key.json)包含预览、提交、冷算、回滚和 46 个拒绝项。重绑保留 19 个原件位姿，增加 1 个电容。旧铜尝试两次仍有开路，求解器放开保留条件后重布 11 网，217 段中只保住 65 段。自由摆放移动 2 件，保住 79 段。这个例子的保位没有增加旧铜复用率。另一次只移动 R1，重布 NRST 和 VCC。

## 失败与通用修复

- 同一个 19 件声明只换开关与上拉电阻的标识。旧程序 12 组中有 3 组 GND 开路。两层普通扩展反复卡在同一棵树时，改用同等优先级中最靠近已接旁路焊盘群的表贴端点重试。平面和通孔规则保留，共用 350,000 次扩展上限。新版 12 组均有产物，3 组使用备选端点，各 262,514 次扩展。其余各 169,336 次。这是标识扰动实验，未对 12 组逐一作独立制造验收。
- 中间版本能连通新滤波板，独立 M09 仍为 `UNKNOWN / SAME_NET_VOID_REVIEW`。修复后装配检查可在同网过孔与走线之间发现狭缝，从孔所在面的入线尝试交换相邻步序。铜、探点和 CAM 重新核验。[历史记录](../output/atlas-link/ports/history.json)保留新旧结果。
- 没有板名、位号、固定器件坐标或固定走线分支。选用声明和拒绝控制放在实验层。通用内核改动在 `physical.rs`、`fanout.rs` 和 `seams/repair.rs`。

## 比较与复验

[同程序回归](../output/atlas-link/ports/session.json)跑完 18 个整板、13 个修改和 131 个拒绝控制。与上次保位实验的 39 份整包比较，38 份连同回执一致，剩下的偏置板增量重布因同网狭缝处理改变了 6 个文件和回执，原有 247 段仍保留 207 段。与本轮前次程序的 49 份整包、1,027 个文件条目及 49 份回执相比全部一致。见[逐包比较](../output/atlas-link/ports/checks.json)。

新按键组中 4 次索引选择共 265 / 3,014 Token，5 次证据读取消耗 270 / 8,081 Token。重绑的 6 次 MCP 往返合计 3,493 / 8,705 字节，1,306 / 3,122 Token，1.97 秒。整组耗时 20.11 秒。全部四组并行其他构建期间耗时 480.96 秒，原三组为 242.66 秒，输入和机器负载不同，无法据此判断提速。计量用 o200k_base，详细读回和冷算另列。

先按[保位实验](atlas-retention.md)生成三组 `build/retain-inputs`。选用相同的 Atlas 快照与有来源的原件缓存。新目录不得覆盖旧证据。

```powershell
python -B experiments/composition.py --exe $exe --out build/ports-new --atlas ../OpenHardwareAtlas --atlas-python ../OpenHardwareAtlas/.venv/Scripts/python.exe --atlas-input build/retain-inputs/twopole --atlas-input build/retain-inputs/sensing --atlas-input build/retain-inputs/atlas --atlas-input examples/composition/key
python -B experiments/composition.py --audit build/ports-new/key/filtered/package
python -B experiments/composition.py --audit-edit build/ports-new/key/filtered
```
