"""Regenerate tables directly from measured samples, without interpolation."""

from pathlib import Path

from component21 import read

BASE = Path("output/v0.21.0/performance")


def run():
    datasets = sorted(
        (read(f) for f in BASE.glob("*.json")), key=lambda d: (d["group"], d["count"])
    )
    lines = [
        """# v0.21 · 索引与 MCP 实测

Windows 11 x64、Core i5-12600KF、16 逻辑处理器、Rust 1.100.1 release、Python 3.13.3。使用 [bench_021.py](../experiments/bench_021.py) 在单独进程逐档构建临时库。每项查询通过同一个常驻 MCP 子进程连续调用 17 次，包含序列化和管道往返。P95 为最近秩法，因此 17 次时等于最大值。每档仅一次构建、一次启动及一次写入，受磁盘缓存、杀毒和同期其他工作负载影响，不应按时间比例外推。

A 为真实器件投影，1061 是扩充过程中的快照，作为历史样本保留。B 使用有原厂依据的 E96 及 0402、2010、2512 编码组合，只用来测试系列规则，未声称可采购。C 是单数值属性、全文索引和单电阻模型的合成薄记录，独立存放于 build。真实库不足一万，系列样本限 1440，均未补齐缺少的规模。只有 C 覆盖百万级。未为 B 和 C 编造曲线。

## 构建

以秒计入库与索引时间，毫秒计一次附加记录提交与 MCP 启动，峰值工作集为 MiB。入库时间从建表到导入事务提交，A 是已编译对象的数据库复制，未包含 PDF 解析。索引时间包含索引创建和计数。总耗时包括临时写入、回撤及文件摘要。单写时间仅含事务和附加索引，不包含审查与全文件重新取摘要。构建和查询分别读取进程峰值工作集。

| 样本及记录 | 文件 B | 入库 s | 建索引 s | 总 s | 单写 ms | 启动 ms | 构建峰值 | 查询峰值 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|"""
    ]
    for d in datasets:
        name = d["group"] + str(d["count"])
        lines.append(
            f"| [{name}](../{BASE.as_posix()}/{name}.json) | {d['bytes']:,} | {d['import_s']:.3f} | {d['index_s']:.3f} | {d['total_sealed_s']:.3f} | {d['increment_commit_ms']:.2f} | {d['startup_ms']:.2f} | {d['peak_build_bytes'] / 2**20:.2f} | {d['peak_query_bytes'] / 2**20:.2f} |"
        )
    lines.append("""
## 常驻查询

exact 为 inspect，load 为指定模型字段，multi 选电阻类别、1 至 1.2 kΩ、最多三条，substitution 为替代初筛，curve 是 TLV755P 在 250 mA 下的压差。A 的 compact 用 search 精确查同一含 38 条曲线的料号，single 以普通单件对照。各次原始收发长度和查询对象见表中样本链接。

| 样本 | 请求 | P50 ms | P95 / 最差 ms | 服务端 P50 µs | 输入 B | 最大输出 B |
|---|---|---:|---:|---:|---:|---:|""")
    for d in datasets:
        for k, r in d["mcp"].items():
            assert (
                len(r["runs"]) == 17
                and r["p95_ms"] == r["worst_ms"]
                and all(a["ok"] for a in r["runs"])
            )
            lines.append(
                f"| {d['group']}{d['count']} | {k} | {r['p50_ms']:.4f} | {r['p95_ms']:.4f} | {r['server_us']} | {r['input_bytes']} | {r['response_bytes']} |"
            )
    lines.append("""
## 如何选择

按精确料号定位时优先使用 search 或指定 field。A1068 的 compact 为 458 B，普通 Buck 的 inspect 为 929 B。带 38 条曲线目录的 inspect 达 8148 B，超过 2 KiB 目标。只读取单个曲线值返回 798 B。曲线点与 PDF 没有常驻进程。多条件测试限制返回条数，不能代表宽泛 Pareto 或复杂 FTS 的最坏时间。

正式索引是 12,611,584 B，测试投影有插入、回撤与页分配差异。Windows x64 主程序从 v0.20 的 8,808,960 B 增至 10,615,296 B，包含新原生模块和 SQLite。各档数据使用同一可执行文件，没有将百万行编入程序。记录数增长仍会增加磁盘、全库审计及重建代价。

运行 `python experiments/bench_021.py A 1068` 可单独重测指定组与规模。省略两项参数会重测完整组，C 的百万档需要约 1.15 GB 数据空间，另预留创建索引和临时文件的空间。不要沿用旧的性能数字替代新硬件测量。""")
    Path("docs/performance-021.md").write_bytes(("\n".join(lines) + "\n").encode())


if __name__ == "__main__":
    run()
