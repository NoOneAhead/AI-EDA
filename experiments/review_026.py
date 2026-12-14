"""Generate self-contained local plots; no remote assets, measurements or JS libraries."""

from field_026 import *
import json


def flux_maps():
    m = np.load(O / "A/map.npz")
    for dataset, name, title in [
        ("current_a_m2", "J", "|J| · A/m² · log10"),
        ("probe_t_per_a", "B", "|B| · μT/A · z = 4 mm"),
    ]:
        p, v = m[dataset].transpose(1, 0, 2)
        val = np.linalg.norm(v, axis=1)
        if name == "B":
            val *= 1e6
            lo, hi = 0, max(val)
        else:
            val = np.log10(np.maximum(val, 1.0))
            lo, hi = 0, max(val)
        scale = np.array(
            [
                [11, 26, 43],
                [19, 78, 119],
                [10, 164, 156],
                [151, 224, 126],
                [255, 201, 89],
                [255, 97, 58],
            ]
        )

        def color(u):
            z = np.clip(u, 0, 1) * 4.9999
            k = int(z)
            return "#%02x%02x%02x" % tuple(
                ((1 - z + k) * scale[k] + (z - k) * scale[k + 1]).astype(int)
            )

        lines = [
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 670 575"><rect width="100%" height="100%" fill="#0b1a2b"/><g font-family="Consolas,monospace" fill="#fff" font-size="14">',
            f'<text x="42" y="26">{title}</text>',
        ]
        for i in range(0, 55, 6):
            lines.append(
                f'<text x="{42 + 10 * i}" y="545" text-anchor="middle">{i}</text>'
            )
        for i in range(0, 49, 6):
            lines.append(
                f'<text x="22" y="{524 - 10 * i}" text-anchor="middle">{i}</text>'
            )
        lines.append(
            '<text x="612" y="545">mm</text></g><g transform="translate(42,520) scale(10,-10)">'
        )
        for i in np.argsort(val):
            x, y, z = p[i] * 1000
            c = color((val[i] - lo) / (hi - lo))
            if name == "J":
                lines.append(f'<circle cx="{x:.3f}" cy="{y:.3f}" r=".135" fill="{c}"/>')
            else:
                lines.append(
                    f'<rect x="{x - 1}" y="{y - 1}" width="2.01" height="2.01" fill="{c}"/>'
                )
        lines.append("</g>")
        for i in range(110):
            lines.append(
                f'<rect x="612" y="{42 + 4 * i}" width="12" height="5" fill="{color(1 - i / 109)}"/>'
            )
        for j in range(6):
            lines.append(
                f'<text x="629" y="{51 + 86 * j}" font-size="11" font-family="Consolas" fill="#fff">{hi - (hi - lo) * j / 5:.1f}</text>'
            )
        (O / f"A/{name}.svg").write_bytes(("".join(lines) + "</svg>").encode())


def plots():
    def samples(x, columns, scale=1):
        a = np.c_[x[:, 0] * 1e6, x[:, columns] * scale]
        return np.round(a, 8).tolist()

    traces = []

    def plot(title, unit, labels, data, src):
        traces.append(
            dict(title=title, unit=unit, labels=labels, data=data, source=src)
        )

    for name, path in [("重布板", "pcb4"), ("原板", "base")]:
        z = np.load(O / f"D/{path}/0/trace.npz")
        x = z["power"]
        src = f"D/{path}/0/result.json"
        for k, t, u in [
            (4, "开关节点", "V"),
            (6, "负载电流", "A"),
            (5, "分流电流", "A"),
            (10, "下管栅压", "V"),
        ]:
            plot(
                name + " · " + t,
                u,
                ["U", "V", "W"],
                samples(x, [k, k + 10, k + 20]),
                src,
            )
        for k, t, unit, scale in [
            (9, "开关干扰", "mV", 1000),
            (2, "差模输入", "mV", 1000),
            (3, "共模输入", "mV", 1000),
            (5, "放大器输出", "V", 1),
            (7, "保持电压", "V", 1),
            (8, "总电流误差", "mA", 1000),
        ]:
            y = np.column_stack(
                [z["f0_p0"][:, 0]] + [z[f"f0_p{i}"][:, k] for i in range(3)]
            )
            plot(
                name + " · " + t,
                unit,
                ["U", "V", "W"],
                samples(y, [1, 2, 3], scale),
                src,
            )
    for key, title in [(0, "半桥原板"), (1, "上版 11"), (7, "本版 7")]:
        folder = f"C/hardware/{key}"
        x = np.load(O / folder / "wave.npz")["wave"]
        plot(
            title + " · VDS",
            "V",
            ["下管", "上管"],
            samples(x, [1, 23]),
            folder + "/pulse.json",
        )
    return traces


