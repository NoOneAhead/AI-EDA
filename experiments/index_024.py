"""Generate a compact file:// review, without a network or embedded design state."""

from review_024 import NAMES, write, OUT, read
from html import escape


def main():
    body = []
    for id, title in NAMES.items():
        out = OUT / id
        x = read(out / "report.json")
        g = read(out / "cam/physical.json")
        m = x["summary"]["metrics"]
        n = x["summary"]["numeric"]
        ref = read(out / "verified.json")
        layers = [(f"L{k}", f"L{k}") for k in range(1, g["layers"] + 1)]
        for key, name, unit in [
            ("current", "电流密度", "A/mm²"),
            ("drop", "铜压降", "mV"),
            ("temperature", "板温", "℃"),
        ]:
            z = x["maps"][key]
            layers.append((key, f"{name} · {z['min']:.2f}–{z['max']:.2f} {unit}"))
        if x.get("loops"):
            layers.append(("loops", "功率回路"))
        layers.append(("netlist", "引脚与网络"))
        controls = "".join(
            f'<button data-src="{id}/{k}.svg">{label}</button>' for k, label in layers
        )
        losses = "".join(
            f"<tr><td>{escape(k)}</td><td>{v * 1000:.3f}</td></tr>"
            for k, v in x["summary"]["loss_w"].items()
        )
        looprows = "".join(
            f"<tr><td>{row['kind']}</td><td>{row['projected_mm2']:.2f}</td><td>{row['copper_path_mm']:.2f}</td></tr>"
            for row in x.get("loops", [])
        )
        if looprows:
            looprows = (
                "<table><tr><th>回路</th><th>投影 mm²</th><th>铜路径 mm</th></tr>"
                + looprows
                + "</table>"
            )
        body.append(f"""<section id="{id}"><h2>{id}　{title}</h2>
  <p>{len(g["parts"])} 个器件　{g["nets"]} 网　{g["pins"]} 端点　{ref["holes"]} 孔　{g["layers"]} 层　{n["cells"]} 热单元</p>
  <div class="views">{controls}</div>
  <div class="columns"><div><a target="_blank" href="{id}/L1.svg"><img loading="lazy" alt="{title} 审查视图" src="{id}/L1.svg"></a>
  <p>图例　低 <span></span> 高　青蓝至红色。板温为线性映射，电流密度和铜压降用平方根映射。点击图像可查看原图。</p>
  <details><summary>器件热源小计（mW）</summary><table>{losses}</table></details></div>
  <aside><small>最差端口压降</small><b>{m["max_drop_v"] * 1000:.3f} mV</b>
  <small>铜箔与孔壁损耗</small><b>{(m["sheet_w"] + m["barrel_w"]) * 1000:.3f} mW</b>
  <small>板面最大温升</small><b>{m["rise_k"]:.2f} K</b>
  <small>局部单元峰值</small><b>{m["peak_a_mm2"]:.2f} A/mm²</b>
  <p>结温未知 · 禁止据此投产</p>{looprows}
  <p><a href="{id}/report.json">计算与损耗</a>　<a href="{id}/verified.json">CAM 回读</a>　<a href="{id}/cam/manifest.json">文件摘要</a></p></aside></div></section>""")
    write(
        OUT / "index.html",
        """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>AI-EDA · 功率板工程审查</title>
<style>body{background:#f3f6f7;color:#172f3a;max-width:1160px;margin:auto;padding:4vw;font:15px/1.65 system-ui,sans-serif}h1,h2,b{line-height:1.25}h1{font-size:2.4em}h2{margin:0}section{scroll-margin-top:60px;padding:24px;background:white;margin:28px 0}nav{position:sticky;top:0;padding:10px;background:#122936;color:#71d7c4}nav a{color:white;padding:0 12px}a{color:#096355}p,small{color:#4e6470}small,b{display:block}b{font-size:1.45em;margin:4px 0 16px}img{width:100%;display:block}.views{display:flex;flex-wrap:wrap;gap:7px;margin-bottom:17px}button{border:1px solid #c4d7d9;background:#eaf3f4;color:#164857;padding:8px;cursor:pointer}button[aria-pressed=true]{color:white;background:#116b63}.columns{display:grid;grid-template-columns:minmax(0,1fr) minmax(240px,28%);gap:26px}span{display:inline-block;width:128px;height:12px;background:linear-gradient(to right,#293c74,#1b76a8,#41ba96,#eed364,#f1324c)}table{width:100%;font-variant-numeric:tabular-nums;font-size:.87em;text-align:left}td{border-bottom:1px solid #dbe6e9}summary{cursor:pointer} @media(max-width:760px){.columns{display:block}section{padding:13px}aside{margin-top:18px}nav a{padding:5px}}</style>
<header>AI-EDA　 /　0.24.0　 /　工程审查</header><h1>从铜几何到功率损耗</h1><p>离线计算与独立图形回读。六块候选板均未打样、通电或取得制造资格。A 图示采用原单点，另见 <a href="A/envelope.json">36 个工况</a>。B、C 展示优化筛选后的结果。</p>
<p>各图按原始坐标投影，Y 向下，各网以本网三角单元的最高电位为零降落点。场图取各层同一分箱内最大值，空白处无采样。图例按各板独立缩放。回路以实线标铜路径，虚线标器件内部连接假设。</p>
<nav>项目　"""
        + "".join(f'<a href="#{k}">{k}</a>' for k in NAMES)
        + "</nav>"
        + "".join(body)
        + """
<script>for(const section of document.querySelectorAll('section')){const controls=section.querySelectorAll('button'),im=section.querySelector('img');controls[0].setAttribute('aria-pressed','true');for(const button of controls)button.onclick=()=>{for(const b of controls)b.setAttribute('aria-pressed',String(b===button));im.src=im.parentElement.href=button.dataset.src;im.alt=button.textContent}}</script></html>""",
    )


if __name__ == "__main__":
    main()
