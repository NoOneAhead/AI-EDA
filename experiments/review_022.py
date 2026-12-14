"""Offline schematic and copper review, including every named endpoint."""

from html import escape
from run_022 import OUT22, read
from cam_022 import parse_gerber

colors = [
    "#67edcb",
    "#facc7b",
    "#eb8f89",
    "#7fb7f4",
    "#c7a2ff",
    "#f3a7dd",
    "#58cee1",
    "#fc7e5b",
]


def save(p, s):
    p.write_bytes(s.encode("utf8"))


def table(head, rows):
    return (
        "<table><thead><tr>"
        + "".join("<th>" + escape(k) + "</th>" for k in head)
        + "</tr></thead><tbody>"
        + "".join(
            "<tr>" + "".join("<td>" + escape(str(v)) + "</td>" for v in r) + "</tr>"
            for r in rows
        )
        + "</tbody></table>"
    )


def board(k, r):
    folder = OUT22 / k
    d = r["board"]
    w, h = d["size"]
    n = len(d["copper"])

    def svg(body):
        return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-300 -300 {w + 600} {h + 600}"><rect width="{w}" height="{h}" rx="280" fill="#092e35"/><g transform="translate(0 {h}) scale(1 -1)">{body}</g></svg>'

    for layer in range(1, n + 1):
        shapes = []
        for clear, (kind, s, t), (x, y), z in parse_gerber(
            folder / "cam" / f"L{layer}.gbr"
        ):
            color = "#092e35" if clear else colors[layer - 1]
            if z:
                shapes.append(
                    f'<path d="M{x} {y} L{z[0]} {z[1]}" stroke="{color}" stroke-linecap="round" stroke-width="{s}"/>'
                )
            elif kind == "R":
                shapes.append(
                    f'<rect x="{x - s / 2}" y="{y - t / 2}" width="{s}" height="{t}" fill="{color}"/>'
                )
            else:
                shapes.append(f'<circle cx="{x}" cy="{y}" r="{s / 2}" fill="{color}"/>')
        for route in r["routes"]:
            for v in route["vias"]:
                if v["first"] <= layer <= v["last"]:
                    x, y = v["at"]
                    color = "#ef512d" if v["drill"] == "laser" else "#06202d"
                    shapes.append(
                        f'<circle cx="{x}" cy="{y}" r="{v["finished"] / 2}" fill="{color}"><title>{route["net"]} L{v["first"]}–L{v["last"]}</title></circle>'
                    )
        for (x, y), t in d["npth"]:
            shapes.append(f'<circle cx="{x}" cy="{y}" r="{t / 2}" fill="#fff"/>')
        save(folder / f"L{layer}.svg", svg("".join(shapes)))
    shapes = []
    for row in r["routes"]:
        for (x, y), (u, v), layer in row["lines"]:
            shapes.append(
                f'<path d="M{x} {y} L{u} {v}" stroke="{colors[layer - 1]}" stroke-width="{d["line"]}" stroke-opacity=".76" stroke-linecap="round"><title>{row["net"]} L{layer}</title></path>'
            )
        for hole in row["vias"]:
            x, y = hole["at"]
            rad = hole["land"] / 2
            col = "#ff7e40" if hole["drill"] == "laser" else "#dde5eb"
            shapes.append(
                f'<circle cx="{x}" cy="{y}" r="{rad}" fill="#05242b" stroke="{col}" stroke-width="40"><title>{row["net"]} L{hole["first"]}–L{hole["last"]}</title></circle>'
            )
        if row["probe"]:
            (x, y), layer = row["probe"]
            shapes.append(
                f'<circle cx="{x}" cy="{y}" r="250" fill="#fffad7" stroke="{colors[layer - 1]}" stroke-width="60"><title>TP {row["net"]} L{layer}</title></circle>'
            )
    for pin in r["pins"]:
        x, y = pin["at"]
        u, v = pin["land"]["size"]
        mark = "#f9cd65" if pin["id"].endswith(".A1") else "#b0cdd0"
        shapes.append(
            f'<rect x="{x - u / 2}" y="{y - v / 2}" width="{u}" height="{v}" rx="{0 if pin["land"]["rect"] else u / 2}" fill="{mark}" fill-opacity=".78"><title>{pin["id"]} {pin["name"]} {pin["net"]}</title></rect>'
        )
    save(folder / "pcb.svg", svg("".join(shapes)))
    # Off-sheet net names are the electrical connection; all physical pins stay separate.
    out = []
    y = 48
    for p in d["parts"]:
        pins = [a for a in r["pins"] if a["id"].startswith(p["id"] + ".")]
        cols = 4 if len(pins) > 8 else 2
        count = (len(pins) + cols - 1) // cols
        h = count * 26 + 60
        out.append(
            f'<rect x="22" y="{y}" width="1156" height="{h}" rx="5" fill="#f2f7f6" stroke="#91b4ae"/><text x="44" y="{y + 26}" font-weight="bold">{p["id"]}   {p["mpn"]}</text>'
        )
        for i, a in enumerate(pins):
            x = 44 + 285 * (i // count)
            t = y + 53 + 26 * (i % count)
            net = a["net"] or "× NC"
            out.append(
                f'<text x="{x}" y="{t}">{a["id"].split(".")[-1]}  {a["name"]}</text><path d="M{x + 116} {t - 5}h42" stroke="#538680"/><circle cx="{x + 158}" cy="{t - 5}" r="3" fill="#11605d"/><text x="{x + 167}" y="{t}" fill="#006d6c" font-weight="bold">{net}</text>'
            )
        y += h + 14
    save(
        folder / "schematic.svg",
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 {y + 15}"><rect width="100%" height="100%" fill="white"/><g font-family="monospace" font-size="15" fill="#163642"><text x="30" y="27">{k}   /   PIN SCHEMATIC     •     SAME LABEL = SAME NET     •     TP = FIXTURE</text>{"".join(out)}</g></svg>',
    )


def run():
    out = [
        """<!doctype html><html lang="zh"><meta charset="utf-8"><title>AI-EDA 0.22 · 互连审查</title>
<style>body{max-width:1100px;margin:auto;padding:4%;font:16px/1.65 system-ui;color:#152e35;background:#f6f9f8}header{background:#082e34;padding:36px;color:white}h1{font-size:36px;margin:12px 0}h2{border-top:2px solid #1a6c6c;padding-top:24px;margin-top:44px}small{letter-spacing:.12em;color:#92ebd3}a{color:#05746a}header a{color:#c4f5e9;margin-right:24px}table{border-collapse:collapse;width:100%;font-size:14px}td,th{padding:7px;text-align:left;border-bottom:1px solid #ced9d6}th{color:#16685e}.two{display:grid;grid-template-columns:48% 50%;gap:2%}img{width:100%;max-height:680px;object-fit:contain}.layers{display:flex;gap:12px;flex-wrap:wrap}.layers a{width:15%}summary{cursor:pointer;padding:12px 0;font-weight:600}b{color:#b93f16}@media(max-width:720px){.two{display:block}.layers a{width:29%}}@media print{section{break-before:page}}</style>
<header><small>AI-EDA　 /　 v0.22.0　 /　 互连工程审查</small><h1>从球位到铜层</h1>布局、工艺与独立 CAM 回读　·　2026-12-14<p><a href="#A">A　主控</a><a href="#B">B　细间距</a><a href="#C">C　混合板</a><a href="#D">D　压力测试</a><a href="#E">E　冻结后扩展</a></p></header>
<p><b>仅供工程审查。</b> 软件校验覆盖声明的网络与文件子集。板厂压合、过孔填充、可靠性、物料资格与实物均未确认。各图使用顶视坐标。总览叠加信号铜，金色为 A1，浅黄为探针端点，橙色为激光孔。单层图取自最终 Gerber。点击图片查看原图。</p>"""
    ]
    for k in "ABCE":
        root = OUT22 / k
        r = read(root / "result.json")
        c = read(root / "comparison.json")
        d = r["board"]
        log = read(root / "verified.json")
        board(k, r)
        out.append(
            f'<section id="{k}"><h2>{k}　{d["parts"][0]["mpn"]}　·　{r["stack"]} 层 {r["process"]}</h2><div class="two"><a href="{k}/pcb.svg"><img src="{k}/pcb.svg" alt="{k} 走线"></a><div>'
        )
        out.append(
            table(
                ["指标", "结果"],
                [
                    ["必连球已连", f"{r['escaped_confirmed']} / {r['balls']}"],
                    ["完整网络", f"{r['connected']} / {r['nets']}"],
                    ["孔 / 激光孔", f"{r['via']} / {r['laser']}"],
                    ["线长", f"{r['length_um'] / 1000:.3f} mm"],
                    [
                        "独立回读",
                        f"{log['islands']} 个铜区域，{log['pads_and_probes']} 个端点",
                    ],
                    ["参考投影相交段，远回流孔，残桩 µm", r["return_risk"]],
                    ["试算热点 °C", round(r["field"]["hotspot"][2], 2)],
                ],
            )
        )
        out.append(
            f'<p>热点采用每个电源引脚 15 mW 假设，仅用于比较。投影包括信号自身反焊盘。<br><a href="{k}/schematic.svg">引脚网络原理图</a>　<a href="{k}/solve.json">输入</a>　<a href="{k}/cam/process.json">钻孔与压合</a>　<a href="{k}/result.json">物理结果</a>　<a href="{k}/verified.json">回读</a></p></div></div><div class="layers">'
        )
        for layer in range(1, r["stack"] + 1):
            out.append(
                f'<a href="{k}/L{layer}.svg"><img src="{k}/L{layer}.svg" alt="铜层 {layer}">L{layer}　{d["planes"].get(str(layer), "")}</a>'
            )
        out.append(
            "</div><details open><summary>全部候选</summary>"
            + table(
                [
                    "序号",
                    "层数",
                    "策略",
                    "已连网络",
                    "孔数",
                    "激光孔",
                    "长度 mm",
                    "搜索 ms",
                ],
                [
                    (
                        str(i) + (" ✓" if i == c["winner"] else ""),
                        v["stack"],
                        v["strategy"],
                        v["connected"],
                        v["via"],
                        v["laser"],
                        round(v["length_um"] / 1000, 3),
                        round(v["search_us"] / 1000, 2),
                    )
                    for i, v in enumerate(c["options"])
                ],
            )
            + "</details>"
        )
        out.append(
            "<details><summary>测试点分配</summary>"
            + table(
                ["网络", "X µm", "Y µm", "层"],
                [
                    (t["net"], *t["probe"][0], t["probe"][1])
                    for t in r["routes"]
                    if t["probe"]
                ],
            )
            + "</details></section>"
        )
    s = read(OUT22 / "stress.json")
    out.append(
        '<section id="D"><h2>D　合成阵列</h2><p>各列为 4、6、8、10、12 层的已连网络数。每个实球接一个独立探针。有限预算下未布通的网络保留原状。</p>'
    )
    for b in [1200, 20000]:
        rows = []
        for name in ["8", "12", "16", "20", "missing", "irregular", "dual"]:
            u = [
                v["summary"] for v in s if v["type"] == name and v["search_budget"] == b
            ]
            rows.append([name, u[0]["nets"], *[v["connected"] for v in u]])
        out.append(
            f"<h3>单次扩展预算 {b}</h3>"
            + table(["阵列", "网络数", "4L", "6L", "8L", "10L", "12L"], rows)
        )
    out.append(
        '</section><footer><p><a href="stress.json">完整压力数据</a>　<a href="cases.json">故障注入</a>　<a href="bench.json">性能原始值</a>　<a href="thermal.json">跨网格复核</a></p></footer></html>'
    )
    save(OUT22 / "index.html", "".join(out))


if __name__ == "__main__":
    run()
