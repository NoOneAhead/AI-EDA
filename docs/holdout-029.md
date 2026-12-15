# v0.29 独立验收批次

依照 [验收合同](acceptance-v1.md) 登记十个[公开工程](../examples/acceptance/public.json)和五个[保留工程](../examples/acceptance/sealed.json)。保留工程编号为 7、8、10、13、14，全部按条件完整预登记。完整性表示设计输入足够明确，可行性及求解表现仍待验证。首轮必须保留全部五项，按 `10 × PASS ≥ 9 × 5` 判定，4/5 未达标。公开工程、压力测试和历史工程均单独计分。

登记时五项均为 UNKNOWN，尚未冻结程序、揭盲或执行。此处只记录封存和计分工具的验证结果。

## 日常检查

从仓库根目录用 Python 3 标准库执行。前两条可在干净检出中运行，第三条只供持有原文的验收方运行。

```powershell
python -B experiments/holdout_v1.py check
python -B experiments/holdout_v1.py self-test
python -B experiments/holdout_v1.py check --private
```

工具固定清单摘要，并核对合同、公开组、编号覆盖、完整性、预算和门槛。入库文本仅将 CRLF 转 LF 后计算 SHA-256。受保护原文、参数、求解程序、依赖及证据均按原始字节计算。自测使用独立临时目录和合成输入，覆盖缺失项、重复键、无效数值、输入或依赖变更、重复揭盲、证据替换、预算越界、分母漂移及重复记分。自测不调用求解器。

## 保管与揭盲

验收方负责保管本机 `build/holdout_v1/`，不得将该目录纳入提交、制品打包、缓存清理或研发检索。共享文件系统上的分工和摘要校验不提供密码学隔离，拥有写权限的人也能篡改本地记录。正式验收需由独立保管人控制原文和首次运行，另存可核对的冻结记录与首轮证据。原文丢失时只允许从可信副本按原摘要逐字节恢复。无法恢复则留存缺口，本批无法验收。禁止伪造原文、重算承诺、随机补题或从分母删除。

以下步骤会实际改变保管状态，仅由验收方在正式测评时依序执行。必须先固定求解器、运行环境、全部算法参数、依赖和种子。参数 JSON 含 `seed` 这个非负 64 位整数、字符串数组 `argv` 和相对参数文件目录的依赖文件名数组 `dependencies`。参数数组应各含一次独立的 `{input}` 与 `{output}` 占位符，其他配置与调用参数完整保存。由验收方检查实际执行使用同一配置，无随机性的程序用 0 并说明原因。

```powershell
python -B experiments/holdout_v1.py freeze --solver $solver --params $params
python -B experiments/holdout_v1.py reveal --solver $solver --params $params --confirm $freezeSha256
```

第一条生成一次性 `freeze.json`，绑定程序、参数、依赖、清单及计分脚本的摘要。保管人应独立保存打印的冻结摘要。第二条要求显式提供该摘要，经复核后将原文释放到 `opened/`。首次揭盲后禁止重新冻结、选种子或择优重跑。中断也要保存现场。工具不执行求解器、不强制操作系统资源上限，也无法验证是否遗漏了未申报的运行依赖。独立测评方需在外部记录按原参数运行的过程、资源和全部失败。

## 独立复核与首次计分

每题复核目录为 `$reports/<编号>/`，存放 `review.json` 和逐项证据。复核者应以实际设计、过程记录、原始测量和独立回读作出结论。计分脚本检查绑定、数值、覆盖和文件摘要，无法鉴定复核者身份、证据语义或工程模型的真实性。单独一份计分输出不能证明设计合格。

| `review.json` 顶层字段 | 通过所需条件 |
|---|---|
| `id`、`input_sha256`、`freeze_sha256`、`reviewer` | 编号、原文摘要、冻结记录摘要和独立复核人 |
| `status`、`software`、`offline_engineering` | 总体、软件和离线工程均为 PASS |
| `time_s`、`rss_mib`、`logical_cpus`、`manual_edits` | 逐工程实测，耗时、峰值内存和逻辑 CPU 数为正，分别不超过 1800 秒、8192 MiB、8，人工修改为零 |
| `required_nets`、`connected_nets` | 必连网络数为正且全部连通 |
| `electrical_required`、`electrical_verified` | 按硬约束逐条清点，要求数为正且全部验算有据 |
| `nc_errors`、`shorts`、`wrong_connections`、`erc_errors`、`drc_errors`、`unresolved_parts`、`electrical_failed`、`manual_routes`、`manual_coordinates` | 每项明确为整数 0 |
| `evidence` | 覆盖清单中 `thresholds.gates` 全部条目，以及题面 `constraints` 按顺序对应的 `constraint_1` 至 `constraint_N` |

每个证据键对应 `{"status":"PASS","sha256":"文件摘要"}`，原始证据保存在同目录下的 `<键>.bin`，可以是独立复核记录和支撑文件组成的归档。不同检查应有独立、非空、可追溯的证据。每条涉及多项指标的要求都要逐项给出角点、单位、误差和裕量。真实失败保留诊断、修复与复验记录，若无自然失败应另附真实失败回归的复核链，禁止凭空标记通过。运行证据覆盖合同约定的全部成本与性能字段，未采集的写未知。

只在独立复核完毕时运行首条命令。它将固定首轮成绩，缺交也会计入。第二条用于对照原件、首轮记录和归档证据重验。

```powershell
python -B experiments/holdout_v1.py score --solver $solver --params $params --reports $reports
python -B experiments/holdout_v1.py verify-score --solver $solver --params $params --reports $reports
```

明确的验算失败、错接、超预算等计 FAIL，超出能力记 UNSUPPORTED，未交、缺证、摘要不符等记 UNKNOWN。只有齐全且通过的复核包可计 PASS。生产、通电及认证始终单独列为 UNKNOWN。首轮结果保存至 `first-score.json`，后续只可作回归，盲测须另立新批次。计分命令退出码 0 表示达到本批比例，1 表示未达到，其他非零值表示操作被拒绝或校验异常。
