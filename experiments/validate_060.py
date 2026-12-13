"""Rebuild the electrical examples, engineering scenarios and physical regression evidence."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from bench_040 import Probe, ROOT

EXE = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2])
EXAMPLES = ROOT / "examples"
OUT.mkdir(parents=True, exist_ok=True)
CASES = "analog crossing filter filter4 mcu quad stm32 stm32-4 f405 coupon6 coupon8 f405-clock conditioner".split()

def save(name, value):
    (OUT / name).write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)+"\n",encoding="utf8",newline="\n")

def run(*args, allow=False):
    r=subprocess.run([EXE,*args],capture_output=True,timeout=240)
    assert r.returncode==0 or allow and r.returncode==1,(args,r.stdout,r.stderr)
    return json.loads(r.stdout)

def src(board):
    if board=="f405-clock":
        original=ROOT/"output/v0.5.0/f405-clock/source.board"
        return original if original.exists() else ROOT/"output/v0.6.0/f405-clock/source.board"
    return EXAMPLES/(board+".board")

def sim(b,q):
    result=run("sim",src(b),json.dumps(q),allow=True)
    assert "error" not in result or result["status"]=="unsupported",result
    return dict(request=q,result=result)

def port(board,net,source,loads):
    q=dict(op="pcb",net=net,material="annealed Cu assumption",rho20=1.724e-8,alpha=0.00393,temp_c=25,
           plating_um=20,loads=loads,detail=True)
    q["from"]=source
    return sim(board,q)

def review():
    boards={}
    for board,supply,load,bounds in [
        ("mcu","VCC",{"VCC":.010},[3.0,3.3,3.6]),
        ("stm32","VIN",{"V33":.040},[4.75,5.,5.25]),
        ("stm32-4","VIN",{"V33":.040},[4.75,5.,5.25]),
        ("f405","VBUS",{"V33":.080,"VEXT":.020},[4.75,5.,5.25])]:
        print("screen",board,flush=True)
        mode=dict(mode="powered, headers high impedance except included aggregate, keys open, user LED sinking, I2C released",
                  loads=load,bus_f="100pF",rise_max_s="1us",vol_v=.4,iol_a=.003,led_vf=1.8,led_low_v=.2,
                  led_max_a=.005,reset_fraction=.7,reset_max_s=.003,power_max_w=.25,
                  logic={"external_3V3":{"voh":2.9,"vih":2.31,"vol":.4,"vil":.99}})
        row=boards[board]={}
        row["source_sha256"]=hashlib.sha256(src(board).read_bytes()).hexdigest()
        row["input_range"]=[sim(board,dict(op="review",conditions={**mode,"supply":{supply:v}},detail=i==1)) for i,v in enumerate(bounds)]
        assert all(r["result"]["status"]=="unknown" for r in row["input_range"])
        row["fast_bus"]=sim(board,dict(op="review",conditions=dict(mode,rise_max_s="300ns")))
        assert row["fast_bus"]["result"]["status"]=="fail"
        if board=="f405":
            row["port"]=port(board,"VBUS","J1.1",{"U2.IN":.082825,"U3.IN":.020025})
        elif board=="mcu":
            row["port"]=port(board,"VCC","J1.1",{"M_U.VDD":.01})
        else:
            row["port"]=port(board,"VIN","J1.1",{"U2.IN":.042825})
        assert row["port"]["result"]["status"]=="warning"
    save("mcu-review.json",boards)

def analog():
    design="conditioner"
    goals=[
        dict(goal="divider",vin=3.3,target=1.65,max_a=.0002,resistors=[1000,4700,10000],stock=["CRCW080510K0FKEA"]),
        dict(goal="rc",target=160,capacitors=[1e-7,1e-6],resistors=[1000,4700,10000],stock=["CRCW080510K0FKEA","C2012X7R2A104K125AA"],prefer="cost"),
        dict(goal="ldo",candidates=["TLV75533PDBVR"],vin_min=4.75,vin_max=5.25,load=.01,max_w=.05,target=3.3),
        dict(goal="i2c",vin=3.3,bus_f=1e-10,rise_max_s=3e-7,vol_v=.4,iol_a=.003,prefer="margin",series="E24")]
    row={"goals":[dict(goal=g,solution=run("synthesize",json.dumps(g))) for g in goals]}
    selection=[r["solution"]["candidates"][0] for r in row["goals"]]
    ir=sim(design,dict(op="ir"))["result"]["ir"]
    devices=ir["devices"]
    assert selection[0]["mpn"]==[devices["R1"],devices["R2"]]
    assert selection[1]["mpn"]==[devices["R5"],devices["C6"]]
    assert selection[2]["mpn"]==[devices["U1"]]
    save("conditioner-ir.json",ir)
    row["dc"]=sim(design,dict(op="dc",detail=True,checks=[{"metric":"v:ADC","min":1.62,"max":1.68}]))
    row["inputs"]=[sim(design,dict(op="dc",set={"VinSig":v},select=["v:REF","v:ADC","v:CLAMP"])) for v in [1.15,1.65,2.15]]
    row["corner"]=sim(design,dict(op="corner",metric="v:ADC",vary={k:dict(nominal=10000,tolerance=.01) for k in ["R1","R2","R4","R5"]},
                                  analysis=dict(op="dc",checks=[dict(metric="v:ADC",min=1.61,max=1.69)]),detail=True))
    rc=dict(metric="high_3db_hz",vary={"R5":[9900,10100],"C6":[9e-8,11e-8]},
            analysis={"op":"ac","out":"ADC","in":"SENSOR","start":1,"stop":5000,"points":151})
    row["mc"]=sim(design,dict(rc,op="monte_carlo",samples=100,seed=606,workers=2,bounds=[130,180],detail=True))
    row["sensitivity"]=sim(design,dict(rc,op="sensitivity"))
    row["port"]=port(design,"V33","U1.OUT",{"U2.VDD":.00012,"R1.1":.000165})
    assert row["port"]["result"]["status"]=="warning"
    for op,q in {
        "tran":dict(out="ADC",step="2us",stop="30ms",method="trap",current="VinSig",checks=[dict(metric="peak_v",max=2.15),dict(metric="min_v",min=1.15)]),
        "ac":{"out":"ADC","in":"SENSOR","start":1,"stop":10000,"points":1001,"current":"VinSig","checks":[dict(metric="high_3db_hz",min=140,max=175)]}
    }.items():
        folder=OUT/("conditioning-"+op)
        if not folder.exists():
            run("simout",src(design),json.dumps(dict(q,op=op),separators=(",",":")),folder)
        row[op]=run("simcheck",folder)
        assert json.loads((folder/"request.json").read_bytes())==dict(q,op=op)
        assert row[op]["analysis_status"]=="pass"
    save("conditioning.json",row)

def manufacture():
    reports={}
    for board in CASES:
        folder=OUT/board
        if not folder.exists():
            run("export",src(board),"--out",folder,"--views")
        reports[board]=run("verify",folder)
        assert reports[board]["status"]=="pass"
        print("verified",board,flush=True)
    save("manifest-review.json",reports)
    rows={}
    for board in ["stm32","stm32-4","f405"]:
        r=run("explore",src(board),"8")
        assert len(r["candidates"])+len(r["failures"])==8
        rows[board]=dict(sha256=hashlib.sha256(src(board).read_bytes()).hexdigest(),result=r)
    save("eight.json",rows)
    save("reference-risk.json",{b:run("quality",src(b))["return"] for b in ["f405","f405-clock","stm32-4"]})

def transaction():
    lab=Probe(EXE)
    records=[]
    def call(tool,**params):
        result,io=lab.call(tool,**params)
        records.append(dict(request={k:v for k,v in params.items() if k!="code"},result=result,wire=io))
        return result
    try:
        code=src("conditioner").read_text(encoding="utf8")
        q=dict(op="dc",select=["v:ADC"],checks=[dict(metric="v:ADC",max=1.68)])
        assert call("eval",code=code,electrical=q)["rev"]==1
        fail=call("eval",base=1,code=code,electrical={**q,"checks":[dict(metric="v:ADC",max=1.5)]})
        assert fail["rev"]==1 and fail["committed"] is False and fail["electrical"]["status"]=="fail"
        call("eval",base=1,edits=[dict(id="R4",rot=180)],preview=True,electrical=q)
        require=call("eval",base=1,code=code,preview=True,electrical=q)
        assert require["rev"]==1 and require["electrical"]["status"]=="pass"
        part=run("place",src("conditioner"))["parts"]["R1"]
        for dx,dy in [(125,0),(-125,0),(0,125),(0,-125)]:
            change=[dict(id="R1",at_um=[part[0]+dx,part[1]+dy])]
            candidate=call("eval",base=1,edits=change,electrical=q)
            if candidate["rev"]==2:
                assert candidate["electrical"]["reuse"]["electrical"]
                moved=lab.call("inspect",topic="source")[0]["code"].encode("utf8")
                cold=json.loads(subprocess.run([EXE,"sim","-",json.dumps(q)],input=moved,capture_output=True,check=True).stdout)
                reused=candidate["electrical"]
                assert all(cold[k]==reused[k] for k in ("status","metrics","checks","trace","topology"))
                records.append(dict(cold_analysis=cold,identical_on_move=True))
                assert call("tx",action="undo",base=2)["rev"]==3
                break
        else:
            raise AssertionError("no feasible local trial")
        circuit={"parts":[["V","V","p","0",5],["A","R","p","o",10000],["B","R","o","0",10000]]}
        def electrical(**q):
            return call("inspect",topic="electrical",query=q)
        first=electrical(circuit=circuit,base=0,commit=True,select=["v:o"])
        assert first["lab_rev"]==1 and first["metrics"]["v:o"]==2.5
        updated=electrical(base=1,synthesize=dict(goal="divider",vin=5,target=2,resistors=[10000,15000]),
                           map={"R1":"A","R2":"B"},checks=[dict(metric="v:o",min=1.95,max=2.05)],
                           select=["v:o"],compare=True,commit=True)
        assert updated["lab_rev"]==2 and abs(updated["delta"]["v:o"]+.5)<1e-10 and updated["cold_verified"]
        assert electrical(op="rollback",base=2)["lab_rev"]==3
        assert electrical(base=3,select=["v:o"])["metrics"]["v:o"]==first["metrics"]["v:o"]
    finally:
        lab.close()
    save("transaction.json",records)

if __name__=="__main__":
    assert __debug__
    for step in (sys.argv[3:] or ["analog","review","manufacture","transaction"]):
        {"analog":analog,"review":review,"manufacture":manufacture,"transaction":transaction}[step]()
