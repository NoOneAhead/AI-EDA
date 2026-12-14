"""Local review in a single HTML document with relative links to the original evidence."""

from complete_028 import *
import numpy as np


def reduce_wave(series, limit=540):
    a = np.asarray(series)
    # Keep both extrema per bucket, ordered by source index.
    bins = np.array_split(np.arange(len(a)), min(limit, len(a)))
    picks = {0, len(a) - 1}
    for b in bins:
        picks.update([int(b[a[b, 1].argmax()]), int(b[a[b, 1].argmin()])])
    return [[round(1e6 * t, 7), round(x, 8)] for t, x in a[sorted(picks)]]


def review():
    d = O / "F/revised"
    a = read(O / "A/audit.json")
    b = read(O / "B/comparison.json")
    c = read(O / "C/comparison.json")
    f = read(d / "faults.json")["result"]
    example = next(
        x
        for x in f["rows"]
        if x["wave"] and x["gate_off_s"] and x["conditional"] == "PASS"
    )
    wave = {}
    for prefix in ["F", "F/revised"]:
        w = end(O / prefix / "cases/charge-25.2-1.47")
        z = np.load(w / "trace.npz", allow_pickle=False)
        col = read(w / "result.json")["columns"]
        for tag, channel, unit in [
            ("高侧 VDS", "0_high_vds_v", "V"),
            ("相电流", "0_phase_a", "A"),
            ("母线", "bus_v", "V"),
        ]:
            wave[("初版" if prefix == "F" else "修订") + " · " + tag + " / " + unit] = (
                reduce_wave(z["power"][:, [0, col.index(channel)]])
            )
    wave["锁存关断 · 栅压 / V"] = reduce_wave(
        np.array(example["wave"])[:, [0, f["columns"].index("gate_v")]]
    )
    q = read(O / "verification.json")
    rc = read(d / "report.json")
    h = read(d / "hotspot/report.json")
    result = read(O / "F/report.json")
    erc = read(d / "erc.json")
    boards = erc["boards"]
    g = read(O / "G/choice.json")
    data = dict(
        a=a,
        b=b,
        c=c,
        gate=read(O / "gates.json"),
        bad=read(O / "A/accuracy.json"),
        ht=h,
        first=result,
        rev=rc,
        follow=read(O / "F/follow/report.json"),
        followStatus=read(O / "F/follow/verification.json")["summary"],
        followPoints=[
            {
                k: r[k]
                for k in (
                    "drive",
                    "phase",
                    "time_s",
                    "corner",
                    "width_s",
                    "phase_a",
                    "settling_lsb",
                    "phase_error_a",
                    "status",
                )
            }
            for r in read(O / "F/follow/points.json")
        ],
        details=q["checks"],
        faults=[
            {
                k: r[k]
                for k in (
                    "id",
                    "channel",
                    "mode",
                    "expected",
                    "conditional",
                    "path",
                    "gate_off_s",
                    "peak_v",
                    "overlap_j",
                    "remaining_j",
                )
            }
            for r in f["rows"]
        ],
        wave=wave,
        demo=example["id"],
        points=[
            {
                k: r[k]
                for k in (
                    "drive",
                    "phase",
                    "time_s",
                    "corner",
                    "width_s",
                    "phase_a",
                    "settling_lsb",
                    "phase_error_a",
                    "status",
                )
            }
            for r in read(d / "points.json")
        ],
        stats=q["summary"],
        counts=f["summary"]["counts"],
        boards=boards,
        storage=read(O / "G/trials" / g["id"] / "storage.json")["result"]["summary"],
        before=read(O / "G/baseline.json")["result"]["summary"],
        caps=g["state"]["caps"],
        long=read(O / "E/long.json")["rated"],
        tree=read(O / "E/selected.json")["summary"],
        stages=read(O / "closure.json"),
        fields={
            x: read(O / x / "fields.json")
            for x in [
                "F/revised/power",
                "F/follow/power",
                "F/revised/control",
                "F/power",
                "G/power",
                "G/control",
            ]
        },
    )
    doc = HTML.replace(
        "__DATA__",
        json.dumps(
            data, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).replace("<", r"\u003c"),
    )
    (O / "review.html").write_bytes(doc.encode())


