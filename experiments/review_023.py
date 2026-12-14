"""Offline evidence view. Colours are derived from actual board, tile and iteration data."""

from stress_023 import ROOT, read, requests
from html import escape
import math


def put(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(data.encode())


def geom(sz):
    w, h = sz
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-240 -240 {w + 480} {h + 480}"><rect width="{w}" height="{h}" rx="270" fill="#102439"/><g transform="translate(0 {h}) scale(1 -1)">'


def heat(d, v, points, missing):
    pitch = v["tile_um"]
    acc = {}
    for layer, x, y, used, holes, demand, denied, history in v["tiles"]:
        a = acc.setdefault((x, y), [0, 0, 0])
        a[0] = max(a[0], used / pitch + holes)
        a[1] += denied
        a[2] = max(a[2], demand)
    maxlog = max([math.log1p(a[1]) for a in acc.values()] + [1])
    out = [geom(d["size"])]
    for (x, y), (peak, denied, dem) in sorted(acc.items()):
        opacity = round(min(1, peak / v["capacity"]), 3)
        hot = round(math.log1p(denied) / maxlog, 3)
        w = min(pitch, d["size"][0] - x * pitch)
        h = min(pitch, d["size"][1] - y * pitch)
        if min(x, y, w, h) < 0:
            continue
        out.append(
            f'<g transform="translate({x * pitch} {y * pitch})"><title>{x},{y} • peak {peak:.1f} / {v["capacity"]} • demand {dem} • denied {denied}</title><rect width="{w}" height="{h}" fill="#1ea6a6" opacity="{opacity}"/><rect width="{w}" height="{h}" fill="#ff8144" opacity="{hot}"/></g>'
        )
    for name, (x, y) in points:
        red = name in missing
        out.append(
            f'<circle cx="{x}" cy="{y}" r="{285 if red else 74}" fill="{"#ef2854" if red else "#ecf4ff"}" stroke="#fff" stroke-width="{50 if red else 0}"><title>{escape(name)}</title></circle>'
        )
    return "".join(out) + "</g></svg>"


def link(k, s):
    return f'<a href="{k}">{s}</a>'


def pictures():
    out = [
        """<!doctype html><html lang="zh-CN"><meta charset=utf-8><meta name="viewport" content="width=device-width,initial-scale=1"><title>AI-EDA 0.23 · 布线证据</title>
<style>
body{margin:0;background:#f2f4f6;color:#17324a;font:16px/1.7 system-ui,'Microsoft YaHei',sans-serif}main{max-width:1140px;margin:auto;padding:2vw 4vw 60px}h1{font-size:clamp(27px,4vw,46px);letter-spacing:-1px;line-height:1.25;margin:16px 0}
h2{font-size:24px;margin:10px 0}a{color:#006c6e;text-decoration-thickness:1px;text-underline-offset:4px}section{padding:22px 24px;background:white;border:1px solid #d5dfe6;margin:25px 0;border-radius:13px}small{color:#4b6174;letter-spacing:.08em;font-weight:600}strong{color:#006a69}
figure{margin:0}figure img{width:100%;height:auto;display:block}figcaption{font-size:14px;margin:8px 0;color:#426078}.grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}td,th{text-align:left;padding:8px 6px;border-bottom:1px solid #dfe8ee;white-space:nowrap}details{margin:12px 0}summary{cursor:pointer}.scroll{overflow:auto}.pass{background:#e2f5f1}.warn{background:#fff0e4}nav a{margin-right:14px}code{font-size:14px}
@media(max-width:680px){.grid{grid-template-columns:1fr}section{padding:14px}}
</style><main><small>AI-EDA　/　0.23.0　/　ROUTING</small><h1>从球位到固定端点</h1><p>本页来自实际求解数据与制造文件。审查范围限于软件验证。材料、装配、工艺、阻抗和实物行为仍需工程验证。</p>"""
    ]
    labels = dict(
        A="20 × 20 压力结构",
        B="STM32F103VBH6 固定连接器核心板",
        C="双 TCA6416A 回环板",
        D="CAN 与 RS-485 双接口",
        E="混合信号控制板",
        F="冻结后接入的四点测温板",
    )
    out.append(
        "<nav>"
        + "".join(link("#" + k, k + " · " + n) for k, n in labels.items())
        + "</nav>"
    )
    base = read(ROOT / "A/base.json")["cases"]
    guided = read(ROOT / "A/guided.json")["cases"]
    old = read(ROOT / "A/base.json")["summary"]["20000"]
    new = read(ROOT / "A/guided.json")["summary"]["20000"]
    out.append(
        f"""<section><small>01　/　原始输入　·　每网预算 20 000</small><h2>全通 {old["solved"]} → {new["solved"]} / 35　·　累计 {old["connected"]} → {new["connected"]} / {new["total"]}</h2>
<p>单元格显示旧版与新版布通数。浅绿代表全通，浅橙代表仍有开路。点击数字查看网络、铜线与迭代记录。</p><div class="scroll"><table><tr><th>阵列</th>"""
        + "".join(f"<th>{layer} 层</th>" for layer in (4, 6, 8, 10, 12))
        + "</tr>"
    )
    pairs = [(i, j) for i, j in zip(base, guided, strict=True) if j["budget"] == 20000]
    for i in range(0, 35, 5):
        out.append(
            f"<tr><th>{pairs[i][1]['type']} · {pairs[i][1]['summary']['nets']}</th>"
        )
        for prev, c in pairs[i : i + 5]:
            v = c["summary"]
            path = f"A/guided/{c['type']}-{c['layers']}-20000.json"
            msg = link(path, f"{prev['summary']['connected']} → {v['connected']}")
            out.append(f'<td class="{"pass" if v["ok"] else "warn"}">{msg}</td>')
        out.append("</tr>")
    out.append(
        "</table></div><p>青色表示单层最大通道负载，橙色表示跨层被拒的走线尝试次数，按各图对数缩放。白点是物理端点，红圈标记未通网络的端点。颜色不代表电流密度。</p>"
    )
    fixtures = {key: q["board"] for key, q, _ in requests()}
    for _, c in pairs:
        if c["summary"]["ok"]:
            continue
        key = (c["type"], c["layers"], 20000)
        fixture = fixtures[key]
        stub = "-".join(map(str, key))
        raw = read(ROOT / "A/guided" / (stub + ".json"))
        pts = [
            (a["bind"][k], (a["at"][0] + x, a["at"][1] + y))
            for a in fixture["parts"]
            for k, _, role, (x, y), _in in a["package"]["sites"]
            if role == "signal"
        ]
        v = raw["diagnostic"]
        out.append(
            f'<details><summary>{key[0]} · {key[1]} 层　未通 {len([x for x in raw["per_net"].values() if "reason" in x])} 网　展开各轮</summary><div class="grid">'
        )
        for row in v["iterations"]:
            path = f"A/replay/{stub}-{row['round']}.svg"
            put(ROOT / path, heat(fixture, v, pts, row["open"]))
            out.append(
                f'<figure><img loading="lazy" src="{path}"><figcaption>轮次 {row["round"]} · 未通 {len(row["open"])} · 累计扩展 {row["expanded"]:,}</figcaption></figure>'
            )
        out.append(
            "</div>各轮红圈按当轮结果更新。底图使用全程拒绝次数和最佳解占用，不重建中间铜线。</details>"
        )
    out.append("</section>")
    for k, label in labels.items():
        a = read(ROOT / k / "result.json")
        v = a["diagnostic"]
        d = a["board"]
        n = len(d["copper"])
        put(
            ROOT / k / "heat.svg",
            heat(d, v, [(p["net"], p["at"]) for p in a["pins"]], a["open"]),
        )
        out.append(
            f'<section id="{k}"><small>{k}　/　{n} 层　·　{a["process"]}</small><h2>{label}</h2><p><strong>端到端 {a["connected"]}/{a["nets"]}</strong>　{len(d["parts"])} 个器件　{a["via"]} 个过孔　走线 {a["length_um"] / 1000:.1f} mm　{len(d["probes"])} 个自由终端</p>'
        )
        out.append('<div class="grid">')
        for name, text in [("pcb", "全层走线与孔位"), ("heat", "通道占用与冲突")]:
            out.append(
                f'<figure><a href="{k}/{name}.svg"><img loading="lazy" src="{k}/{name}.svg"></a><figcaption>{text}</figcaption></figure>'
            )
        out.append(
            "</div><p>"
            + "　".join(link(f"{k}/L{i}.svg", f"L{i}") for i in range(1, n + 1))
            + "</p>"
        )
        out.append(
            "　".join(
                link(f"{k}/{f}", label)
                for f, label in [
                    ("schematic.svg", "引脚原理图"),
                    ("result.json", "求解记录"),
                    ("verified.json", "独立回读"),
                    ("cam/manifest.json", "制造清单"),
                ]
            )
        )
        if k == "D":
            out.append(
                "<p>两组双轨均同步换层。原层叠的底面参考距离较远。"
                + link("D/rerouted.json", "新层叠搜索与重新布线")
                + "给出假设介电常数下的对照。</p>"
            )
        if k == "E":
            out.append(
                "<p>"
                + link("E/search.json", "移动与回滚记录")
                + "　"
                + link("E/field-selection.json", "候选电热筛查")
                + "</p>"
            )
        out.append("</section>")
    put(ROOT / "index.html", "".join(out) + "</main></html>")


if __name__ == "__main__":
    pictures()
