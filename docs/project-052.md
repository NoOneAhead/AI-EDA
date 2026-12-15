# 四层控制器项目与证据交接

## 输入

在发行包根目录使用以下命令。目标目录请用未占用的路径。

~~~powershell
dist/aieda.exe hdi examples/acceptance/hardware-project.json --out build/controller
~~~

[请求](../examples/acceptance/hardware-project.json) 的 `op` 是 `hardware_project`。内层 `brief` 只收 `op=hardware_brief`、`stage=review`、中文 `text`、`layers`、`size_mm`。不接受恢复标志、手选器件方案或坐标。外层 `common` 包含板型、工艺、接口、温度、压降和预算等公共条件。`detail=true` 用于获取包含回执的完整响应。也可通过 MCP 的 `inspect` 调用，在 `topic=hdi` 内提交同一份 `query`。

本次接通的是现有受控词汇能编译的 MCU 族，时钟审查限定 8 MHz 晶体和 400 kHz 总线。其他拓扑继续使用原有入口。任意自然语言接口和制造条款仍不能自动编译，独立程序用冻结文本逐项审查。原生搜索依据时间预算停止扩展，完整进程时限、处理器亲和性和峰值工作集由外部冷启动程序核验，直接运行 CLI 不提供进程资源隔离。

## 搜索与复验

1. 从原文推导电路需求，按器件能力及复用组选择引脚。由真实端子分配旁路、复位、启动和外供。对比单路和分路稳压、上拉、保护串阻等组合。保留所有尝试及拒绝项。
2. 从[叠层记录](../library/laminate/choices.json)选择可行材料，按首层介质厚度排序。以单点耗散、总线电阻、触点保护作为电路排序依据。自动布局布线后分配探点，检查端子与连通，按实际走线重算晶体和电容。找到首个通过指定几何和电热筛查的修订即停止，未证明全局最优。
3. 按总注入功率挑选压力工况。依次试原铜、按热源邻近度扩宽与额外铜带。每次尝试重新检查连通、回流、线距及端子电压。要求 500 µm 分段和集中、250 与 200 µm 分段四种热解逐一通过。再次对所有声明工况作制造前复算。时钟失败可随审查包交付，不能由热筛查覆盖。
4. 回执的 `earlier_attempts` 记录供电筛选以及每次铜修订和热裕量。区分 `board` 几何键、`routes_sha256` 走线摘要、`revision` 交付修订及回执文件摘要。相同器件和位置可能对应不同铜，复核还需比对原文、程序、网表及工况。

`ok` 与 `written` 描述生成和写入。具体时序失败看 `signal_check.failures` 和各有符号裕量。原生 `qualified` 未授权生产。完整六组判定来自独立复验。

## 编辑和证据

打开同一请求用 `review_open` 的 `package`。在 `review_move.step` 内提交基于当前修订的 `from`、`budget` 和 `shifts`。每个移动包含 `id` 与二维 `delta_um`。先用 `preview=true` 查看变化，再移除预览标志提交。用 `review_read` 读取指定修订的文件，`review_undo` 恢复父修订，最后用 `review_close` 释放状态。`review_replay` 可在新进程重建原请求和移动链。示例程序见 [MCP 分支测试](../experiments/branch_048.py)。

交付目录包含 `request.json`、`design.json`、`source.json`、`review.json`、`schematic.json`、原理图分页、`assembly.json` 与 `assembly.svg`。制造目录包含 Gerber、钻孔、BOM、贴装坐标、工艺和文件清单。回执不在自身的摘要列表中，应另行记录其 SHA-256。

## 独立复跑

开发机使用已配置独立解析和科学计算依赖的仓库，执行如下命令。脚本按公开输入编号读取原文，编号不传入设计内核。输出须为新目录。

~~~powershell
python -B experiments/project_052.py --project 2 --exe $env:AIEDA_EXE --out build/controller-audit
python -B experiments/contract_052.py --manifest build/controller-audit/inputs.json --out build/controller-reaudit.json
~~~

第一次运行包含两个 Windows 冷进程、独立制造与电气回读、直流和热复算、时钟、分支、回滚及变异。第二条命令从已保存的输入复核，不再调用设计求解器。缺少必要证据或哈希不同会中止判定。旧的单独导出分数保存在原目录。新计分按预定原题整行替换，即使结果更差也保留。详见[本版记录](validation-052.md)。
