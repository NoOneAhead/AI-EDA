"""Offline review. Graphics are derived from the same delivered ledger and traces."""

from common_024 import read, run, Path, save, enc
import html
import numpy as np
from collections import Counter

O = Path("output/v0.27.0")


def get(p):
    return read(O / (p + ".json"))


def diagram(d):
    lines = [r for link in get(d + "/assembly")["ports"] for r in link["map"]]
    result = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="820" height="760" viewBox="0 0 820 760" font-family="Consolas,monospace" font-size="16" fill="#163750"><rect width="820" height="760" fill="white"/><g text-anchor="middle"><text x="130" y="34">Power / TSW</text><text x="410" y="34">Net / load (mA)</text><text x="690" y="34">Control / SSW</text>'
    ]
    for j, v in enumerate(lines):
        y = 68 + j * 34
        color = "#007878" if v["net"] != "GND" else "#54738c"
        for x, k in [(130, "left"), (690, "right")]:
            result.append(f'<text x="{x}" y="{y}">{html.escape(v[k])}</text>')
        result.append(
            f'<path d="M180 {y - 5}h118m224 0h118" stroke="{color}" stroke-width="2"/><text x="410" y="{y}" fill="{color}">{html.escape(v["net"])} / {v["amps"] * 1e3:g}</text>'
        )
    (O / d / "interconnect.svg").write_bytes(("".join(result) + "</g></svg>").encode())


def section():
    q = read("examples/system27/field-stage.json")
    for p in q["ports"]:
        p["sections"][0].update(columns=20, rows=4)
    q["deck"] = False
    v = run(q)
    graph = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="860" height="530" viewBox="0 0 860 530" font-family="Consolas,monospace" font-size="17" fill="#17354e"><rect width="860" height="530" fill="white"/>'
    ]
    g = np.array(v["geometry"])
    rows = []
    for n, i in enumerate([0, -1]):
        r = v["rows"][i]
        uv = np.array(r["currents"])
        density = np.linalg.norm(uv[0] - uv[1], axis=1) / (g[:, 3] * g[:, 4]) * 1e-6
        rows.append(dict(hz=r["hz"], density_a_mm2=density.tolist()))
        y0 = 54 + n * 248
        graph.append(
            f'<text x="30" y="{y0 - 22}">{r["hz"] / 1e6:g} MHz    +1 A / -1 A     max |J| = {max(density):.1f} A/mm²</text>'
        )
        for j, (_, x, y, w, h, _) in enumerate(g):
            col = min(1, density[j] / 150)
            rgb = tuple(
                int(u)
                for u in (
                    (1 - col) * np.array([186, 226, 243])
                    + col * np.array([173, 24, 37])
                )
            )
            graph.append(
                f'<rect x="{430 + (x - w / 2) * 500000:.2f}" y="{y0 - (y + h / 2) * 388000:.2f}" width="{w * 500000:.2f}" height="{h * 388000:.2f}" fill="rgb{rgb}"><title>{density[j]:.3f} A/mm²</title></rect>'
            )
    graph.append(
        '<text x="30" y="505">Projected section    0 → 150 A/mm² (clipped)    x and y scaled separately</text></svg>'
    )
    (O / "A/section.svg").write_bytes("".join(graph).encode())
    save(
        O / "A/section.json",
        dict(
            request=q,
            geometry=v["geometry"],
            rows=rows,
            scope="Common-axis port difference, not board fields",
        ),
    )


def sample(src):
    d = O / src
    v = read(d / "result.json")
    w = np.load(d / "trace.npz")["power"]
    c = v["cycle"]
    l = c["ledger"]
    # Preserve extrema within each time bucket across all plotted channels.
    w = w[:, [0, 6, 16, 26, 12, 22, 32, 5, 15, 25]]
    w[:, 0] *= 1e6
    keep = {0, len(w) - 1}
    for a, b in zip(
        *[
            np.searchsorted(w[:, 0], np.linspace(0, 50, 451))[j : j + 450]
            for j in range(2)
        ]
    ):
        if b > a:
            s = w[a:b, 1:]
            for f in [np.argmin, np.argmax]:
                keep.update(a + f(s, axis=0))
    rows = v["sampling"]["filters"][0]["tests"]
    return dict(
        src=src,
        w=w[sorted(keep)].round(6).tolist(),
        peak=max(v["peaks_v"]),
        iters=c["iterations"],
        error=l["error_j"],
        heat=l["heat_w"],
        power=l["input_w"],
        points=[
            dict(phase=x["phase"], corner=x["corner"], **p)
            for x in rows
            for p in x["schedule"]["points"]
        ],
        branches={k: round(b["w"], 9) for k, b in l["branches"].items() if b["w"] != 0},
    )


