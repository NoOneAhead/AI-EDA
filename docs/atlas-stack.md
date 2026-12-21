# 同一原理图下的铜厚、介质、供电与工艺约束

本轮从[联调实验](atlas-link.md)的双通道采集板 `capture` 和加 CAN 的 `gateway` 出发。两块板均为 90 × 54 mm 四层。控制器、RS-485 接法和串口来自项目证据，ADC、CAN 和电源实现由本地模块库展开。没有拷贝来源板的布局或走线。24 个固定走线工况用于分析归因，另外做完整重布和工艺候选比较。每部分使用独立冻结的程序，分别记账。

## 铜厚能否解决温升

先固定几何。在已生成的叠层 37 上保留全部走线、过孔和负载，以 37 和 46 的铜厚、介质厚度作交叉实验。层厚单位为 µm，从顶层到背面。各列为第 3 号工况（从零开始）在 500、300、360 µm 三个网格的最大温升，单位 K。细网格中电源平面细分为 2，500 µm 网格的细分为 4。

| 铜厚 | 介质 | 库内条目 | 双路 | 双路加 CAN |
|---|---|---|---:|---:|
|70 / 35 / 35 / 70|93 / 130 / 93|37|18.569|26.713|
|70 / 70 / 70 / 70|93 / 130 / 93|仅敏感性|16.640|23.893|
|70 / 35 / 35 / 70|305 / 630 / 305|仅敏感性|27.783|38.543|
|70 / 70 / 70 / 70|305 / 630 / 305|46|25.640|35.583|

两块板在相同介质和走线下把内层铜从 35 增至 70 µm，峰值均下降。实际换用 46 还会增大介质厚度，此处抵消了内层厚铜的收益。交叉组合只隔离变量，未声明厂方可生产。参见[固定铜形的输入摘要与逐次输出](../output/atlas-link/stack/fixed-copper.json)和[24 次回放与 3 项拒绝](../output/atlas-link/stack/fixed-replay.json)。

[完整重布](../output/atlas-link/stack/rerouted.json)只改原始 `hardware_project` 请求中 `brief.copper_um`，复用原程序和 353 份库文件。双路板两种叠层的走线摘要一致，实算峰值同表。加 CAN 板的 46 方案触发自动修复，加宽 16 段走线、增加一个过孔，峰值从 35.583 降至 25.590 K。该结果包含走线变化。四次构建均通过独立图纸、几何、CAM 等六项复核，仍有热模型和供应商风险。

四次重布用时 211.63 秒，输入 / 输出 6,470 / 6,977 字节，2,312 / 2,246 Token。24 次 `rail_audit` 用时 210.84 秒，输入 / 输出 1,971,264 / 106,362 字节，783,672 / 40,801 Token。第二轮原生回放 303.47 秒。完整几何留给程序复验，日常查询只需要简报。

## 工艺前筛与候选排序

原 `stack_search` 在处理包含本地直连器件的模块清单时抛出 [E_MODEL missing module](../output/atlas-link/stack/first-failure.json)，尚未进入布线。`hardware_project` 先校验声明和引脚绑定，随后只从有版本的模块定义中查找支持 `external_rail` 的供电模块。保留原来的清单序号。回归用另一个电阻放在首位，同时验证接错端子仍拒绝。

两份输入复用既有请求。将 `spi_host` 的版本约束调整为 `=1.1.0`，允许外接负载共用或独立稳压。电源输入假设为 4.25 V，外载 80 mA，RS-485 负载为条件假设。每份输入声明 6 个供电与材料组合。先复核材料、钻孔径向裕量，再对可行候选布局布线，检查表面工艺、电热工况与细网格。按 `lower_rise` 选取温升较低的方案。默认温升上限 30 K，额外温升裕量要求 0 K。序号从 0 起，✗ 表示失败。

| 序号 | 外接供电 | 库内叠层 | 铜厚 µm | 双路峰值 K | 双路加 CAN 峰值 K |
|---:|---|---:|---|---:|---:|
|0|共用|35|35 / 35 / 35 / 35|19.774|28.544|
|1|共用|37|70 / 35 / 35 / 70|18.569|26.713|
|2|共用|46|70 / 70 / 70 / 70|25.640|**25.590**|
|3|独立|35|35 / 35 / 35 / 35|**15.405**|26.238|
|4|独立|37|70 / 35 / 35 / 70|15.798|26.641|
|5|独立|46|70 / 70 / 70 / 70|26.823|31.518 ✗|

双路选独立供电增加 4 个器件，得到 54 件、33 个网络和 196 个端子。带 CAN 选共用供电，共 54 件、36 个网络和 201 个端子。投影复核分别追溯到 17 个被选中的端子。外部供电和制造取舍由明确的设计目标决定，不能由有无 CAN 推断。

## 收紧加工裕量

仅在双路请求增加 `min_drill_margin_um:5`。条目 35 的径向裕量 1.789 µm，两种供电均在布局前排除，未生成板号。其余四项通过。选中独立稳压、外层 70 / 内层 35 µm 的条目 37，温升峰值从 15.405 K 增至 15.798 K，径向裕量增至 6.789 µm。[结果和成本](../output/atlas-link/stack/capture/drill-5.json)保留初次搜索中未被选中的同一候选作对照。再次将门槛设为 7 µm，[双路](../output/atlas-link/stack/capture/drill-7.json)和[加 CAN](../output/atlas-link/stack/gateway/drill-7.json)共 12 个候选均在布局前拒绝，分别耗时 0.0136 和 0.0147 秒，无包。两档均为主动施加的试验要求，尚未取得供应商承诺。

