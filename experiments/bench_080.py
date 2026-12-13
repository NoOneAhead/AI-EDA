"""Same hardware, sequential timings. Keep raw samples and failed attempts."""
import hashlib
import json
import platform
import subprocess
import sys
from pathlib import Path

from bench_040 import Probe, ROOT
from bench_060 import stats


def main(exe, out):
    raw = {}
    version = subprocess.check_output([exe, '-V'], text=True).strip()
    report = dict(engine=version, sha256=hashlib.sha256(exe.read_bytes()).hexdigest(),
                  bytes=exe.stat().st_size, cpu=platform.processor(), platform=platform.platform(),
                  scope="each trial starts a new MCP server; wire request timed after initialization; feedback on same server",
                  samples=raw)
    def read(name):
        return json.loads((ROOT/'examples/intent'/(name+'.intent')).read_bytes())

    def group(label, query, n, refine=None, electrical=False):
        samples = []
        for i in range(n):
            p = Probe(exe)
            try:
                topic = 'electrical' if electrical else 'design'
                if refine:
                    old, pre = p.call('inspect',topic=topic,query=query)
                reply, wire = p.call('inspect', topic=topic, query=refine or query)
                summary = reply.get('summary',reply)
                r=dict(ms=wire['server_us']/1000, wire_ms=wire['ms'], request=wire['in_bytes'],
                       response=wire['out_bytes'], rss=p.rss, status=summary.get('status'), ok=wire['ok'])
                for k in ('best','metrics','rule','topologies','combinations','calls','reused','feasible','reason','retained',
                          'elapsed_us','parse_us','graph_us'):
                    if k in summary:
                        r[k]=summary[k]
                if 'summary' in reply:
                    r['cost']=reply['cost']
                    rows=reply['search']
                    total=sum(t.get('tested',0) for t in rows)
                    r['screened']=sum(t.get('screened_in',0) for t in rows)
                    r['rejected']=total-r['screened']
                    r['duplicate']=sum(t.get('skip')=='equivalent' for t in rows)
                    r['raw_rules']=len(rows)
                    r['trials']=[{k:a[k] for k in ('stage','reason','id','trials','electric_us') if k in a}
                                 for a in reply['attempts']]
                    r['per_s']=total*1e6/max(1,reply['cost']['parameter_us'])
                if refine:
                    r.update(full_ms=pre['server_us']/1000, prior=old.get('best'))
                samples.append(r)
            finally:
                p.close()
        results = dict(input=query,change=refine, raw=samples)
        keys=['ms','wire_ms','request','response','rss','per_s','full_ms']
        for k in keys:
            if all(k in r for r in samples):
                results[k]=stats([r[k] for r in samples])
        print(label,results['ms'],results['response']['p50'],[r['status'] for r in samples],flush=True)
        raw[label]=results
        out.write_bytes((json.dumps(report,indent=2)+'\n').encode())
    group('inverse',dict(op='synthesize',goal='divider',vin=5,target=2,resistors=[1000,2200,3300,4700,6800,10000]),15,electrical=True)
    a,b=read('filter18'),read('filter40')
    group('parse',dict(intent=a,op='intent'),15)
    group('functional',dict(intent=a,op='decompose'),15)
    budget=dict(candidates=1)
    base=dict(intent=b,level='B',budget=budget,detail=True)
    for name,extra in [('enumerate',dict(dedup=False,prune=False)),('dedup',dict(prune=False)),('staged',{})]:
        group(name,dict(base,**extra),7)
    for name,count in [('filter18',9),('filter40',9),('sensor',5),('sensor_gain',5),('tiny',3),('stm32',3)]:
        request=dict(intent=read(name),budget=budget)
        if name in ('filter18','filter40'):
            group(name+'_electrical',dict(request,level='C'),count)
        group(name,request,count)
    group('refine',dict(intent=b,budget=budget),7,dict(op='refine',change=dict(hard=dict(parts=6)),budget=budget))
    group('refine_cold',dict(intent=dict(b,hard=dict(parts=6)),budget=budget),7)
    for n in [1,3,6]:
        group('retain_'+str(n),dict(intent=b,budget=dict(candidates=n,beam=6,simulations=3000,pcb=20),detail=True),3)
    assert raw['refine']['raw'][0]['metrics']==raw['refine_cold']['raw'][0]['metrics']
    assert all(r['ok'] for v in raw.values() for r in v['raw'])


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    main(*(Path(p).resolve() for p in sys.argv[1:]))
