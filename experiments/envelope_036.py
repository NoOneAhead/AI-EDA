"""An independent primal multi-RHS resistor solve and bounded linear programmes."""
from collections import defaultdict
import itertools
from pathlib import Path
import time

import numpy as np
from scipy.optimize import linprog
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import splu

from common_024 import EXE, deepcopy, enc, read, run, save, sha


def direct(q, answer):
    # The Rust engine solves adjoints for each measured terminal. Instead
    # assemble primary source/return excitations and optimise the linear map.
    domains=q["domains"]
    ground=q["board"]["ground"]
    columns=[]
    totals=[]
    bounds=[]
    grouped=defaultdict(list)
    for d in domains:
        for side, bank in enumerate(("feed","returns")):
            net=d["net"] if side==0 else ground
            cap=d["per_feed_max_a" if side==0 else "per_return_max_a"]
            for end in d[bank]:
                grouped[net].append(len(columns))
                columns.append((d["name"],side,d["source"][side],end))
                bounds.append((0, d["current_a"] if cap is None else cap))
            totals.append(d["current_a"])
    groups=np.zeros((len(totals),len(columns)))
    for i,d in enumerate(domains):
        for j,(name,bank,*_) in enumerate(columns):
            if d["name"]==name:
                groups[2*i+bank,j]=1
    values={}
    residual=0.
    for net,model in answer["conductors"].items():
        n=model["nodes"]
        pins=model["ports"]
        edges=np.asarray(model["conductance_s"])
        assert np.all(np.isfinite(edges)) and np.min(edges[:,2])>0
        m=len(edges)
        inc=coo_matrix((np.tile([1.,-1.],m),(np.repeat(np.arange(m),2),edges[:,:2].astype(int).ravel())),shape=(m,n)).tocsr()
        lap=(inc.T @ diags(edges[:,2]) @ inc).tocsc()
        pairs=sorted({columns[j][2:] for j in grouped[net]})
        loads=np.zeros((n,len(pairs)))
        for i,(src,sink) in enumerate(pairs):
            sign=-1. if net==ground else 1.
            loads[pins[src],i]+=sign
            loads[pins[sink],i]-=sign
        # Fix the final node, independently of the native reference.
        potentials=np.zeros_like(loads)
        solver=splu(lap[:-1,:-1].tocsc())
        potentials[:-1,:]=solver.solve(loads[:-1,:])
        residual=max(residual,float(np.abs(lap@potentials-loads).max()))
        transfer=loads.T@potentials
        assert np.max(np.abs(transfer-transfer.T))<1e-8
        for pin,node in pins.items():
            values[pin]=np.zeros(len(columns))
            for j in grouped[net]:
                values[pin][j]=potentials[node,pairs.index(columns[j][2:])]
    assert residual<1e-7
    rows=[]
    for d,native in zip(domains,answer["domains"],strict=True):
        assert d["name"]==native["name"]
        a,g=d["source"]
        ranges={}
        for p,r in itertools.product(d["feed"],d["returns"]):
            # Express the measured drop in mV at this source/sink port.
            gain=(values[a]-values[p]+values[r]-values[g])*1000.
            def optimise(sign):
                result=linprog(sign*gain,A_eq=groups,b_eq=totals,bounds=bounds,method="highs")
                assert result.success, result.message
                return float(sign*result.fun)
            ranges[p,r]=[optimise(1),optimise(-1)]
        peak=max(abs(x) for pair in ranges.values() for x in pair)
        z=native["critical"]
        p,r=z["terminals"]
        assert abs(peak-native["max_abs_mv"])<1e-6
        diff=float(np.max(np.abs(np.array(ranges[p,r])-z["range_mv"])))
        assert diff<1e-6
        loads=np.zeros(len(columns))
        for bank in z["witness"]:
            for end,amps in bank["amps"].items():
                k=columns.index((bank["domain"],bank["bank"],bank["source"],end))
                assert 0<=amps<=bounds[k][1]+1e-14 and loads[k]==0
                loads[k]=amps
        # The witness need not prescribe positive-feed allocations on
        # unrelated nets. They cannot influence this terminal pair.
        for i,x in enumerate(domains):
            keep=(0,1) if x["net"]==d["net"] else (1,)
            for side in keep:
                assert abs(groups[2*i+side]@loads-x["current_a"])<1e-12
        attained=float((values[a]-values[p]+values[r]-values[g])@loads*1000.)
        assert abs(attained-z["extreme_mv"])<1e-6 and abs(abs(attained)-peak)<1e-6
        rows.append(dict(domain=d["name"],pairs=len(ranges),peak_mv=peak,
                         witness_mv=attained,max_difference_mv=diff))
    return dict(residual_a=residual,programs=sum(x["pairs"]*2 for x in rows),rows=rows)


