"""Single offline document with embedded SI/PI curves and copper objects. No remote dependencies."""

from common_019 import OUT, encode, read


def report():
    f = read(OUT / "f405.json")
    p = read(OUT / "pdn.json")
    c = OUT / "cluster"
    boards = {}
    for k in "ABCDE":
        root = c / k
        a = read(root / "pi.json")
        rows = a["coarser"] + [a]
        v = read(root / "validation.json")
        em = read(root / "emc.json")
        state = dict(
            cuts=em["cuts"],
            em=em["metrics"],
            via=v["info"]["vias"],
            mm=v["stack"]["height"] / 1000,
            thermal=v["thermal"]["metrics"],
            mfg=v["manufacture"]["status"],
            numeric=a["numeric"],
            scope=a["scope"],
            grid=[
                dict(
                    pins=[round(x["drop_v"] * 1000, 7) for x in r["ports"]],
                    nodes=r["numeric"]["nodes"],
                    step=r.get("max_step"),
                    pitch=r["h_um"],
                )
                for r in rows
            ],
        )
        if k in "AE":
            base = read(root / "cam_ir.json")["base"]
            copper = [
                [r[1:] for r in base[x]]
                for x in [
                    "F_Cu.gbr",
                    "In1_Cu.gbr",
                    "In2_Cu.gbr",
                    "In3_Cu.gbr",
                    "In4_Cu.gbr",
                    "B_Cu.gbr",
                ]
            ]
            state["copper"] = copper
            state["field"] = {
                net: [
                    [l, x, y, round(drop * 1e6, 3), round(j, 6)]
                    for l, x, y, drop, j, area in a["field"][net]
                ]
                for net in ["GND", "VIN"]
            }
        boards[k] = state
    lines = {}
    for k in ["usb", "sck", "pc", "pc_reverse", "hse_in", "hse_out"]:
        item = f[k]
        lines[k] = dict(metrics=item["metrics"], segments=item["path"]["pieces"])
        if k in ["usb", "sck"]:
            lines[k].update(time=item["response"]["time"], s=item["response"]["curve"])
    gallery = read(OUT / "galerkin.json")[-1]["solver"]["field"]
    sweep = [
        dict(curve=[[v[0], v[1][0]] for v in a["curve"]], peaks=a["interior_peaks"])
        for a in p["alternatives"]
    ]
    data = dict(
        boards=boards,
        lines=lines,
        field=gallery,
        pdn=sweep,
        summary=read(c / "summary.json"),
        term=f["termination"]["trials"],
    )
    (OUT / "index.html").write_text(
        template.replace("/*DATA*/", encode(data).decode().replace("</", "<\\/")),
        encoding="utf8",
        newline="\n",
    )