HTML = r"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>AI-EDA · 双板工程验证 0.28.0</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f5f3;color:#122e33;font:15px/1.65 "Microsoft YaHei UI","PingFang SC",sans-serif;--ink:#072e36;--red:#9e3d2c;--sea:#066c5e}
header{background:#0a333c;color:white;padding:18px 0}header span,.mono,output{font:13px/1.5 Consolas,monospace;letter-spacing:.02em}
header strong{letter-spacing:.1em;font:bold 19px/1.4 Consolas;letter-spacing:.09em}header span{color:#addcd2}
.wrap{width:min(1216px,94%);margin:auto}main{padding:28px 0 60px}
.flex,.tools{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}.tools{justify-content:flex-start;margin:10px 0}
h1{font-size:clamp(26px,3vw,38px);letter-spacing:.015em;margin:0;line-height:1.45}h2{font-size:19px;margin:0 0 12px}h3{font-size:16px;margin:20px 0 7px}
p{margin:6px 0;color:#4a6268}a{color:#006b62;text-underline-offset:4px}button,input,select{font:inherit;color:inherit}
nav{display:flex;gap:24px;overflow:auto;margin:23px 0;border-bottom:1px solid #bdcecd}
button{white-space:nowrap;background:none;border:none;border-bottom:3px solid transparent;cursor:pointer;color:#597278;padding:8px 2px 11px}
button[aria-selected="true"]{font-weight:bold;color:#006b60;border-color:#007867}
section{display:none}section.on{display:block}select,input{background:white;border:1px solid #acbfbd;border-radius:5px;padding:7px 10px;max-width:100%}
.kpis,.split{display:grid;gap:16px;grid-template-columns:repeat(4,minmax(0,1fr));margin:16px 0}.split{grid-template-columns:1fr 1fr;align-items:stretch}
article{background:white;border:1px solid #d8e3e0;border-radius:10px;padding:20px;min-width:0;margin-bottom:16px}
.kpis article,.split article{margin:0}.kpis b{display:block;font:bold clamp(22px,2.45vw,31px)/1.6 Consolas,monospace;letter-spacing:-.05em}
small{color:#526b70;font-size:13px}em{font-style:normal;font:bold 12px/1.4 Consolas,monospace;border-radius:4px;display:inline-block;background:#efece4;color:#785615;padding:4px 8px}
em.FAIL,.no{color:#9a3623;background:#fbe4dd}em.PASS{color:#00634f;background:#d9f3e9}
#status em{font-size:15px;padding:8px 14px}.scroll{overflow:auto;max-height:65vh}table{width:100%;font-size:13px;white-space:nowrap;border-spacing:0;font-variant-numeric:tabular-nums;text-align:left}th{color:#607479;background:#eff5f4;position:sticky;top:0;z-index:1}
th,td{border-bottom:1px solid #e3eae9;padding:9px 10px}tr:hover td{background:#f0faf7}
img{display:block;width:100%;border-radius:5px;max-height:76vh;object-fit:contain}
#cover{object-fit:contain;max-height:342px;background:#112533}#scan{max-height:75vh;overflow:auto;background:#102630}#scan img{max-height:none;min-width:600px}#scan img.large{width:175%}
.meter{height:10px;overflow:hidden;background:#edf2f1;border-radius:2px;margin:7px 0 16px}.meter div{height:100%;background:#087b68}
footer{font-size:13px;color:#536c70;border-top:1px solid #c7d4d1;margin-top:25px;padding:16px 0}.note{padding:13px 16px;background:#fff4df;border-left:3px solid #be8037;color:#724b19;margin:14px 0}
canvas{display:block;cursor:crosshair;width:100%;height:290px}output{font-size:15px;color:#006b60}
@media(max-width:810px){.kpis{grid-template-columns:1fr 1fr;gap:8px}.split{grid-template-columns:minmax(0,1fr)}article{padding:14px}.wrap{width:93%}nav{gap:19px}header .flex{gap:4px}main{padding:17px 0 30px}.kpis b{font-size:22px}.kpis article{padding:10px}small{font-size:12px}header span{font-size:11px}h2{font-size:17px}}
</style><header><div class="wrap flex"><strong>AI-EDA <span>/ 0.28.0</span></strong><span>HARDWARE REVIEW &nbsp; · &nbsp; OFFLINE</span></div></header>
<main class="wrap"><div class="flex"><div><h1>伺服驱动器双板工程审查</h1><p>24 V · 3 A · 20 kHz　 /　六层功率板与控制板　 /　外部三相电气激励</p></div><div id="status"></div></div>
<nav id="tabs" aria-label="报告章节"></nav>
<section class="on">
<div class="kpis" id="stats"></div>
<div class="split"><article><div class="flex"><h2>采样有效且误差不超过 0.10 A</h2><small>10 组工况</small></div><div id="rates"></div><div id="cause" class="note"></div><a href="F/revised/points.json">逐点误差预算</a> · <a href="A/accuracy.json">旧版超限反例</a></article>
<article><div class="flex"><h2>修订功率板 · 顶层铜</h2><small>122 × 94 mm</small></div><a href="F/revised/power/L1.svg"><img src="F/revised/power/L1.svg" alt="修订功率板顶层图" id="cover"></a></article></div>
<article><h2>追加候选 · AD8410A</h2><p id="extra"></p><a href="F/follow/verification.json">独立判定</a> · <a href="F/follow/faults.json">重算保护链</a> · <a href="F/revised/ablation/results.json">四组消融</a></article><article><h2>分项验收</h2><div class="scroll" id="panels"></div><p>表内 PASS 的范围只限该行的物理量，完整资格由 F 的全部硬约束共同决定。</p></article>
</section>
<section><article><h2>采样前端重构</h2><div class="scroll" id="sensors"></div><p>同一工况和 108 个原始采样条件。母线电流不能直接替代相电流。三相同时通过代表同一时刻的模型判据，ADC 并发资源仍需复核。</p></article>
<article><h2>反接保护与局部温升</h2><div class="scroll" id="input"></div><p>每轮反馈都重新求解局部焊盘热场，温度是 PCB 端子代理量。结温未知。</p></article>
<article><h2>整机迭代与热网格</h2><div class="scroll" id="mesh"></div><p>跨度取相同声明工况下三档局部网格的极差。热点复验不能取消原网格的失败。<a href="F/voltage/rank.json">九组栅阻比较</a> · <a href="closure.json">逐轮电热数据</a></p></article>
<article><h2>再生边界与长时激励</h2><p id="energy"></p><a href="E/regeneration.json">回馈边界</a> · <a href="E/long.json">基波与平台</a> · <a href="G/repairs.json">冻结后迁移</a></article></section>
<section><article><div class="flex"><h2>物理视图</h2><div class="tools"><select aria-label="电路板" id="board"></select><select aria-label="视图" id="view"></select><button id="zoom">切换放大</button><a id="orig">打开原图</a></div></div><div id="scan"><img id="map" alt="板级审查图"></div><p id="scale"></p><div class="tools" id="assets"></div></article></section>
<section><article><h2>开关与故障波形</h2><div class="tools"><select aria-label="波形" id="curve"></select><output id="hover"></output></div><canvas id="plot"></canvas><p id="desc"></p></article>
<article><h2>采样逐点复核</h2><div class="tools"><select id="instrument" aria-label="放大器"><option>INA241A2</option><option>AD8410A</option></select><select aria-label="工况" id="case"></select><select aria-label="采样判据" id="valid"></select><small id="size"></small></div><div class="scroll" id="samples"></div></article>
<article><h2>旧版有效点中的精度反例</h2><div id="old" class="scroll"></div></article></section>
<section><article><h2>修订版硬件保护链</h2><p id="faultmeta"></p><div class="tools"><select aria-label="条件结果" id="outcome"></select><input id="filter" placeholder="搜索通道、故障或路径" aria-label="故障搜索"><small id="matches"></small></div><div id="fault" class="scroll"></div><p>样本计数不表示工业诊断覆盖率。<a href="F/revised/faults.json">原始结果</a> · <a href="F/revised/rating.json">额定审核</a> · <a href="D/summary.json">历史重放与半步复核</a></p></article></section>
<section><article><h2>工程要求与证据</h2><div class="tools"><select id="grade" aria-label="验收状态"></select><small id="totals"></small></div><div id="checks" class="scroll"></div><p><a href="F/revised/requirements.json">需求及证据摘要</a> · <a href="verification.json">核验明细</a> · <a href="F/revised/mechanical.json">装配风险</a></p></article></section>
<footer>仅供离线模型审查。未采购、打样、通电、送厂或认证。板上电压与散热限值均为本次工程筛选条件。<br>在完整便携包或源码目录中打开本页，可跟随相对链接查看原始证据。</footer></main>
<script>
const d=__DATA__, $=s=>document.getElementById(s), entries=Object.entries, keys=Object.keys
const n=(v,k=3)=>v==null?"—":Number(v).toFixed(k), pct=(x,total)=>n(100*x/total,1)+"%", badge=x=>'<em class="'+x+'">'+x+'</em>'
function table(id,heads,rows){$(id).innerHTML='<table><thead><tr>'+heads.split('|').map(x=>'<th>'+x+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(v=>'<td>'+(v??'—')+'</td>').join('')+'</tr>').join('')+'</tbody></table>'}
function options(id,items,action){for(const [k,x] of entries(items))$(id).add(new Option(x,k));$(id).onchange=action}
function list(id,items,first,action){options(id,{'':first,...Object.fromEntries(items.map(x=>[x,x]))},action)}
const active=(i)=>{document.querySelectorAll('section').forEach((e,j)=>e.classList.toggle('on',i===j));document.querySelectorAll('#tabs button').forEach((e,j)=>e.setAttribute('aria-selected',j===i));if(i===3)draw()}
;['工程总览','重构对照','双板与装配','波形与采样','动态故障','需求验收'].forEach((x,i)=>{let el=document.createElement('button');el.textContent=x;el.onclick=()=>active(i);$('tabs').appendChild(el)})
$('status').innerHTML='整机判定　'+badge(d.stats.status)
const sum=k=>d.boards.reduce((s,b)=>s+b[k],0), peak=z=>Math.max(...z.rows.map(r=>r.peak)),rise=z=>Math.max(...z.rows.map(r=>r.history.metrics.rise_k),...z.mesh)
$('stats').innerHTML=[['双板必连端点',sum('required')+' / '+sum('required'),sum('parts')+' 件 · '+sum('nets')+' 个板级网络'],['修订版峰值应力',n(peak(d.rev),2)+' V','十组热态 · 限值 58 V'],['三相同时通过',d.rev.points.simultaneous+' / '+d.rev.points.groups,'同一时刻 · 不做电流重构'],['热点网格跨度',n(d.ht.span)+' K','原网格 '+n(d.rev.span)+' K · 限值 0.5 K']].map(x=>'<article>'+x[0]+'<b>'+x[1]+'</b><small>'+x[2]+'</small></article>').join('')
$('rates').innerHTML=[['历史厚铜板',d.a.thick],['在线分流 · 60.4 Ω',d.first.points],['修订版 · 71.5 Ω',d.rev.points],['追加对照 · AD8410A',d.follow.points]].map(([k,z])=>'<div class="flex">'+k+'<strong class="mono">'+z.combined+' / '+z.total+'　'+pct(z.combined,z.total)+'</strong></div><div class="meter"><div style="width:'+pct(z.combined,z.total)+'"></div></div>').join('')
let w=d.stages['F/revised'].windows
$('cause').textContent='修订版消除了有效点中的精度超限。仍有 '+w.amplifier+' 点未满足放大器判据，另有 '+w.adc_settling+' 点未满足 ADC 连续建立窗口要求。'
$('extra').textContent='十组工况联合通过 '+d.follow.points.combined+'/1080，三相同时通过 '+d.follow.points.simultaneous+'/360。有效点最大误差 '+n(d.follow.points.worst_valid,5)+' A，峰值温升 '+n(rise(d.follow))+' K，判定 '+d.followStatus.status+'。主审查对象仍为 INA241A2 修订板。'
const groups=['历史厚铜板 · 原始失败项','前端选择 · 有效性与带宽','输入保护 · 温升和网格跨度','保护链 · 条件结果及共享风险','内部电源 · 负载与长时边界','双板修订 · 全部硬约束','冻结后迁移 · 储能和系统复查']
table('panels','工程|核验范围|状态|硬失败|未闭合|追溯',entries(d.gate).map(([k,s],i)=>[k,groups[i],badge(s.status),s.failed,s.blocked,'<a href="'+(k==='C'?'C/comparison':k==='F'?'verification':k+'/gate')+'.json">证据 ↗</a>']))
table('sensors','前端|可观测|联合通过|三相通过|带宽 kHz|有效点最大误差 A|图纸',entries(d.b).map(([k,s])=>[({low:"三低侧",dual:"双低侧",bus:"母线",inline:"INA241A2",fast:"AD8410A",hall:"TMCS1100"})[k],s.observable,s.combined,s.simultaneous,n(s.bandwidth/1000,1),n(s.worst_valid,5),'<a href="B/'+k+'/netlist.svg">连接</a> · <a href="B/'+k+'/L1.svg">顶层</a>']))
table('input','输入方案|峰值温升 K|网格跨度 K|局部判定|物理图',entries(d.c).map(([k,s])=>[({series:"原串联二极管",tab:"STPS10L60D",ideal:"LM74700 + MOSFET"})[k],n(s.rise),n(s.span),badge(s.result.summary.status),'<a href="C/'+k+'/L1.svg">顶层</a>']))
table('mesh','版本|最高温升 K|1200 μm|1050 μm|900 μm|跨度 K|热态峰值 V|联合通过', [d.first,d.rev,d.ht,d.follow].map((s,i)=>[['60.4 Ω','71.5 Ω','71.5 Ω 热点','AD8410A 热点'][i],n(rise(s)),...[s.mesh[1],s.mesh[0],s.mesh[2]].map(x=>n(x)),n(s.span),n(peak(s)),s.points.combined]))
$('energy').textContent='内部供电预算的估算损耗为 '+n(d.tree.loss_w)+' W。完整基波的总 RMS 为 '+n(d.long.rms_a[0],7)+' A，瞬时峰值为 '+n(d.long.peak_a[0],6)+' A。冻结后测试三次 6 mJ 回馈，改为 '+d.caps+' 只并联电容，母线峰值从 '+n(d.before.peak_v)+' V 降至 '+n(d.storage.peak_v)+' V。'
function map(){let k=$('board').value,v=$('view').value,m=d.fields[k][v],a=k.split('/').slice(0,-1).join('/');$('map').src=$('orig').href=k+'/'+v+'.svg';$('scale').textContent=m?'图内分箱极值　'+n(m.min)+' 至 '+n(m.max)+' '+({temperature:'°C',drop:'mV',current:'A/mm²'})[v]+'　 /　分箱间距 '+m.pitch_um+' μm　 /　该板导出工况，非全工况上限。':'视图对应保存的板源和制造图层。实物装配空间仍需审核。'
$('assets').innerHTML=entries({'系统 BOM':a+'/bom.csv','板间针序':a+'/mate.csv','装配风险':a+'/mechanical.json','制造清单':k+'/cam/manifest.json','回读':k+'/readback.json','板源':k+'/source.board'}).map(([key,url])=>'<a href="'+url+'">'+key+'</a>').join('')}
options('board',{'F/revised/power':'修订功率板','F/revised/control':'修订控制板','F/power':'初版功率板','G/power':'迁移功率板','G/control':'迁移控制板','F/follow/power':'追加 AD8410A 功率板'},map)
options('view',{L1:'顶层',L2:'L2',L3:'L3',L4:'L4',L5:'L5',L6:'底层',temperature:'温度',current:'电流密度',drop:'压降',netlist:'引脚连接原理图'},map)
$('zoom').onclick=()=>$('map').classList.toggle('large');map()
$('instrument').onchange=points;function points(){const r=($('instrument').selectedIndex?d.followPoints:d.points).filter(x=>(!$('case').value||x.drive===$('case').value)&&(!$('valid').value||x.status===$('valid').value));$('size').textContent=r.length+' 点';table('samples','工况|角点|相|时刻 μs|相电流 A|误差 A|窗口 μs|建立 LSB|状态',r.map(x=>[x.drive,x.corner,x.phase,n(x.time_s*1e6),n(x.phase_a,4),n(x.phase_error_a,5),n(x.width_s*1e6),n(x.settling_lsb),x.status]))}
list('case',d.rev.rows.map(x=>x.name),'全部工况',points);list('valid',[...new Set([...keys(w),...keys(d.stages['F/follow'].windows)])],'全部采样结果',points);$('case').selectedIndex=1;points()
table('old','工况|相|角点|实际电流 A|总误差 A|分流 mA|增益 mA|参考 mA|失调 mA',d.bad.map(({point:x,parts_a:y})=>[x.drive,x.phase,x.corner,n(x.phase_a),n(x.phase_error_a,5),...[y.shunt,y.gain,y.reference,y.offset].map(t=>n(t*1000,2))]))
function faults(){let t=$('filter').value.trim().toUpperCase(),r=d.faults.filter(x=>(!$('outcome').value||x.conditional===$('outcome').value)&&(x.id+' '+x.path.join(' ')).toUpperCase().includes(t));$('matches').textContent=r.length+' 项';table('fault','条件结果|故障|需求|关断 μs|峰值 V|交叠 μJ|剩余 μJ|传播路径',r.map(x=>[badge(x.conditional),x.id,x.expected,x.gate_off_s===null?'—':n(x.gate_off_s*1e6),n(x.peak_v),n(x.overlap_j*1e6),n(x.remaining_j*1e6),x.path.join(' · ')]))}
list('outcome',keys(d.counts),'全部条件结果',faults);$('filter').oninput=faults;faults()
$('faultmeta').textContent=entries(d.counts).map(([k,v])=>k+'　'+v).join('　 /　 ')
function show(v){return v==null?'—':typeof v=='number'?String(+v.toPrecision(7)):String(v).replaceAll('&','&amp;').replaceAll('<','&lt;').slice(0,55)}
function grade(){let r=d.details.filter(x=>!$('grade').value||x.status===$('grade').value);$('totals').textContent=r.length+' 项 · 未绑定 '+d.stats.unbound;table('checks','结果|要求|模块|属性|比较|要求值|实际值|单位|裕量|原因',r.map(x=>{let b=x.requirement;return [badge(x.status),b.id,b.module,b.hard?'硬':'软',b.method,show(x.limit),show(x.measured),b.unit,show(x.margin),x.reason]}))}
list('grade',keys(d.stats.counts),'全部结果',grade);grade()
function draw(ev){
 const el=$('plot'),W=el.clientWidth,H=el.clientHeight,r=window.devicePixelRatio||1
 if(!W)return
 el.width=W*r;el.height=H*r
 const ctx=el.getContext("2d");ctx.scale(r,r);ctx.font="12px Consolas"
 const label=$('curve').value,raw=d.wave[label],top=Math.max(...raw.map(a=>a[1])),bot=Math.min(...raw.map(a=>a[1])),end=raw.at(-1)[0]
 const X=t=>52+t/end*(W-68),Y=v=>14+(top-v)/(top-bot)*(H-54)
 for(let i=0;i<=4;i++){
  let v=bot+(top-bot)*i/4,y=Y(v),t=end*i/4
  ctx.strokeStyle="#dce7e5";ctx.beginPath();ctx.moveTo(52,y);ctx.lineTo(W-16,y);ctx.stroke()
  ctx.fillStyle="#425862";ctx.fillText(n(v,2),3,y+4);ctx.fillText(n(t,1),X(t)-12,H-18)
 }
 ctx.lineWidth=1.65;ctx.strokeStyle="#017665";ctx.beginPath();for(let [t,x]of raw)ctx.lineTo(X(t),Y(x));ctx.stroke()
 let p=ev?.offsetX??X(raw.find(a=>a[1]===top)[0]),pt=raw.reduce((a,b)=>Math.abs(X(a[0])-p)<Math.abs(X(b[0])-p)?a:b)
 ctx.beginPath();ctx.strokeStyle="#bd5026";ctx.moveTo(X(pt[0]),10);ctx.lineTo(X(pt[0]),H-38);ctx.stroke()
 $('hover').textContent=n(pt[0],5)+' μs　'+n(pt[1],5)+' '+label.at(-1)
 $('desc').textContent=(label.includes('锁存')?d.demo:'25.2 V · 电荷模型 · 1.47 工况 · 相 0')+'　/　横轴为时间（μs）。显示每个区间的极小和极大值，移动指针读取图中样点。'
}
options('curve',Object.fromEntries(keys(d.wave).map(x=>[x,x])),()=>draw())
$('plot').onpointermove=draw;window.addEventListener("resize",()=>draw());active(0)
</script></html>"""

if __name__ == "__main__":
    review()
