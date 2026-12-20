# 声明两组 SPI 采集

开发实验，使用原 `hardware_project`、MCP 修改及回滚。四个声明只指定模块、引脚关系和参数。没有输入器件坐标、预制走线或另开板型入口。完整输入见 [四路](../output/composition-modules/dual-spi/four/input.json)、[六路](../output/composition-modules/dual-spi/six/input.json)、[八路](../output/composition-modules/dual-spi/eight/input.json)、[重分组](../output/composition-modules/dual-spi/move/input.json)。冻结题成绩不变。

## 声明和局部修改

`spi_host` 选择 `=2.0.0`，声明两对 `SCLK/SDATA`、`SCLK2/SDATA2` 和独立片选向量 `CS`。每块 `sar_pair` 的时钟和数据须接到同一对，两个片选分别接到向量中的独立网络。两组各接 2 或 4 路，共用采样参数和参考源。原有单总线声明仍可用。

从四路到六路、六路到八路，每次扩展片选向量并加一个双通道模块。六路改分组只下发一项绑定，不指定 MCU 管脚。

```json
{"op":"bind","id":"sense3","ports":{"SCLK":"CLK_B","SDATA":"DATA_B"}}
```

|设计|SPI1 通道|SPI2 通道|件 / 网|最小帧间余量 ns|最高板温升 K|重连试探|
|---|---|---|---:|---:|---:|---:|
|four|1, 2|3, 4|60 / 39|9152.69|5.641|0|
|six|1, 2, 5, 6|3, 4|74 / 47|3944.90|6.995|2|
|eight|1, 2, 5, 6|3, 4, 7, 8|88 / 55|1341.01|5.828|11|
|move|3, 4, 5, 6|1, 2|74 / 47|3944.90|5.973|6|

两次加通道各影响 14 件、12 网。六路重分组 BOM 无变化，影响 6 网。内核重新安排 SPI1/2，CS1 和 CS3 的 PA4、PB12 对调。三次均重新布线，未宣称纯局部重布。各次提交、重放、回滚见同目录的 `edit/session.json`。

## 证据与限制

* [固定程序和声明摘要](../output/composition-modules/dual-spi/freeze.json) 为 `7a30980280b658897400270c2852742b36d633ffa4b51cd919654ace458284bc` 和四份输入摘要。354 个库 JSON 的集合摘要为 `4ccd025daf0c39c1d1aab3e594abb3b863a51fe13a464c966e5c2faecb6e72ef`。相同库下旧内核 `4741a6c8be4fbaf89f2d08b30339078d95b1b510e9380efa5a56f4acc9eecb52` 对四案都报 `E_HDI shared rails or select count`。
* [首次展开](../output/composition-modules/dual-spi/initial/frozen.json) 四路布通，M09 仍有同网空隙和铜率分母缺证。六路断 DATA_B、VREF，八路断 CS5、DATA_B、DEBUG_SWDIO、UART2_TX，重分组断 CS2、CS3、DATA_B。[恢复布线后](../output/composition-modules/dual-spi/reconnect/frozen.json) 四路通过，六路仍有封闭铜缝。保留原失败及 UNKNOWN。
* 四层重连按同一预算记录断网集、受阻网络、移开对象及续搜起点，跳过参考平面。工艺候选考虑平面接入过孔、同网封闭间隙与局部填充。独立检查比较同一初始布局、引脚和搜索消耗。最终四项直接交付、三项修改各通过 L2、几何、CAM、M09、M10、M11，详细冷算 108 文件一致。另一次开发构建 `6f3eb15942dd9247a592a73884daeeddac2469bbd6625d25d886e989819e197a` 的四套直接交付也与最终程序的 108 文件逐字节相同。
* 5 项反例在 CLI 和 MCP 都拒绝，含空组、单组超过四路、交叉接线、阻带不合要求和吞吐超限。八路每通道 20 kS/s 超过本声明时钟下的 19315.90 S/s 上限。60 项篡改独立拒绝。重建旧的 23 个组合，500 个文件中仅 load-direction 的评审和回执不同，最大温升差小于 5.89×10⁻⁸ K，修订一致。
* ADS7866 的两组时钟均为 2.5 MHz，按全板轮流采样，每通道 16 kS/s，不计并行吞吐。50 pF 测试负载扣除每个未选输出的 10 pF 及控制器典型 5 pF 后，每组两路、四路在计入 PCB 前分别余 35、15 pF。走线寄生、输入典型值的上界、动态精度、串扰、同步与实物未证。保留 `interleaved_only`、`application_unverified`。内核简报的独立复核状态仍为 UNKNOWN，复核程序另报同一修订结果。

## 成本与复验

`o200k_base` 双向合计。主机有并行任务，时间只作观测。旧程序拒绝和中间试验均没有完成同等工作。

|项目|调用|字节|Token|秒|
|---|---:|---:|---:|---:|
|旧程序拒绝|4|6796|2384|0.164|
|首次展开|4|9637|3349|309.923|
|恢复布线后|4|10383|3622|310.141|
|最终 CLI 简报|4|11953|4213|830.585|
|MCP 修改全过程|18|46596|16246|1067.500|
|详细冷算|4|311571|119612|431.372|
|修改冷重建|3|8756|3319|917.581|
|反例 CLI|5|9269|3206|0.297|
|反例 MCP|20|33465|11990|926.003|

直接交付和修改的独立复验分别另计 37.624、20.939 秒。全量重连成本仍高。复用硬件 IR、模块声明、时钟选项、ADC 模型、物理核与交付验证。共用 Rust +631/−102，其中包括 SPI 器件族的时序和复用检查，测试 +244/−4，样题专用逻辑 0。库 +125，Python +565/−18。格式、Clippy 及 901 项 Rust 测试通过，1 项忽略。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/dual-spi
```

用同一程序重新生成当前设计时，三个历史目录只读复用。历史程序和固定库摘要须与归档匹配。

```python
import sys
import shutil
from pathlib import Path
sys.path.insert(0, "experiments")
import composition as api, module_buses as lanes, module_ranges as ranges

root = Path("build/test-dual-spi")
exe = Path("target/release/aieda.exe")
cases, edits, misses = lanes.plan()
ranges.execute(root, api, exe, cases, edits, misses, spi_buses=True)
for phase in ("initial", "reconnect", "baseline"):
    shutil.copytree(Path("output/composition-modules/dual-spi") / phase, root / phase)
print(lanes.audit(root, api))
```
