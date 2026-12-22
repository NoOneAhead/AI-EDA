# PCB 现场与三维回放

预览是可选的本机观察工具。它从已生成的板图或内核事件读取几何，未启用时不写文件。浏览器与设计进程互相独立，预览不修改设计，不需要外部网络、模型密钥或额外的渲染引擎。

## 查看已有设计

用浏览器打开 [pcb_live.html](../experiments/pcb_live.html)，拖入交付目录里的 `design.json`。一份文件按成板的器件和线段顺序播放演示，多份文件按加载顺序比较修订。演示顺序不代表求解过程。位号和料号来自板图。拖动旋转，右键平移，滚轮缩放，点击器件查阅位置、封装和网络。可切换正反面、展开层间距、筛选单层或高亮单网。橙色表示新加或变化，红色虚线标出旧位置或撤去的线段。

## 观察新设计

在源码仓库根目录运行。实时事件需要包含本次修改的内核，旧 v0.74.0 便携包可提供成板文件。双击根目录的 `PCB-Preview.cmd` 可替代第一行 Python 命令。

```powershell
python -B experiments/pcb_live.py --open
```

观察服务只监听本机 127.0.0.1，默认端口 8774。关闭服务用 Ctrl+C。另开终端，从仓库根目录执行。输出路径须未被占用。

```powershell
cargo build --locked --bin aieda
$env:AIEDA_PREVIEW_DIR = (Resolve-Path build/pcb-live).Path
.\target\debug\aieda.exe hdi examples/composition/dense-filter.json --out build/live-filter-01
```

在支持 stdio 的 AI 客户端中，把同一个环境变量传给 AI-EDA 的 MCP 子进程，重新启动该进程。中间件配置不变。按实际路径修改以下示例。

```json
{
  "mcpServers": {
    "aieda": {
      "command": "E:/Project/AI-EDA/target/debug/aieda.exe",
      "args": ["mcp"],
      "cwd": "E:/Project/AI-EDA",
      "env": {"AIEDA_PREVIEW_DIR": "E:/Project/AI-EDA/build/pcb-live"}
    }
  }
}
```

观察目录应事先存在，使用单独的本机绝对路径，不能用交付目录。每个设计进程使用独立目录，多窗口用不同的 `--dir` 和 `--port`。取消环境变量并重启内核可关闭输出。快照包含实际电路数据，保留在本地；分享回放前检查内容。

## 事件与限制

- 支持通用摆放搜索、扇出和部分布线求解路径的中间候选，以及工程生成、打开、预览、提交、拒绝和回滚。候选会随搜索失败和重新尝试而改变。尚未接入的专用求解路径可能只显示最终板图。无可用板图的错误以 CLI 或 MCP 返回的诊断为准。
- 中间帧按约 45 ms 采样，页面约每 320 ms 查询一次，最多保留 160 个快照槽。写盘会产生额外耗时。快速变化或重启进程可能覆盖旧帧。要保存本轮过程，请在下一轮前导出。只看关键节点时选「仅修订」。回放可暂停、逐帧查看、拖动时间轴和调速。
- 器件按封装外形和高度简化为立体包络，排针和焊盘做近似展示。按板图绘制走线、过孔和非金属化孔。未重建真实器件模型、完整平面填铜或阻焊。预览不提供机械干涉、工艺合格或电气性能证明。

## 导出和测试

导出为可离线打开的单文件 HTML，目标必须是新文件。

```powershell
python -B experiments/pcb_live.py --export build/live-session.html
python -B experiments/pcb_live.py --design build/live-filter-01/design.json --export build/live-board.html
python -B experiments/test_pcb_live.py
```