## 复核范围和成本

- 搜索用程序 SHA-256 为 `2dfea6c11f2b1779fb52854c50546424d3238a9e96756d1f5ceb555639495ce6`。额外铜厚实验沿用 [原冻结程序](../output/atlas-link/stack/fixed-copper.json)。两份叠层搜索均沿用单次 1,800 s、8 逻辑核、8 GiB 和零人工改板预算。
- [双路](../output/atlas-link/stack/capture/direct.json)和[加 CAN](../output/atlas-link/stack/gateway/direct.json)各 6 个候选逐个调用 `hardware_project`。重新核对每个板号、材料、样本、BOM、端子、布局及 CAM。入选项各有 25 份清单文件逐字节相同。搜索包额外记录 `stack.json`，回执随之变化。被筛掉的加 CAN 方案有可读图纸和 CAM，但 31.518 K 超限，仍判失败。仅查看 `review_only` 无法据此判断温升合格。
- 两个搜索结果各另做 8 份原生细网格回放和 8 项篡改检查。另从 CAM 重建铜形和钻孔，用独立稀疏求解复核第 3 号工况，复用原生焦耳热源。相同离散方式的峰值差均小于 0.000001 K。将铜面积采样由 8 提至 16、32 后，[双路](../output/atlas-link/stack/capture/cam-thermal.json)最大差 0.203 K，热点格不变。[加 CAN](../output/atlas-link/stack/gateway/cam-thermal.json)最大差 3.524 K，300 µm 网格热点格变化。仍缺独立电损耗、网格收敛与物理热验证。
- 表中是一次实测，使用 o200k_base。逐候选构建与其他研发工作存在并发，不作性能排名。独立读图另计，12 项合计 32.71 秒。焦耳热图和求解详情仅在程序间传递，勿直接放入大模型上下文。

|板与用途|次数|输入 / 输出字节|输入 / 输出 Token|耗时 s|
|---|---:|---:|---:|---:|
|[双路筛选](../output/atlas-link/stack/capture/brief.json)|1|1,864 / 2,302|643 / 713|418.095|
|[加 CAN 筛选](../output/atlas-link/stack/gateway/brief.json)|1|2,165 / 2,384|761 / 737|616.179|
|双路 5 µm 前筛和求解|1|1,888 / 2,265|651 / 692|294.949|
|双路独立构建|6|8,967 / 10,416|3,159 / 3,395|256.328|
|加 CAN 独立构建|6|10,773 / 11,416|3,867 / 3,682|512.732|
|双路细网格回放|8|691,444 / 37,052|275,056 / 14,194|64.984|
|加 CAN 细网格回放|8|692,240 / 37,377|275,072 / 14,241|137.308|
|双路导出热源并独立热解|3|259,353 / 5,781,082|103,164 / 3,399,981|54.809|
|加 CAN 导出热源并独立热解|3|259,647 / 5,768,620|103,170 / 3,397,012|108.922|

## 复现

使用[已有 Windows 构建和审查环境](atlas-link.md)。下面是单份搜索和独立复核。改用 [capture/input.json](../output/atlas-link/stack/capture/input.json) 和新的输出位置可复现双路板。

```powershell
& $exe hdi output/atlas-link/stack/gateway/input.json --out build/gateway-stack-new
python -B experiments/composition.py --audit build/gateway-stack-new
```

完整复核可在仓库根目录使用已有的 `module_trials` 和 `module_heat`。不要启用 Python 优化模式。运行前装好数值和 Gerber 解析依赖，指定新的输出位置。更换编译环境会改变程序摘要，录入和复查要使用同一个程序。

```powershell
@'
import sys
from pathlib import Path
sys.path.insert(0, 'experiments')
import composition as api
import hardware_037, module_trials as trials, module_heat
from common_024 import read, save
exe = Path(sys.argv[1])
src = Path("output/atlas-link/stack")
root = Path("build/stack-reproduction")
root.mkdir(parents=True)
lock = api.fingerprint(exe)
bpe = hardware_037.tokenizer()
for name in ("capture", "gateway"):
    req = read(src/name/"input.json")
    folder = root/name
    trials.run_stack(exe, folder, req, api, bpe, lock)
    trials.stack_audit(exe, root, name, api)
    trials.direct_options(exe, root, name, api, bpe)
    trials.compare_options(root, name, api)
    for pitch in (500,300,360):
        check = module_heat.crosscheck(exe,folder/"package",None,api,bpe,
                                       counts=(8,16,32),pitch=pitch)
        save(folder/f"cam-thermal-{pitch}.json", check)
    for margin in ([5,7] if name == "capture" else [7]):
        held = trials.run_stack(exe,root/(name+str(margin)),dict(req,min_drill_margin_um=margin),api,bpe,lock)
        assert (held.get("selected")==4 if margin==5 else not held.get("written"))
    first = read(src.parent/"requests"/(name+".json"))
    first["brief"]["copper_um"] = [70,35,35,70]
    reply, _ = api.measure(exe,first,root/(name+"35")/"package",bpe)
    assert reply["written"]
save(root/"fixed-copper.json",read(src/"fixed-copper.json"))
print(trials.replay_copper(exe,root))
assert lock == api.fingerprint(exe)
'@ | python -B - $exe
```

原始复验同时保留目录中的失败、UNKNOWN 和不同网格峰值。该实验为开发用例，不更改十题、盲题和 L3/L4 结论。
