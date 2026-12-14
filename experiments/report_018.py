"""Single-file inspection of saved evidence. All coordinates are from the routed board."""

import json

from common_018 import ARCH, BOARDS, OUT, digest, read


def report():
    data = read(OUT / "returns.json")["current"]
    art = read(ARCH / "cluster/cam/routes.json")
    assert data["trace"]["design"] == digest(BOARDS["cluster"])
    sig = {
        n: [v for v in r["segments"] if v[-1] in (1, 6)]
        for n, r in art["routes"].items()
    }
    obj = dict(
        cuts=data["cuts"],
        zones=[v for v in art["zones"] if v["layer"] in [2, 5]],
        routes=sig,
    )

    def rows(file):
        return read(OUT / (file + ".json"))

    bench = rows("bench")
    obj["pi"] = [
        dict(
            grid=t["result"]["mesh"]["raster_um"],
            pitch=t["result"]["pitch_um"],
            node=t["result"]["numeric"]["nodes"],
            kcl=t["result"]["numeric"]["reference_kcl_a"],
            m=t["result"]["metrics"],
            pin=t["result"]["worst_pin"],
            ms=t["cost"]["ms"],
        )
        for t in bench["current"]["power"]
    ]
    obj["jobs"] = [
        dict(
            name=r["id"],
            local=r["local"],
            ms=r["warm"]["ms"],
            error=r["warm"].get("error", ""),
            reuse=r["warm"].get("cost", {}).get("reused"),
            speed=r["speed"],
        )
        for r in rows("edits")["trials"]
    ]
    obj["tests"] = [
        dict(
            name=k,
            parts=v["current"]["result"]["result"]["parts"],
            nets=v["current"]["result"]["result"]["nets"],
            nodes=v["current"]["result"]["result"]["cost"]["nodes"],
            ms=v["current"]["cost"]["ms"],
            old=v["previous"]["cost"].get("error"),
        )
        for k, v in rows("stress").items()
    ]
    obj["regions"] = [
        dict(
            count=int(n),
            auto=t["auto"],
            policy=t["policy"],
            kinds=t["kinds"],
            ms=t["cost"]["ms"],
            reason=json.loads(t["cost"]["error"])["code"] if not t["result"] else None,
            vias=t["result"]["result"]["vias"] if t["result"] else None,
            holes=t.get("independent_holes"),
        )
        for n, r in rows("stress").items()
        for t in r.get("regional", [])
    ]
    html = page.replace(
        "/*snapshot*/",
        json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace(
            "<", r"\u003c"
        ),
    )
    (OUT / "index.html").write_text(html, encoding="utf8", newline="\n")


