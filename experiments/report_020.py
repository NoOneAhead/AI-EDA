"""Offline review. Decimated views only; numerical evidence stays in adjacent JSON."""

import json

from common_020 import OUT, read


def collect(k):
    acq = len(k) == 1
    folder = ("cluster/" if acq else "supplies/") + k
    d = OUT / folder
    file = "peak.json" if acq else "electrothermal.json"
    a = read(d / file)
    current = read(d / "rail.json")
    xs, ys, ls = [sorted({x[0][i] for x in a["field"]}) for i in range(3)]
    v = {
        (l, x, y): [round(t, 4), round(1e6 * w, 3)] for (x, y, l), t, _, w in a["field"]
    }
    fields = [[v[l, x, y] for y in ys for x in xs] for l in ls]
    density = []
    for net, samples in current["field"].items():
        for l, x, y, _, avg, area in samples:
            if avg > 1.0e-3 and area >= 100000:
                density.append([l, x, y, round(avg, 4), net])
    tree = a["tree"]
    rows = [
        (name, v["input_a"], v["in_v"], v["out_v"], v["output_a"], v["local_w"])
        for name, v in tree["items"].items()
        if v["kind"] != "load"
    ]
    q = dict(
        path=f"{folder}/{file}",
        xs=xs,
        ys=ys,
        fields=fields,
        peak=a["critical"],
        m=a["metrics"],
        n=a["numeric"],
        loss=sorted(a["loss_w"].items(), key=lambda x: -x[1]),
        iteration=a["history"],
        input=tree["metrics"]["input_w"],
        vin=a["request"]["tree"]["vin_v"],
        vias=[
            [net, x, y, l, z, round(i * 1000, 5)]
            for net, x, y, l, z, i, w in a["barrels"]
            if abs(i) > 1e-6
        ],
        density=density,
        tree=rows,
    )
    if acq:
        audit = read(d / "comparison.json")
        q.update(
            profiles={m: audit[m]["samples"] for m in ["sync", "stagger"]},
            modes=[
                audit["states"][m]["metrics"]["heat_w"]
                for m in ["standby", "scan", "transmit", "peak"]
            ],
            gradient=read(d / "mapping.json")["gradient_k_mm"][0],
        )
    else:
        q.update(stress=read(d / "synthesis.json")["stress"])
    return q


def main():
    s = read(OUT / "supplies/search.json")
    assert s["chosen"] == "p06"
    p = read(OUT / "independent.json")
    for name in p["mesh"]:
        p["mesh"][name].extend(
            dict(electrical_um=500, thermal_um=z["pitch_um"], metrics=z["metrics"])
            for z in read(OUT / "refinement.json")["boards"][name]
        )
    rows = {k: collect(k) for k in ["p06", "p00", "linear", *"ABCDE"]}
    data = dict(
        boards=rows,
        variants=s["candidates"] + s["footprints"] + s["sinks"],
        mesh=p["mesh"],
        cascade={
            k: [v["input_w"], v["efficiency_to_rails"]]
            for k, v in read(OUT / "cascade/comparison.json")["cases"].items()
        },
        bode=read(OUT / "models.json")["result"]["loop"]["bode"],
    )
    page = HTML.replace(
        "__JSON__",
        json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace(
            "<", "\\u003c"
        ),
    )
    (OUT / "index.html").write_bytes(page.encode())