def request(design, high=False):
    sol=design["solution"]
    return dict(op="rail_envelope",board=sol["board"],routes=sol["routes"],
                domains=design["sensitivity_domains" if high else "power_domains"],
                pitch_um=500,plane_refinement=4,copper_c=75.,max_drop_fraction=0.02)


def failures(q):
    failed={}
    for mode in ("shorted","wrong_pin","repeat","insufficient","over","grid","open","reference","name"):
        m=deepcopy(q)
        d=m["domains"][0]
        if mode=="shorted":
            d["feed"][0]=d["source"][0]
        elif mode=="wrong_pin":
            d["returns"][0]=d["feed"][0]
        elif mode=="repeat":
            d["feed"].append(d["feed"][0])
        elif mode=="insufficient":
            d["per_return_max_a"]=0.00001
        elif mode=="over":
            m["copper_c"]=250
        elif mode=="grid":
            m["plane_refinement"]=13
        elif mode=="open":
            m["routes"].pop()
        elif mode=="reference":
            m["domains"][1]["nominal_v"]*=1.5
        elif mode=="name":
            m["domains"][1]["name"]=d["name"]
        z=run(m,strict=False)
        assert z.get("error"), (mode,str(z)[:120])
        failed[mode]=z["error"]
    return failed


def review(path, output, full=True):
    design=read(path)
    assert design["geometry_ok"] and not design["qualified"]
    result=dict(engine=sha(EXE),source=sha(path),cases=[],measured=False,qualified=False)
    if full:
        result["faults"]=failures(request(design))
    for high in [False,True]:
        q=request(design,high)
        for pitch,factor in ([(1000,1),(500,1),(1000,4),(500,4),(500,5)] if full and not high else [(500,4)]):
            export=full and pitch==500 and factor==4
            probe=dict(q,pitch_um=pitch,plane_refinement=factor,detail=True,matrices=export)
            begin=time.perf_counter()
            a=run(probe,strict=False)
            row=dict(high=high,pitch=pitch,factor=factor,seconds=time.perf_counter()-begin)
            if "error" in a:
                assert factor==1 and ("contact" in a["error"] or "island" in a["error"]),a["error"]
                row["error"]=a["error"]
            else:
                assert a["board"]==design["key"] and not a["qualified"] and not a["measured"]
                if export:
                    row["direct"]=direct(probe,a)
                for k,m in a["conductors"].items():
                    assert m["residual_a"] < 1e-7 and m["responses"]==m["reused"]+1
                    m.pop("conductance_s",None)
                row["envelope"]=a
            print(path.name,"dc",high,pitch,factor,a.get("min_margin_mv",a.get("error")),flush=True)
            result["cases"].append(row)
            save(output,result)
        if full and not high:
            impossible=run(dict(q,max_drop_fraction=1e-8))
            assert not impossible["ok"] and impossible["min_margin_mv"]<0
            result["tight_limit"]=impossible
    c=design["recommended_conditions"]
    for high in ([False,True] if full else [False]):
        sol=design["solution"]
        cond=design["sensitivity_conditions"] if high else c
        begin=time.perf_counter()
        a=run(dict(op="rail_audit",board=sol["board"],routes=sol["routes"],conditions=cond,detail=True))
        elapsed=time.perf_counter()-begin
        assert a["converged"] and abs(a["balance_w"])<1e-6 and a["board"]==design["key"]
        for port in a["terminals"]:
            (src,gnd),(dst,ret)=port["source"],port["sink"]
            volts=a["port_volts"]
            assert abs(1000*(volts[src]-volts[dst])-port["feed_mv"])<1e-7
            assert abs(1000*(volts[ret]-volts[gnd])-port["return_mv"])<1e-7
        result["sensitivity" if high else "normal"]=dict(seconds=elapsed,reply=a)
        print(path.name,"heat",high,a["max_rise_k"],a["status"],flush=True)
        save(output,result)
    return result
