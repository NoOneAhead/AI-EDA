"""Static, offline component and PCB review with calibrated plot axes and evidence links."""

import re
from collections import defaultdict
from html import escape
from pathlib import Path

from component21 import SRC, read
from plots21 import inverse

OUTPUT = Path("output/v0.21.0")
CSS = """
*{box-sizing:border-box}body{margin:0;color:#172e43;background:#f1f4f6;font:15px/1.6 'Microsoft YaHei',sans-serif}
main,header>div{max-width:1176px;padding:30px 28px;margin:auto}header{background:#102a40;color:#e6f1f5}
header p{color:#c8d8e1;margin:0}small,.kicker{font:13px/1.8 Consolas,monospace;letter-spacing:1px;color:#08766d}
.kicker{color:#66d8bf}h1{font-size:clamp(25px,4vw,38px);line-height:1.3;margin:12px 0 10px}
h2{margin:34px 0 14px;font-size:22px}h3{margin:0 0 6px;font-size:17px}
section,details,.panel{background:#fff;border:1px solid #d7e1e6;border-radius:9px;padding:18px;overflow:auto}
.kpis,.pair{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(230px,100%),1fr));gap:13px}
b{display:block;font:600 31px/1.35 Consolas,monospace;color:#145963}.kpis span{color:#4a6172}
nav{display:flex;flex-wrap:wrap;gap:19px;margin-top:21px}
a{color:#006f74;text-decoration:underline;text-underline-offset:4px}nav a{color:#8ce6d7}a:hover{color:#b86a20}
.note{background:#fff6e8;border-left:4px solid #de8f38;padding:14px 17px;margin:18px 0}
table{white-space:nowrap;text-align:left;border-collapse:collapse;width:100%;font-size:14px}
th,td{padding:10px 12px;border-bottom:1px solid #e4ecef}th{font-weight:600;background:#f2f7f9;color:#405e70}
code,td:first-child{font-family:Consolas,monospace}tr:last-of-type td{border-bottom:none}
p{margin:8px 0 12px}details{margin:9px 0}summary{cursor:pointer;font-weight:bold}
img,svg{display:block;max-width:100%;height:auto}figure{margin:8px 0}figcaption{font-size:13px;color:#496273}
ul{padding-left:20px}footer{margin-top:25px;font-size:13px;overflow-wrap:anywhere}
"""


def table(labels, rows):
    return (
        "<table><thead><tr>"
        + "".join(f"<th>{x}</th>" for x in labels.split())
        + "</tr></thead><tbody>"
        + "".join(
            "<tr>" + "".join(f"<td>{x}</td>" for x in row) + "</tr>" for row in rows
        )
        + "</tbody></table>"
    )


def graph(curves):
    f = curves[0]
    chart = [
        '<svg viewBox="0 0 520 248" font-family="Consolas,monospace" font-size="12" fill="#47677b">'
    ]
    for i in range(5):
        x, y = 70 + i * 103, 203 - i * 43
        chart.append(f'<path d="M{x} 31v172 M70 {y}h412" stroke="#d5e0e6"/>')
        for j, (lo, hi) in enumerate(f["calibration"]):
            v = (
                lo * (hi / lo) ** (i / 4)
                if f["scale"][j] == "log"
                else lo + (hi - lo) * i / 4
            )
            chart.append(
                f'<text x="{62 if j else x}" y="{y + 4 if j else 222}" text-anchor="{"end" if j else "middle"}">{v:.3g}</text>'
            )
    chart.append(
        f'<text x="70" y="19">{escape(f["y_unit"])}</text><text x="482" y="241" text-anchor="end">{escape(f["x_unit"])}</text>'
    )
    legend = []
    for c, color in zip(
        curves, ["#077f78", "#cf5f2c", "#495ac4", "#b24275", "#54812d"], strict=False
    ):

        def norm(i, v):
            return inverse(v, c["calibration"][i], c["scale"][i])

        points = " ".join(
            f"{70 + 412 * norm(0, x):.3f},{203 - 172 * norm(1, y):.3f}"
            for x, y in c["points"]
        )
        chart.append(
            f'<polyline fill="none" stroke="{color}" stroke-width="1.9" points="{points}"/>'
        )
        legend.append(
            f'<span style="color:{color}">● {escape(c["condition"].split("; ")[-1])}</span>'
        )
    return "".join(chart) + "</svg><figcaption>" + "　".join(legend) + "</figcaption>"