HTML = r"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI-EDA 0.20 · PCB 电热审查</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f7f5ee;color:#173737;font:15px/1.68 "Microsoft YaHei",sans-serif;--ink:#173737;--copper:#a44325;--sea:#166d70;--line:#cccdbf}
main{max-width:1320px;margin:auto;padding:0 4vw 70px}header,.bar,.legend,.head{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px}
header{border-bottom:2px solid;padding:14px 0}strong{font:700 18px Consolas,monospace;letter-spacing:1px}
header span{font-size:14px;color:var(--copper);font-weight:700}a{color:var(--sea);text-underline-offset:4px}nav{display:flex;gap:14px}
h1,h2,h3{line-height:1.25;margin:0}h1{font-size:clamp(26px,3.2vw,42px);letter-spacing:-1px}h2{font-size:24px;margin-top:34px;border-top:2px solid;padding:20px 0 16px}h3{font-size:19px;margin:8px 0 14px}
.head{padding:29px 0 19px}.head p{margin:6px 0 0}.sheet{display:grid;grid-template-columns:minmax(0,1.9fr) minmax(320px,1fr);gap:32px}
article,aside{min-width:0}.bar{padding:8px 0 12px;justify-content:flex-start}
select,button{font:inherit;background:#fffef9;border:1px solid #93a199;color:inherit;padding:5px 8px;max-width:100%;cursor:pointer;border-radius:2px}
select:focus,button:focus{outline:3px solid #db8b41}#board{font-size:16px;font-weight:700;padding:11px 15px;color:#f9f6e9;background:var(--ink)}label{display:flex;align-items:center;gap:7px}
figure{margin:0;background:#102929;color:#e9ece0;padding:8px 16px 12px}
canvas{display:block;width:100%;height:auto;touch-action:pan-y}#map{cursor:crosshair}
.legend{font:13px Consolas,monospace;gap:8px;flex-wrap:nowrap}.legend i{height:9px;background:linear-gradient(90deg,#163846,#246d7a,#67a89b,#f3db8e,#ef8642,#c23c28);flex:1}
output{display:block;text-align:center;font:14px/2.3 Consolas,"Microsoft YaHei",monospace;min-height:34px}
p{margin:11px 0}small,.note{font-size:13px;color:#44615e}
#insight{font-weight:700;color:var(--copper)}aside{border-left:1px solid var(--line);padding-left:26px}
.pair{display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid var(--line);padding:6px 0;gap:5px}
b,td,code{font-family:Consolas,"Microsoft YaHei",monospace;font-variant-numeric:tabular-nums}b{font-size:17px}
.rank{display:grid;grid-template-columns:minmax(62px,auto) minmax(40px,1fr) 86px;align-items:center;gap:8px;font:14px/1.8 Consolas,monospace}.rank i{background:#b44c29;height:9px}.rank span{text-align:right}
#split{display:flex;height:24px;margin:8px 0}#split i{display:block;min-width:0}
.two{display:grid;grid-template-columns:1fr 1fr;gap:32px}.two>div{min-width:0}
.scroll{overflow:auto;max-height:420px}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:14px}td,th{text-align:right;padding:7px 9px;border-bottom:1px solid var(--line)}
td:first-child,th:first-child{text-align:left}th{font-weight:500;font-size:13px;color:#496763;background:#e5e9df;position:sticky;top:0}
tr.active{background:#f5dec0}tr.failed{color:var(--copper)}
#flow{display:flex;align-items:center;gap:12px;margin-bottom:14px;flex-wrap:wrap}
#flow div{padding:10px 16px;border-left:4px solid #b44c29;background:#edeadf;flex:1;min-width:142px}
#flow div:nth-of-type(2){border-color:var(--sea)}#flow b{display:block;font-size:20px}
code{word-break:break-all}footer{padding:20px 0 0;margin-top:32px;border-top:1px solid var(--ink)}
@media(max-width:830px){.sheet,.two{grid-template-columns:minmax(0,1fr);gap:18px}aside{padding:0;border:none}header{gap:5px}nav{width:100%;font-size:14px}.head{padding:18px 0 8px}figure{padding:5px 8px}.legend{font-size:12px}#board{font-size:15px}h2{margin-top:24px}#flow{gap:6px}#flow div{min-width:115px}output{font-size:12px}}
</style><main>
<header><strong>AI-EDA / 0.20</strong><nav><a href="#power">功率流</a><a href="#time">瞬态</a><a href="#search">设计取舍</a><a href="#audit">验证边界</a></nav><span>软件计算 · 未经实测 · 未放行</span></header>
<section class="head"><div><h1>PCB 电热审查</h1><p id="title"></p></div>
<select id="board" aria-label="审查工程"><option value="p06">24 V 降压 · 入选方案 p06</option><option value="p00">24 V 降压 · 初始方案 p00</option><option value="linear">5 V 线性稳压 · LDO</option></select></section>
<section class="sheet"><article>
<div class="bar"><select id="view" aria-label="场类型"><option value="t">板温</option><option value="w">焦耳热</option><option value="i">孔壁电流</option><option value="j">单轨电流密度</option><option value="z">三维分层板温</option></select><select id="layer" aria-label="铜层"></select><label><input type="checkbox" id="mark" checked>热点</label></div>
<figure><canvas id="map" width="1100" height="678" aria-label="PCB 分层场图"></canvas><div class="legend"><span id="lo"></span><i></i><span id="hi"></span></div><output id="pick"></output></figure>
<p class="note" id="hint"></p>
</article><aside><h3 id="state">稳态工况</h3><div id="stats"></div><p id="insight"></p><h3>器件损耗 / mW</h3><div id="rank"></div><p class="note" id="detail"></p><a id="raw">原始结果与工况 JSON ↗</a></aside></section>
<h2 id="power">能量从哪里来，在哪里耗散</h2>
<div id="flow"></div><div id="split"></div><p id="labels"></p>
<div class="two"><div><h3>电源级与独立支路</h3><div id="rails" class="scroll"></div><p class="note" id="margin"></p></div>
<div><h3>电热反馈</h3><div id="delta" class="scroll"></div><p class="note" id="residual"></p></div></div>
<h2 id="time">同步与错峰负载</h2>
<div class="two"><div><label>32 通道板 <select id="sample" aria-label="时序板"></select></label><canvas id="wave" width="760" height="315" aria-label="两种负载的温度变化"></canvas><p id="timing"></p></div><div><h3>四种模式的整板热源</h3><div id="modes"></div><p>每个节点依次运行待机、采集、发送和峰值模式，每段 2 s，共两轮。错峰时各节点的起始模式依次相差一段。曲线记录每个时刻的最高板温。</p><p class="note">按各模式的收敛热源分段积分。周期内未实时更新电阻，也未达到重复周期热稳态。</p></div></div>
<h2 id="search">相同负载下的设计取舍</h2>
<p id="decision"></p><div class="scroll" id="plans"></div>
<p class="note">前 14 项固定板框。area 改板框，sink 增加假设的导热界面与散热器。两组都单独评估。通过软件检查的方案仍需人工复核。不同策略可能产生相同铜形状。</p>
<div class="two"><div><h3>细化热网格后的温升 / K</h3><div class="scroll" id="mesh"></div><p class="note">两组都固定电网格目标 500 µm。细化到 200 µm 后两组温升仍未满足 1% 相邻网格判据。</p></div>
<div><h3>多级电源 · 四通道与八通道分板</h3><p id="multi"></p><p class="note">两板各自保留 3.3 V 稳压与独立基准。假设线束阻抗为零、热边界互不影响。轻载 PFM 和模拟电源噪声仍待验证。</p><a href="cascade/comparison.json">分板功率账本 ↗</a></div></div>
<h2 id="audit">模型与证据</h2><div class="two"><div><h3>教学模型的环路增益 / dB</h3><canvas id="loop" width="760" height="315" aria-label="假设控制器的幅频图"></canvas><p class="note">横轴为 log₁₀(f / Hz)。合成电压模式补偿器与理想 CCM 功率级。商用芯片的环路稳定性未知。</p></div>
<div><h3>审查前提</h3><p>板温来自分层热阻网络。热源经过焊盘、各铜层及孔壁导热，表面采用等效对流。实际器件结温、风道与散热结构安装状态均未知。A、E 板热网格从 1.25 mm 改成 1 mm 时，温升变化约 30%。请勿按单一网格的板温判定安全裕量。</p><p>降压方案参考 TI SLUSEF6C、SLUUCG9 和 Würth 74437349100。有效容量、开关边沿、电阻温度系数和偏置损耗含情景假设。缺少磁芯损耗与完整控制器资料。</p>
<p><a href="supplies/p06/schematic.svg">原理图</a> · <a href="supplies/p06/board.svg">PCB</a> · <a href="supplies/envelope.json">36 个工况</a> · <a href="coupons/index.json">23 个试件</a> · <a href="independent.json">独立计算</a> · <a href="refinement.json">加密网格</a> · <a href="pad_area.json">焊盘面积复算</a></p></div></div>
<footer>完整记录以相邻 JSON 为准。场图使用四舍五入和显示阈值。计算结果不能作为元件额定值、可靠性或量产证据。</footer>
</main><script>
const data=__JSON__, $=id=>document.getElementById(id), fmt=(v,n=2)=>Number(v).toFixed(n), put=(id,s)=>$(id).innerHTML=s;
const B=data.boards,c=['#163846','#246d7a','#67a89b','#f3db8e','#ef8642','#c23c28'];
function color(t){let u=Math.max(0,Math.min(t,1))*4.999,j=Math.floor(u),a=c[j],b=c[j+1];return 'rgb('+[1,3,5].map(i=>Math.round(parseInt(a.slice(i,i+2),16)*(1-u+j)+parseInt(b.slice(i,i+2),16)*(u-j))).join(',')+')'}
const pair=(k,v)=>'<div class=pair>'+k+'<b>'+v+'</b></div>', tab=(h,r)=>'<table><thead><tr>'+h.map(x=>'<th>'+x+'</th>').join('')+'</tr></thead><tbody>'+r.map(x=>'<tr class="'+(x[0]=='p06'?'active':x[1]=='拒绝'?'failed':'')+'">'+x.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
for(let k of 'ABCDE'){ $('board').add(new Option('32 通道 · 方案 '+k,k));$('sample').add(new Option(k,k)) }
let d,points=[];

function draw(){
 const can=$('map'),g=can.getContext('2d'),l=+$('layer').value,mode=$('view').value,st=mode=='z',via=mode=='i',J=mode=='j',watt=mode=='w',nx=d.xs.length,ny=d.ys.length,N=d.fields.length;
 let width=(d.xs[0]+d.xs.at(-1))/1000,height=(d.ys[0]+d.ys.at(-1))/1000;
 $('layer').disabled=st;points=[];g.resetTransform();g.clearRect(0,0,1100,678);
 let scale=st?Math.min(805/(width+.36*height),325/(.16*width+.44*height)):Math.min(990/width,604/height);
 let C=d.fields.flat(),min=via||J||watt?0:Math.min(...C.map(x=>x[0])),max=via?Math.max(...d.vias.map(v=>Math.abs(v[5]))):J?Math.max(...d.density.map(v=>v[3])):Math.max(...C.map(x=>x[+watt]));
 const unit=via?'mA':J?'A/mm²':watt?'µW':'°C',sh=v=>color((v-min)/(max-min||1));
 put('lo',fmt(min)+' '+unit);put('hi',fmt(max)+' '+unit);
 const offset=st?330/(N-1):0;
 for(let l0=st?N:l;l0>=(st?1:l);l0--){
  let x0=(1100-scale*(width+(st?.36*height:0)))/2,y0=st?20+(l0-1)*offset+scale*.16*width:(678-scale*height)/2;
  g.setTransform(scale,st?-.16*scale:0,st?.36*scale:0,st?.44*scale:scale,x0,y0);
  g.fillStyle='#18373a';g.fillRect(0,0,width,height);
  let dx=width/nx,dy=height/ny;
  function sample(x,y,z,label){let u=g.getTransform().transformPoint({x,y});points.push([u.x,u.y,label+'　'+fmt(x)+' / '+fmt(y)+' mm　'+fmt(z,3)+' '+unit])}
  if(via){
   for(let [net,x,y,a,b,i] of d.vias)if(a==l||b==l){
    g.beginPath();g.fillStyle=sh(Math.abs(i));g.arc(x/1000,y/1000,(4+13*Math.sqrt(Math.abs(i)/max))/scale,0,Math.PI*2);g.fill();g.lineWidth=1/scale;g.strokeStyle='#93b4aa';g.stroke();sample(x/1000,y/1000,i,net+' L'+a+'→L'+b)}
  }else if(J){
   for(let [z,x,y,i,net] of d.density)if(z==l){g.fillStyle=sh(i);g.fillRect(x,y,1.01,1.01);sample(x+.5,y+.5,i,net)}
  }else{
   let f=d.fields[l0-1];for(let j=0;j<ny;j++)for(let i=0;i<nx;i++){
    let v=f[j*nx+i][+watt];g.fillStyle=sh(v);g.fillRect(i*dx,j*dy,dx+.72/scale,dy+.72/scale);
    sample((i+.5)*dx,(j+.5)*dy,v,'L'+l0)
   }
  }
  g.strokeStyle='#9ead9b';g.lineWidth=1.4/scale;g.strokeRect(0,0,width,height);
  let point=via?d.peak.barrel.slice(1,4):d.peak.temperature;
  let orig=g.getTransform().transformPoint({x:point[0]/1000,y:point[1]/1000});
  g.resetTransform();g.fillStyle='#f8f7e7';g.font='22px Consolas';g.fillText('L'+l0,9,y0+8);
  if(!watt&&!J&&$('mark').checked&&point[2]==l0){g.strokeStyle='white';g.lineWidth=3;g.beginPath();g.arc(orig.x,orig.y,14,0,Math.PI*2);g.stroke();g.beginPath();g.moveTo(orig.x-21,orig.y);g.lineTo(orig.x+21,orig.y);g.moveTo(orig.x,orig.y-21);g.lineTo(orig.x,orig.y+21);g.stroke()}
 }
 put('pick',fmt(width,1)+' × '+fmt(height,1)+' mm　·　指向图内查看读数');
 put('hint',st?'分层斜投影，层距放大。悬停查看投影附近的单元中心。':via?'圆面积随电流变化，颜色按电流绝对值缩放。仅显示与选中层相接且超过 1 µA 的孔段，正号表示沿层号递增方向。':J?'独立定温 FEM · 40 °C 下的单一供电轨及回流。按 1 mm 分箱，仅显示铜面积 ≥ 0.1 mm² 且平均值 > 0.001 A/mm² 的单元。':watt?'各单元内的铜箔及孔壁焦耳热。不同网格单元的功率不能当作面功率密度比较。':'白色十字标出整板最高温单元。自板顶向下编号，坐标原点在左上角。');
}
$('map').onpointermove=e=>{let b=e.target.getBoundingClientRect(),x=1100*(e.clientX-b.left)/b.width,y=678*(e.clientY-b.top)/b.height,dist=44,text='该位置无显示样本';for(let [u,v,name] of points){let r=Math.hypot(x-u,y-v);if(r<dist){dist=r;text=name}}$('pick').textContent=text};
function board(){
 let k=$('board').value;d=B[k];let m=d.m,r=d.peak,n=d.n,h=r.temperature,eff=m.external_w/d.input;
 put('state',d.profiles?'峰值模式 · 稳态':k=='linear'?'连续负载 · 137 mA':'连续负载 · 1 A');
 put('title',d.vin+' V 输入 · '+d.fields.length+' 层 · 30 °C 环境 · 双面对流 10 W/(m²·K)');
 put('layer',d.fields.map((_,i)=>'<option value="'+(i+1)+'">L'+(i+1)+'</option>').join(''));$('layer').value=h[2];
 put('stats',pair('最高板温',fmt(m.max_c,3)+' °C')+pair('最大支路压降',fmt(m.max_drop_v*1e3,3)+' mV')+pair('最大孔段电流',fmt(m.peak_barrel_a*1e3,2)+' mA')+pair('1 mm 分箱峰值',fmt(m.mean_peak_a_mm2)+' A/mm²')+pair('结温','缺封装模型'));
 put('insight','热点在 L'+h[2]+'，坐标 '+fmt(h[0]/1000)+' × '+fmt(h[1]/1000)+' mm。');
 put('rank',d.loss.slice(0,6).map(([id,x])=>'<div class=rank>'+id+'<i style="width:'+100*x/d.loss[0][1]+'%"></i><span>'+fmt(x*1000,3)+'</span></div>').join(''));
 put('detail',d.gradient?'通信损耗按本地耗散上界处理。最大相邻单元面内温度梯度 '+fmt(d.gradient,3)+' K/mm。':'U1 计入已建模的内部损耗。电感与电容的损耗按分配位置单独显示。');
 $('raw').href=d.path;
 put('flow','<div>输入<b>'+fmt(d.input,4)+' W</b></div>→<div>外部负载<b>'+fmt(m.external_w,4)+' W</b></div>＋<div>板上发热<b>'+fmt(m.heat_w,4)+' W</b></div>');
 let id=['器件','铜箔','孔壁'],colors=['#236965','#c0512a','#9d6502'],w=[m.devices_w,m.sheet_w,m.barrel_w];
 put('split',w.map((v,i)=>'<i style="width:'+100*v/m.heat_w+'%;background:'+colors[i]+'"></i>').join(''));
 put('labels',w.map((v,i)=>'<span style="color:'+colors[i]+'">'+id[i]+' '+fmt(v*1000,3)+' mW</span>').join('　')+'　'+(eff?'端口效率 '+fmt(eff*100)+'%':'本工况的下游负载均计为本地热源'));
 put('rails',tab(['级','输入 mA','输出 V','输出 mA','本地 mW'],d.tree.map(([a,i,v,u,o,p])=>[a,fmt(i*1e3,3),fmt(u,3),fmt(o*1e3,3),fmt(p*1e3,3)])));
 put('margin',d.stress?.vin_recommended_margin_v?'推荐输入余量 '+fmt(d.stress.vin_recommended_margin_v)+' V，绝对最大额定余量 '+fmt(d.stress.absolute_margin_v)+' V。典型饱和电流余量 '+fmt(d.stress.isat_typ_margin_a)+' A，待核对热态。':d.profiles?'四节点共用入口。U2 与独立参考 V1 分开记账。':'线性稳压筛查，未计入外部负载自热。');
 put('delta',tab(['轮次','ΔT / K','ΔI / A','导体 mW'],d.iteration.map((v,i)=>[i+1,v.delta_k.toExponential(2),v.delta_a==null?'—':v.delta_a.toExponential(2),fmt(v.conductor_w*1e3,4)])));
 put('residual',n.cells+' 个热单元。电流不平衡 '+n.kcl_a.toExponential(2)+' A，热量映射误差 '+n.mapping_w.toExponential(2)+' W，热平衡误差 '+n.thermal_w.toExponential(2)+' W。');
 if(d.profiles){$('sample').value=k;time()}draw()
}
function plot(id,series,unit){
 const g=$(id).getContext('2d'),a=series.flat(),x=a.map(v=>v[0]),y=a.map(v=>v[1]),l=Math.min(...x),r=Math.max(...x),b=Math.floor(Math.min(...y)),t=Math.ceil(Math.max(...y));
 const X=u=>68+648*(u-l)/(r-l),Y=v=>260-224*(v-b)/(t-b);
 g.clearRect(0,0,760,315);g.fillStyle='#294b46';g.font='19px Consolas';
 for(let i=0;i<=4;i++){let v=b+(t-b)*i/4,u=l+(r-l)*i/4;g.fillText(fmt(v,1),5,Y(v)+6);g.fillText(fmt(u,1),X(u)-15,291);g.strokeStyle='#c6ccbd';g.beginPath();g.moveTo(62,Y(v));g.lineTo(720,Y(v));g.stroke()}
 g.fillText(unit,5,20);
 series.forEach((s,i)=>{g.beginPath();g.strokeStyle=i?'#116b68':'#bd5026';g.lineWidth=3;g.setLineDash(i?[10,6]:[]);for(let [x,y] of s)g.lineTo(X(x),Y(y));g.stroke()});g.setLineDash([])
}
function time(){let a=B[$('sample').value],{sync,stagger}=a.profiles;plot('wave',[sync,stagger],'°C / s');put('timing','16 秒末　<span style="color:#ad4924">同步 '+fmt(sync.at(-1)[1],3)+' °C</span>　<span style="color:#116b68">错峰 '+fmt(stagger.at(-1)[1],3)+' °C</span>');put('modes',a.modes.map((v,i)=>pair(['待机','采集','发送','峰值'][i],fmt(v,5)+' W')).join(''))}
$('sample').onchange=time;$('board').onchange=board;for(let i of ['view','layer','mark'])$(i).onchange=draw;time();board();
let a=B.p00.m,b=B.p06.m;
put('decision','在 24 V 输入、1 A 负载下，功率线宽从 400 增到 500 µm，铜厚从 35 增到 70 µm。温升降低 '+fmt(a.rise_k-b.rise_k,3)+' K，最大支路压降减少 '+fmt(1000*(a.max_drop_v-b.max_drop_v),3)+' mV。增加铜厚的采购与制造差价未知。');
put('plans',tab(['方案','状态','线宽 / 铜厚 µm','温升 K','压降 mV','效率 %','SW mm','过孔','板框 mm'],data.variants.map(v=>v.valid?[v.name,'待审',v.rules.slice(0,2).join(' / '),fmt(v.metrics.rise_k,3),fmt(v.metrics.max_drop_v*1e3,3),fmt(100*v.efficiency,3),fmt(v.sw_um/1000),v.via,(v.width_mm||46)+' × '+(v.height_mm||32)]:[v.name,'拒绝',v.reason.code||v.reason.error,'—','—','—','—','—',(v.width_mm||46)+' × '+(v.height_mm||32)])));
put('mesh',tab(['热网格 µm','p00','p06','差值'],data.mesh.p00.map((v,i)=>[v,data.mesh.p06[i]]).filter(([v])=>v.electrical_um==500).sort(([v],[w])=>w.thermal_um-v.thermal_um).map(([v,w])=>[v.thermal_um,fmt(v.metrics.rise_k,3),fmt(w.metrics.rise_k,3),fmt(v.metrics.rise_k-w.metrics.rise_k,3)])));
put('multi',Object.entries(data.cascade).map(([id,[w,eff]])=>pair(id=='shared'?'集中供电':'分组供电',fmt(w,4)+' W · '+fmt(100*eff,2)+'%')).join('')+'效率按各末端负载标称轨功率与 24 V 输入功率之比计算。');
plot('loop',[data.bode.map(v=>[Math.log10(v[0]),v[1]])],'dB');
</script></html>"""
if __name__ == "__main__":
    main()
