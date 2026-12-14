"""Standalone inspection of native traces. All candidates and all errors remain visible."""

import json
from engineering_025 import OUT, read, np


def chart(folder):
    a = read(folder / "result.json")
    path = folder.relative_to(OUT).as_posix()
    v = np.load(folder / "trace.npz")["si"]
    pts = [0, len(v) - 1]
    # Per-bin extrema preserve brief excursions. Full precision remains in trace.npz.
    groups = np.searchsorted(v[:, 0], np.linspace(0, v[-1, 0], 621))
    for i, j in zip(groups, groups[1:]):
        if i == j:
            continue
        pts.extend(
            [
                i + int(fn(v[i:j, k]))
                for k in [1, 2, 3, 4, 23]
                for fn in [np.argmin, np.argmax]
            ]
        )
    x = v[sorted(set(pts)), :][:, [0, 1, 2, 3, 4, 23, 8, 5]]
    x[:, 0] *= 1e9
    return dict(
        path=path,
        ok=a["ok"],
        trace=x.round(5).tolist(),
        m=a["metrics"],
        n=a["numeric"],
        bins=np.round(a["emi"]["bins_hz_v_a"], 7).tolist(),
        band=a["emi"]["band_screen_hz"],
        key=a["key"],
    )


def main():
    c = read(OUT / "comparison.json")
    opt = read(OUT / "optimization.json")
    cases = [
        chart(OUT / p)
        for p in ["C/original", "C/optimized", "B/tol-4", "C/tol-4", "optimized/tol-4"]
        + [f"D/leg{i}" for i in range(3)]
    ]
    cases += [
        chart(OUT / r["name"])
        for k in ["transfer", "causal"]
        for r in read(OUT / (k + ".json"))
        if r["ran"]
    ]
    rows = []
    for j, r in enumerate(opt["trials"]):
        m = r.get("metrics", {})
        rows.append(
            [j, json.dumps(r["change"], separators=(",", ":"))]
            + [
                round(m[k] * s, 3) if k in m else "—"
                for k, s in [
                    ("peak_v", 1),
                    ("high_peak_v", 1),
                    ("loss_j", 1e9),
                    ("snubber_w", 1e3),
                    ("rise_k", 1),
                ]
            ]
            + [
                r.get("error")
                or ", ".join(r["violations"])
                or ("Pareto" if j in opt["pareto"] else "可行")
            ]
        )
    data = json.dumps(
        dict(cases=cases, rows=rows, best=opt["best"], gain=c["gain"]),
        ensure_ascii=False,
        separators=(",", ":"),
    ).replace("</", "<\\/")
    (OUT / "review.html").write_bytes(PAGE.replace("/*PAYLOAD*/", data).encode())


