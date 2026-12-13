"""Rebuild the six intent projects, retain failed attempts, run post-development cases.
Python 3.11+ standard library. Run in a NEW directory. No solver reference to legacy samples.
"""
from pathlib import Path
import hashlib
import json
import subprocess
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT/'examples'
DATA = EX/'intent'


def read(p):
    return json.loads(p.read_bytes())


def save(p, v):
    p.write_bytes((json.dumps(v, indent=2, ensure_ascii=False)+'\n').encode())


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main(exe, out):
    assert __debug__
    out.mkdir(exist_ok=True, parents=True)
    def run(*args, raw=None):
        result = subprocess.run([exe, *args], input=raw, capture_output=True, timeout=180)
        assert result.returncode == 0, (args[:2], result.stdout[:800], result.stderr[:800])
        return json.loads(result.stdout)

    inputs = {p: digest(p) for p in [*EX.glob('*.board'), *DATA.iterdir()] if p.is_file()}
    suite = {'version': subprocess.check_output([exe,'-V'], text=True).strip(),
             'binary': digest(exe), 'topologies': run('design',DATA/'filter18.intent','{"op":"library"}'),
             'cases': {}, 'controls': {}}
    for src in sorted(DATA.glob('*.intent')):
        key = src.stem
        path = out/key
        x = read(src)
        q = {}
        if x.get('interfaces',{}).get('spi'):
            q['budget'] = dict(candidates=3, variants=5, beam=8, pcb=32)
        start = perf_counter()
        result = run('generate',src,json.dumps(q),'--out',path)
        elapsed = perf_counter()-start
        verify = run('designcheck',path)
        assert verify['status']=='verified' and result['retained']>0, result
        detail = read(path/'search.json')
        assert detail['intent']==x
        if x['function']=='mcu':
            assert result['status']=='unknown' and result['feasible']==0
        else:
            assert result['status']=='feasible' and result['feasible']==result['retained']
        for row in detail['candidates']:
            cam = path/row['id']
            assert run('verify',cam)['status']=='pass'
            assert run('eval',cam/'source.board')['length_um']==row['pcb']['length_um']
            assert row['pcb']['erc']=='pass' and row['cam']['readback']=='verified'
            assert row['physical']['thermal']['result']['status']=='computed'
        suite['cases'][key]=dict(summary=result, replay=verify, seconds=elapsed,
                                 cost=detail['cost'], budget=q)
        print(key,result['status'],result['rule'],result['retained'],round(elapsed,3),flush=True)

    a, b = [read(out/key/'search.json') for key in ['filter18','filter40']]
    assert {k:v for k,v in a['intent'].items() if k!='stop'}=={k:v for k,v in b['intent'].items() if k!='stop'}
    assert a['library']==b['library'] and a['summary']['rule']!=b['summary']['rule']
    assert a['search'][0]['screened_in']>0 and b['search'][0]['screened_in']==0
    assert len(b['candidates'][0]['trace']['signal']['bindings'])>len(a['candidates'][0]['trace']['signal']['bindings'])
    for name in ('mcu','stm32','conditioner'):
        src=EX/(name+'.board')
        t=perf_counter()
        board=run('eval',src)
        dt=perf_counter()-t
        r=dict(geometry=board, pcb_seconds=dt, sha256=digest(src))
        if name=='conditioner':
            ir=run('sim',src,'{"op":"ir"}')['ir']
            r['mpns']=sorted(set(ir['devices'].values()))
            r['dc']=run('sim',src,'{"op":"dc","detail":true}')['metrics']
            ac=dict(op='ac',out='ADC',start=.001,stop=20000,points=241,waveform=True)
            ac['in']='SENSOR'
            result=run('sim',src,json.dumps(ac))
            r['low_gain']=result['waveform'][0][3]
            r['ac']=result['metrics']
            r['sine']=run('sim',src,'{"op":"tran","out":"ADC","stop":0.03,"step":0.000025,"method":"trap"}')['metrics']
            link=dict(net='ADC',**{'from':'R6.2'},to='J3.1',assume_reference='opposite',er=4.2,
                      bind=[dict(branch='ADCload',terminal='p',pin='J3.1')])
            r['parasitic']=run('physics',src,json.dumps(dict(op='annotate',links=[link],plating_um=20,temp_c=25,
                                        analysis=dict(op='dc',select=['i:ADCload']))))
        suite['controls'][name]=r
    for name in ('sensor','sensor_gain'):
        x=read(DATA/(name+'.intent'))
        x['tolerance']='corners'
        suite['controls'][name+'_strict']=run('design','-',raw=json.dumps(x).encode())
    # End-to-end holdouts are data, independent of filenames and board labels.
    rows=[]
    for c in read(DATA/'holdout.json'):
        r=run('design','-',json.dumps(c['query']),raw=json.dumps(c['intent']).encode())
        rows.append(dict(test=c['test'],expected=c['expect'],actual=r,matched=r['status']==c['expect']))
        print(c['test'],r['status'],str(r.get('reason',''))[:80],flush=True)
    suite['unchanged']=all(digest(p)==v for p,v in inputs.items())
    suite['holdout_sha256']=digest(DATA/'holdout.json')
    save(out/'acceptance.json',suite)
    save(out/'holdout.json',rows)
    assert suite['unchanged']
    assert all(r['matched'] for r in rows), [r for r in rows if not r['matched']]


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    main(*(Path(a).resolve() for a in sys.argv[1:]))
