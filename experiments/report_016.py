"""Static, script-free dossier. Numbers come only from exported evidence."""

from common_016 import OUT, read
from html import escape
from pathlib import Path
from urllib.parse import unquote


def show(value):
    return escape(str(value))


def table(names, rows):
    return (
        "<table><thead><tr>"
        + "".join(f"<th>{show(x)}</th>" for x in names.split())
        + "</tr></thead><tbody>"
        + "".join(
            "<tr>" + "".join(f"<td>{show(x)}</td>" for x in row) + "</tr>"
            for row in rows
        )
        + "</tbody></table>"
    )


def render():
    r = read(OUT / "A/system.json")
    validation = read(OUT / "validation.json")
    a = r["analysis"]
    f = r["fw"]
    d = a["adc"]
    c = d["chain"]
    v = r["verification"]
    pi = v["power"]
    fr = read(OUT / "A/fixture.json")
    scene = read(OUT / "A/case/report.json")
    direct = read(OUT / "A/cam/cost.json")
    boards = []
    for k in "ABCE":
        x = read(OUT / k / "system.json")
        b = x["analysis"]
        m = x["verification"]["geometry"]
        mfg = x["verification"]["manufacturing"]
        boards.append(
            [
                k,
                len(x["fw"]["adc"]),
                " × ".join(str(int(q)) for q in x["architecture"]["selected"]["mm"]),
                len(x["net"]["bom"]),
                m["nets"],
                m["vias"],
                x["delivery"]["dft"],
                int(b["link"]["baud"]),
                f"{b['link']['fraction']:.0%}",
                round(b["power"]["modes"]["peak"]["input_w"], 4),
                mfg["cost_conversion_micro_usd"] / 1e6,
            ]
        )
    count = validation["counts"]
    channels = []
    for z in d["scan"]:
        j = z["channel"]
        channels.append(
            [
                j + 1,
                f"X{j}_J.1",
                z["pin"],
                z["rank"] + 1,
                f"{z['input_v']:.4f}",
                f"{z['goal_v']:.5f}",
                f"{v['electrical']['dc']['metrics'][f'v:ADC{j}']:.5f}",
                z["code"],
            ]
        )
    bounds = sorted(d["error"]["volts"].items(), key=lambda item: -item[1])
    pages = "".join(f'<a href="{k}/system.json">工程 {k}</a>' for k in "ABCE")
    body = f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>四通道采集控制器 · AI-EDA 工程审查</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f4f6f8;color:#122637;font:15px/1.7 "Segoe UI","Microsoft YaHei",sans-serif}}main{{max-width:1140px;margin:auto;padding:40px 24px}}header{{background:#0a293e;color:white;padding:32px 36px;border-top:6px solid #2cb59e}}h1{{font-size:34px;margin:14px 0}}h2{{margin:28px 0 12px;font-size:23px}}h3{{margin-bottom:6px}}.meta{{letter-spacing:2px;color:#78e3d9}}nav{{display:flex;flex-wrap:wrap;gap:10px;padding:15px 0}}a{{color:#075764;background:white;border:1px solid #cbd8e1;padding:5px 10px;text-decoration:none}}a:hover{{border-color:#12998f}}section{{overflow:auto}}table{{background:white;text-align:left;white-space:nowrap;border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}th,td{{padding:7px 10px;border-bottom:1px solid #dfe5e9}}th{{background:#dfebf0}}.chain{{display:flex;align-items:center;gap:9px;flex-wrap:wrap}}b{{display:inline-block;background:#e1f3ef;border-bottom:3px solid #119684;padding:11px 15px}}.warn{{background:#fff1da;padding:13px 20px;border-left:4px solid #c67318}}.pair{{display:grid;grid-template-columns:1fr 1fr;gap:20px}}.preview{{width:100%;background:#fff;max-height:520px;object-fit:contain}}small{{overflow-wrap:anywhere}}@media(max-width:760px){{main{{padding:14px}}.pair{{grid-template-columns:1fr}}h1{{font-size:24px}}}}@media print{{body{{background:white}}section,table,img{{break-inside:avoid}}}}
