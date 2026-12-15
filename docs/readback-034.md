# ML23 制造与装配二次读回

`readback_034.py` 用 Gerbonara 1.6.3 和 Shapely 2.1.2 离线读取本轮四层矩形板。工具文件与回归均留在项目内。Gerbonara 与几何依赖只用于独立验证。主检查使用原始原理图的 `bom/nets/nc`、经摘要校验的器件档案、板框与工艺约束。无须 Rust 布线路径、引脚坐标缓存或原通过状态。旧检查器仅在可选对照阶段读取旧接口所需路径。

独立读取 BOM、贴片面、单位、旋转方向和原点。按原厂资料库的针脚顺序旋转铜面，区分 TSM 交错排针、USB-C 板边坐标、QFN 裸露焊盘钢网分窗和两款历史 HDI 封装。向量合成正负极性图形后按钻针外径去铜，孔环四向命中同一铜岛才跨层连接。焊盘和探针都必须在钻后铜中命中，电气图按原理图逐网验证断路、短路、孤岛及 NC。孔内走线拐点仅在异网间距分类时归入已经核验过的孔环。圆轮廓每象限 96 段，净距按原始中心线与半径计算。

额外检查覆盖固定 ML23 工艺与证据、ENIG 工序声明、贯穿钻文件与层跨、厚度与孔深、镀厚、孔环、钻孔纵横比、轮廓线宽及闭合、异网铜间距、阻焊桥与异网开窗、钻孔与阻焊套准、钢网开口和器件包络。钢网面积比按 125 µm 的条件场景计算。USB-C 的贴片原点为板边，和名义体中心相差 3325 µm，实际吸取点未知。双总线另有两只单独跳帽附件。未见独立极性丝印图层。工艺声明、引脚朝向和附件需求均不构成生产线确认。

测试性按双方约定的 250 µm 触头、60 µm 位置误差、750 µm 同面器件与开窗避让半径、同面 1500 µm 节距、异面至少 900 µm 与 1500 µm 板边距做二维筛查。覆铜和阻焊分别保留 64 和 75 µm 接触余量。排针可连接性单列，不抵扣专用测试点缺失。未验证夹具、Z 轴、接触力、工艺公差实测、导通或上电。

## 复现

在仓库根设定 Python 模块路径含 `build/gerberparser`、`build/em19/independent` 和 `experiments`。脚本的 `--design` 指制造文件对应完整 JSON，`--cam` 指文件目录，`--out` 为独立输出。对于 `power_access` 的结果，额外使用 `--schematic` 引用原始原理图响应。`--faults` 启用异常注入，`--compare-old` 同时复跑旧检查器，`--require-access` 令缺专用测试点返回 1。数据错误返回 2，限定检查通过返回 0，始终 `qualified=false`。

```powershell
$env:PYTHONPATH='build/gerberparser;build/em19/independent;experiments'
$reader='experiments/readback_034.py'
python $reader --design build/s34/results/access/usblaunch/result.json --schematic build/s34/results/access/usblaunch/source.json --cam build/s34/results/access/usblaunch/cam --out build/s34/results/recheck-launch.json --compare-old --require-access
python $reader --design build/s34/results/access/can485/result.json --schematic build/s34/results/access/can485/geometry-only-source.json --cam build/s34/results/access/can485/cam --out build/s34/results/recheck-bus.json --compare-old --require-access
```

## 开发记录

| 工程 | 网络 / NC / 钻孔 | 钻后铜岛 | 最小异网铜距 / 阻焊桥 | 专用测试点 |
|---|---|---|---|---|
| USB 原 4 mm | DP、DM 断开 | 无制造文件 | 不可评 | 不计入 |
| USB 8 mm 条件变体 | 15 / 17 / 39 | 148 | 150 / 80 µm | 0 → 3 |
| USB 新 4 mm | 15 / 17 / 42 | 156 | 150 / 80 µm | 0 → 3 |
| CAN 与 RS-485 | 14 / 3 / 29 | 104 | 150 / 135 µm | 0 → 3 |

原始 4 mm 分支记录 DP stub 4404 µm 超限，`power_access` 返回 `input_open` 且未出 CAM。新 4 mm 分支单列。初版 8 mm 条件变体的 VBUS 测试点到障碍仅有 751.329 µm。保留 750 µm 工装约束后，在搜索阶段额外保守避让 80 µm。重算的三组制造结果最小障碍净距均约 870.66 µm。USB 阻焊桥仍无工艺余量。

对所有文件级变异重新计算清单摘要，避免把摘要拦截计作几何识别。基础每板 20 项负例全部被第二读回器拒绝，其中旧版接受 12 项，包括审查标记、工序、孔深、孔环、工艺限制、CSV 表头与单位、外形光圈以及仅改原理图的冲突。带探针分支每板 23 项全拒，其中旧检查器接受 14 项，新增的两项为禁入区和超大触头，原接口未处理工装需求。上述数据仅覆盖本轮样本与指定故障。
