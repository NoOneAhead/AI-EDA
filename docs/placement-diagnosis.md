# 摆放失败的简报

[旧简报](../output/composition-modules/placement-diagnosis/previous/q56x36/brief.json) 在没有生成候选板时仍尝试读取它，导致返回空值解析错误。[新简报](../output/composition-modules/placement-diagnosis/q56x36/brief.json) 在摆放阶段直接提供失败记录。复用 `hardware_project`，不增加入口。

`placement` 列出板框、非金属化孔数、几何停止和预算停止次数、输入摘要，以及一条代表性记录。记录来自求解器本身，含位号、料号、所在阶段、试探次数和该次搜索的窗口。记录存在边沿或旋转限制时也会带上。优先显示多次找不到几何候选的器件。搜索预算耗尽不代表物理上放不下。没有已摆放的候选时清空会话中的旧诊断，后续动作可用 `detail:true` 核对各次搜索，再通过 `size_mm` 等改动复验。

## 冻结对照

[程序和库](../output/composition-modules/placement-diagnosis/freeze.json) 由原 `547b68ad0c070735b57189df0c3c20590a03350589da089eb63775d70fd3506f` 到新 `72391f4e8160211fcf23f5d9fddc6e9660b5865075c24b56e092e6439dcc5dae`，库均为 354 份文件。固定四通道采集设计，仅改变板框。各组无安装孔。

| 板框 mm | 几何停止 | 预算停止 | 代表性记录 |
|---|---:|---:|---|
| 56 × 36 | 4 | 2 | AUB2，3 次 |
| 64 × 36 | 4 | 2 | AUB2，2 次 |
| 72 × 32 | 3 | 3 | J2，3 次 |
| 70 × 38 | 3 | 3 | J2，3 次 |
| 88 × 32 | 已摆放 | 已进入布线 | BOOT0、BOOT1、GND 未连接 |

对照详细记录的原始错误、试探次数和输入摘要。去掉计时和新增的停止记录后，五组原、新详细结果完全一致，均无文件交付。第五组保留已有的端口读取方式。[MCP 会话](../output/composition-modules/placement-diagnosis/session.json) 先读未布通板的端口，再解未摆放板，验证旧标识失效且没有伪造端口或热数据。

[88 × 52 mm](../output/composition-modules/placement-diagnosis/wider/quad/input.json) 在同一程序下交付 60 个器件、37 个网络，L2、几何、CAM、M09、M10、M11 通过。冷算 24 份文件一致，8 个工况估算最高 16.311 K。保留驱动、参考、噪声和时序等缺口，无实测，开发实验不计冻结十题。

## 成本

| 工作 | 调用 | 双向字节 | o200k_base Token | 秒 |
|---|---:|---:|---:|---:|
| 原程序五次简报 | 5 | 8236 | 2677 | 53.629 |
| 新程序五次简报 | 5 | 9962 | 3273 | 64.310 |
| 原程序五次详细 | 5 | 1408927 | 553944 | 51.683 |
| 新程序五次详细 | 5 | 1411721 | 554895 | 65.511 |
| 新程序 MCP | 5 | 9558 | 3195 | 61.205 |
| 放大板框后的直调 | 1 | 2825 | 956 | 66.903 |
| 详细冷算 | 1 | 25773 | 9222 | 66.851 |

四个未摆放输入每次简报平均多 149 Token，现可直接定位代表性器件。四份简报共 2720 Token，同一程序的详细输出连输入共 219122 Token。计时包括完整搜索，机器负载有变化，未显示提速。放大后的独立复验另耗 3.249 秒。通用 Rust +109/−4，测试 +37，专用板型分支增量 0，Python 编排和复验 +198。调试测试通过 923 项、1 项默认忽略，fmt、Clippy 通过。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/placement-diagnosis
```

重新生成使用 [module_diagnostics.study](../experiments/module_diagnostics.py) 传入新目录、composition 模块、新程序与对照程序。
