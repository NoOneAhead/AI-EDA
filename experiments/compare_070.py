"""Analyze all original F405 variants under identical port/edge assumptions."""
from pathlib import Path
import argparse
import json
import subprocess
from validate_070 import board, operating

def compare(exe,out):
    history=json.loads((out/"routing.json").read_bytes())
    primary=json.loads((out/"systems.json").read_bytes())['f405']
    a,b=primary['coupling']['risks'][0]['nets']
    same=dict(op='coupling',net=a,other=b,swing_v=3.3,rise_s=1e-9)
    q=dict(op='batch',cases=[operating("f405"),dict(op='return_path'),
            dict(op='coupling',swing_v=3.3,rise_s=1e-9,screen=32),dict(op='extract',net='SCK',plating_um=20)])
    data=dict(watched=same,analysis=q,variants={})
    for c in history['current']['candidates']:
        i=str(c['variant'])
        def ask(query):
            p=subprocess.run([exe,'physics',board('f405'),json.dumps(query),'--variant',i],capture_output=True,timeout=180)
            assert p.returncode in (0,1),p.stderr
            return json.loads(p.stdout)
        r=ask(q)
        if r.get('error'):
            r['individual']=[ask(x) for x in q['cases']]
        specific=ask(same)
        data['variants'][i]=dict(geometry=c,report=r,watched=specific,cam=history['CAM'][i]['tracks_hash'])
        print(i,r['status'],specific['status'],flush=True)
    assert len(data['variants'])==8
    (out/'comparison.json').write_text(json.dumps(data,indent=2,allow_nan=False)+'\n',encoding='utf8',newline='\n')

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument("exe",type=Path)
    ap.add_argument("out",type=Path)
    args=ap.parse_args()
    compare(args.exe.resolve(),args.out)