def main():
    flux_maps()
    rows = read(O / "C/screen.json")["trials"]
    grid = []
    for i, r in enumerate(rows):
        g = r["change"]
        rc = g.get("snubber", {})
        name = f"{i}　{g.get('rg_ohm', 4.7)} Ω　" + (
            f"{rc['r_ohm']} Ω × {rc['c_f'] * 1e9:g} nF" if rc else "无吸收"
        )
        grid.append(
            dict(
                name=name,
                cells=[
                    [
                        int(x["ok"]),
                        round(x["burden"], 5),
                        x["dominant"],
                        *[
                            round(x["metrics"][k], 6)
                            for k in ("peak_v", "high_peak_v", "id_a", "gate_pp_v")
                        ],
                        round(x["metrics"]["snubber_j"] * 2e7, 4),
                    ]
                    for x in r["rows"]
                ],
            )
        )
    params = read(P / "C.json")["scenarios"]
    d = read(O / "D/hardware.json")
    qoss = ""
    for k, v in read(O / "B/models.json").items():
        a = v["audit"]["audit"]
        qoss += f'<tr><th>{k}</th><td>{a["reference_nc"]:g}</td><td>{a["old_nc"]:.2f}</td><td>{a["predicted_nc"]:.2f}</td><td class="{"good" if abs(a["predicted_rel"]) <= 0.1 else "bad"}">{a["predicted_rel"]:+.2%}</td></tr>'
    html = PAGE.replace("%%models%%", qoss).replace(
        "%%payload%%",
        json.dumps(
            dict(traces=plots(), grid=grid, params=params),
            ensure_ascii=False,
            separators=(",", ":"),
        ),
    )
    html = html.replace("%%gain%%", f"{d['relative_reduction']:.2%}")
    (O / "review.html").write_bytes(html.encode())


PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI-EDA 0.26　铜、电路与采样</title>
<style>
:root{--ink:#142635;--teal:#006b58;--rule:#bed0cd;--paper:#f7faf9;--amber:#ab410a}
*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.65 "Microsoft YaHei UI","PingFang SC",sans-serif}main,header{width:min(1296px,93vw);margin:auto}
header,.flex,nav,.legend{display:flex;align-items:center;justify-content:space-between;gap:15px;flex-wrap:wrap}header{padding:17px 0;border-bottom:1px solid var(--rule)}header b{font:700 18px Consolas,monospace}nav{justify-content:start}a{color:var(--teal);text-decoration:underline;text-underline-offset:4px}nav a{text-decoration:none}a:hover{text-decoration:underline}
h1{font-size:clamp(27px,3.4vw,48px);font-weight:680;letter-spacing:-.045em;line-height:1.24;margin:32px 0 10px}h2{font-size:23px;margin:0;line-height:1.5}
h3{margin:0 0 8px}section{padding:30px 0;border-bottom:1px solid var(--rule)}p{max-width:78em;text-wrap:pretty;margin:8px 0 17px}small,.muted{font-size:13px;color:#466154}
select,button,input{font:inherit;cursor:pointer}select,button{background:#fff;border:1px solid #91a5a2;color:var(--ink);padding:5px 12px;border-radius:4px}button:hover,select:hover{border-color:var(--teal)}
:focus-visible{outline:3px solid #1280e7;outline-offset:2px}
.scope{background:#101f2c;color:#eef7f7;display:grid;grid-template-columns:minmax(0,1fr) 262px;margin-top:16px;overflow:hidden;border-radius:5px}
canvas{width:100%;height:350px;display:block;touch-action:pan-y}
aside{padding:18px 22px;background:#182e3d;line-height:1.8}aside a{color:#a0f1e3}aside small{color:#c6d9dc}output{display:block;font:17px/1.88 Consolas,monospace;font-variant-numeric:tabular-nums;margin:15px 0}aside input{width:100%;accent-color:#64daba}
.note{color:var(--amber)}.good{color:var(--teal)}.bad{color:var(--amber)}
.table{overflow:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;white-space:nowrap;text-align:right}td,th{padding:7px 11px;border-bottom:1px solid var(--rule)}th:first-child{text-align:left}
#matrix th{font:14px/1.6 Consolas,"Microsoft YaHei",monospace}#matrix td{padding:2px}#matrix button{display:block;min-width:42px;width:100%;font:14px/1.6 Consolas,monospace;padding:3px;border:0;border-radius:2px}#matrix button.chosen{outline:2px solid var(--ink);outline-offset:0}
#case{margin-top:16px;background:#e3efec;padding:14px 18px;min-height:80px}details{margin:10px 0}summary{cursor:pointer}#sheet{display:block;max-height:560px;width:100%;object-fit:contain;background:#e9eeef;margin-top:17px}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:46px}.cols>*{min-width:0}footer{padding:22px 0 50px}footer a{display:inline-block;margin:0 20px 12px 0}
@media(max-width:800px){.scope,.cols{grid-template-columns:1fr}.cols{gap:20px}canvas{height:270px}aside{padding:12px 18px}output{margin:4px 0;font-size:15px}output div{display:inline-block;margin-right:14px}nav{gap:12px}h1{margin-top:20px}section{padding:21px 0}th,td{padding:6px}header{gap:5px}}
</style>
<header><b>AI-EDA　0.26.0</b><nav><a href="#signal">三相波形</a><a href="#matrix">半桥筛查</a><a href="#copper">铜与热场</a><a href="#models">器件误差</a></nav><span class="note">离线仿真 · 未实测</span></header>
<main><h1>开关干扰如何传到采样端</h1>
<p>同一组激励下，重布板的最坏干扰从 238.73 mV 降至 46.62 mV，降幅 %%gain%%。截止时刻的总测量误差仍达 85.40 mA。</p>
<section id="signal"><div class="flex"><h2>三相共母线换流</h2><div><select id="signalType" aria-label="波形"></select> <button id="zoom">全时段</button></div></div>
<div class="scope"><canvas aria-label="三相波形图"></canvas><aside><small>游标读数　·　最近采样点</small><output></output>
<input aria-label="时间游标" type="range" min="0" max="10000" id="cursor" value="5100">
<small>移动指针或用方向键读数<br>图中显示单次错峰激励</small><br><a id="source">查看原始求解记录</a></aside></div>
<p class="muted">全组共 6 种激励 × 6 个公差与耦合情景 × 3 相。图中干扰为注入与抑制耦合后的配对差值。分流器只在对应下管回流期间跟踪相电流。<a href="D/hardware.json">逐组结果</a>　<a href="D/search.json">候选与失败</a></p></section>
<section><div class="flex"><h2>半桥的 192 个电气筛查点</h2><a href="C/verified.json">查看精细复算</a></div>
<p>单元格显示各电气指标与原限值之比的最大值。绿色点满足电气初筛，橙色点存在越限或边沿问题。选择单元格查看工况。</p>
<div class="table"><table id="matrix"></table></div><div id="case" aria-live="polite"></div>
<p class="muted">候选 1 复现上版 11。候选 7 的历史事件窗口损耗通过筛查，按整段双脉冲重复的严苛工况超过 80 mW。器件脉冲额定、SOA 和结温边界仍待核实。</p></section>
<section id="copper"><div class="flex"><h2>铜、电磁场与温度</h2><div><select id="board" aria-label="工程"></select> <select id="view" aria-label="图层"></select></div></div>
<a id="large" target="_blank"><img id="sheet" alt="工程审查图"></a><p id="caption" class="muted"></p></section>
<section class="cols" id="models"><div><h2>六款器件的 Qoss 留出核查</h2>
<p>30 V、VGS = 0。电荷单位为 nC。表格约束情景只用于敏感性分析。</p>
<div class="table"><table><thead><tr><th>料号</th><th>原厂</th><th>上版</th><th>曲线模型</th><th>偏差</th></tr></thead><tbody>%%models%%</tbody></table></div></div><div>
<h2>哪些结论可以复用</h2>
<details open><summary>求解器在同一方程上的差异</summary><p>原半桥保留 1.30 至 1.46 μs 的有符号积分窗口。两种积分方法细化后差异缩小。独立工具在一部分更细步长下仍失败。<a href="oracle/fine.json">查看全部细化记录</a></p></details>
<details open><summary>储能状态收敛的局限</summary><p>新双路电流测量板的理想斜坡激励触发了梯形积分的电压交替振荡。后向欧拉和 TR-BDF2 与解析电压吻合。<a href="F/check.json">核对 F 板</a></p></details>
<details><summary>工业电源与模拟端口</summary><p>将 p06 输入电流投影到另一块八层模拟板的输入端，计算分压与电流接收端的干扰。<a href="E/response.json">查看边界</a></p></details></div></section>
<footer><a href="acceptance.json">历史回归</a><a href="A/order.json">Touchstone 顺序</a><a href="B/models.json">器件审计</a><a href="bench.json">性能数据</a><a href="inventory.json">文件摘要</a></footer></main>
<script>
const $=id=>document.getElementById(id),payload=%%payload%%,traces=payload.traces;
const colors=['#5be6c4','#ffbf68','#8fbaff'],canvas=document.querySelector('canvas'),cx=canvas.getContext('2d');
const sel=$('signalType'),cursor=$('cursor');let zoom=true;
traces.forEach((x,i)=>sel.add(new Option(x.title,i)));
function draw(){
const x=traces[+sel.value],a=x.data,w=canvas.clientWidth,h=canvas.clientHeight,s=devicePixelRatio||1;
canvas.width=w*s;canvas.height=h*s;cx.scale(s,s);
let end=zoom?Math.min(1.6,a.at(-1)[0]):a.at(-1)[0],lo=Infinity,hi=-Infinity;
for(let r of a){if(r[0]>end)break;for(let b of r.slice(1)){lo=Math.min(lo,b);hi=Math.max(hi,b)}}
const gap=(hi-lo||1)*.09;lo-=gap;hi+=gap;
const X=t=>58+t*(w-78)/end,Y=v=>h-35-(h-72)*(v-lo)/(hi-lo);
cx.font='12px Consolas,monospace';cx.fillStyle='#bad0e3';cx.strokeStyle='#304454';cx.lineWidth=1;
for(let i=0;i<=5;i++){
 const u=lo+i*(hi-lo)/5;cx.beginPath();cx.moveTo(58,Y(u));cx.lineTo(w-20,Y(u));cx.stroke();
 cx.textAlign='right';cx.fillText(u.toFixed(hi-lo<12?2:1),50,Y(u)+4);
 const t=end*i/5;cx.beginPath();cx.moveTo(X(t),37);cx.lineTo(X(t),h-35);cx.stroke();
 cx.textAlign='center';cx.fillText(t.toFixed(2),X(t),h-14)
}
cx.fillText(x.unit,32,21);cx.fillText('μs',w-25,21);
let time=end*cursor.value/10000,k=0;
while(k+1<a.length&&Math.abs(a[k+1][0]-time)<Math.abs(a[k][0]-time))k++;
let r=a[k];cx.strokeStyle='#e6f7ff90';cx.beginPath();cx.moveTo(X(r[0]),37);cx.lineTo(X(r[0]),h-35);cx.stroke();
let text='<div>'+r[0].toFixed(5)+' μs</div>';
x.labels.forEach((label,i)=>{
 cx.strokeStyle=cx.fillStyle=colors[i];cx.beginPath();cx.lineWidth=1.7;
 for(let b of a){if(b[0]>end)break;cx.lineTo(X(b[0]),Y(b[i+1]))}
 cx.stroke();cx.fillText(label,91+56*i,21);cx.beginPath();cx.arc(X(r[0]),Y(r[i+1]),3.7,0,2*Math.PI);cx.fill();
 text+='<div style="color:'+colors[i]+'">'+label+'　'+r[i+1].toFixed(4)+' '+x.unit+'</div>'
});
document.querySelector('output').innerHTML=text;$('source').href=x.source
}
canvas.onpointermove=e=>{cursor.value=Math.max(0,Math.min(10000,(e.offsetX-58)*10000/(canvas.clientWidth-78)));draw()};
cursor.oninput=draw;sel.onchange=draw;window.onresize=draw;
$('zoom').onclick=()=>{zoom=!zoom;$('zoom').textContent=zoom?'全时段':'展开开关区';draw()};draw();
const mt=$('matrix');let header=mt.insertRow();header.innerHTML='<th>候选　栅阻　吸收支路</th>'+payload.params.map((p,i)=>'<th>'+i+'</th>').join('');
payload.grid.forEach((g,i)=>{
 let row=mt.insertRow();row.innerHTML='<th>'+g.name+'</th>';
 g.cells.forEach(([ok,ratio,key,low,high,id,gate,loss],j)=>{
 const cell=row.insertCell(),btn=document.createElement('button'),p=payload.params[j];
 btn.textContent=ratio.toFixed(2);btn.title='候选 '+i+' 工况 '+j+' '+(ok?'通过初筛':'未通过');
 btn.style.background=ok?'#b1e3d3':ratio>1.3?'#ffb189':'#f9dec8';
 btn.onclick=()=>{document.querySelector('.chosen')?.classList.remove('chosen');btn.className='chosen';
 $('case').innerHTML='<b>'+btn.title+'</b>　'+p.compact+'　'+p.bus_v.toFixed(2)+' V　'+p.temp_c.toFixed(1)+' °C　主导指标 '+key+'<br>下管 '+low.toFixed(2)+' V　上管 '+high.toFixed(2)+' V　峰流 '+id.toFixed(2)+' A　栅极振铃 '+gate.toFixed(2)+' Vpp　事件投影 '+loss.toFixed(2)+' mW'}
 cell.append(btn);if(i===7&&j===6)btn.click()
 })
})
const boards=[['半桥原板','C/hardware/0',6],['半桥上版 11','C/hardware/1',6],['半桥候选 7','C/hardware/7',6],['三相原板','D/base/hardware',6],['三相重布板','D/pcb4/hardware',6],['双路测量板','F',4],['工业模拟板','../v0.24.0/E',8]]
boards.forEach((x,i)=>$('board').add(new Option(x[0],i)));
function sheet(){
 const k=$('view').value,d=boards[+$('board').value],map=['J','B'].includes(k);
 const url=(map?'A':d[1])+'/'+k+'.svg';$('sheet').src=$('large').href=url;
 $('caption').textContent=({J:'端口 1 A 激励。按电流密度模值的常用对数着色，叠加各层单元中心，显示高值在上。',B:'板面下方 z = 4 mm 采样，色阶为磁感应强度模值。基于电流矩的近似，未作辐射场校准。',temperature:'温度为给定功率与对流条件下的板级估计。未推断芯片结温。',netlist:'按电气网络绘制的原理连接图。'})[k]||'点击查看原始矢量图。工业模拟板沿用上版几何。'
}
function board(){
 const n=+$('board').value,v=$('view');v.replaceChildren();
 let fields=n?[]:[['B','磁场探针'],['J','体电流密度']];
 fields.push(['temperature','稳态板温'],['current','铜电流'],['drop','供电压降'],['netlist','原理连接'],['loops','路径'])
 for(let i=1;i<=boards[n][2];i++)fields.push(['L'+i,'铜层 L'+i]);
 fields.forEach(([k,t])=>v.add(new Option(t,k)));sheet()
}
$('board').onchange=board;$('view').onchange=sheet;board()
</script></html>"""
if __name__ == "__main__":
    main()
