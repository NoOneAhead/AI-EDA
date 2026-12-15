"""Reconstruct the optional thermal grid independently from post-plating artwork."""
import time
import numpy as np
import shapely as sh
import readback_034 as reader
from common_024 import EXE, read, run, sha, save, enc
from rails_033 import review


def grid(files, board, pitch):
    nx, ny = [a // pitch for a in board["size"]]
    sub = 8
    offsets = np.floor((np.arange(sub) + 0.5) * pitch / sub + 0.5)
    xx = np.add.outer(np.arange(nx)*pitch, offsets).reshape(-1)
    yy = np.add.outer(np.arange(ny)*pitch, offsets).reshape(-1)
    # The thermal sheet includes plated copper. CAM drill diameters are tools.
    # Subtract finished bores here. Topological readback removes the full tool.
    radius = board["through_um"][1]/2
    bores = sh.union_all([reader.disc(t[4], radius) for t in reader.signals(files, "PTH_L1-L2.drl")])
    edges = {}
    m = nx*ny
    for layer, thickness in enumerate(board["copper"]):
        commands = list(reader.signals(files, f"L{layer+1}.gbr"))
        assert all(t[0] for t in commands) and not board["planes"]
        area = sh.union_all([reader.geometry(t) for t in commands])
        # Chord error for a 300 um radius at 96 edges per quadrant <0.011 um.
        # No exact circle-boundary samples in this fixture are assumed.
        sh.prepare(area)
        copper = sh.intersects_xy(area, xx[None, :], yy[:, None])
        copper &= ~sh.intersects_xy(bores, xx[None, :], yy[:, None])
        cells = copper.reshape(ny, sub, nx, sub).transpose(0,2,1,3)
        for axis, stride in [(2,1),(3,nx)]:
            widths = cells.mean(axis=axis)
            r = 1/(0.3e-4 + thickness*390e-6*widths)/sub
            lo = r[:, :, :sub//2].sum(axis=2)
            hi = r[:, :, sub//2:].sum(axis=2)
            cond = (1/(hi[:, :-1]+lo[:, 1:]) if stride == 1
                    else 1/(hi[:-1, :]+lo[1:, :]))
            for (y, x), value in np.ndenumerate(cond):
                i = layer*m+y*nx+x
                edges[i,i+stride] = float(value)
    return edges


def source_heat(design, files, c):
    b, logic = reader.parameters(design)
    positions = reader.inventory(files, b, logic)
    lib, books = reader.resources()
    pads = reader.model(logic, b, positions, books, lib)[0]
    pitch = c["pitch_um"]
    nx, ny = [a//pitch for a in b["size"]]
    power = np.zeros((len(b["copper"]),ny,nx))
    x, y = np.meshgrid(np.arange(nx)*pitch, np.arange(ny)*pitch)
    cells = sh.box(x,y,x+pitch,y+pitch)
    for k, w in c["watts"].items():
        layer, at, width, height = pads[k][:4]
        pad = reader.rect(at, width, height)
        power[layer-1] += w*sh.area(sh.intersection(cells,pad))/pad.area
    return power.ravel()


def sweep(folder):
    path = folder / "result.json"
    design = read(path)
    sol = design["solution"]
    board = sol["board"]
    files = reader.contents(folder / "geometry-review-only")
    q = dict(op="rail_audit", board=board, routes=sol["routes"])
    report = dict(engine=sha(EXE), source=sha(path), board=design["key"], cases=[], qualified=False)
    cases = design["physical"]["cases"]
    assert len(cases)==4 and not design["ok"]
    assert "error" in run(dict(q, conditions=dict(cases[0]["conditions"],heat_model="unknown")),strict=False)
    reference = grid(files, board, 500)
    for ci, case in enumerate(cases):
        for model in ("land","slices"):
            for pitch in (1000,500,250,125):
                c = dict(case["conditions"], heat_model=model, pitch_um=pitch)
                export = pitch==500 and ci in (0,2)
                start = time.perf_counter()
                v = run(dict(q, conditions=c, detail=export, matrices=export))
                elapsed = time.perf_counter()-start
                assert v["heat_model"]==model and not v["mesh_qualified"] and not v["qualified"]
                assert v["converged"] and abs(v["balance_w"])<1e-6
                row = dict(case=ci, spread=case["spread_over_connected_pads"], active=case["active"],
                           model=model, pitch_um=pitch, seconds=elapsed, bytes=len(enc(v)),
                           **{k:v[k] for k in ("status","max_rise_k","balance_w","copper_w","iterations","hotspot")})
                if export:
                    row["scipy"] = review(v,c)
                    heat=v["heat_system"]
                    rated=source_heat(design, files, c)
                    joule=np.asarray(heat["rhs"])-rated
                    assert np.min(joule)>-1e-10 and abs(np.sum(joule)-v["copper_w"])<1e-9
                    row["device_w"]=float(rated.sum())
                    if model=="slices":
                        got={(a,b):k for a,b,k in heat["edges"] if b-a in (1, board["size"][0]//pitch)}
                        assert got.keys()==reference.keys()
                        delta = {k:abs(got[k]-v) for k,v in reference.items()}
                        row["cam_edges"] = dict(count=len(delta), different=sum(x>1e-12 for x in delta.values()),
                                                max_abs_w_k=max(delta.values()))
                        print(row["cam_edges"],flush=True)
                        assert row["cam_edges"]["different"]==0
                print(ci, model, pitch, v["max_rise_k"], v["status"],flush=True)
                report["cases"].append(row)
                save(folder / "sweep.json",report)
    return report