PAGE = """<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI-EDA · 开关瞬态审查</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f5f3;color:#142c34;font:15px/1.65 system-ui,"Microsoft Yahei",sans-serif}main,header>div{max-width:1210px;margin:auto;padding:24px}header{background:#102f37;color:#f0f8f8}header span,header a{color:#81dbbd}h1{margin:9px 0;font-size:clamp(24px,4vw,38px)}h2{font-size:21px;margin:22px 0 10px}p{margin:6px 0}a{color:#096e64}small{color:#50686f}section,.tiles{background:white;border:1px solid #dae4df;border-radius:10px;margin:12px 0;padding:18px}.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(155px,1fr));gap:14px}.tiles strong{display:block;font-size:26px;font-weight:600;letter-spacing:-.04em}strong{font-variant-numeric:tabular-nums}.warn{color:#af3d1e}.good{color:#087261}select,button{font:inherit;border:1px solid #bdcdc9;padding:6px 10px;border-radius:5px;background:white;color:#0c4244;max-width:100%;cursor:pointer}button[aria-pressed=true]{background:#146658;color:white}nav{display:flex;flex-wrap:wrap;gap:9px;align-items:center;margin:8px 0}.legend{color:#226c65}canvas{display:block;width:100%;height:330px;touch-action:pan-y}output{display:block;min-height:28px;color:#18605b;font:14px/2 monospace;overflow-wrap:anywhere}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;font-size:13px}td,th{text-align:right;padding:9px;border-bottom:1px solid #e1eae5;font-variant-numeric:tabular-nums;white-space:nowrap}th{color:#4d696c;background:#f3f7f6}td:nth-child(2){font-family:monospace;text-align:left}tr.best{background:#d4f5e8}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:12px}.grid img{display:block;width:100%}#hash{overflow-wrap:anywhere}@media(max-width:660px){main,header>div{padding:12px}section{padding:10px}.tiles strong{font-size:21px}canvas{height:268px}}
</style>
<header><div><span>AI-EDA　/　v0.25.0　/　离线工程审查</span><h1>24 V 半桥的开关瞬态</h1><p>比较两只 MOSFET 的应力与吸收支路代价。所有结果均来自数值计算，尚无硬件测量或制造资格。</p></div></header>
<main><nav><a href="#waves">波形与频谱</a>　<a href="#search">候选搜索</a>　<a href="#board">铜与热场</a>　<a href="models.json">器件证据</a>　<a href="convergence.json">收敛记录</a></nav>
<h2 id="waves">01　查看同一工况下的变化</h2>
<nav><label>工况　<select id="sel"></select></label><strong id="status"></strong></nav>
<div class="tiles" id="tiles"></div>
<section><nav id="tabs"></nav><nav id="times"></nav>
<canvas id="plot" aria-label="切换电压、电流和幅度频谱"></canvas>
<output id="read"></output><div id="links"></div><small id="hash"></small></section>
<p>时间以外部逻辑输入为基准。关断窗口从 1050 到 1300 ns，开通窗口从 1300 到 1460 ns。预览保留各时间段内的主要极值，积分使用全部接收步。频谱为线性重采样后加 Hann 窗的单边峰值，不用于 EMC 限值比较。</p>
<h2 id="search">02　哪一项改善付出了什么代价</h2>
<p>加入 8.2 Ω 与 1 nF 串联吸收支路后，下管过冲下降 <strong id="gain"></strong>。下管事件耗散和板上热点温升均有增加。原始基线超出模型额定范围，改善幅度仅作筛查。</p>
<section class="scroll"><table><thead><tr><th>编号</th><th>变更</th><th>下管 V</th><th>上管 V</th><th>下管 nJ</th><th>吸收 mW</th><th>温升 K</th><th>门槛与前沿</th></tr></thead><tbody id="rows"></tbody></table></section>
<p><a href="optimization.json">查看完整请求和迭代记录</a>　<a href="causal.json">五组因果对照和附加工况</a>　<a href="causal/driver/0/result.json">零位移电容失败记录</a></p>
<h2 id="board">03　核对铜几何和热场</h2>
<nav><label>图层　<select id="view"><option value="L1">顶层铜</option><option value="L2">地平面</option><option value="L5">电源平面</option><option value="loops">回路</option><option value="temperature">温度</option><option value="current">电流</option><option value="drop">压降</option><option value="netlist">引脚原理图</option></select></label></nav>
<div id="images" class="grid"></div>
<section><strong>工程边界</strong><p>三相板采用独立 Kelvin 采样，双向静态量程成立。磁耦合、放大器恢复与实际 ADC 输入仍有风险。降压板仅计算指定激励下的外部功率级。</p><a href="D/measurement.json">三相误差预算</a>　<a href="E/compare.json">降压板对照</a>　<a href="oracle/B.json">独立积分</a>　<a href="C/grid.json">热网格</a></section>
</main>
<script>
const data=/*PAYLOAD*/;
const $=s=>document.getElementById(s),el=(n,t,p)=>{let e=document.createElement(n);e.textContent=t;p.append(e);return e};
let mode=0,zoom=0,cur=null;
const tabs=['下管 VDS · V','栅极 VGS · V','漏极 ID · A','栅极 IG · A','上管 VDS · V','续流二极管 · A','SW · V','SW 频谱 · V','输入频谱 · A'],windows=[[0,1950],[1050,1300],[1300,1460],[1460,1950]];
data.cases.forEach((r,i)=>el('option',(['C 原始半桥','C 优化半桥','B 夹具 · 细','C 原始 · 细','C 优化 · 细'][i]||r.path),$('sel')).value=i);
function controls(list,id,fn){list.forEach((t,i)=>{el('button',t,$(id)).onclick=()=>{fn(i);cur=null;draw()}})}
controls(tabs,'tabs',i=>mode=i);controls(['完整双脉冲','首次关断','第二次开通','关断后振铃'],'times',i=>zoom=i);
function draw(){
 const a=data.cases[+$('sel').value],m=a.m,sp=mode>=7;
 $('tiles').replaceChildren();$('status').textContent=a.ok?'数值收敛 · 未定标':'数值收敛 · 额定值或边沿未通过';$('status').className=a.ok?'good':'warn';
 for(let [label,val,u] of [['下管峰值',m.peak_v,' V'],['上管峰值',m.high_peak_v,' V'],['开通耗散',m.eon_j*1e9,' nJ'],['关断耗散',m.eoff_j*1e9,' nJ'],['振铃峰频',m.ring_hz&&m.ring_hz/1e6,' MHz'],['接收步数',a.n.steps,'']]){let e=el('div','',$('tiles'));el('small',label,e);el('strong',val===null?'—':val.toFixed(u?2:0)+u,e)}
 for(let [k,i] of [['tabs',mode],['times',zoom]])Array.from($(k).children).forEach((b,j)=>b.setAttribute('aria-pressed',i==j));
 $('times').style.display=sp?'none':'flex';
 const p=$('plot'),ctx=p.getContext('2d'),w=p.clientWidth,h=p.clientHeight,r=devicePixelRatio||1;p.width=w*r;p.height=h*r;ctx.scale(r,r);
 const arr=sp?a.bins.filter(x=>x[0]<=a.band).map(x=>[x[0]/1e6,x[mode-6]]):a.trace.map(x=>[x[0],x[mode+1]]);
 const [lo,hi]=sp?[0,a.band/1e6]:windows[zoom];const v=arr.filter(x=>x[0]>=lo&&x[0]<=hi),y=v.map(x=>x[1]);let mn=Math.min(0,...y),mx=Math.max(.001,...y);
 const X=t=>55+(w-78)*(t-lo)/(hi-lo),Y=t=>16+(h-53)*(mx-t)/(mx-mn);
 ctx.font='12px monospace';ctx.lineWidth=1;ctx.strokeStyle='#dfe8e5';ctx.fillStyle='#546f71';ctx.textAlign='right';
 for(let i=0;i<=5;i++){let t=mn+(mx-mn)*i/5;ctx.beginPath();ctx.moveTo(55,Y(t));ctx.lineTo(w-23,Y(t));ctx.stroke();ctx.fillText(t.toPrecision(3),49,Y(t)+4)}
 ctx.textAlign='center';for(let i=0;i<=4;i++){const t=lo+(hi-lo)*i/4;ctx.fillText(t.toFixed(1),X(t),h-18)}
 ctx.fillText(sp?'MHz':'ns',w/2,h-2);ctx.strokeStyle='#087461';ctx.lineWidth=1.6;ctx.beginPath();v.forEach(([t,z],j)=>j?ctx.lineTo(X(t),Y(z)):ctx.moveTo(X(t),Y(z)));ctx.stroke();
 if(!sp&&(mode===0||mode===4)&&mx>60){ctx.strokeStyle='#b04026';ctx.setLineDash([6,3]);ctx.beginPath();ctx.moveTo(55,Y(60));ctx.lineTo(w-24,Y(60));ctx.stroke();ctx.setLineDash([])}
 if(cur!==null&&v.length){let t=v.reduce((a,b)=>Math.abs(X(a[0])-cur)<Math.abs(X(b[0])-cur)?a:b);ctx.beginPath();ctx.fillStyle='#e78426';ctx.arc(X(t[0]),Y(t[1]),4,0,Math.PI*2);ctx.fill();$('read').textContent=t[0].toFixed(4)+(sp?' MHz   ':' ns   ')+tabs[mode]+'   '+t[1].toPrecision(6)}
 else $('read').textContent='移动指针读取预览值';
 $('links').replaceChildren();for(let [f,t] of [['request.json','输入'],['result.json','网表、能量与频谱'],['trace.npz','完整波形'],['check.json','独立积分复核']])el('a',t+'　  ',$('links')).href=a.path+'/'+f;
 $('hash').textContent='计算标识　'+a.key
}
$('plot').onpointermove=e=>{cur=e.offsetX;draw()};$('sel').onchange=()=>{cur=null;draw()};window.onresize=draw;
$('gain').textContent=(data.gain*100).toFixed(2)+'%';
data.rows.forEach(r=>{const tr=el('tr','',$('rows'));for(let s of r)el('td',s,tr);if(r[0]===data.best)tr.className='best'});
function maps(){ $('images').replaceChildren();for(let [folder,name] of [['C/original','原始半桥'],['C/optimized','吸收支路候选'],['D','三相 Kelvin 采样']]){let z=el('section','',$('images'));el('strong',name,z);let a=el('a','',z);a.href=folder+'/'+$('view').value+'.svg';el('img','',a).src=a.href;el('a','制造回读',z).href=folder+'/verified.json'}}
$('view').onchange=maps;draw();maps();
</script></html>"""
if __name__ == "__main__":
    main()
