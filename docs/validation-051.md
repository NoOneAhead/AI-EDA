# 0.51 工程复验和首板第 1 轮

[冻结合同](acceptance-v1.md) · [第 0 轮](first-board-050.md) · [十题原始运行](../output/v0.51.0/briefs/matrix.json) · [发布索引](../output/v0.51.0/validation.json)

旧入口完整通过仍为 0/10，1、5、6、11、12、15 失败，2、3、4、9 未知。五道盲题未揭盲。第 2 题另行审核恢复版，保留独立的失败结论，不与其他设计或叠层试验拼接。以下仅涉及软件和离线工程，生产、通电及认证均无证据。

## 第 2 题四层控制器

[工程包](../output/v0.51.0/carrier48/package/receipt.json) · [独立校核](../output/v0.51.0/carrier48/independent.json) · [局部修订及重放](../output/v0.51.0/branch48/mcu/summary.json) · [六组逐项账本](../output/v0.51.0/contract.json)

修订 `12d8eefcf5ecd123797651e1bf0ed2a92cdfc998376f8c0e57acf9f061f28c73` 包含 29 件、119 端子、27 个 NC，连通 18/18。独立校验从原文、板框、执行程序和文件摘要开始，检查 BOM、端子分区、图纸、制造回读和局部修改。错版、异线、漏 NC、换料和缺门槛五种反例均被拒绝。主动请求恢复仍是前置条件，通用入口按公共约束自行选解有待验证。当前缺口采用 [稳定编号](first-board-050.md)。

|类别|期初|转出或解决|转入或新增|期末|
|---|---:|---|---|---:|
|硬失败|3|M09 孔处理冲突消除，完整工艺仍未知|无|2|
|证据不足|8|M12 局部修改与回滚闭合|M09 转入，M14 新增|9|
|未支持|2|无|无|2|
|未闭合合计|13|1|1|13|

新增 M14 单列模拟去耦值及 VDD3 储能电容接入点。原有 M07 高角点超 42 Hz、M10 缺少板上方向与极性审查图。没有已通过项退化。M12 的复验限定于这次恢复修订，下一版自主修订须重新做。M01 和 M13 的缺口分别在自动入口和对同一完整请求的两次冷启动及预算复验。下一步在自动生成期间引入带来源的叠层、供电替换、局部加铜、装配标识和负载复核。

## 散热和工艺

[叠层筛选](stack-search-051.md) · [独立检查](stack-parts-051.md) · [限定工况](../output/v0.51.0/stack51/independent.json) · [反例](../output/v0.51.0/stack51/all-independent.json)

同一路由上，内外铜各 70 µm、表层介质 80 µm 的候选在 10 mA 控制器加 80 mA 外供下单点热源由 55.158 降至 29.954 K，分摊为 15.011 K。50 mA 分摊为 24.149 K。要求 50 mA 也做单点时，四个候选为 81.376、50.175、47.114、45.392 K，均超过 30 K，拒绝导出。独立检查分别拒绝 31 与 20 项变异。未证明实际工作电流上界、接触热分布及板厂对 2 oz 细间距和阻焊的支持。

[孔类型与覆盖](finish-051.md) · [七组回读](../output/v0.51.0/finish51.json) · [USB 热修订](usb-thermal-051.md) · [USB 几何校验](../output/v0.51.0/usb51/independent.json)

排针引脚为开放镀通孔，常规路由孔双面盖油，盘中孔填盖，机械非镀孔单列。对四组 RMII、混合采集、MCU 和叠层修订交叉检查。独立 USB 分支的九个填盖孔和铜厚调整降低分摊模型温升，单点 31.947 K、低换热边界 33.634 K 仍不满足。独立校验拒绝 18 项变异。初次隔离测试缺少 0.41 和 0.42 的历史输入，补齐只读副本后从头重跑。

## 回归与开销

[与 0.50 交替运行](../output/v0.51.0/paired.json) · [独立重建](../output/v0.51.0/rebuild.json) · [完整调度](../output/v0.51.0/release_schedule.json)

两个预算每版各跑三轮，每轮 35/35、6220/6220。时间为 35 板之和的中位数，工作集为采样峰值。并行编译和其他回归会影响测量，不能据此推断确定性加速。

|每网预算|搜索秒，旧 → 新|冷启动秒，旧 → 新|工作集字节，旧 → 新|
|---|---|---|---|
|1200|1.440 → 1.388|2.969 → 2.896|40386560 → 33325056|
|20000|2.248 → 2.233|3.653 → 3.683|40382464 → 33288192|

DDR 的 [73 组](../output/v0.51.0/augment/summary.json)接通 5872/8030，联合条件下最佳 99/110，整板通过 0/73。保留 1080 个采样条件、四组各 513 个动态故障和 G26 失效复验。未取得实物或认证证据。

调试与优化构建各通过 411 项，慢速消融另通过 1 项。Windows x64 程序 20,421,632 字节，比前一版增加 150,528 字节。独立重建有 23 字节不同，归一化时间戳和 CodeView GUID 后摘要相同，代码段原始摘要相同。六个工作进程上限下的任务调度耗时 1681.55 秒，最终汇总、独立账本、编译与包装分开计。

## 复跑

沿用 [0.50](validation-050.md) 环境，新增 AIEDA_050 指向 0.50 发行程序。AIEDA_EXE 与 AIEDA_PACKAGE_EXE 指向本次 Windows x64 程序。调度总并发 6，矩阵并发 4。使用未占用的输出目录。开发环境需独立的制造回读和数值检查依赖。

~~~powershell
python -B experiments/release_051.py all
python -B experiments/contract_051.py --results build/s51/results --out build/s51/results/contract.json
python -B experiments/paired_045.py --before $env:AIEDA_050 --current $env:AIEDA_EXE --out build/s51/results/paired.json
python -B experiments/pe_compare_046.py --shipping $env:AIEDA_EXE --rebuild build/s51/test-rebuild.exe --out build/s51/results/rebuild.json
python -B experiments/portable.py
~~~

先运行 cargo fmt --check、cargo clippy --all-targets --locked -- -D warnings、cargo test --locked、cargo test --release --locked 和 cargo test --locked legacy_gate_ablation -- --ignored。发布包的解压运行与隔离库检查另计。
