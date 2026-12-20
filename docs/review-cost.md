# MCP 设计修改的日常简报

后续的[短确认实验](short-confirm.md)保留相同的完整报告和操作顺序，允许对已预览的修改直接使用修订确认。下文保留当时的协议与计量。

公开十题正式 L3 维持 6/10，定向新增 0。L1、L2 各 9/10，L4 与原合同各 0/10，未分级 0。USB、BGA、综合板的制造证据缺口、DDR 的历史失败和[开发复验](ddr-readback.md)保留。这里仅对照两层、四层声明组合的编辑成本。下一步针对紧凑板实测封装、板边和装配空间约束。

## 调用

在同一个 MCP 会话里使用 `inspect` 的 `topic=hdi`。把完整的 [hardware_project 声明](../examples/composition/signal-access.json)传给 `review_open.package`。当有 `brief.instances` 并使用 `module_assembly` 时，打开、预览、确认和撤销默认返回简报。传入 `package.detail=true` 可让该会话一直返回完整报告。其余引擎与直接 CLI 工程交付保持原协议。

下例把探测面改为顶层，并把附加探测网络改为 IN 和 SLOW。先用打开时获得的修订，再直接调用返回的 `next`。预览不改当前修订，确认使用候选修订作 `expected`，确认后的 `next` 是一次撤销。验收完关闭会话。

```python
opened = call({"op": "review_open", "package": project})
step = {"from": opened["revision"], "changes": [
    {"op": "constrain", "access": {"face": "top", "nets": ["IN", "SLOW"]}}
]}
preview = call({"op": "review_move", "step": step, "preview": True})
assert preview["ok"] and preview["head"] == opened["revision"]
# 需要逐项差异时，在确认前读取
report = call(preview["more"])["report"]
assert report["impact"]["access"]
updated = call(preview["next"])
assert updated["committed"] and updated["revision"] == preview["revision"]
restored = call(updated["next"])
assert restored["receipt_sha256"] == opened["receipt_sha256"]
call({"op": "review_close", "revision": restored["revision"]})
```

- **产物**为内存中的评审修订。保留状态、修订、收据摘要、分支深度及适用的确认与复用标志。预览摘要列出 BOM、网络与文件变动数、改变的电气或接入参数名和走线是否相同。可用 `review_read` 读取已确认修订的文件、网络或按 `changes_from` 查差异。需要落盘时按原始工程和顺序修改调用 CLI `review_replay`，带预期修订和新输出目录。
- **独立复核**在运行时仍为 UNKNOWN。回读记录与工程修订绑定，完整制造验收、实物及认证仍需单独证据。
- **风险**保留 `risk`、未决项、约束违规与可用的故障诊断。电气简报保留直流输出、额定冲突和适用的 P70、端点、稳压器及探测数据。逐点幅相和完整差异按需读取。
- **后续操作**在有确认、撤销或诊断指令时放在 `next`，独立的详情查询放在 `more`。打开或恢复等没有先行操作时，`next` 直接给出详情查询。详情使用现有 `review_read`，同时核对当前修订和 `report_sha256`。失败时先查 `ok`、`rejection` 和 `diagnostic`，修正后重新预览。

详情只保留最近一次简报对应的完整报告。摘要覆盖内部报告的紧凑有序 JSON，不含外层计时和传输字段。重复读取和普通查询都不提交、不消耗候选。旧摘要不能读取已替换的报告，关闭清除会话。显式完整模式不产生这份临时报告。拒绝测试覆盖错误修订、错误摘要、空摘要、选择器混用、已提交、已撤销、关闭及重开后的陈旧查询。

[实验清单](../output/composition-modules/review-cost/freeze.json) · [程序对照与成本](../output/composition-modules/review-cost/summary.json) · [完整工程与复验](../output/composition-modules/review-cost/projects/summary.json) · [管道记录](../output/composition-modules/review-cost/wire) · [复验脚本](../experiments/module_review_cost.py)

## 同程序与同输入

|数据或程序|SHA-256|
|---|---|
|对照程序 `646ec2a4`|600c3cec063a4299242d37ded50ebf306b468bc659ef81249bfd18f04cd4681a|
|本次 Windows 优化构建|60e254c07f70ea285fa248cb10b41fd589892362de8a04fd1d5b4940bdb0c9df|
|共用 349 份 JSON 库数据|713fc65a9a01e0439083e6b664a6b7745a3954fc91114039354f008d46e725bf|

