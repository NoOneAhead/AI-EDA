"""Standalone, local-only product review. No external scripts or stylesheets."""

from html import escape
from pathlib import Path
from urllib.parse import unquote

from common_017 import OUT, read


def render():
    info = read(OUT / "engineering.json")
    cluster = read(OUT / "cluster/system.json")
    eco = read(OUT / "eco.json")
    incr = read(OUT / "incremental.json")
    rows = info["results"]
    uses = info["dependencies"]
    files = [
        ("原理图", "schematic.svg"),
        ("PCB", "pcb.svg"),
        ("BOM", "cam/engineering.csv"),
        ("装配坐标", "cam/assembly.csv"),
        ("三维审查", "case/index.html"),
        ("测试", "plan.json"),
        ("固件", "firmware.json"),
        ("制造", "cam/manifest.json"),
        ("工程", "system.json"),
    ]
    content = []
    for k, r in rows.items():
        name = k if not k.endswith("ch") else k[:-2] + " 路"
        modules = " ".join(m for m, models in uses.items() if k in models)
        links = "".join(
            f'<a href="{k}/{file}">{label}</a>'
            for label, file in files
            if (OUT / k / file).is_file()
        )
        cam = r["cam"]
        assert cam["cam_verified"]
        config = (
            f"{r['baud'] / 1000:g} kbaud · 忙时 {r['fraction']:.1%}"
            if "baud" in r
            else f"{r['active']} 路 · DNP {r['dnp']}"
            if "dnp" in r
            else {
                "cluster": "32 路 · 四条链路",
                "gateway": "RS485 + UART",
                "independent": "RS485 + SPI + I²C",
            }[k]
        )
        status = (
            f"尺寸未知 {r['unknown']} · 测试阻断 {r['blocked']}"
            if "unknown" in r
            else "装配待验证"
        )
        watts = f"{r['peak_w']:.4f}" if "peak_w" in r else "—"
        count = r.get("nets") or read(OUT / k / "cam/ir.json").get("nets")
        if not isinstance(count, int):
            count = "共板"
        drop = f"{1000 * r['drop_v']:.3f}" if "drop_v" in r else "—"
        content.append(
            f'<tr data-uses="{modules}"><th scope="row">{escape(name)}<small>{config}</small></th>'
            f"<td>{cam['placements']}</td><td>{count}</td><td>{cam['drills']}</td><td>{watts}</td><td>{drop}</td>"
            f'<td class="warn">{status}</td><td><div class="files">{links}</div></td></tr>'
        )
    chips = "".join(
        f'<option value="{m}">{m} · {len(ids)} 项</option>'
        for m, ids in sorted(uses.items())
    )
    details = []
    for k, t in eco["changes"].items():
        cases = [r for r in eco["comparisons"] if r["eco"] == k]
        distinct = sorted({r["cause"] for r in cases if "cause" in r})
        note = " / ".join(escape(x) for x in distinct) or "无硬错误，仍须资格审查"
        details.append(
            f'<tr><th scope="row">{k}<small>{t["module"]}</small></th><td>{len(t["depends"])}</td>'
            f"<td>{len(cases)}</td><td>{sum(r['status'] == 'rejected' for r in cases)}</td>"
            f'<td>{sum(r["status"] == "qualification_required" for r in cases)}</td><td class="note">{note}</td></tr>'
        )
    m = cluster["return_path"]["classification"]
    totals = rows["cluster"]["cam"]
    page = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>AI-EDA · 产品族审查</title>
