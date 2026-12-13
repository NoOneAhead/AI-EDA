"""Generate engineering evidence from actual snapshots. No measurements are implied."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
from bench_040 import Probe, ROOT

EXAMPLES = ROOT/'examples'
DC = {"op":"power","plating_um":20,"temp_c":25,"rails":[{"source":"J1.1","return":"J1.2","volts":1.65,"loads":[{"pin":"R1.1","return":"R1.2","amps":0.05},{"pin":"R2.1","return":"R2.2","amps":0.05},{"pin":"R3.1","return":"R3.2","amps":0.05},{"pin":"R4.1","return":"R4.2","amps":0.05},{"pin":"R5.1","return":"R5.2","amps":0.05},{"pin":"R6.1","return":"R6.2","amps":0.05}]}]}
HOT = {"op":"coupled","plating_um":20,"temp_c":25,"rails":[{"source":"J1.1","return":"J1.2","volts":1.65,"loads":[{"pin":"R1.1","return":"R1.2","amps":0.05},{"pin":"R2.1","return":"R2.2","amps":0.05},{"pin":"R3.1","return":"R3.2","amps":0.05},{"pin":"R4.1","return":"R4.2","amps":0.05},{"pin":"R5.1","return":"R5.2","amps":0.05},{"pin":"R6.1","return":"R6.2","amps":0.05}]}],"watts":{"R1":0.0825,"R2":0.0825,"R3":0.0825,"R4":0.0825,"R5":0.0825,"R6":0.0825},"h_w_m2k":10,"ambient_c":25}
PDN = {"op":"pdn","plating_um":20,"temp_c":25,"rails":[{"source":"J1.1","return":"J1.2","volts":1.65,"loads":[{"pin":"R1.1","return":"R1.2","amps":0.05}]}],"source_model":{"r_ohm":0.02,"l_h":1e-9},"loop_h":2e-9,"mount_h_m":5e-7,"caps":[{"id":"C1","esr_ohm":0.03,"esl_h":7e-10}],"start_hz":1000,"stop_hz":100000000,"points":241,"detail":True}
SI = {"op":"signal","net":"DM","driver_ohm":25,"load_ohm":100000,"load_f":5e-12,"swing_v":3.3,"rise_s":1e-9,"gap_um":300,"plating_um":20,"terms_ohm":[0,22,33]}
ANNOTATION = {"op":"annotate","temp_c":25,"plating_um":20,"analysis":{"op":"dc"},"gbw_hz":{"U2/A":1000000,"U2/B":1000000},"links":[{"net":"ADC","from":"R6.2","to":"J3.1","assume_reference":"opposite","er":4.2,"bind":[{"branch":"ADCload","terminal":"p","pin":"J3.1"},{"branch":"C7","terminal":"p","pin":"C7.1"}]},{"net":"REF","from":"U2.OUTA","to":"J3.3","assume_reference":"opposite","er":4.2,"bind":[{"branch":"U2/A","terminal":"cn","pin":"U2.INA_N"},{"branch":"U2/B","terminal":"cp","pin":"U2.INB_P"}]}],"circuit":False}
PDN["detail"]=True


def save(name,data):
    (OUT/(name+'.json')).write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8',newline='\n')


def board(name):
    return EXAMPLES/(name+'.board')


def cli(*args,allow=False):
    p=subprocess.run([EXE,*args],capture_output=True,timeout=240)
    assert p.returncode==0 or allow and p.returncode==1,(p.returncode,p.stdout[:500],p.stderr[:500])
    return json.loads(p.stdout)


def run(b,q,optional=False):
    r=cli('physics',board(b) if isinstance(b,str) else b,json.dumps(q),allow=True)
    if not optional:
        assert not r.get('error'), (q['op'],r)
    return r


def export(name,source):
    from verify_050 import check
    folder=OUT/name
    if not folder.exists():
        cli('export',source,'--out',folder,'--views')
    assert (folder/'source.board').read_text(encoding='utf8')==source.read_text(encoding='utf8')
    assert cli('verify',folder)['status']=='pass'
    return check(folder,name)


def operating(b,mult=1.):
    if b=='mcu':
        return dict(DC,rails=[{'source':'J1.1','return':'J1.4','volts':3.3,
            'loads':[{'pin':'M_U.VDD','return':'M_U.GND','amps':mult*.01}]}])
    high=b=='f405'
    pairs=[(f'VDD_{i}',f'VSS_{1+(i-1)%4}') for i in range(1,7 if high else 4)]+[('VDDA','VSSA')]
    loads=[{'pin':'U1.'+a,'return':'U1.'+z,'amps':(.08 if high else .04)*mult/len(pairs)} for a,z in pairs]
    rails=[{'source':'U2.OUT','return':'U2.GND','volts':3.3,'loads':loads}]
    if high:
        rails.append({'source':'U3.OUT','return':'U3.GND','volts':3.3,
                      'loads':[{'pin':'J8.1','return':'J8.2','amps':.02*mult}]})
    return dict(DC,rails=rails)


def systems():
    boards={}
    for b in ['mcu','stm32','stm32-4','f405']:
        print('PI',b,flush=True)
        p=Probe(EXE)
        try:
            def ask(**q):
                r,i=p.call('inspect',topic='physics',query=q)
                assert (i['ok'] or r.get('status')=='fail' and 'metrics' in r) and 'error' not in r,(b,r)
                return r
            assert p.call('eval',code=board(b).read_text(encoding='utf8'))[0]['rev']==1
            baseline=operating(b)
            row=boards[b]=dict(dc=ask(**baseline,detail=True))
            if b=='mcu':
                continue
            if b=='f405':
                row['loads']=[ask(**operating(b,m),detail=True) for m in [.5,1.5,2.]]
                assert max(x['cold_max_delta_a'] for x in row['loads'])<1e-7
            cap='C5' if b=='f405' else 'C1'
            rail=baseline['rails'][0]
            one=dict(rail,loads=[rail['loads'][0]])
            capsets=[[],[dict(PDN['caps'][0],id=cap)],[dict(PDN['caps'][0],id=c) for c in [cap, 'C6' if b=='f405' else 'C2']]]
            row['impedance']=[ask(**dict(PDN,rails=[one],caps=c,port=k,limits={'peak_ohm':dict(max=1.)}))
                              for c,k in [(a,'load') for a in capsets]+[(capsets[1],'source')]]
            if b=='f405':
                row['cuts']=ask(op='return_path',detail=True)
                assert len(row['cuts']['cuts'])==sum(row['cuts']['classification'].values())==193
                row['pair']=ask(**dict(SI,op='pair',detail=True))
                row['edges']=[ask(**dict(SI,rise_s=t)) for t in [2.5e-10,2e-9]]
                row['lines']={}
                for net in ['DM','DP','HSE_IN','HSE_OUT','SCK','SCK_SRC']:
                    row['lines'][net]=ask(op='extract',net=net,plating_um=20,frequency_hz=1e7,detail=True)
                row['coupling']=ask(op='coupling',rise_s=1e-9,swing_v=3.3,screen=32,detail=True)
                row['reverse']=[]
                for target in [50,90,100]:
                    q=dict(op='impedance',layers=[1,6],widths_um=[200,220,250,300,350,400],
                           target_ohm=target,tolerance_ohm=3,net='DM',
                           corners=[{'copper_um':30},{'height_um':160},{'er':4.0},{'width_um':210}],detail=True)
                    if target!=50:
                        q['gaps_um']=[200,300,400]
                    row['reverse'].append(ask(**q))
        finally:
            p.close()
        save('systems',boards)
    sync=board('f405').read_text(encoding='utf8').replace('path DM,DP ','path DM,DP escape=sync ')
    with tempfile.TemporaryDirectory() as tmp:
        src=Path(tmp)/'sync.board'
        src.write_text(sync,encoding='utf8',newline='\n')
        boards['sync']={'cam':export('f405-sync',src),'pair':run(src,dict(SI,op='pair')),'cuts':run(src,dict(op='return_path'))}
    for candidate in ['f405-clock']:
        src=OUT/candidate/'source.board'
        boards[candidate]={'cuts':run(src,dict(op='return_path')),'sck':run(src,dict(op='extract',net='SCK',plating_um=20),True)}
    save('systems',boards)


def pullups():
    goal=dict(goal='i2c',vin=3.3,bus_f=1e-10,rise_max_s=3e-7,vol_v=.4,iol_a=.003,prefer='margin',
              series='E24',stock=['CRCW08051K80FKEA'])
    chosen=cli('synthesize',json.dumps(goal))['candidates'][0]
    assert chosen['set']['R']==1800 and chosen['mpn'][0] in goal['stock']
    conditions=dict(mode='powered, keys open, V33 aggregate, bus released',supply={'VIN':5.},loads={'V33':.04},
                    bus_f='100pF',rise_max_s='300ns',vol_v=.4,iol_a=.003,led_vf=1.8,led_low_v=.2,led_max_a=.005,
                    reset_fraction=.7,reset_max_s=.003,power_max_w=.25)
    q=dict(board=True,op='review',conditions=conditions,detail=True)
    patch={ref:f'device("{chosen["mpn"][0]}") | auto()' for ref in ['R5','R6']}
    p=Probe(EXE)
    try:
        origin=board('stm32').read_text(encoding='utf8')
        assert p.call('eval',code=origin)[0]['rev']==1
        before=p.call('inspect',topic='electrical',query=q)[0]
        result=p.call('eval',base=1,patch=patch)[0]
        assert result['rev']==2,result
        after=p.call('inspect',topic='electrical',query=q)[0]
        code=p.call('inspect',topic='source')[0]['code']
        assert before['status']=='fail' and after['status']=='unknown',(before,after)
        assert original_equal(origin,code)
        for bus in ('SDA','SCL'):
            for metric in ('rise_s','sink_a'):
                assert any(x['metric']==f'{metric}:{bus}' and x['status']=='pass' for x in after['checks'])
        assert p.call('tx',action='undo',base=2)[0]['rev']==3
        assert p.call('inspect',topic='source')[0]['code']==origin
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/'pullups.board'
            src.write_text(code,encoding='utf8',newline='\n')
            cam=export('stm32-pullups',src)
            pi=run(src,operating('stm32'))
        save('pullups',dict(goal=goal,chosen=chosen,query=q,before=before,after=after,patch=patch,cam=cam,undo=True,power=pi))
    finally:
        p.close()


def original_equal(origin,modified):
    return origin.replace('CRCW08054K70FKEA','CRCW08051K80FKEA')==modified if origin.count('CRCW08054K70FKEA')==2 else all(
        b==a.replace('CRCW08054K70FKEA','CRCW08051K80FKEA') if a.startswith(('R5 =','R6 =')) else a==b
        for a,b in zip(origin.splitlines(),modified.splitlines(),strict=True))


def analog():
    rows={}
    for name,fields in [('v060',{}),('copper',dict(links=ANNOTATION['links'],resistive=True)),
                        ('rlgc',dict(links=ANNOTATION['links'])),
                        ('pole',dict(links=ANNOTATION['links'],gbw_hz=ANNOTATION['gbw_hz']))]:
        print(name,flush=True)
        group=rows[name]=[]
        for t in [25,65]:
            q=dict(op='annotate',plating_um=20,temp_c=t,analysis=dict(op='dc',detail=True),circuit=True,**fields)
            r=run('conditioner',q)
            parts={p['id']:p for p in r['circuit']['parts'] if isinstance(p,dict)}
            adc=parts['ADCload']['p']
            ref=parts['U2/B']['cp']
            assert r['status']=='pass'
            dc=r['metrics']
            scan=dict(op='ac',out=adc,**{'in':'SENSOR'},start=1,stop=5e5,points=121,waveform=True)
            a=run('conditioner',dict(q,analysis=scan,circuit=False))
            assert a['status']=='pass',a
            group.append(dict(input=q,dc_trace=r['trace'],extracted=r['extracted'],adc=adc,ref=ref,
                              adc_v=dc['v:'+adc],ref_v=dc['v:'+ref],adc_delta_v=dc['v:'+adc]-1.65,
                              ref_delta_v=dc['v:'+ref]-1.65,ac_input=scan,ac=a['metrics'],frequency=a['waveform']))
    rows['ideal']={'assumption':'Ideal unity inverting stage, bias 1.65 V, input 1.65 V, infinite load, R5/C6 pole only',
                   'adc_v':1.65,'ref_v':1.65,'high_3db_hz':1/(2*3.141592653589793*10000*1e-7)}
    save('analog-models',rows)


def fixture():
    data={'cam':export('distribution',board('distribution'))}
    data['conditions']=dict(power=DC,thermal=HOT,ac=PDN)
    data['reduced']=run('distribution',dict(op='reduce',plating_um=20,temp_c=25,ports=['J1.1','R1.1','R3.1','R6.1'],matrix=True,circuit=True,
        extra=[['I','I','J1.1','R1.1',0,{'ac':1}]],analysis=dict(op='ac',out='R6.1',start=10,stop=1000,points=11)))
    data['dc']=run('distribution',dict(DC,detail=True))
    data['control']=run('distribution',dict(HOT,detail=True))
    assert data['control']['feedback']['rounds']>=2
    data['thermal_sweep']=[]
    for h,t,scale in [(10,25,.5),(10,40,1),(20,25,1)]:
        q=dict(HOT,op='thermal',h_w_m2k=h,ambient_c=t,watts={k:v*scale for k,v in HOT['watts'].items()},detail=True)
        del q['rails']
        data['thermal_sweep'].append(run('distribution',q))
    data['pdn']=run('distribution',dict(PDN,waveform=True,circuit=True))
    data['events']=[]
    for kind in ['ideal','ramp','pulse']:
        for dt in [1e-9,5e-10,2.5e-10,1.25e-10,6.25e-11]:
            step={"low_a":0.01,"high_a":0.05,"delay_s":1e-7,"step_s":1e-9,"stop_s":0.000002,"probe":"C1"}
            step['step_s']=dt
            if kind!='ideal':
                points=[[0,.01],[1e-7,.01],[1.2e-7,.05]]
                if kind=='pulse':
                    points.extend([[8e-7,.05],[8.2e-7,.01]])
                step['wave']=dict(type='pwl',points=points+[[2e-6,points[-1][1]]])
                step['final_a']=points[-1][1]
                step['method']='be'
            data['events'].append(dict(kind=kind,result=run('distribution',dict(PDN,transient=step))))
    save('fixture',data)
    code=board('distribution').read_text(encoding='utf8')
    cu=[dict(old=l,new=l.replace('0.035mm','0.070mm')) for l in code.splitlines() if l.startswith('layer ')]
    choices=[dict(replace=cu),dict(replace=cu[1:3]),
             dict(patch=dict(R6='device("CRCW080533R0FKEA") | auto(16mm,4mm,23mm,10mm)')),
             dict(insert=['keepout pour L3 13mm,13mm,26mm,17mm']),
             dict(insert=['zone GND L4','stitch GND 9mm']),dict(insert=['zone GND L4','stitch GND 6mm']),dict(insert=['zone GND L4']),
             dict(patch={'J1':'device("TSW-102-07-G-D") | auto(1mm,2mm,9mm,8mm)'})]
    request=dict(op='physical_optimize',analysis=dict(HOT,limits=dict(max_drop_v={'max':.00072},rise_k={'max':30})),
                 electrical=dict(op='dc',select=['v:BUS']),freeze=['J1','J2'],objectives=['max_drop_v','rise_k','via_count','copper_um'],
                 candidates=choices,widths_um=[300,400,500],**{'class':'rail'},detail=True,source=True)
    r=run('distribution',request)
    save('optimization',r)
    assert r['best'] and r['committed']==False and r['trials'][0]['status']=='fail',r['states'] if 'states' in r else r['status']
    with tempfile.TemporaryDirectory() as tmp:
        src=Path(tmp)/'winner.board'
        src.write_text(r['source'],encoding='utf8',newline='\n')
        data['best_cam']=export('distribution-best',src)
        data['best']=run(src,dict(HOT,detail=True))
        assert abs(data['best']['metrics']['max_drop_v']-r['metrics']['max_drop_v'])<1e-10
        data['mesh']=[]
        for source in [board('distribution'),src]:
            for pitch in [120,100,80,50]:
                field=run(source,dict(DC,pitch_um=pitch),True)
                data['mesh'].append(dict(board=source.stem,pitch_um=pitch,result=field))
        data['heat_mesh']=[run(src,dict(HOT,thermal_um=h,detail=True)) for h in [2000,1000,750]]
    save('fixture',data)

if __name__=='__main__':
    assert __debug__
    parser=argparse.ArgumentParser()
    parser.add_argument("exe",type=Path)
    parser.add_argument("out",type=Path)
    parser.add_argument("steps",nargs='*')
    args=parser.parse_args()
    EXE=args.exe.resolve()
    OUT=args.out
    OUT.mkdir(exist_ok=True,parents=True)
    for step in args.steps or ['pullups','systems','analog','fixture']:
        print(step,flush=True)
        globals()[step]()