复用[信号接入实验](signal-access.md)的 50 份声明和 41 次修改。在加入[电阻额定依据](standard-dissipation.md)之后重新冻结两组可执行程序和相同的库文件。每份声明各自建立新的 MCP 进程，交替先后顺序，逐字节比较新旧请求，独立重新统计管道字节与 `o200k_base` Token。六次会话依次打开、预览、确认、读完整差异、撤销、关闭。五次会话仅省略读差异，单独实跑和计量。两者都完整核对父、子及回滚收据。

|调用路径|调用|输入 B / Token|输出 B / Token|秒|
|---|---:|---:|---:|---:|
|六次 · 旧程序|246|129,614 / 48,145|519,170 / 183,396|18.920|
|六次 · 默认简报|246|129,614 / 48,145|377,593 / 127,270|18.924|
|五次 · 旧程序|205|117,642 / 43,257|376,413 / 135,090|19.227|
|五次 · 默认简报|205|117,642 / 43,257|234,845 / 78,972|19.115|
|六次 · 显式完整|246|130,188 / 48,309|519,174 / 183,396|18.877|
|简报后读取四份详情及保护性反例|427|183,696 / 70,156|790,193 / 277,321|19.210|
|接入拒绝与详情|40|21,238 / 7,930|54,226 / 18,461|0.997|
|直接交付|50|81,901 / 30,227|77,435 / 26,413|16.350|
|详细冷算|50|82,601 / 30,427|1,589,332 / 612,708|15.183|
|修改冷算|41|77,901 / 29,330|57,193 / 22,174|23.086|

六次会话 41/41 组减少回复字节，合计减少 27.3%，回复 Token 减少 30.6%。其中预览从 55,503 降至 24,273，降幅 56.3%。五次会话回复 Token 减少 41.5%。表中时间使用管道实测，包含调度波动。显式完整与逐次展开额外计量，不能把可选详情的开销计作默认收益。所有原始请求、回复和计时按输入保存，可离线解压复算。

## 正反复验

全部 164 份按需读取的完整报告都与对照程序、显式完整模式一致，比较时排除计时与传输字段。50 份直接工程和 41 次修改均对同一修订独立核对 L2、几何、CAM、M09、M10、M11，共 546 项通过。冷算分别核对 1,076 与 882 个文件，独立复核用时另计 40.817 和 33.936 秒。8 个接入反例分别走直接和修改路径，并从简报取回拒绝详情，确认原修订未变。另在多支路工程上对旧报告、错误修订、重复读取和冲突选项等执行 17 次额外操作。

[第一版试验](../output/composition-modules/review-cost/pilot/freeze.json)在默认模式已节省回复 Token，但显式完整模式在确认时丢失了显示偏好。[原失败](../output/composition-modules/review-cost/pilot/failure.json)与重新抓取的管道都显示确认回执缺少 `design_sha256`，详细验收因此中止。偏好现在保存在会话中。复验对照首版的 50 份直接交付收据，内容均未改变。第一版的时间、成本及失败单列在 `summary.pilot`，不混入上表。

复用原编辑分支、声明、确认保护、冷算、差异、故障与独立回读。相对 `646ec2a4` 通用 Rust +192/−5，测试 +108/−0，板型专用 Rust 0。Python +575/−7。离线测试 859 项通过，历史消融按原设置忽略 1 项，Clippy 严格检查通过。尚未执行正式 Windows 发布门槛。

## 在项目根目录复验

第一条 Python 命令不需要开发二进制文件，按[已有验证环境](signal-access.md)安装独立回读和离线分词依赖。第二条用两份开发程序重跑到新目录。历史原型只在归档中复查。

```powershell
$env:PYTHONPATH = "build/gerberparser;build/em19/independent;experiments"
$env:OPENBLAS_NUM_THREADS = "1"
$env:OMP_NUM_THREADS = "1"
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/review-cost
python -B -c "from pathlib import Path as P; import composition as a, module_review_cost as m; print(m.study(P('build/review-repeat'),a,P('build/briefs/session.exe'),P('build/ratings/wire.exe')))"
```