def run_report():
    diagram("E")
    diagram("F")
    section()
    sweep = get("E/optimization")["by_boundary"]
    table = []
    for g in ["trials", "mid", "long"]:
        for r in sweep[g]:
            table.append(
                dict(
                    r,
                    dead=dict(trials=150, mid=265, long=450)[g],
                    gate=r["path"].split("/")[-1],
                )
            )
    refined = get("E/stress/refined/decision")
    diagram("E/stress/refined")
    diagram("E/stress/thick")
    extra = [
        dict(row, gate=g["ohm"], dead=265)
        for g in [get("E/stress/decision"), refined, get("E/stress/thick/decision")]
        for row in g["rows"]
    ]
    d = dict(
        extra=extra,
        waves=[
            sample(x)
            for x in (
                "E/stress/thick/graph-24-1/60.4/2",
                "E/stress/refined/graph-24-1/60.4/2",
                "E/mid/56/2",
                "F/feedback/2",
                "C/conditioned/0",
                "C/conditioned/7",
            )
        ],
        faults=get("E/faults")["rows"],
        sweep=table,
        b=get("B/snubber"),
        fields=get("A/field"),
        coverage=get("C/coverage")["stats"],
        old=get("C/old")["stats"],
        contacts=get("E/stress/thick/contact"),
        limits=get("limits")["rows"],
    )
    (O / "review.html").write_bytes(
        PAGE.replace("@DATA@", enc(d).decode().replace("<", r"\u003c")).encode()
    )


