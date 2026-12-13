"""Cross-version checks, cache invalidation, time-step refinement and direct AC comparison."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from bench_040 import ROOT, Probe
from validate_070 import PDN, DC, board

def checks(exe,base,old):
    def call(*args, binary=exe):
        return json.loads(subprocess.check_output([binary,*args]))
    data={}
    history=data['manufacturing']={}
    for folder in sorted((ROOT/'output').glob('v*/**/manifest.json')):
        result=call('verify',folder.parent)
        assert result['status']=='pass',result
        history[folder.parent.relative_to(ROOT/'output').as_posix()]=result['status']
    assert len(history)>=65
    print('verified',len(history),'manufacturing directories',flush=True)
    for kind in ['ac','tran']:
        x=ROOT/'output/v0.6.0'/('conditioning-'+kind)
        y=base/x.name
        assert call('simcheck',y)['analysis_status']=='pass'
        if old:
            assert call('simcheck',x,binary=old)['analysis_status']=='pass'
        for f in ('source.txt','request.json','wave.csv','wave.svg'):
            assert (x/f).read_bytes()==(y/f).read_bytes()
        left,right=[json.loads((p/'result.json').read_bytes()) for p in [x,y]]
        versions=[a['trace'].pop('engine') for a in [left,right]]
        assert versions==['0.6.0','0.7.0'] and left==right
        data[kind]=dict(engines=versions,exact_wave=True,only_result_difference='trace.engine',
                        sha256=hashlib.sha256((x/'wave.csv').read_bytes()).hexdigest())
    ac=json.loads((base/'fixture.json').read_bytes())['pdn']
    values={p[0]:p[4] for p in ac['circuit']['parts']}
    errors=[]
    for f,mag,*_ in ac['waveform']:
        s=2j*math.pi*f
        src=values['Rs']+values['Rf']+s*(values['Ls']+values['Lf'])
        local=values['C1.r']+s*values['C1.l']+1/(s*values['C1'])
        y=1/src+1/local+s*values['planes']
        errors.append(abs(mag*abs(y)-1))
    assert max(errors)<1e-7
    data['ac_network']=dict(samples=len(errors),max_relative_error=max(errors),scope='direct complex impedance of exported compact model')
    waves=data['finite_edge']=[]
    for method,dt in [(m,t) for m in ("be","trap") for t in [20,10,5,2.5,1.25]]:
        step=dict(high_a=.05,low_a=.01,probe='C1',method=method,step_s=dt*1e-12,stop_s=40e-9,
                  wave=dict(type='pwl',points=[[0,.01],[5e-9,.01],[25e-9,.05],[40e-9,.05]]))
        rows=json.loads(subprocess.run([exe,'physics',board('distribution'),json.dumps(dict(PDN,detail=False,transient=step))],capture_output=True).stdout)
        assert rows['status'] in ('computed','unconverged'),rows
        waves.append(dict(step=step,metrics=rows['metrics'],resolution=rows['resolution'],status=rows['status']))
    # Solve the same piecewise-affine differential equations via matrix
    # exponentials, state (i_feed, i_cap, v_port, v_cap, i_load, 1).
    import numpy as np
    from scipy.linalg import expm
    r=values['Rs']+values['Rf']
    l=values['Ls']+values['Lf']
    a,c,b=values['C1.l'],values['C1'],values['planes']
    v=values['Vs']
    initial=v-.01*r
    runs=[]
    for dt in [2.5e-12,.625e-12]:
        state=np.array([.01,0,initial,initial,.01,1.])
        low=initial
        for duration,slope in [(5e-9,0.),(20e-9,.04/20e-9),(15e-9,0.)]:
            mat=np.array([[-r/l,0,-1/l,0,0,v/l],[0,-values['C1.r']/a,1/a,-1/a,0,0],
                          [1/b,-1/b,0,0,-1/b,0],[0,1/c,0,0,0,0],[0,0,0,0,0,slope],[0]*6])
            advance=expm(dt*mat)
            for _ in range(round(duration/dt)):
                state=advance@state
                low=min(low,state[2])
        runs.append(dict(dt_s=dt,droop_v=float(initial-low)))
    data['expm']=runs
    for trial in waves:
        trial['relative_to_expm']=abs(trial['metrics']['droop_v']/runs[-1]['droop_v']-1)
    assert waves[-1]['relative_to_expm']<.001
    data['cache']=cache(exe)
    return data


def cache(exe):
    with tempfile.TemporaryDirectory() as tmp:
        lib=Path(tmp)/'library'
        shutil.copytree(ROOT/'library',lib)
        record=json.loads((lib/'materials/standard.json').read_bytes())
        copper=record['materials']['copper']
        copper['source']='sensitivity test, +5% copper resistivity'
        copper['rho']*=1.05
        path=lib/'materials/trial.json'
        path.write_text(json.dumps(record),encoding='utf8')
        path.with_suffix('.sha256').write_text(hashlib.sha256(path.read_bytes()).hexdigest(),encoding='utf8')
        prev=os.environ.get('AIEDA_LIBRARY')
        os.environ['AIEDA_LIBRARY']=str(lib)
        try:
            p=Probe(exe)
        finally:
            if prev is None:
                del os.environ['AIEDA_LIBRARY']
            else:
                os.environ['AIEDA_LIBRARY']=prev
        try:
            code=board('distribution').read_text(encoding='utf8')
            current=code
            cases={}
            rev=p.call('eval',code=code)[0]['rev']
            change=json.loads(json.dumps(DC))
            change['rails'][0]['loads'][0]['amps']=.06
            for label,patch,q in [
                ('cold',None,DC),('drive',None,change),('ambient',None,dict(DC,temp_c=65)),
                ('material',None,dict(DC,library='trial')),('hotspot',None,dict(DC,refine_um=[[20000,14000]])),
                ('device',code.replace('C2012X7R1C225K125AB','C2012X7R2A104K125AA'),DC),
                ('move',code.replace('26mm,3mm,34mm,12mm','16mm,4mm,23mm,10mm'),DC),
                ('trace',code.replace('width=0.25mm','width=0.5mm'),DC),
                ('zone',code+'\nzone GND L4\n',DC),
                ('vias',code+'\nzone GND L4\nstitch GND 6mm\n',DC),
                ('stack',code.replace('1.10mm','0.95mm'),DC),
                ('back',code,DC)]:
                if patch:
                    result,io=p.call('eval',base=rev,code=patch)
                    assert io['ok'] and result['rev']==rev+1,(label,result)
                    rev=result['rev']
                    current=patch
                value,io=p.call('inspect',topic='physics',query=q)
                assert io['ok'] and value['status']=='computed',(label,value)
                fresh=json.loads(subprocess.check_output([exe,'physics','-',json.dumps(q)],input=current.encode(),
                                 env=dict(os.environ,AIEDA_LIBRARY=str(lib))))
                err=max(abs(fresh['metrics'][k]-value['metrics'][k]) for k in ['loss_w','max_drop_v','max_ground_v','min_load_v'])
                assert err<1e-8
                cases[label]=dict(metrics=value['metrics'],trace=value['trace'],reuse=value['reuse'],cold_error_v_or_w=err,
                                  cold_error_a=value.get('cold_max_delta_a'),numeric=value['numeric'],rev=rev)
            assert cases['drive']['reuse']['factors']==2
            assert cases['trace']['reuse']['rebuilt'] and cases['trace']['reuse']['layers']
            fail=p.call('inspect',topic='physics',query=dict(DC,iterations=1,refine_um=[[5000,5000]],temp_c=37))[0]
            assert fail['status']=='unconverged' and fail['rev']==rev,fail
            assert p.call('inspect',topic='source')[0]['code']==code
            cases['failure']=fail
            return cases
        finally:
            p.close()

if __name__=='__main__':
    assert __debug__
    ap=argparse.ArgumentParser()
    ap.add_argument('exe',type=Path)
    ap.add_argument('out',type=Path)
    ap.add_argument('--baseline',type=Path)
    args=ap.parse_args()
    result=checks(args.exe.resolve(),args.out,args.baseline)
    (args.out/'regression.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf8',newline='\n')