def render():
    counts = read(OUTPUT / "coverage.json")
    parts = read(OUTPUT / "registration.json")
    results = read(OUTPUT / "verification.json")
    charts = defaultdict(list)
    for f in sorted(SRC.glob("curves*.json")):
        for r in read(f):
            charts[(r["mpn"], r["name"], r["evidence"]["figure"])].append(r)
    out = [
        '<!doctype html><html lang="zh-CN"><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>AI-EDA · 器件工程审查</title><style>'
        + CSS
        + '</style><header><div><div class="kicker">AI-EDA　 /　 0.21.0　　 COMPONENT REVIEW</div><h1>器件资格与工程复核</h1><p>从资料记录追踪到实际焊盘、热网格与制造文件。下列结果仅覆盖离线软件检查。</p><nav>'
    ]
    for anchor, label in [
        ("boards", "工程"),
        ("heat", "热网格"),
        ("library", "器件与符号"),
        ("curves", "典型曲线"),
        ("check", "资格与证据"),
    ]:
        out.append(f'<a href="#{anchor}">{label}</a>')
    out.append('</nav></div></header><main><div class="kpis">')
    for v, k in [
        (f"{counts['parts']:,}", f"{len(counts['makers'])} 家厂商 · 去重料号"),
        (counts["curves"], "典型曲线 · 3 个具体料号"),
        (f"{counts['holdout']['placements']} / 9", "未改 Rust 核心的新料试用"),
        (f"{results['passed']} / {results['total']}", "本版定向用例"),
    ]:
        out.append(f"<section><b>{v}</b><span>{k}</span></section>")
    out.append(
        '</div><p class="note">工程尚未放行。器件资格取决于具体模型和工况，7 份 CAM 独立回读均通过，所有板仍需工艺审查。未采购、打样或实测。</p><h2 id="boards">01　从器件记录到 PCB</h2><section>'
    )
    rows = []
    for name in results["boards"]:
        r = read(OUTPUT / name / "report.json")
        i = r["info"]
        m = r["manufacture"]
        rows.append(
            [
                f'<a href="{name}/report.json">{name}</a>',
                i["parts"],
                i["nets"],
                i["vias"],
                m["dft"]["accessible"],
                r["mechanical"]["counts"]["unknown"],
                f"{r['electrothermal']['metrics']['max_c']:.2f}",
                f'<a href="{name}/source.board">板源</a>　<a href="{name}/cam/manifest.json">CAM</a>',
            ]
        )
    out.append(table("工程 实例 网络 过孔 可达测试网 装配未知 板峰值/°C 证据", rows))
    out.append("""<p>表内为统一 500 μm 热网格的筛查结果。B/fixture 使用显式测试电流，通信动态和芯片结温未知。A/sensitive 的开关、反馈与自举测试点仅用于断电通断审查。</p><p class="note">原 B/ldo 在 5 V 工况的估算效率为 65.99%，未达到 80%。B/ldo4 是 4.00 至 4.10 V 独立输入情景。<a href="criteria.json">查看约束及电源扫描</a></p><a href="A/probes.json">测试点负载分析</a>　<a href="freeze/outcome.json">留出器件去向</a>　<a href="C/decisions.json">C7 两项替代均待审</a>　<a href="D/modules.json">六类工业模块阻断</a></section>
 <h2 id="heat">02　温度与离散误差</h2><div class="pair">""")
    for name, title in [("p06", "p06 降压板"), ("A", "32 通道板 A")]:
        rows = []
        for v in read(OUTPUT / f"thermal/{name}-sensitivity.json")["results"]:
            obs = v["observation"]
            rows.append(
                [
                    f"{v['thermal_um']} ×{v['refine']['factor']}",
                    v["raster_um"],
                    f"{v['metrics']['max_c']:.3f}",
                    f"{obs['square_c']:.3f}",
                    f"{obs['pad_c']:.3f}",
                ]
            )
        out.append(
            f"<section><h3>{title}</h3>"
            + table("网格/μm 铜/μm 峰值 2mm方区 焊盘", rows)
            + f'<p>温度单位为 °C，最后一行只改变铜栅格。</p><a href="thermal/{name}-sensitivity.json">残差与能量</a>　<a href="thermal/{name}.json">旧模型对照</a></section>'
        )
    out.append("""</div><p class="note">32 通道板 A 在另一组网格中，焊盘温差达到 0.83 K，超过 0.5 K 阈值。<a href="thermal/A-confirm.json">查看独立复核</a>。封装本体和结温保留未知。</p>
 <h2 id="library">03　符号与接触面</h2><section><div class="pair"><img alt="同步降压芯片逻辑分组" src="components/LMR54410DBVR/logic-1.svg"><img alt="同步降压芯片焊盘与参考坐标" src="components/LMR54410DBVR/top.svg"></div>""")
    out.append(
        f'<p>对照 {len(parts["checks"])} 个实例的 {parts["terminals"]} 个物理端点。蓝色虚线来自独立标注的参考坐标，坐标来源见<a href="registration.json">放置复核</a>。底视图展示镜像方向，未验证底面贴装。</p>'
    )
    rows = []
    for m in parts["parts"]:
        folder = OUTPUT / "components" / m

        def link(name, t):
            return (
                f'<a href="components/{escape(m)}/{name}">{t}</a>'
                if (folder / name).is_file()
                else "—"
            )

        sheets = read(folder / "logic.json")["sheets"]
        rows.append(
            [
                link("logic.json", escape(m)),
                "　".join(
                    link(f"logic-{n + 1}.svg", n + 1) for n in range(len(sheets))
                ),
                link("top.svg", "顶视"),
                link("bottom.svg", "底视"),
                link("contact.json", "接触模型"),
            ]
        )
    out.append(
        table("器件 逻辑分组页 顶面 底面 空间数据", rows)
        + '</section><h2 id="curves">04　原厂典型曲线</h2><p>按图号与工况分开。坐标采用原图的线性或对数刻度。读数只在曲线定义域内有效，禁止作为保证极限。</p><div class="pair">'
    )
    for (mpn, name, fig), group in charts.items():
        r = group[0]
        caption = r["condition"].rsplit("; ", 1)[0]
        out.append(
            f"<section><small>{mpn}　/　p.{r['evidence']['page']}　/　{fig}</small><h3>{escape(name)}</h3><figure>{graph(group)}</figure><p>{escape(caption)}</p></section>"
        )
    out.append('</div><h2 id="check">05　资格与追溯</h2><section>')
    states = ["qualified", "conditional", "unknown", "blocked", "unsupported"]
    out.append(
        table(
            "能力 " + " ".join(states),
            [
                [k, *[v.get(x, 0) for x in states]]
                for k, v in counts["capabilities"].items()
            ],
        )
    )
    out.append("""<p>资格只适用于列明的子模型。功率覆盖以电阻损耗为主，结温模型没有取得目标板资格。旧版 Touchstone 仍有 12 项预期差异。</p>
 <a href="coverage.json">资格统计</a>　<a href="cases.json">测试明细</a>　<a href="verification.json">回归与失败记录</a>　<a href="performance/A1068.json">性能样本</a>　<a href="inventory.json">文件摘要</a></section>""")
    out.append(
        f"<footer>Rust · {counts['core']}<br>SQLite · {counts['sha256']}</footer></main></html>"
    )
    page = "\n".join(out)
    for name in re.findall(r'(?:href|src)="([^"#]+)"', page):
        assert (OUTPUT / name).is_file(), name
    (OUTPUT / "index.html").write_bytes(page.encode())


if __name__ == "__main__":
    render()