page = r"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI-EDA · 六层主板回流审查</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f5f8fb;color:#142e44;font:15px/1.65 "Microsoft YaHei",system-ui,sans-serif;font-variant-numeric:tabular-nums}main,header{max-width:1380px;margin:auto;padding:0 4vw}
header{display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid #b0c0cc;padding-block:15px}
header b{letter-spacing:1px;font:700 19px Consolas,monospace}header span{color:#4a6479}h1,h2{line-height:1.25;letter-spacing:-.04em}h1{font-size:clamp(24px,2.5vw,36px);margin:28px 0 9px}h2{margin:30px 0 14px;font-size:22px}p{margin:6px 0 16px;max-width:75em;color:#445e71}strong{color:#9e390d}
section{display:grid;grid-template-columns:1.35fr 1fr;gap:26px;align-items:start}figure{margin:0}figcaption,aside{font-size:13px;color:#475f75;margin:6px 0}svg{display:block;width:100%;background:#102f43;max-height:65vh;min-height:290px}nav,.controls{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
button,select,input{font:inherit;padding:7px 10px;background:white;border:1px solid #b0c0cc;color:inherit;border-radius:2px;min-width:0}button,select{cursor:pointer}input{flex:1;width:100px}button:hover,button[aria-pressed=true]{background:#164c75;color:white}button:focus-visible,input:focus-visible,select:focus-visible,a:focus-visible{outline:3px solid #0c859e;outline-offset:1px}
#detail{background:#e5eef5;border-left:4px solid #17638e;padding:12px 15px;line-height:1.8;margin-bottom:10px;font-size:14px;overflow-wrap:anywhere}#detail b{font:bold 18px Consolas,monospace}#list{max-height:40vh;overflow:auto;background:white}
#list button{width:100%;border:0;border-bottom:1px solid #d5e1e9;text-align:left;display:grid;grid-template-columns:1.5fr 1fr 1fr;gap:5px;font:14px/1.8 Consolas,monospace;padding:6px 13px}#list button span:last-child{text-align:right}
table{width:100%;border-collapse:collapse;background:white;text-align:right;white-space:nowrap}th,td{padding:9px 12px;border-bottom:1px solid #d4dfe7}th:first-child,td:first-child{text-align:left}th{background:#e5eef5;color:#304f67}a{color:#075e8c}footer{padding:24px 0 48px}.scroll{overflow:auto}.mono{font-family:Consolas,monospace}
@media(max-width:830px){section{grid-template-columns:100%;gap:8px}header{font-size:12px}#list{max-height:240px}svg{min-height:0}nav{gap:6px}button,input,select{font-size:14px}body{font-size:14px}}
</style>
<header><b>AI-EDA　0.18</b><span>工程 C　/　32 通道　·　6 层　·　200 × 160 mm</span></header>
<main><h1>逐段检查参考铜与回流</h1>
<p>保留全部 305 处投影中断。原先未决的 192 处在独立电源铜区找到邻近路径，交流回流阻抗仍未知。<strong>制造审查未通过</strong>，1.57 mm 叠层不在当前工艺厚度表中。</p>
<section><figure><nav id="layers"><button data-l="5" aria-pressed="true">L6 信号 / L5 电源</button><button data-l="2" aria-pressed="false">L1 信号 / L2 地</button><button id="zoom" aria-pressed="false">放大选段</button></nav>
<svg id="board" role="img" aria-label="真实 PCB 走线与受影响线段，坐标原点在左下角" viewBox="0 0 200000 160000"></svg>
<figcaption>青色为参考铜，灰白为当前层走线，橙色为中断位置，黄色圆圈标出选段。板图显示信号投影，回流搜索只给出长度估计。</figcaption></figure>
<div><div class="controls"><input id="find" type="search" placeholder="按网络名查找" aria-label="网络名"><select id="filter" aria-label="分类"><option value="">当前层全部</option><option value="old">原未决</option><option value="check_reroute">建议重布</option><option value="nearby">邻近路径</option></select><b id="num"></b></div>
<div id="detail" aria-live="polite"></div><div id="list" aria-label="中断清单"></div><aside>依绕行距离降序排列。点选记录可查看端点与逐区搜索证据。</aside></div></section>
<h2>公共 VIN 与地回路</h2><p>输入 5 V，四个稳压器输入端各取 137.058 mA，铜温 40 °C。正向和地抬升为各自最大值，最差往返压降按同一负载端口计算。</p>
<div id="mesh" class="scroll"></div><p>三档求解的电流残差均满足判据。压降随网格非单调变化，最细档仅供比较，真实板误差尚无实测定标。</p>
<h2>局部修改与回退</h2><div class="scroll" id="jobs"></div>
<h2>跨区与密度压力测试</h2><div class="scroll" id="stress"></div>
<h2>区域自动布局对照</h2><p>每个模块共享同一可放置区域。连接器和测试点固定。仅改变布局策略，规则、网络和 400 万节点预算保持一致。过孔增加会提高制造成本。</p><div class="scroll" id="regions"></div>
<footer><nav><a href="returns.json">回流证据</a><a href="bench.json">数值与计时</a><a href="4ch.json">四通道优化</a><a href="8ch.json">八通道优化</a><a href="f405.json">F405 信号</a><a href="cases.json">定向验收</a><a href="stress.json">制造回读</a></nav>仅为离线软件与模型审查。未打样、上电、校准或执行 EMC 和接口认证。</footer></main>
<script>
const db=/*snapshot*/,el=id=>document.getElementById(id),fmt=(x,n=2)=>Number(x).toFixed(n),svg=el('board')
let layer=5,zoom=false,items=[],index=0
function draw(){
 const v=items[index],rects=db.zones.filter(z=>z.layer===layer)
 const path=(d,c,w,a=1)=>'<path d="'+d+'" fill="none" stroke="'+c+'" stroke-width="'+w+'" opacity="'+a+'" stroke-linecap="round"/>'
 const line=(x,y,u,v)=>'M'+x+' '+y+'L'+u+' '+v
 let html='<g transform="translate(0,160000) scale(1,-1)">'
 for(const z of rects){
  const d=z.rects.map(([x,y,u,v])=>'M'+x+' '+y+'H'+u+'V'+v+'H'+x+'Z').join('')
  html+='<path d="'+d+'" fill="#195767"/>'
 }
 for(const [net,lines]of Object.entries(db.routes)){
  const d=lines.filter(x=>x[4]===(layer===5?6:1)).map(a=>line(...a)).join('')
  if(d)html+=path(d,net===v?.net?'#fff4bf':'#b4d6dd',net===v?.net?400:200,net===v?.net?1:.62)
 }
 for(const c of items)html+=path(line(...c.a,...c.b),'#ff9151',zoom?285:700)
 svg.setAttribute('viewBox','0 0 200000 160000')
 el('detail').textContent='当前层没有匹配的中断记录'
 if(v){
   const x=(v.a[0]+v.b[0])/2,y=(v.a[1]+v.b[1])/2
   html+=path(line(...v.a,...v.b),'#ffeb78',zoom?350:1050)+'<circle cx="'+x+'" cy="'+y+'" r="'+(zoom?1200:3200)+'" fill="none" stroke="#ffeb78" stroke-width="'+(zoom?100:520)+'"/>'
   if(zoom)svg.setAttribute('viewBox',[x-14000,160000-y-11200,28000,22400].join(' '))
   const terms={connected:'连通',no_launch_copper:'起点无铜',no_destination_copper:'终点无铜',search_limit:'预算耗尽',split_or_detour_over_5mm:'铜面分割或绕行超限'}
   el('detail').innerHTML='<b>'+v.net+'</b>　参考 '+v.reference_net+'<br>端点 ('+v.a+') → ('+v.b+') µm<br>路径 '+fmt(v.path_um/1000,3)+' mm　绕行 '+fmt(v.excess_um/1000,3)+' mm<br>'+v.trials.map(([n,t])=>n+' '+terms[t]).join('　')
 }
 svg.innerHTML=html+'</g>'
 for(const [j,b] of Array.from(el('list').children).entries())b.setAttribute('aria-pressed',index===j)
}
function refresh(){
 const k=el('filter').value,find=el('find').value.toUpperCase().trim()
 items=db.cuts.filter(v=>v.ref===layer&&v.net.includes(find)&&(!k||(k==='old'?v.was==='unresolved':v.action===k)))
 index=0;el('num').textContent=items.length+' 段'
 el('list').replaceChildren(...items.map((v,i)=>{const b=document.createElement('button');b.innerHTML='<span>'+v.net+'</span><span>'+v.reference_net+'</span><span>+'+fmt(v.excess_um,0)+' µm</span>';b.onclick=()=>{index=i;draw()};return b}))
 el('list').scrollTop=0;draw()
}
el('zoom').onclick=()=>{zoom=!zoom;el('zoom').setAttribute('aria-pressed',zoom);draw()}
for(const b of document.querySelectorAll('[data-l]'))b.onclick=()=>{layer=Number(b.dataset.l);for(const t of document.querySelectorAll('[data-l]'))t.setAttribute('aria-pressed',t===b);refresh()}
el('find').oninput=el('filter').onchange=refresh;refresh()
function table(id,head,rows){
 const row=(data,tag)=>'<tr>'+data.map(v=>'<'+tag+'>'+v+'</'+tag+'>').join('')+'</tr>'
 el(id).innerHTML='<table><thead>'+row(head,'th')+'</thead><tbody>'+rows.map(r=>row(r,'td')).join('')+'</tbody></table>'
}
table('mesh',['请求 / 边缘 µm','未知量','正向 mV','地抬升 mV','往返 mV','最差负载','KCL 残差 A','秒'],db.pi.map(x=>[x.pitch+' / '+x.grid,x.node,...['max_forward_v','max_ground_v','max_drop_v'].map(k=>fmt(x.m[k]*1000,4)),x.pin,x.kcl.toExponential(2),fmt(x.ms/1000)]))
const labels={resistor:'移动电阻',rotate_cap:'电容旋转',opamp:'移动运放',mcu:'移动 MCU',connector:'连接器',channel:'采集通道',cluster:'跨模块移动',pad:'焊盘尺寸',net:'网络端点',probe:'测试点',keep:'禁布区',outline:'板框',module:'模块',rotate_aux:'旋转滤波电容'}
table('jobs',['修改','结果','保留网络','会话 ms','冷启动 / 会话'],db.jobs.map(x=>[labels[x.name]||x.name,x.error?'<strong>拒绝 · '+x.error.split(' ')[0]+'</strong>':x.local?'局部':'全局重布',x.reuse??'—',fmt(x.ms),x.speed?fmt(x.speed)+'×':'—']))
table('stress',['结构','器件与测试点','网络','搜索节点','耗时 ms','v0.17','v0.18'],db.tests.map(x=>[x.name,x.parts,x.nets,x.nodes,fmt(x.ms),x.old?JSON.parse(x.old).code:'通过','布通且已回读']))
table('regions',['总数','自动布局','器件','布局策略','结果','过孔','回读孔数','毫秒'],db.regions.map(x=>[x.count,x.auto,({U:'芯片',ABCDEF:'阻容',UABCDEF:'芯片与阻容'})[x.kinds],x.policy==='escape'?'预留出线空间':'默认',x.reason?'<strong>'+x.reason+'</strong>':'布通',x.vias??'—',x.holes??'—',fmt(x.ms)]))
</script></html>"""
if __name__ == "__main__":
    report()
