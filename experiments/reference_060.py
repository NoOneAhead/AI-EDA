"""Development-only independent comparisons. No Python or simulator in the engine."""
from pathlib import Path
import argparse, json, math, subprocess, tempfile, time, hashlib
import numpy as np

def main():
    p=argparse.ArgumentParser()
    p.add_argument("exe",type=Path)
    p.add_argument("ngspice",type=Path)
    p.add_argument("report",type=Path)
    args=p.parse_args()
    native=str(args.exe.resolve())
    oracle=str(args.ngspice.resolve())
    ver=subprocess.check_output([oracle,"-v"],text=True).splitlines()
    report={"reference":next(s for s in ver if "ngspice-" in s),"time":"ms, cold process including JSON/file I/O","cases":[]}
    def run(cmd,**kw):
        t=time.perf_counter_ns()
        r=subprocess.run(cmd,capture_output=True,timeout=45,**kw)
        if r.returncode: raise RuntimeError((r.stderr,r.stdout))
        return r.stdout,(time.perf_counter_ns()-t)/1e6
    def compare(title,parts,query,net,analysis):
        with tempfile.TemporaryDirectory() as d:
            deck=("same network "+title+"\n.options tnom=25 temp=25 reltol=1e-10 abstol=1e-15 vntol=1e-12\n"+net+
                  "\n.control\nset wr_singlescale\nset numdgt=16\n"+analysis+"\nwrdata ref.dat v(o) i(Vin)\nquit\n.endc\n.end\n")
            if title.startswith("conditioner tran"):
                deck=deck.replace("reltol=1e-10 abstol=1e-15 vntol=1e-12",
                                  "reltol=1e-7 abstol=1e-13 vntol=1e-9 method=gear maxord=2")
            Path(d,"ref.cir").write_text(deck,encoding="ascii")
            src={"parts":parts,"temp_c":25,"analysis":query}
            log,nt=run([oracle,"-b","ref.cir"],cwd=d)
            assert b"Error" not in log and b"aborted" not in log
            ref=np.loadtxt(Path(d,"ref.dat"),ndmin=2)
            if parts is None:
                board=Path(__file__).resolve().parents[1]/"examples/conditioner.board"
                src={"example":"conditioner.board","sha256":hashlib.sha256(board.read_bytes()).hexdigest(),"analysis":query}
                result,at=run([native,"sim",str(board),json.dumps(query)])
            else:
                result,at=run([native,"sim","-"],input=json.dumps(src).encode())
            r=json.loads(result)
            assert r["status"]=="pass",r
            if analysis=="op":
                a=np.array([[r["metrics"]["v:ADC"],r["metrics"]["i:VinSig"]]] if parts is None else [[r["metrics"]["v:o"],r["metrics"]["i:Vin"]]])
                b=ref[:,1:]
            elif query["op"]=="tran":
                x=np.array(r["waveform"])
                assert abs(x[-1,0]-ref[-1,0])<1e-12
                a=x[:,1:]
                b=np.stack([np.interp(x[:,0],ref[:,0],r) for r in ref.T[1:]],axis=1)
            else:
                x=np.array([row[:7] for row in r["waveform"]])
                assert np.allclose(x[:,0],ref[:,0],rtol=1e-10)
                a=x[:,3::2]+1j*x[:,4::2]
                b=ref[:,1::2]+1j*ref[:,2::2]
            delta=np.abs(a-b)
            floor=np.array([1e-9,1e-12])
            relative=delta/np.maximum(np.abs(b),floor)
            row=dict(case=title,native_ms=at,ngspice_ms=nt,matched_points=len(a),reference_points=len(ref),
                     abs_V_A=delta.max(axis=0).tolist(),relative_V_A=relative.max(axis=0).tolist(),
                     relative_floor_V_A=floor.tolist(),native=r["numeric"],source=src,deck=deck)
            report["cases"].append(row)
            print(title,row["abs_V_A"],row["relative_V_A"])
            row["within_50uV_50nA"]=bool(np.all(delta.max(axis=0)<[5e-5,5e-8]))

    compare("divider",[["Vin","V","i","0",5],["r","R","i","o",1500],["t","R","o","0",1000]],{},
            "Vin i 0 5\nR1 i o 1500\nR2 o 0 1000","op")
    compare("diode",[["Vin","V","i","0",3.3],["r","R","i","o",330],["D","D","o","0",1e-14,{"n_factor":1}]],{},
            "Vin i 0 3.3\nR1 i o 330\nD1 o 0 junction\n.model junction D(IS=1e-14 N=1)","op")
    rc=[["r","R","i","o",1000],["c","C","o","0",1e-6]]
    for method,step in (("be",2e-7),("be",5e-8),("trap",2e-7)):
        compare("RC ramp "+method+str(step),[["Vin","V","i","0",0,{"wave":{"type":"pwl","points":[[0,0],[1e-4,1],[0.002,1]]}}],*rc],
                {"op":"tran","method":method,"step":step,"stop":0.002,"out":"o","current":"Vin","waveform":True},
                "Vin i 0 PWL(0 0 100u 1 2m 1)\nR1 i o 1000\nC1 o 0 1u","tran 200n 2m 0 100n")
    compare("RC ac",[["Vin","V","i","0",0,{"ac":1}],*rc],
            {"op":"ac","out":"o","in":"i","start":1,"stop":1e5,"points":501,"current":"Vin","waveform":True},
            "Vin i 0 DC 0 AC 1\nR1 i o 1000\nC1 o 0 1u","ac dec 100 1 100k")
    # Independent schematic transcription. Replace the always regulated supply
    # with a stiff rail only for this downstream, light-load two-port comparison.
    nvt=(.35-.29)/math.log(10)
    i_s=.001/math.expm1(.29/nvt)
    ideality=nvt/(8.617333262145e-5*298.15)
    conditioning=f"""Vin sensor 0 DC 1.65 AC 1 SIN(1.65 0.5 100)
Vreg rail 0 3.3
R1 rail mid 10k
R2 mid 0 10k
C4 mid 0 1u
EA ref 0 mid ref 100000
R3 sensor clamp 1k
Dlow 0 clamp bat
Dhigh clamp rail bat
.model bat D(IS={i_s} N={ideality})
C5 clamp 0 100n
R4 clamp inv 10k
EB filt 0 ref inv 100000
R5 inv filt 10k
C6 inv filt 100n
R6 filt o 1k
C7 o 0 100n
Rload o 0 1meg"""
    compare("conditioner dc",None,dict(op="dc",select=["v:ADC","i:VinSig"]),conditioning,"op")
    compare("conditioner ac",None,{"op":"ac","out":"ADC","in":"SENSOR","start":1,"stop":1e4,"points":1001,
            "current":"VinSig","waveform":True},conditioning,"ac dec 250 1 10k")
    for step in [1e-5,2e-6]:
        compare("conditioner tran "+str(step),None,dict(op="tran",out="ADC",current="VinSig",method="trap",step=step,
                stop=.03,waveform=True),conditioning,"tran 10u 30m 0 1u")
    args.report.parent.mkdir(exist_ok=True,parents=True)
    args.report.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n",encoding="utf8",newline="\n")
    deviations=[r["case"] for r in report["cases"] if not r["within_50uV_50nA"]]
    print("above threshold",deviations)
    # Require the production steps to pass the original absolute gates.
    for row in report["cases"]:
        if row["case"] in ["RC ramp be5e-08","RC ramp trap2e-07","conditioner tran 2e-06"] or row["case"].endswith("ac") or row["case"] in ["diode","divider","conditioner dc"]:
            assert row["within_50uV_50nA"],row["case"]

if __name__=="__main__":main()