PAGE = r"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>三相驱动器工程审查 · AI-EDA 0.27</title>
<style>
*{box-sizing:border-box}body{margin:0 auto;max-width:1240px;padding:0 4vw 32px;background:#f6fafc;color:#153750;font:16px/1.55 "Microsoft YaHei UI",sans-serif;font-variant-numeric:tabular-nums}
header,nav,.line{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
header{padding:22px 0 16px}h1,h2,p{margin:0}h1{font-size:clamp(21px,2.6vw,31px);font-weight:650}h2{font-size:19px}p{max-width:70ch;margin:12px 0}a{color:#006767;text-underline-offset:4px}small,footer{color:#406078;font-size:14px}
nav{border-block:1px solid #adbfcc;gap:0;justify-content:start}button,select{font:inherit;color:inherit;padding:8px 13px;border-radius:0;border:1px solid #9ab1c0;background:white;cursor:pointer}button{border:0;background:none;border-bottom:3px solid transparent}button[aria-selected=true]{border-color:#007575;color:#006968;font-weight:bold;background:#e2f1f2}button:hover{background:#d3e9ee}button:focus-visible,select:focus-visible{outline:3px solid #1963ae}
.line{margin:20px 0 12px}.warn{color:#9c3420;font-weight:bold}.yes{color:#00685f;font-weight:bold}
canvas{width:100%;display:block;height:346px;touch-action:pan-y;background:#102e46}
aside{display:flex;gap:6px 26px;flex-wrap:wrap;padding:9px 0;color:#244760}output{color:#f1fbff;background:#102e46;display:block;padding:0 18px 12px;font-family:Consolas,monospace;min-height:36px}
.scroll{overflow:auto;max-height:530px;margin:10px 0 18px}
table{border-spacing:0;width:100%;font-size:14px;white-space:nowrap;text-align:right}
td,th{padding:8px 11px;border-bottom:1px solid #d0dfe7}td:first-child,th:first-child{text-align:left}
th{position:sticky;top:0;background:#e2edf3}tr:hover{background:#dfedf3}
img{display:block;max-width:100%;max-height:73vh;margin:auto}footer{border-top:1px solid #adc3ce;margin-top:24px;padding-top:12px}
[hidden]{display:none!important}details{padding-block:6px}summary{cursor:pointer;color:#006968}
@media(max-width:600px){body{font-size:14px}button,select{padding:8px}canvas{height:280px}nav{justify-content:space-between}header{gap:6px}}
</style>
<header><h1>三相驱动器工程审查</h1><small>AI-EDA v0.27.0　离线计算　<span class="warn">系统未放行</span></small></header>
<p class="warn">厚铜候选的局部温升超过 55 K，低侧采样仍有盲区。<a href="disposition.json">阻断清单</a></p><nav id="tabs"></nav>
<section><div class="line"><select id="board" aria-label="选择工况"><option>厚铜 E　60.4 Ω</option><option>复核 E　60.4 Ω</option><option>分板 E　56 Ω</option><option>迁移 F　105 µm</option><option>原板 C　基线</option><option>原板 C　47 Ω</option></select><select id="channel" aria-label="波形"><option>相电流 / A</option><option selected>低侧 VDS / V</option><option>分流器电流 / A</option></select></div>
<canvas tabindex="0" aria-label="单周期波形，左右方向键读取数值"></canvas><output></output><aside id="metric"></aside>
<div class="line"><h2>周期内的采样判定</h2><select id="corner" aria-label="测量角"></select></div>
<div id="points"></div><div id="branch"></div></section>
<section hidden><h2 class="line">同一边界内比较候选</h2><p>电热反馈全过程必须满足 58 V、55 K 和 50 mV 门槛。表中功率扣除负载电阻。采样和硬件资格单独审查。</p><div id="trials"></div><h2>电荷模型与栅阻复核</h2><p>56 Ω 在另一套端电荷模型下超过 60 V。下面按栅阻、模型、母线电压及反电动势倍率列出重新布板后的结果。表内温升按原网格计算。70 µm 铜的 60.4 Ω 方案改用细网格后达到 59.28 K，超过 55 K。完整系统仍受采样和保护资格阻断。</p><div id="retry"></div><h2>厚铜热点局部复核</h2><p>在最坏工况固定功耗，细化 DREV 焊盘及其附近铜。原网格通过的热门槛在下表的局部模型中失败。<a href="disposition.json">查看全部阻断项</a></p><div id="heat"></div><h2>补充工况</h2><p>仅改变外部激励、模型或步长容差，沿用末轮温度。峰值试算没有覆盖持续时间。</p><div id="limits"></div></section>
<section hidden><div class="line"><h2>两板与互连</h2><select id="pcb" aria-label="板源"><option value="E/stress/thick/power">厚铜功率板 E</option><option value="E/stress/refined/power">功率板 E　60.4 Ω</option><option value="E/power">功率板 E　56 Ω</option><option value="D">控制板 D</option><option value="F/power">功率板 F</option></select><select id="view" aria-label="审查层"></select></div><p id="files"></p><a id="large"><img id="map" alt="工程审查图"></a><p>点击原图放大。ERC、几何布通和独立 CAM 回读不覆盖插接空间、绝缘、封装与工艺资格。</p></section>
<section hidden><div class="line"><h2>硬件保护</h2><select id="mode" aria-label="故障模式"></select></div><p>486 个暴露样本含正常工况。234 个满足条件逻辑，48 个行为未知。传播时间使用声明边界，全部缺少 SOA 放行证据。</p><div id="fault"></div><a href="E/faults.json">完整故障矩阵</a></section>
<section hidden><h2 class="line">吸收支路的整周期平均功率</h2><p>原 80 mW 条件适用于吸收电阻。历史双脉冲的两个换流窗折算 74.46 mW，整条记录折算 139.53 mW。下表采用 50 µs 周期稳态，峰值承载和纹波资格仍未知。</p><div id="snub"></div><a href="B/snubber.json">启动能量、温升与器件降额</a></section>
<section hidden><h2 class="line">铜截面电流密度</h2><img src="A/section.svg" alt="等幅反向一安激励，直流和高频截面电流密度"><p>功率板 SW0 直段和局部 L2 回流窗的平行截面投影。颜色按电流密度幅值映射，红端截在 150 A/mm²。下表为各结构单导体或差模输入，不代表整个回路阻抗。</p><div id="axial"></div><a href="A/section.json">投影模型和单元数据</a></section>
<footer>仅供工程复核。没有实物测试、功能安全认证或制造放行。　<a href="acceptance.json">软件验收</a>　<a href="C/coverage.json">连续采样</a>　<a href="traces.json">波形清单</a></footer>
<script>const D=@DATA@,$=x=>document.getElementById(x),f=(n,d=3)=>typeof n==='number'?n.toFixed(d):'—',esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;'),opt=(id,s)=>$(id).add(new Option(s,s)),table=(head,rows)=>'<div class="scroll"><table><thead><tr>'+head.split('|').map(x=>'<th>'+x+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(x=>'<td>'+x+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>',mark=(b,y='通过',n='阻断')=>b?'<span class="yes">'+y+'</span>':'<span class="warn">'+n+'</span>';

const cn={unobservable:'不可观测',adc_settling:'保持未建立',amplifier:'放大器恢复',valid:'有效'};
const cv=document.querySelector('canvas'),ctx=cv.getContext('2d'),board=$('board'),channel=$('channel'),corner=$('corner'),phase=['U','V','W'];
let cursor=10.2,swatch=['#51d6d0','#ffd184','#e2b2ff'];
function scope(){
 const z=D.waves[board.selectedIndex],a=z.w,n=channel.selectedIndex*3+1,w=cv.clientWidth,h=cv.clientHeight,r=window.devicePixelRatio||1;if(!w)return;
 cv.width=w*r;cv.height=h*r;ctx.scale(r,r);
 let min=0,max=0,index=0;
 a.forEach((row,i)=>{if(Math.abs(row[0]-cursor)<Math.abs(a[index][0]-cursor))index=i;for(let j=n;j<n+3;j++){min=Math.min(min,row[j]);max=Math.max(max,row[j])}});
 const span=Math.max(.01,max-min),x=t=>46+t*(w-65)/50,y=v=>h-34-(v-min)*(h-64)/span;
 ctx.font='13px Consolas,monospace';ctx.fillStyle='#c2deeb';ctx.strokeStyle='#34516a';ctx.beginPath();
 for(let j=0;j<=5;j++){
 let t=10*j,b=min+j*span/5;ctx.moveTo(x(t),16);ctx.lineTo(x(t),h-30);ctx.moveTo(46,y(b));ctx.lineTo(w-19,y(b));ctx.fillText(t,x(t)-5,h-10);ctx.fillText(f(b,1),4,y(b)+4)}
 ctx.stroke();
 ctx.fillText('µs',8,h-10);
 for(let j=0;j<3;j++){ctx.beginPath();ctx.strokeStyle=swatch[j];ctx.lineWidth=1.6;for(let d of a)ctx.lineTo(x(d[0]),y(d[n+j]));ctx.stroke()}
 let q=a[index];ctx.strokeStyle='#fff';ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(x(q[0]),10);ctx.lineTo(x(q[0]),h-30);ctx.stroke();
 document.querySelector('output').innerHTML=f(q[0])+' µs　'+phase.map((k,j)=>'<span style="color:'+swatch[j]+'">'+k+' '+f(q[n+j])+'</span>').join('　');
}
cv.onpointermove=e=>{cursor=Math.max(0,Math.min(50,(e.offsetX-46)*50/(cv.clientWidth-65)));scope()};
cv.onkeydown=e=>{if(['ArrowLeft','ArrowRight'].includes(e.key)){cursor=Math.max(0,Math.min(50,cursor+(e.key==='ArrowLeft'?-.1:.1)));scope()}};
function show(){
 let z=D.waves[board.selectedIndex],p=z.points.filter(t=>t.corner===corner.selectedIndex);
 $('metric').innerHTML=['六管峰值 '+f(z.peak,2)+' V','正向输入 '+f(z.power)+' W','周期残差能量 '+f(z.error*1e9,2)+' nJ','有效点 '+z.points.filter(t=>t.valid).length+' / '+z.points.length,'<a href="'+z.src+'/result.json">原始记录</a>'].map(t=>'<span>'+t+'</span>').join('');
 $('points').innerHTML=table('相|时刻 µs|实际 A|分流 A|差模 mV|保持 V|码值|误差 A|判定',p.map(t=>[phase[t.phase],f(t.time_s*1e6),f(t.phase_a),f(t.shunt_a),f(t.differential_v*1e3),f(t.hold_v,5),t.code,f(t.phase_error_a), mark(t.valid,'有效',cn[t.status]||t.status)]));
 $('branch').innerHTML='<details><summary>支路平均功率与能量账本</summary><p>负号表示向网络供电。热功率含外部负载。</p>'+table('支路|W',Object.entries(z.branches).map(([k,v])=>[esc(k),f(v,7)]))+'</details>';scope()
}
for(let i=0;i<6;i++)opt('corner','测量参数组 '+i);
board.onchange=corner.onchange=show;channel.onchange=window.onresize=scope;
$('trials').innerHTML=table('栅阻 Ω|死区 ns|峰值 V|温升 K|损耗 W|有效点|功率门槛',D.sweep.map(r=>['<a href="'+r.path.split('v0.27.0/')[1]+'/history.json">'+r.gate+'</a>',r.dead,f(r.peak_v),f(r.rise_k),f(r.loss_w),r.required?r.valid+'/'+r.required:'—',r.block?esc(r.block.slice(0,30)):mark(r.pass_power)]));
$('retry').innerHTML=table('栅阻 Ω|铜厚 µm|模型、电压、倍率|峰值 V|温升 K|压降 mV|有效点|功率门槛',D.extra.map(r=>['<a href="'+r.path.split('v0.27.0/')[1]+'/history.json">'+r.gate+'</a>',r.path.includes('/thick/')?105:70,r.name,f(r.peak_v),f(r.rise_k,5),f(1e3*r.drop_v),r.required?r.valid+'/'+r.required:'—',mark(r.pass_power)]));
$('heat').innerHTML=table('网格 µm|细化倍率|接触步长 µm|热点|温升 K|55 K 门槛',D.contacts.map(r=>[r.h_um,r.factor||'均匀',r.contact_um||'—',r.hot||'—',f(r.rise_k),r.ok?mark(r.rise_k<=55):'无结果']));
$('limits').innerHTML=table('方案|条件|电荷模型|峰值 V|吸收 mW|周期闭合',D.limits.map(r=>[esc(r.source),r.condition,r.mode,f(r.peak_v),f(r.sw_w*1000),mark(r.closed)]));
const names={temperature:'温度',current:'电流密度',drop:'压降',netlist:'逻辑原理图',interconnect:'板间互连'};
for(let j=1;j<7;j++)names['L'+j]='铜层 '+j;
for(let [k,v]of Object.entries(names))$('view').add(new Option(v,k));
function view(){
 let p=$('pcb').value,k=$('view').value;let parent=p==='D'?'E':p.slice(0,-6);let src=(k==='interconnect'?parent:p)+'/'+k+'.svg';
 $('large').href=$('map').src=src;$('files').innerHTML=[['source.board','板源'],['cam/BOM.csv','板级 BOM'],['cam/manifest.json','制造清单'],['verified.json','独立回读']].map(([k,v])=>'<a href="'+p+'/'+k+'">'+v+'</a>').join('　')+'　<a href="'+parent+'/bom.csv">系统 BOM</a>'
}
$('view').onchange=$('pcb').onchange=view;
for(const k of new Set(['全部模式',...D.faults.map(r=>r.mode)]))opt('mode',k);
function faults(){
 let a=D.faults.filter(r=>!$('mode').selectedIndex||r.mode===$('mode').value);
 $('fault').innerHTML=table('样本|输入 V|检测|锁存|关断|包络 mJ|条件逻辑',a.map(r=>[esc(r.id),f(r.pin_v),r.detected?'是':'否',r.latched?'是':'否',r.disabled?'是':'否',r.envelope_j==null?'—':f(r.envelope_j*1e3),mark(r.conditional,'满足',r.unknown?'未知':'未满足')]))
}
$('mode').onchange=faults;
$('snub').innerHTML=table('方案|工况|平均 mW|裕量 mW|峰值 W|纹波 A|启动 µJ|温升 K',D.b.map(r=>[r.id,r.corner,f(r.pss_w*1000),f(80-r.pss_w*1000),f(r.peak_w),f(r.rms_a),f(r.startup_j*1e6),f(r.rise_k)]));
$('axial').innerHTML=table('结构|细化|直流 mΩ|50 MHz mΩ|独立 KKT 残差',D.fields.map(r=>[r.name,r.mesh,f(1e3*r.dc),f(1e3*r.series.at(-1)[1]),r.residual.toExponential(3)]));
['三相波形','候选对比','两板图纸','保护矩阵','吸收支路','截面场'].forEach((name,i)=>{let button=document.createElement('button');button.textContent=name;button.onclick=()=>{document.querySelectorAll('section').forEach((s,j)=>s.hidden=i!==j);document.querySelectorAll('button').forEach((b,j)=>b.setAttribute('aria-selected',i===j));if(!i)scope()};$('tabs').append(button)});
$('tabs').firstChild.click();show();view();faults();
</script></html>"""
if __name__ == "__main__":
    run_report()