<style>
*{box-sizing:border-box}body{background:#f6f6f1;margin:0;color:#182c32;font:15px/1.6 "Segoe UI","Microsoft YaHei",sans-serif}
main,header{width:min(1320px,94%);margin:auto}
header,.bar,.links,.files{display:flex;gap:14px;flex-wrap:wrap;align-items:center}
header,.bar{justify-content:space-between}header{border-bottom:1px solid #becdc5;padding:20px 0;font-weight:600;letter-spacing:.06em}
h1,h2,h3,p{margin:0}h1{font-size:clamp(24px,3.2vw,46px);letter-spacing:-.045em;line-height:1.26}
h2{font-size:23px;margin:22px 0 14px}p,small{color:#52636c}small{display:block;font-weight:400;font-size:12px}
a{color:#00695e;text-underline-offset:4px}a:hover{text-decoration-thickness:2px}
.hero{background:#102f35;color:white;padding:28px;border-radius:10px;display:grid;grid-template-columns:1fr minmax(245px,34%);align-items:center;gap:30px;margin:26px 0}
.hero p,.hero small{color:#c2d8d4}.hero a{color:#9aeace}.hero p{margin:14px 0;max-width:60ch}.hero img{width:100%;display:block;max-height:288px;object-fit:contain}
.stats{display:flex;flex-wrap:wrap;gap:15px 32px;margin:18px 0}.stats b{font:600 29px/1.4 Consolas,monospace;color:#a6efd2}
.table{background:white;border:1px solid #d7ded8;border-radius:8px;overflow:auto;margin:14px 0}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:14px;white-space:nowrap}
th,td{text-align:right;padding:12px 14px;border-bottom:1px solid #e1e8e4}
th:first-child,th:last-child,td:last-child{text-align:left}thead th{background:#e6ece7;color:#405354;font-size:13px}
tbody tr:hover{background:#f2faf6}.warn{color:#90500c}.files{font-size:13px;gap:4px 12px;min-width:260px}
select{padding:9px 13px;border:1px solid #8c9f99;background:white;color:inherit;border-radius:5px;font:inherit}
.note{white-space:normal;min-width:270px;max-width:600px;overflow-wrap:anywhere}
section{margin:26px 0 40px}footer{border-top:1px solid #becdc5;padding:25px 0 50px}
@media(max-width:790px){.hero{grid-template-columns:1fr;padding:20px;gap:20px}.hero img{max-height:230px}h2{margin:14px 0 6px}.links{gap:8px}th,td{padding:9px}select{max-width:90vw}}
</style>"""
    page += f"""<header><span>AI-EDA &nbsp; / &nbsp; 0.17.0</span><span class="warn">软件审查 · 未实测 · 未放行</span></header><main>
<div class="hero"><div><h1>从单路采集到四节点主板</h1>
<p>同一套模块定义生成 8 个采集型号、2 块接口控制板、1 块六层主板及 5 个共板装配版本。点击右侧 PCB 可查看完整布线。</p>
<div class="stats"><div><b>32</b><small>采集通道</small></div><div><b>{totals["placements"]}</b><small>实际装配位</small></div><div><b>{rows["cluster"]["nets"]}</b><small>板级网络</small></div><div><b>{totals["drills"]}</b><small>钻孔</small></div></div>
<p>在每路 2 kS/s、500 kbaud 下，共用一条总线需要 272% 带宽。分为两组仍需 136%，四条独立链路各占 68%。</p>
<a href="cluster/system.json">查看整板证据</a> &nbsp; <a href="cluster/firmware.json">节点契约</a></div>
<a href="cluster/pcb.svg"><img alt="六层主板布线审查图" src="cluster/pcb.svg"></a></div>
<section><div class="bar"><h2>产品与依赖 <small id="total">16 个工程</small></h2>
<label>按模块筛选 &nbsp; <select id="select"><option value="">全部模块</option>{chips}</select></label></div>
<p>表中功耗为模型峰值。六层板压降只计公共输入至四个稳压器的正线和回流。共板版本共享铜层、焊盘、板框及钻孔，空白指标未独立求解。</p>
<div class="table"><table><thead><tr><th>产品 · 资源</th><th>装配</th><th>网络</th><th>孔</th><th>W</th><th>mV</th><th>待查项</th><th>离线文件</th></tr></thead>
<tbody id="products">{"".join(content)}</tbody></table></div>
<p>六层板回流投影仍有 {m["unresolved"]} 处未决，{m["nearby"]} 处存在邻近参考，{m["check_reroute"]} 处建议复查走线。几何连通通过不能证明信号质量。</p></section>
<section><h2>模块升级与失败隔离</h2><p>共比较 {len(eco["comparisons"])} 个预览分支。另有 {len(eco["dependent_preflight"])} 项下游预检，逐一核验装配电路、节点及接口资源。预检不授予整板放行，未合并候选。</p>
<div class="table"><table><thead><tr><th>变更 · 模块</th><th>依赖数</th><th>复验</th><th>拒绝</th><th>资格待补</th><th>核查说明</th></tr></thead><tbody>{"".join(details)}</tbody></table></div>
<h3>工业请求仍阻断</h3><p>24 V 输入、降压、两类现场信号、端子与隔离候选均缺少完整额定范围和验证数据。替代电容未写入公共库。</p></section>
<footer><div class="links"><a href="engineering.json">独立回读</a><a href="migration.json">端点迁移</a><a href="cases.json">定向案例</a>
<a href="incremental.json">{len(incr["results"])} 组增量对照</a><a href="eco.json">ECO 明细</a><a href="performance.json">性能原始值</a><a href="development.json">开发失败记录</a></div></footer></main>"""
    page += """<script>
const select=document.querySelector('#select'),rows=[...document.querySelectorAll('#products tr')];
select.addEventListener('change',()=>{let n=0;for(const row of rows){
row.hidden=select.value!==''&&!row.dataset.uses.split(' ').includes(select.value);if(!row.hidden)n++}
document.querySelector('#total').textContent=n+' 个工程'});
</script></html>"""
    (OUT / "index.html").write_text(page, encoding="utf-8", newline="\n")


def audit():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=True)
        except Exception:
            browser = pw.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(offline=True)
        issues = []
        page.on("pageerror", lambda e: issues.append(str(e)))
        page.on(
            "request",
            lambda r: (
                issues.append(r.url) if r.url.startswith(("http:", "https:")) else None
            ),
        )
        page.goto((OUT / "index.html").resolve().as_uri())
        links = page.locator("a").evaluate_all(
            "els=>els.map(e=>e.getAttribute('href'))"
        )
        for link in links:
            assert (OUT / Path(unquote(link))).is_file(), link
        assert page.locator("img").evaluate_all("e=>e.every(x=>x.naturalWidth>0)")
        for width in (390, 1280):
            page.set_viewport_size(dict(width=width, height=880))
            assert page.evaluate(
                "document.documentElement.scrollWidth<=window.innerWidth"
            )
        for k, v in read(OUT / "engineering.json")["dependencies"].items():
            page.select_option("#select", k)
            assert page.locator("#products tr:visible").count() == len(v)
        page.select_option("#select", "")
        assert page.locator("#products tr:visible").count() == 16
        for name in ["8ch", "gateway", "common-basic"]:
            page.goto((OUT / name / "case/index.html").resolve().as_uri())
            page.locator("#iso").click()
            page.locator("#side").click()
        assert not issues, issues
        browser.close()
        print(
            "Checked", len(links), "offline links, dependency filters and 3 assemblies"
        )


if __name__ == "__main__":
    render()
    audit()
