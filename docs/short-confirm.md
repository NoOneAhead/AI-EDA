# 用同一修订直接确认模块修改

在 `inspect` 的 `topic=hdi` 会话中，按[原有的打开、预览、确认、撤销与关闭流程](review-cost.md)操作。预览简报仍然保留候选修订、风险、影响与报告索引。在 `ok` 为真，且当前会话保存了可复用的预览时，`next` 允许用下列形式确认。

```python
preview = call({"op": "review_move", "preview": True, "step": step})
if preview["ok"]:
    next_action = preview["next"]
    assert next_action["expected"] == preview["revision"]
    updated = call(next_action)
    assert updated["committed"] and updated["revision"] == preview["revision"]
```

`next.step` 可以是字符串 `"preview"`。客户端直接照发 `next`，不需要拼装声明。需要复核原始修改时，在确认前读取 `call(preview["more"])["report"]["next"]`，其中的完整命令仍可执行。完整报告模式与无法缓存的操作继续提供显式步骤。保存跨进程操作记录时仍需保留完整步骤，冷算使用原始声明和显式修改。

确认时重新检查父修订、预览的完整编码、依赖和交付收据。更换预览、被拒绝的设计、已确认、撤销或关闭都会让原来的目标失效。新的会话必须先生成自己的预览。修订绑定的是设计内容，不能用作身份认证或跨会话令牌。

## 对照

复用[测试接入实验](../output/composition-modules/review-cost/projects)的 41 次编辑和[多端负载](../output/composition-modules/loads)的 13 次编辑，分别用[冻结的两个程序](../output/composition-modules/short-confirm/freeze.json)运行。两个 Windows 开发程序使用同一套 349 个库文件和[开发构建参数](rail-screens.md)。本次程序 SHA-256 为 `2becc83dbf8479b8f96afa5c50ad5e953dd5c7911f32032b8905e7b9a73343c2`。

每项按顺序轮换三个进程的起始组。前两组五次请求逐字节相同，第三组只有第 3 次请求按新 `next` 变化。核对原始 JSON-RPC 字节、响应、详情摘要、父和子收据、影响、实际修改与撤销。去掉计时和预览的 `next.step` 编码后，三组的简报逐项相同。[归档](../output/composition-modules/short-confirm/summary.json)记录每次会话，Token 按 o200k_base 计入完整协议行。按进程实测往返时间，CPU、峰值和模型费用没有采集。

|模式|调用|请求 / 回复字节|请求 / 回复 Token|累计秒|
|---|---:|---:|---:|---:|
|原完整确认|270|159,566 / 318,102|59,309 / 107,384|38.363|
|新程序仍发相同完整确认|270|159,566 / 306,085|59,309 / 102,291|38.436|
|新程序照发短确认|270|148,873 / 306,094|54,618 / 102,306|38.126|
|另计详情和拒绝测试|23|9,608 / 32,971|3,602 / 11,476|1.302|

54 个预览回复共 33,909 → 28,810 Token，54 个确认请求 9,133 → 4,442。相同请求下全部 Token 减少 3.06%。照发短确认后，五步总计 166,693 → 156,924 Token，减少 5.86%，字节减少 4.75%。计时与其他本机工作重叠，不据此推算速度。首次对照因为手工构造的完整确认键序不同，逐字节断言失败。脚本按原返回顺序重建并重新跑完三组，未计入首次失败。

[拒绝试验](../output/composition-modules/short-confirm/guards/invalid.json.gz)包含无修订、错误修订、重复预览引用、对象伪装、重复确认、撤销后确认、候选被覆盖、设计被拒绝、关闭及重开，无一次误提交。只改通用修改流程，Rust 内核 +49/−4，测试 +34/−1，板型专用 0，Python 复核 +197/−4。定向 Rust 61 项与严格 Clippy 通过。L3 仍按公开组的同修订独立验收，未开启盲题，未增加实物证据。

沿用[验证环境](review-cost.md)，在同一归档的上级目录中选择未使用的新目录，分别执行回读或重新计量。运行时需要 `output/composition-modules` 下原实验提供的独立包和编辑记录。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/short-confirm
python -B -c "import sys, composition as api, module_confirm as m; from pathlib import Path; print(m.study(Path(sys.argv[1]), api, Path(sys.argv[2]), Path(sys.argv[3])))" output/composition-modules/short-new $exe $before
```