template = r"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>六层采集板 · 电磁审查 | AI-EDA</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f2f6fa;color:#16343f;font:15px/1.6 "Microsoft YaHei UI",sans-serif;font-variant-numeric:tabular-nums}
header{background:#123845;color:white}header div,main{max-width:1360px;margin:auto;padding:0 4vw}header div,.row{display:flex;align-items:center;gap:16px;flex-wrap:wrap}header div{min-height:57px}header b{font:700 19px Consolas,monospace;letter-spacing:1px}header a{color:#e1f0f7;text-decoration:none}header span{color:#a0ced3;margin-right:auto}
h1,h2,h3,p{margin:0}h1{font-size:clamp(24px,3.1vw,43px);line-height:1.45}h2{font-size:25px;margin:0 0 16px}h3{font-size:17px;margin:16px 0 10px}p,.note{color:#456171}section{margin:32px 0 56px;scroll-margin-top:12px}.tools{display:flex;gap:12px;flex-wrap:wrap;margin:18px 0 12px;align-items:center}.tools label{font-size:14px}select,input,button{font:inherit;color:inherit;background:white;border:1px solid #91acb8;border-radius:5px;padding:6px 10px;min-width:0;max-width:100%}button{cursor:pointer}button:hover,button[aria-pressed=true]{background:#065969;color:white;border-color:#065969}
.map{display:grid;grid-template-columns:minmax(0,1.57fr) minmax(325px,1fr);background:white;box-shadow:0 8px 28px #0a344812}
.stage{background:#103b43;padding:18px;color:#c4e4e2;display:flex;align-items:center;justify-content:center;flex-direction:column}#pcb{display:block;cursor:crosshair;width:100%;max-height:59vh;aspect-ratio:1.25;object-fit:contain}
.stage .row{width:100%;font-size:13px;justify-content:space-between;margin-top:10px}.right{padding:22px 24px;min-width:0}.focus{border-left:4px solid #ea673e;background:#f4f8fa;padding:10px 14px;margin:12px 0;overflow-wrap:anywhere}.num{font-family:Consolas,monospace}#name{font:bold 21px Consolas,monospace}#list{width:100%;font:14px/1.6 Consolas,monospace;padding:5px}option{padding:4px}#net{width:100%;margin:12px 0 6px}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:28px}.panel{background:white;padding:15px 20px;margin:12px 0}.plot{width:100%;display:block}table{border-collapse:collapse;width:100%;text-align:right;background:white;white-space:nowrap}td,th{padding:10px 13px;border-bottom:1px solid #dce6ec}th{background:#dfebef;color:#325866;font-size:14px}td:first-child,th:first-child{text-align:left}.scroll{overflow:auto;margin:14px 0}.key{color:#994320}a{color:#00667c}small{font-size:13px;line-height:1.55}footer{padding:20px 0 60px}#field{display:block;width:100%;image-rendering:pixelated;background:#0b3846}#elec{margin:10px 0}#legend{color:#ffdb9c}#boardInfo{margin-left:auto}#center{font:16px Consolas,monospace}
@media(max-width:880px){.grid,.map{grid-template-columns:minmax(0,1fr)}header div{padding:12px 4vw}#boardInfo{margin:0}.right{padding:16px}section{margin:25px 0}header div{gap:8px;font-size:13px}header b{font-size:16px}.panel{padding:10px}.stage{padding:10px}}@media print{body{background:white}section{break-inside:avoid}.tools,header a{display:none}*{print-color-adjust:exact}}
</style>
<header><div><b>AI-EDA</b><span>0.19.0 · 物理审查</span><a href="#layout">回流</a><a href="#compare">候选</a><a href="#power">电源</a><a href="#si">互连</a><a href="#proof">验证</a></div></header>
<main>
<section id="layout">
<h1>六层采集板的回流路径</h1>
<p>200 × 160 mm　·　32 通道　·　四个独立电源域　·　软件计算，未实测</p>
<div class="tools"><label>方案 <select id="board"><option value="A">A　原始铜层</option><option value="E">E　联合调整</option></select></label>
<label>显示 <select id="view"><option value="cut">投影中断</option><option value="cu">制造铜层</option><option value="V">VIN 压降</option><option value="G">GND 电位</option><option value="J">VIN 电流密度</option><option value="K">GND 电流密度</option></select></label>
<label>铜层 <select id="layer"></select></label><button id="zoom" aria-pressed="false">放大定位</button><b id="boardInfo"></b></div>
<div class="map"><div class="stage"><canvas id="pcb" width="1600" height="1280" aria-label="实际铜层与当前网格"></canvas><div class="row"><span id="legend"></span><span id="center"></span></div></div>
<div class="right"><div class="row"><b>中断索引</b><label><input type="checkbox" id="priority"> 仅建议重布</label><span id="count"></span></div>
<input id="net" placeholder="按网络检索，如 ADC7" aria-label="检索网络"><select id="list" size="5" aria-label="中断位置"></select>
<div class="focus"><div id="name"></div><div id="location"></div><div id="reason"></div></div>
<div id="numbers"></div><p><small id="model"></small></p><div id="links"></div></div></div>
<p class="note">点击铜图选取最近的中断。深色背景区域无该层场样本。电流密度按三角形质心分箱，拐角峰值随网格变化。</p>
</section>
<section id="compare"><h2>同一电路的五组解</h2>
<div class="scroll"><table><thead><tr><th>候选</th><th>厚度 mm</th><th>中断</th><th>ADC</th><th>建议重布</th><th>过孔</th><th>线长 mm</th><th>最大压降 mV</th><th>温升 K</th><th>工艺</th></tr></thead><tbody id="variants"></tbody></table></div>
<p>逐项保留基线 305 个中断。坐标不再相同，仍可能在同一网络产生新的缺口。<a href="cluster/tracking.json">查看逐项跟踪</a> · <a href="cluster/search.json">查看搜索和失败记录</a></p></section>
<section id="power"><h2>电源与参考平面</h2>
<div class="grid"><div><h3>采集板各端口压降 · mV</h3><div class="panel" id="convergence"></div><p id="residual"></p></div>
<div><h3>F405 负载阻抗 · Ω</h3><div class="panel" id="pdn"></div><p id="peaks"></p></div></div>
<div class="grid"><div><h3>二维截面场强 · V/m</h3><canvas id="field"></canvas><p id="ef"></p></div><div><h3>独立求解对照</h3><p>双导体均匀介质截面，顶底为地，第一根导体为 1 V，第二根为 0 V。独立双线性有限元与原生有限体积的 C、L 矩阵元素最大相对差随网格细化下降。</p><div class="scroll"><table><tr><th>间距</th><th>20 µm</th><th>10 µm</th><th>5 µm</th></tr><tr><td>最大差异</td><td class="key">6.07%</td><td>2.82%</td><td>1.36%</td></tr></table></div><p>粗网格超过 6% 判据。误差只适用于这一边界条件。<a href="galerkin.json">原始矩阵</a></p></div></div></section>
<section id="si"><h2>F405 沿程阻抗与波形</h2>
<div class="tools"><select id="sig" aria-label="信号路径"><option value="usb">USB DM / DP</option><option value="sck">SCK_SRC → R2 → SCK</option><option value="pc">PC11 / PC12</option><option value="pc_reverse">PC12 / PC11</option><option value="hse_in">HSE_IN</option><option value="hse_out">HSE_OUT</option></select><span id="stats"></span></div>
<div class="panel" id="offset"></div><p id="xt"></p>
<div id="waves"><div class="grid"><div><h3>反射系数与传输阶跃 · 1 V 输入</h3><div class="panel" id="tdr"></div></div><div><h3>回波损耗与插入损耗 · dB</h3><div class="panel" id="s"></div></div></div>
<div class="grid"><div><h3>PRBS7 眼图 · V</h3><div class="panel" id="eye"></div></div><div><h3>串联端接扫描 · SCK</h3><div class="panel" id="term"></div><p>发射端时钟对齐，接收器阈值未知。无随机抖动与噪声，扫描只替换电阻模型。</p></div></div></div></section>
<section id="proof"><h2>证据与未决项</h2><p>电压收敛度量采用同一物理端口连续两次相邻变化。回流阻抗只估算局部导体条与参考转换，端点接地是假设。平面开口、焊盘、连接器和支路负载会影响真实波形。缺少板厂叠层、材料定标、实测激励及暗室数据。</p>
<footer><a href="f405.json">信号分段</a>　<a href="pdn.json">电源频扫</a>　<a href="scipy.json">稀疏复算</a>　<a href="coupons/index.json">试件清单</a>　<a href="cases.json">原始案例</a>　<a href="order.json">端口顺序核验</a>　<a href="bench.json">性能</a></footer></section>
</main><script>
const D=/*DATA*/, $=id=>document.getElementById(id), palette=['#006d79','#c4542e','#3950a4','#93701e'], fmt=(v,n=2)=>v==null?'未定':v.toFixed(n);
let code='A',rows=[],selected=null,zoom=false,extent;
for(let i=1;i<=6;i++)$('layer').add(new Option('L'+i,i));
const names=['原始','仅板厚','L5 接地','布局与重布','联合调整'];
$('variants').innerHTML=Object.entries(D.summary).map(([k,a],i)=>'<tr>'+[k+'　'+names[i],D.boards[k].mm.toFixed(3),a.cuts,a.adc,a.reroute,a.vias,fmt(a.length/1000),fmt(a.dc.max_drop_v*1000,4),fmt(a.thermal.rise_k),a.eco=='blocked'?'阻断':'待审查'].map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('');
function plot(id,curves,unit,log=false){
 const all=curves.flatMap(c=>c.pts).filter(p=>p[1]!=null&&isFinite(p[1])),xs=all.map(p=>p[0]),ys=all.map(p=>p[1]);
 const xmin=Math.min(...xs),xmax=Math.max(...xs),lo=Math.min(...ys),hi=Math.max(...ys),pad=(hi-lo)*.09||.01,yl=lo-pad,yh=hi+pad;
 const X=v=>61+(v-xmin)/(xmax-xmin||1)*531,Y=v=>202-(v-yl)/(yh-yl)*169;
 let svg='<svg viewBox="0 0 620 247" class="plot" font-family="Consolas,monospace" font-size="14" fill="#375761">';
 for(let i=0;i<=4;i++){let v=yl+(yh-yl)*i/4,t=xmin+(xmax-xmin)*i/4;
 svg+='<path stroke="#d9e4e8" d="M61 '+Y(v)+'H592"/><text x="53" y="'+(Y(v)+4)+'" text-anchor="end">'+Number(v.toPrecision(3))+'</text><text text-anchor="middle" x="'+X(t)+'" y="221">'+(log?'10^'+Number(t.toFixed(2)):Number(t.toPrecision(3)))+'</text>'}
 for(let [i,c] of curves.entries()){let col=c.color||palette[i%4],path=c.pts.filter(p=>p[1]!=null).map((p,k)=>(k?'L':'M')+X(p[0]).toFixed(2)+','+Y(p[1]).toFixed(2)).join('');
 svg+='<path fill="none" stroke="'+col+'" opacity="'+(c.opacity||1)+'" stroke-width="'+(c.opacity?1:2.3)+'" d="'+path+'"/>';
 if(c.name)svg+='<text font-weight="bold" x="'+(62+i*135)+'" y="19" fill="'+col+'">'+c.name+'</text>'}
 $(id).innerHTML=svg+'<text x="590" y="243" text-anchor="end">'+unit+'</text></svg>'
}
function heat(t){return 'hsl('+(191-170*t)+' 77% '+(28+37*t)+'%)'}
function draw(){
 const b=D.boards[code],canvas=$('pcb'),ctx=canvas.getContext('2d'),view=$('view').value,l=+$('layer').value,p=selected;
 const span=zoom&&p?28000:200000, x0=span===200000?0:Math.max(0,Math.min(200000-span,(p.a[0]+p.b[0]-span)/2)),y0=span===200000?0:Math.max(0,Math.min(160000-span*.8,(p.a[1]+p.b[1]-span*.8)/2));
 extent=[x0,y0,span];ctx.resetTransform();ctx.fillStyle='#11333c';ctx.fillRect(0,0,1600,1280);ctx.translate(0,1280);ctx.scale(1600/span,-1600/span);ctx.translate(-x0,-y0);
 let wires=view==='cut'||view==='cu';
 if(wires){
 if(view==='cut'&&(l===1||l===6)){
  const colors=['#225e65','#255363','#1b5155','#2a6063'];
  for(const [n,role,shape,x,y,u,v,w,h] of b.copper[l===1?1:4]){
    if(role==='zone'){ctx.fillStyle=colors[Number(n[1])||0];ctx.fillRect(x-w/2,y-h/2,w,h)}
  }
 }
 for(const [net,role,shape,x,y,u,v,w,h] of b.copper[l-1]){
 let color=net===p?.net?'#b3fff0':role==='zone'?'#236876':role==='pad'?'#e2b87b':role==='via'?'#dca078':'#86c2bf';
 ctx.strokeStyle=ctx.fillStyle=color;ctx.globalAlpha=(view==='cut'&&p&&net!==p.net)?.54:1;ctx.lineWidth=w;ctx.lineCap='round';
 if(shape==='R'){ctx.fillRect(x-w/2,y-h/2,w,h)}else if(x===u&&y===v){ctx.beginPath();ctx.arc(x,y,w/2,0,Math.PI*2);ctx.fill();if(role==='via'){ctx.fillStyle='#103b43';ctx.beginPath();ctx.arc(x,y,w/4,0,Math.PI*2);ctx.fill()}}else{ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(u,v);ctx.stroke()}}
 ctx.globalAlpha=1;$('legend').textContent=view==='cut'?'橙色标记中断　浅青标记所选网络':'金色为焊盘与过孔　蓝绿色为铜层'}
 else{
 let net='VJ'.includes(view)?'VIN':'GND',col='JK'.includes(view)?4:3,field=b.field[net].filter(a=>a[0]===l),max=field.reduce((v,r)=>Math.max(v,r[col]),0);
 for(let a of field){ctx.fillStyle=heat(Math.sqrt(Math.max(0,a[col]/max)));ctx.fillRect(a[1]*1000,a[2]*1000,1000,1000)}
 $('legend').textContent=field.length?'青 → 黄橙　0 – '+fmt(max)+(col===4?' A/mm²':' µV')+'　平方根色标':'该层无场样本'}
 if(view==='cut'){
 for(let v of rows){ctx.beginPath();ctx.moveTo(...v.a);ctx.lineTo(...v.b);ctx.lineWidth=span*.004;ctx.strokeStyle=v.action==='check_reroute'?'#ff6142':'#ffd18b';ctx.stroke()}
 if(p){ctx.strokeStyle='#fff';ctx.lineWidth=span*.0019;ctx.beginPath();ctx.arc((p.a[0]+p.b[0])/2,(p.a[1]+p.b[1])/2,span*.018,0,Math.PI*2);ctx.stroke()}}
 $('center').textContent=(span/1000)+' × '+Number((span*.0008).toFixed(1))+' mm';
}
function select(){
 selected=rows[+$('list').value]||null;const p=selected;
 if(p){$('name').textContent=p.net+'  L'+p.layer+' → L'+p.ref;$('location').textContent=p.a.map(v=>v/1000).join(', ')+' → '+p.b.map(v=>v/1000).join(', ')+' mm';
 $('reason').textContent='参考 '+p.reference_net+' · '+(p.action==='check_reroute'?'建议重布':'邻近铜区')+' · 绕行 '+fmt(p.excess_um,0)+' µm';
 $('numbers').innerHTML='<table><tr><th>MHz</th><th>R / Ω</th><th>X / Ω</th><th>|Z| / Ω</th></tr>'+p.impedance.map(a=>'<tr><td>'+a[0]/1e6+'</td>'+a.slice(1).map(v=>'<td>'+fmt(v,4)+'</td>').join('')+'</tr>').join('')+'</table>';
 $('model').textContent=(p.impedance.length?'局部回流估算。':'同一网格内无法分辨路径。')+'中断编号 '+p.id.slice(0,12)}
 else{$('name').textContent='未找到中断';for(let id of ['location','reason','numbers','model'])$(id).textContent=''}
 draw()
}
function refresh(){
 code=$('board').value;const b=D.boards[code],v=$('view').value;
 rows=b.cuts.filter(p=>p.net.includes($('net').value.trim().toUpperCase())&&(!$('priority').checked||p.action==='check_reroute')&&(v!=='cut'||p.layer===+$('layer').value));
 $('boardInfo').textContent=b.cuts.length+' 处中断　'+b.via+' 个过孔';$('count').textContent=rows.length+' 项';
 $('list').replaceChildren(...rows.map((p,i)=>new Option(p.net+' · L'+p.layer+' · '+(p.peak_ohm==null?'未定':fmt(p.peak_ohm)+' Ω'),i)));$('list').selectedIndex=rows.length?0:-1;
 $('links').innerHTML='<a href="cluster/'+code+'/emc.json">原始记录</a>　<a href="cluster/'+code+'/pi.json">场数据</a>';
 select();
 plot('convergence',[0,1,2,3].map(i=>({name:'N'+i+' U2',pts:b.grid.map(a=>[a.nodes/1000,a.pins[i]])})),'千节点');
 $('residual').textContent=code+' 组逐端口最大相邻变化 '+b.grid.slice(1).map(p=>fmt(100*p.step,3)+'%').join('、')+'。最大残差 '+b.numeric.residual_a.toExponential(2)+' A。'
}


$('board').onchange=()=>{$('priority').checked=false;$('net').value='';refresh()};
$('view').onchange=()=>{let v=$('view').value;$('layer').value='VJ'.includes(v)?3:'GK'.includes(v)?2:6;refresh()};
$('layer').onchange=()=>{if($('view').value==='cut'&&![1,6].includes(+$('layer').value))$('view').value='cu';refresh()};
$('priority').onchange=$('net').oninput=refresh;$('list').onchange=select;
$('zoom').onclick=()=>{zoom=!zoom;$('zoom').setAttribute('aria-pressed',zoom);$('zoom').textContent=zoom?'全板':'放大定位';draw()};
$('pcb').onclick=e=>{
 if(!rows.length)return;
 let [a,b,w]=extent,r=e.target.getBoundingClientRect(),scale=Math.min(r.width/200,r.height/160),x=a+w*((e.clientX-r.left-r.width/2)/(scale*200)+.5),y=b+w*(.4-(e.clientY-r.top-r.height/2)/(scale*200));
 let dist=v=>Math.hypot((v.a[0]+v.b[0])/2-x,(v.a[1]+v.b[1])/2-y);
 $('list').value=rows.reduce((i,v,j)=>dist(v)<dist(rows[i])?j:i,0);select()
};
$('layer').value=6;refresh();
plot('pdn',D.pdn.map((p,i)=>({name:['无旁路','C5','C5 + C6'][i],pts:p.curve.map(x=>[Math.log10(x[0]),x[1]])})),'Hz');
$('peaks').textContent='三种工况的最大值均在 100 MHz 扫描上限。后两组的带内局部峰分别在 '+D.pdn.slice(1).map(v=>fmt(v.peaks[0][1]/1e6)+' MHz').join('、')+'。';
let ef=D.field,fc=$('field'),W=fc.width=ef.x_um.length-1,H=fc.height=ef.y_um.length-1,fr=fc.getContext('2d'),max=Math.max(...ef.v_m);
ef.v_m.forEach((a,i)=>{fr.fillStyle=heat(Math.sqrt(a/max));fr.fillRect(i%W,H-1-Math.floor(i/W),1,1)});
$('ef').textContent='标准试件　1 × 0.4 mm，5 µm 网格。黄色最强，局部峰值 '+fmt(max,0)+' V/m。';
function signal(){
 let key=$('sig').value,x=D.lines[key],p=x.metrics,d=key==='usb'?2:1;
 $('stats').textContent=fmt(p.length_um/1000,3)+' mm　'+fmt(p.delay_s*1e12,2)+' ps　'+fmt(p.min_ohm*d)+' – '+fmt(p.max_ohm*d)+' Ω';
 let z=x.segments.filter(r=>r.z_ohm),segments=z.flatMap(r=>[[r.offset_um/1000,r.z_ohm*d],[(r.offset_um+r.length_um)/1000,r.z_ohm*d]]);
 let lines=[{name:d===2?'差分 Ω':'局部 Ω',pts:segments}];
 let parallel=z.filter(r=>r.gap_um!=null);
 parallel.forEach((r,i)=>lines.push({name:i===0?'平行耦合':'',color:palette[1],pts:[[r.offset_um/1000,r.z_ohm*d],[(r.offset_um+r.length_um)/1000,r.z_ohm*d]]}));
 plot('offset',lines,'mm');
 $('xt').textContent='平行段 '+fmt(p.parallel_um/1000,3)+' mm，最大阻抗阶跃 '+fmt(d*p.max_step_ohm)+' Ω。'+(p.off_path_edges?'另有 '+p.off_path_edges+' 个路径外分支边，未计入负载。':'')+(key==='usb'?'偏斜 '+fmt(p.skew_s*1e12,3)+' ps，共模转换估算峰值 '+fmt(p.scd21_proxy,4)+'。':key.startsWith('pc')?'3.3 V、1 ns 边沿的近端分段估算合计 '+fmt(p.next_sum_v*1000,2)+' mV。':'');
 $('waves').hidden=!x.time;if(!x.time)return;
 const a=x.time,points=y=>y.map((v,i)=>[i*a.dt_s*1e9,v]).filter(v=>v[0]<5);
 plot('tdr',[{name:'TDR Γ',pts:points(a.tdr_gamma)},{name:'TDT V',pts:points(a.tdt_v)}],'ns');
 plot('s',[1,2].map(k=>({name:k===1?'回波':'插入',pts:x.s.map(v=>[v[0]/1e9,v[k]])})),'GHz');
 plot('eye',a.eye.traces.map(v=>({pts:points(v),opacity:.12,color:'#155c8d'})),'ns');
}
$('sig').onchange=signal;signal();
plot('term',[{name:'眼高 V',pts:D.term.map(x=>[x.series,x.eye])},{name:'过冲 V',pts:D.term.map(x=>[x.series,x.overshoot])}],'Ω');
</script></html>"""
if __name__ == "__main__":
    report()
