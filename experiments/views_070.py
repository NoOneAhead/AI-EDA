"""On-demand SVG review from kernel JSON. Standard library, no desktop or plotting backend."""
import argparse
import collections
import json
import math
import subprocess
from pathlib import Path
from xml.sax.saxutils import escape

ROOT=Path(__file__).resolve().parents[1]
INK="#132840"
PALETTE=['#1a285e','#205995','#0a94a0','#49ba94','#d2d85b','#f6a444','#dc4944']
COLORS={'nearby':'#60bcb2','check_stitch':'#816ee2','check_reroute':'#e05939','unresolved':'#ecb24a'}


def txt(x,y,t,s=15,c=INK,w=400):
    return f'<text x="{x}" y="{y}" fill="{c}" font-size="{s}" font-weight="{w}">{escape(str(t))}</text>'


def render(folder,name,title,scope,elements,source):
    header=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 980 660" width="980" height="660" font-family="Segoe UI, Microsoft YaHei, sans-serif"><title>{escape(title)}</title>',
            '<rect width="980" height="660" fill="#f5f7fb"/>',txt(46,40,title,25,INK,650),txt(46,69,scope,15,"#4f667b"),
            txt(46,635,'AI-EDA   /   '+name+'     ·     '+source+'     ·     模型计算，未经实测',14,"#49607a")]
    folder.mkdir(exist_ok=True,parents=True)
    (folder/(name+'.svg')).write_text('\n'.join(header+elements+['</svg>\n']),encoding='utf-8',newline='\n')


def color(t):
    a=min(1,max(0,t))*(len(PALETTE)-1)
    i=min(len(PALETTE)-2,int(a))
    return "#"+''.join(f'{round(int(PALETTE[i][j:j+2],16)*(1-a+i)+int(PALETTE[i+1][j:j+2],16)*(a-i)):02x}' for j in [1,3,5])


def scale_bar(lo,hi,unit):
    a=[txt(792,132,unit,17,INK,600)]
    for i in range(64):
        a.append(f'<rect x="795" y="{160+6*i}" width="19" height="6.3" fill="{color(1-i/63)}"/>')
    for i in range(5):
        a.append(txt(826,165+i*96,f'{hi-(hi-lo)*i/4:.5g}'))
    return a


def heat(folder,key,title,cells,unit,scope):
    lo=min(v for *_,v in cells)
    hi=max(v for *_,v in cells)
    bins=collections.defaultdict(list)
    for x,y,w,h,value in cells:
        n=round(63*(value-lo)/max(1e-20,hi-lo))
        bins[n].append(f'M{x-w/2:g} {y-h/2:g}h{w:g}v{h:g}h{-w:g}z')
    graph=['<g transform="translate(50,590) scale(.0165,-.0165)" shape-rendering="crispEdges">',
           '<rect width="42000" height="30000" fill="#dbe4eb"/>']
    for i,paths in bins.items():
        graph.append(f'<path fill="{color(i/63)}" d="{"".join(paths)}"/>')
    graph.append('</g>')
    render(folder,key,title,scope,graph+scale_bar(lo,hi,unit),'distribution   /   42 × 30 mm')


def chart(folder,key,title,scope,points,xlabel,ylabel,source):
    x,y=zip(*points)
    a,b=min(x),max(x)
    z,t=min(y),max(y)
    d=max(1e-12,(t-z)*.06)
    z,t=z-d,t+d
    path=[]
    for i in range(6):
        xx=103+159*i
        yy=102+88*i
        path.extend([f'<path d="M103 {yy}H898M{xx} 102V542" fill="none" stroke="#d5dfe8"/>',
                     txt(32,yy+5,f'{t-(t-z)*i/5:.3g}'),txt(xx-9,569,f'{a+(b-a)*i/5:.3g}')])
    line=' '.join(f'{103+(x-a)/(b-a)*795:.2f},{542-(y-z)/(t-z)*440:.2f}' for x,y in points)
    path.extend([f'<polyline points="{line}" fill="none" stroke="#076d83" stroke-width="3"/>',
                 txt(33,93,ylabel,15,INK,600),txt(414,602,xlabel,15,INK,600)])
    render(folder,key,title,scope,path,source)