</style><main><header><div class="meta">AI-EDA　/　0.16.0　·　SYSTEM  A</div>
<h1>四通道采集控制器</h1>
STM32F103C8T6　·　{r["product"]["sps"]} S/s 每通道　·　RS485 半双工　·　4 层 PCB
<br><small>产品摘要 {r["product_hash"]}</small></header>
<p class="warn">离线工程候选，仍需审查。未打样，未上电，未连接仪器。下列功耗、码值和误差均来自模型。量产放行和实物验收均未完成。</p>
<nav><a href="A/system.board">板源</a><a href="A/schematic.svg">原理图</a><a href="A/pcb.svg">PCB</a><a href="A/cam/engineering.csv">BOM</a><a href="A/cam/placement.csv">坐标</a><a href="A/cam/manifest.json">制造清单</a><a href="A/case/index.html">三维装配</a><a href="A/fixture/fixture/index.html">探针夹具</a><a href="A/firmware.json">固件契约</a></nav>
<h2>信号和控制流</h2>
<div class="chain"><b>4 路输入</b>→<b>33 Ω 与双肖特基</b>→<b>反相有源低通</b>→<b>330 Ω / 27 pF</b>→<b>ADC1 扫描</b>→<b>DMA1</b>→<b>{a["link"]["device"]}</b></div>
<p>HSI 驱动 TIM3，定时器更新触发扫描。ADC1 的 DMA 使用通道 1。USART1 发送和接收分别占用通道 4、5。DIR 同时控制 DE 与低有效 RE，发送完成后再切回接收。SWD、复位、启动脚及指示灯单独分配。</p>
<div class="pair"><section><h3>PCB 铜层与器件</h3><a href="A/pcb.svg"><img alt="实际布线" class="preview" src="A/pcb.svg"></a></section>
<section><h3>顶层装配与位号</h3><a href="A/cam/F_Assembly.svg"><img alt="顶层装配图" class="preview" src="A/cam/F_Assembly.svg"></a></section></div>
<h2>输入到数字码</h2><p>增益 {c["gain"]:.6f}，截止 {c["cutoff_hz"]:.2f} Hz。50 Hz 衰减 {c["pass_db"]:.3f} dB，奈奎斯特频率处衰减 {c["nyquist_db"]:.3f} dB。采样窗 {d["sample_us"]:.3f} µs，扫描含触发延迟 {d["scan_us"]:.2f} µs。下表比较稳态目标与有限增益电路直流解。最后一列来自电荷转移模型。</p>
<section>{table("通道 接口 ADC脚 次序 输入_V 目标_V 电路_V 预计码", channels)}</section>
<p>REF3433 给调理链提供偏置。LQFP48 的转换参考是 VDDA 和 VSSA。12 位只表示标称码宽。满刻度标称 3.3 V，1 LSB 约 {d["lsb_v"] * 1e3:.4f} mV。误差情景按绝对值相加为 {d["error"]["absolute_mv"]:.3f} mV。</p>
<div class="pair"><section><h3>误差分配</h3>{table("来源 输出等效_mV", [(k, round(x * 1e3, 6)) for k, x in bounds])}</section>
<section><h3>接口资源</h3>{table("网络 MCU焊盘", sorted(f["pins"].items()))}</section></div>
<h2>供电与板级反馈</h2><div class="chain"><b>5 V 输入</b>→<b>TLV75533</b>→<b>3.3 V 数字及模拟电源</b>　<b>5 V 输入</b>→<b>REF3433</b>→<b>各路偏置缓冲</b></div>
<p>按分配电流估算，峰值工况的供电与回流联合最大压降为 {pi["metrics"]["max_drop_v"] * 1000:.4f} mV，最差端口 {pi["worst_pin"]}。网格步长 {pi["pitch_um"]} µm。温升按假设热路径计算。</p>
<section>{table("模式 3V3_mA 输入_W 稳压损耗_W 假设温升_K", [[k, round(x["vcc_a"] * 1e3, 2), round(x["input_w"], 6), round(x["ldo_w"], 6), round(x["rise_k"], 2)] for k, x in a["power"]["modes"].items()])}</section>
<h2>测试与证据</h2><p>本次回读 {count["routes"]}/{count["nets"]} 个设计网络，定向检查 {count["passed"]}/{count["cases"]}。A 装配运动检查 {scene["counts"]["motions"]} 项，确定失败 {scene["counts"]["fail"]}，尺寸未定 {scene["counts"]["unknown"]}。夹具未验证接触力和电气性能。</p>
<section>{table("目标 探针 针尖 针管", [[name, x["pin"], x["tip"], x["holder"]] for name, x in fr["access"].items()])}</section>
<nav><a href="A/plan.json">实验计划</a><a href="A/scanner.json">离线激励与码表</a><a href="A/fixture/wiring.csv">接线表</a><a href="A/case/report.json">装配问题</a><a href="validation.json">独立复算</a><a href="faults.json">故障注入</a><a href="performance.json">性能</a></nav>
<h2>产品变体与成本</h2><section>{table("项目 通道 板框_mm 器件 网络 过孔 探测点 波特率 占用 峰值_W 加工情景_USD", boards)}</section>
<p>加工费为本地经济工艺情景，A 的费用为 {direct["micro_usd"]["conversion_per_produced"] / 1e6} 美元，包含一次性工装分摊。缺少完整的同日采购报价，BOM 采购总价未知。D 的 24 V、工业输入及隔离、浪涌保护缺少资格，未输出电路。</p>
<nav>{pages}<a href="engineering.json">全体结果</a><a href="A/inventory.json">A 文件校验</a></nav>
<h2>审查前仍需处理</h2><p class="warn">核实 SWCLK 邻近线路、参考平面绕行、去耦实效、运放驱动和钳位电流。补齐 HSI 偏差、噪声、校准、上电、结温及线缆实测。审查外壳开窗、连接器公差和探针机械可达性。不能据此认定工业可靠性或协议合规。</p></main></html>"""
    (OUT / "index.html").write_text(body, encoding="utf8", newline="\n")


def audit():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=True)
        except Exception:
            browser = pw.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(offline=True)
        problems = []
        page.on("pageerror", lambda e: problems.append(str(e)))
        page.on(
            "request",
            lambda x: (
                problems.append(x.url)
                if x.url.startswith(("http:", "https:"))
                else None
            ),
        )
        page.goto((OUT / "index.html").resolve().as_uri())
        for href in page.locator("a").evaluate_all(
            "els=>els.map(e=>e.getAttribute('href'))"
        ):
            assert (OUT / Path(unquote(href))).is_file(), href
        assert page.locator("img").evaluate_all("e=>e.every(x=>x.naturalWidth>0)")
        for width in (390, 1280):
            page.set_viewport_size(dict(width=width, height=820))
            assert page.evaluate(
                "document.documentElement.scrollWidth<=window.innerWidth"
            )
        for file in ["A/case/index.html", "A/fixture/fixture/index.html"]:
            page.goto((OUT / file).resolve().as_uri())
            page.locator("#iso").click()
            page.locator("#side").click()
        assert not problems, problems
        browser.close()
    print("Offline dossier, local links, images and two 3D views checked")


if __name__ == "__main__":
    render()
    audit()
