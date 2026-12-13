"""Secondary experiments: all 50 one-pole bindings, a physical feedback loop, paired timings."""
from pathlib import Path
from itertools import product
import json
import re
import subprocess
import sys
import tempfile
import time

from bench_040 import ROOT, Probe, metrics
from bench_060 import stats


def read(p):
    return json.loads(p.read_bytes())


def exhaustive(exe, out):
    task=read(out/'filter18/search.json')
    one=next(t for t in task['search'] if t['rule']==['rc'])
    src=task['candidates'][0]['source']
    rows=[]
    def run(*args):
        p=subprocess.run([exe,*args],capture_output=True)
        return json.loads(p.stdout)
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/'candidate.board'
        for r,c in product(*one['domains']):
            text=src
            for ref,id in [('R1',r),('C1',c)]:
                text,n=re.subn('(?m)^'+ref+' = device\\("[^"]+"\\)',ref+' = device("'+id+'")',text)
                assert n==1
            path.write_bytes(text.encode())
            t=time.perf_counter_ns()
            ac=run('sim',path,json.dumps(dict(op='ac',out='OUT',start=100,stop=5000,points=2,waveform=True)))
            dt=time.perf_counter_ns()-t
            assert ac['status']=='pass'
            values=[sample[1] for sample in ac['waveform']]
            t=time.perf_counter_ns()
            pcb=run('eval',path)
            dp=time.perf_counter_ns()-t
            rows.append(dict(mpn=[r,c],magnitudes=values,in_mask=values[0]>=10**(-1/20) and values[1]<=10**(-18/20),
                             sim_us=dt/1000,pcb_us=dp/1000,pcb_status=pcb['status'],failure=pcb.get('error')))
    assert len(rows)==one['tested'] and sum(r['in_mask'] for r in rows)==one['screened_in']
    return dict(rows=rows, full_pcb=len(rows), filtered_pcb=sum(r['in_mask'] for r in rows),
                full_ms=sum(r['sim_us']+r['pcb_us'] for r in rows)/1000,
                subset_ms=sum(r['sim_us']+(r['pcb_us'] if r['in_mask'] else 0) for r in rows)/1000,
                method='all AC and PCB measured separately; subset sum reuses measured times, not a second run')


def feedback(exe, out):
    task=read(ROOT/'examples/intent/sensor.intent')
    task['hard']={'drop':'8uV'}
    q=json.dumps(dict(detail=True,budget=dict(candidates=1,pcb=12,variants=6,simulations=1500)))
    folder=out/'feedback'
    subprocess.check_output([exe,'generate','-',q,'--out',folder],input=json.dumps(task).encode())
    checked=json.loads(subprocess.check_output([exe,'designcheck',folder]))
    r=read(folder/'search.json')
    assert r['summary']['status']=='feasible' and checked['status']=='verified'
    assert any(t['widened_rail'] for attempt in r['attempts'] for t in attempt.get('trials',[]))
    return {k:r[k] for k in ('summary','intent','query','attempts')}


def paired(old,new,out):
    q=read(out/'baseline-070.json')['samples']['100k-ic0']['first_input']
    data={'v070':[],'v080':[]}
    bins=[('v070',old),('v080',new)]
    for i in range(8):
        for tag,binary in (bins if i%2==0 else bins[::-1]):
            small=metrics(binary,ROOT/'examples/mcu.board',1)['raw_ms'][0]['total_ms']
            p=Probe(binary)
            try:
                r,wire=p.call('inspect',topic='physics',query=q)
                assert r['status']=='computed'
                data[tag].append(dict(ic0_ms=wire['server_us']/1000,mcu_ms=small,metrics=r['metrics']))
            finally:
                p.close()
    assert all(r['metrics']==data['v070'][0]['metrics'] for group in data.values() for r in group)
    return dict(raw=data,request=q,stats={k:{field:stats([r[field] for r in v]) for field in ['ic0_ms','mcu_ms']}
                                          for k,v in data.items()})


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    new,old,out=map(lambda p:Path(p).resolve(),sys.argv[1:])
    evidence=dict(stages=exhaustive(new,out),feedback=feedback(new,out),paired=paired(old,new,out))
    (out/'comparison.json').write_bytes((json.dumps(evidence,indent=2)+'\n').encode())
    print(evidence['feedback']['summary']['status'],evidence['paired']['stats'])