def generate(exe,base,folder):
    def read(name):
        return json.loads((base/name).read_bytes())
    def ask(name,q):
        return json.loads(subprocess.check_output([exe,'physics',base/name/'source.board',json.dumps(q)]))
    f=read('fixture.json')
    q=f['conditions']['power']
    rows=ask('distribution',dict(q,field=True))['field']
    heat(folder,'potential','地平面电位   /   L2',[(x,y,w,w,v*1e3) for x,y,l,w,v,j in rows['GND'] if l==2],
         'mV','J1.2 为零电位。灰色区域没有该层的有效网格数据。')
    heat(folder,'drop','供电平面压降   /   BUS · L3',[(x,y,w,w,-v*1e3) for x,y,l,w,v,j in rows['BUS'] if l==3],
         'mV','相对 J1.1 计算正线压降。实际供电还需扣除地回路抬升。')
    heat(folder,'density','供电平面电流密度   /   BUS · L3',[(x,y,w,w,j) for x,y,l,w,v,j in rows['BUS'] if l==3],
         'A/mm²','各网格相邻面的最大平均电流密度，含过孔连接。焊盘与孔壁内的细节没有展开。')
    temp=ask('distribution',dict(f['conditions']['thermal'],field=True,layer=1))
    heat(folder,'temperature','电热迭代后的板温   /   L1',[(x,y,1500,1500,v) for (x,y,l),v in temp['field']],
         '°C','六路各 50 mA，环境 25 °C，双面对流系数 10 W/(m²·K)。板面温度不代表结温。')
    chart(folder,'pdn','负载端阻抗   /   J1 → R1','有限源阻抗与 C1 的等效网络。横轴按十进制对数标示。',
          [(math.log10(r[0]),r[1]) for r in f['pdn']['waveform']],'log₁₀ ( f / Hz )','Ω','distribution')
    p=read('systems.json')['f405']
    a=ask('f405',dict(p['pair']['request'],detail=False,waveform=True))
    chart(folder,'signal','差分端电压   /   DM − DP','采用相反边沿和指定的均匀间距，显示所选串阻的奇模近似响应。',
          [(r[0]*1e9,r[1]) for r in a['waveform']],'时间 (ns)','V','F405')
    graph=['<g transform="translate(149,593) scale(.0058,-.0058)" fill="none" stroke-linecap="round">',
           '<rect width="98000" height="86000" fill="#14283c"/>']
    routes=read('f405/routes.json')['routes']
    impedances={}
    for n,r in routes.items():
        for (_,_,_,_,layer),w in zip(r['segments'],r['widths_um']):
            impedances.setdefault((w,layer),n)
    keys=list(impedances)
    results=ask('f405',{'op':'batch','cases':[dict(op='impedance',layer=l,net=n,width_um=w) for (w,l),n in impedances.items()]})
    z={k:r['metrics']['z_ohm'] for k,r in zip(keys,results['cases'],strict=True)}
    lo,hi=min(z.values()),max(z.values())
    trace=graph.copy()
    for n,r in routes.items():
        for (x,y,u,v,l),w in zip(r['segments'],r['widths_um']):
            stroke=f'<path d="M{x} {y}L{u} {v}" stroke-width="{w}"'
            graph.append(stroke+' stroke="#345166"/>')
            trace.append(stroke+f' stroke="{color((z[w,l]-lo)/(hi-lo))}"/>')
    for c in sorted(p['cuts']['cuts'],key=lambda v:v['action']!='nearby'):
        (x,y),(u,v)=c['a'],c['b']
        graph.append(f'<path d="M{x} {y}L{u} {v}" stroke-width="420" stroke="{COLORS[c["action"]]}"/>')
    graph.append('</g>')
    trace.append('</g>')
    for i,(key,zh) in enumerate(zip(COLORS,['邻近路径','检查回流孔','检查重布','未判定'])):
        graph.append(txt(772,172+72*i,f'●  {zh}  {p["cuts"]["classification"].get(key,0)}',17,COLORS[key],650))
    render(folder,'returns','参考投影中断   /   F405','高亮每个被标记的线段。多层投影存在重叠，完整坐标与分类见 systems.json。',graph,'F405')
    render(folder,'impedance','各层布线截面阻抗   /   F405','按实际层和线宽计算单端截面值，多层叠画。未加入开槽或邻线的局部扰动。',trace+scale_bar(lo,hi,'Ω'),'F405')


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument("exe",type=Path)
    p.add_argument("base",type=Path)
    p.add_argument("out",type=Path)
    args=p.parse_args()
    generate(args.exe.resolve(),args.base,args.out)
