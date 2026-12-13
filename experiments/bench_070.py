"""Run only on an otherwise idle machine. All repetitions retained, including failures."""
import argparse
import hashlib
import json
import platform
import subprocess
import sys
import tempfile
from pathlib import Path
from bench_040 import Probe, ROOT
from bench_060 import stats
from validate_070 import HOT, DC, SI, board

def legacy(exe,old,count):
    with tempfile.TemporaryDirectory() as tmp:
        rows={}
        out=Path(tmp)/'raw.json'
        for key,binary in [('v060',old),('v070',exe)]:
            subprocess.run([sys.executable,'-X','utf8',ROOT/'experiments/bench_060.py',binary,out,
                            '--count',str(count),'--physical','5'],check=True)
            item=json.loads(out.read_bytes())
            del item['pcb_order']
            item['pcb']={b:p['v060'] for b,p in item['pcb'].items()}
            rows[key]=item
        return rows


def measure(exe,n,make,src=None):
    p=Probe(exe)
    raw=[]
    try:
        if src:
            assert p.call('eval',code=board(src).read_text(encoding='utf8'))[0]['rev']==1
        for i in range(n):
            q=make(i)
            r,wire=p.call("inspect",topic="physics",query=q)
            row={k:r[k] for k in ('status','message','numeric','compute_us','hit','reuse','metrics','algorithm','cold_max_delta_a','feedback','balance_error','balance_w') if k in r}
            if q['op']=='sheet' and 'metrics' in r:
                exact=1.724e-8*q['width_mm']/q['height_mm']/(35e-6)
                row['relative_error']=abs(r['metrics']['resistance_ohm']/exact-1)
            row.update(native_ms=wire['server_us']/1000,wire_ms=wire['ms'],rx=wire['in_bytes'],tx=wire['out_bytes'],peak_wset=p.rss)
            raw.append(row)
    finally:
        p.close()
    result={k:stats([v[k] for v in raw]) for k in ('native_ms','wire_ms','rx','tx','peak_wset')}
    result.update(raw=raw,count=n,failed=sum(v['status']!='computed' for v in raw),
                  hits=sum(x.get("hit",False) for x in raw),first_input=make(0),last_input=make(n-1))
    return result


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('exe',type=Path)
    ap.add_argument('out',type=Path)
    ap.add_argument('--baseline',type=Path)
    ap.add_argument('--count',type=int,default=15)
    args=ap.parse_args()
    exe=args.exe.resolve()
    rows={}
    n=args.count
    report=dict(version=subprocess.check_output([exe,'-V'],text=True).strip(),bytes=exe.stat().st_size,
                cpu=platform.processor(),platform=platform.platform(),sha256=hashlib.sha256(exe.read_bytes()).hexdigest(),
                samples=rows,meaning="single MCP session per group, inclusive server time, raw JSON-RPC bytes, process peak working set; no exclusions")
    def case(k,count,make,src=None):
        r=rows[k]=measure(exe,count,make,src)
        print(k,r["native_ms"],r["tx"]["p50"],r["failed"],flush=True)
        args.out.write_text(json.dumps(report,indent=2)+'\n',encoding='utf8',newline='\n')
    line=dict(op='impedance',width_um=400,copper_um=40,height_um=200,er=4.2)
    case('analytic',n,lambda i:dict(line,level=1,width_um=400+i))
    case('numeric',n,lambda i:dict(line,width_um=400+i))
    case('fine',n,lambda i:dict(line,width_um=400+i,mesh_um=1.25))
    case('memo',n,lambda i:dict(line))
    for k,x,y in [('10k',100,100),('100k',400,250)]:
        for method in ('multigrid','ic0'):
            case(k+'-'+method,5 if method=='ic0' else n,lambda i:dict(op='sheet',algorithm=method,
                width_mm=x/10,height_mm=y/10,nx=x,ny=y,thickness_um=35,amps=1+i/100))
    case('point10k',5,lambda i:dict(op='sheet',width_mm=10,height_mm=10,nx=100,ny=100,
                                   thickness_um=35,amps=1+i/100,source=[5,5],sink=[94,94]))
    def power(i):
        q=json.loads(json.dumps(DC))
        q['rails'][0]['loads'][0]['amps']+=i*.001
        return q
    case('power',n,power,'distribution')
    case('thermal',n,lambda i:dict(op='thermal',watts=HOT['watts'],ambient_c=25+i,h_w_m2k=10,plating_um=20),'distribution')
    case('coupled',5,lambda i:dict(HOT,ambient_c=25+i),'distribution')
    case('signal',5,lambda i:dict(SI,driver_ohm=25+i),'f405')
    if args.baseline:
        report['legacy']=legacy(exe,args.baseline.resolve(),n)
    args.out.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf8',newline='\n')
    assert not any(g['failed'] for g in rows.values())
    assert rows['memo']['hits']==n-1

if __name__=='__main__':
    main()
