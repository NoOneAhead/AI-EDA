"""Independent membership, waveform, and geometry audits. No changes to decisions."""

from cam_028 import *
from review_024 import schematic, write, labels
from collections import Counter
from html import escape
from baseline_028 import audit as previous
import numpy as np


def control_input():
    """Prepare the published control-side boundary independently of power-field output size."""
    from common_024 import env

    s = read(O / "F/system.json")
    q = dict(
        op="power_board",
        text=s["boards"][1]["text"],
        detail=True,
        plating_um=20,
        conditions=env(
            [
                ("JX.1", "UREG.1", 0.14),
                ("UREG.5", "MC.24", 0.05),
                ("MC.23", "UREG.2", 0.05),
                ("UREG.2", "JX.2", 0.14),
            ],
            watts={"MC": 0.165, "UREG": 0.238, "CAN": 0.06, "RS": 0.04, "ENC": 0.04},
            thermal_um=1500,
            h_um=1600,
        ),
    )
    q["conditions"].update(field=True, flux=True, limit=300000, flux_limit=350000)
    q["mounting"] = dict(tht_bottom=[v["name"] for v in s["links"]])
    path = O / "F/control/thermal-request.json"
    if path.exists():
        assert read(path) == q
    else:
        save(path, q)


def layouts():
    for group in ("B", "C"):
        for p in sorted((O / group).glob("*/system.json")):
            d = p.parent
            s = read(p)
            erc = run(s)
            assert erc == read(d / "erc.json")
            q = dict(
                op="power_board",
                text=s["boards"][0]["text"],
                detail=True,
                plating_um=read(O / "F/power/thermal-request.json")["plating_um"],
            )
            v = run(q)
            g = v["ir"]
            assert v["revision"] == erc["boards"][0]["revision"]
            deck = d if group == "B" else end(d / "1050")
            assert read(deck / "result.json")["revision"] == v["revision"]
            (d / "source.board").write_bytes(q["text"].encode())
            write(d / "netlist.svg", schematic(g))
            save(d / "physical.json", g)
            art = []
            palette = ["#47c7a9", "#6e9ae2", "#cd9771", "#bbdf70", "#70add6"]
            for i, (layer, net, rings) in enumerate(g["films_10nm"]):
                if layer != 1:
                    continue
                path = "".join(
                    "M" + " ".join(f"{x},{y}" for x, y in ring) + "Z" for ring in rings
                )
                art.append(
                    f'<path transform="scale(.01)" fill-rule="evenodd" fill="{palette[i % 5]}" d="{path}"><title>{escape(net)}</title></path>'
                )
            w, h = g["size_um"]
            write(
                d / "L1.svg",
                f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}"><rect width="100%" height="100%" fill="#112533"/>'
                + "".join(art)
                + labels(g)
                + "</svg>",
            )
            print(d, len(g["pads"]), flush=True)


def classify():
    a = read(O / "A/audit.json")
    z = read(O / "A/accuracy.json")
    assert len(z) == 24 and a["thick"]["rejected"] == 24
    x = max(z, key=lambda q: abs(q["point"]["phase_error_a"]))
    save(
        O / "A/diagnosis.json",
        dict(
            worst=x,
            corner=Counter(r["point"]["corner"] for r in z),
            direction=Counter(r["point"]["direction"] for r in z),
            range_a=[fn(abs(r["point"]["phase_a"]) for r in z) for fn in [min, max]],
            mean_abs_a={
                k: sum(abs(t["parts_a"][k]) for t in z) / len(z) for k in x["parts_a"]
            },
        ),
    )
    b = {}
    for folder in sorted((O / "B").glob("*/result.json")):
        p = folder.parent
        v = read(folder)
        pts = list(samples(p.name, v))
        verdict = audit(pts, 108)
        if (p / "samples.json").exists():
            assert verdict["summary"] == read(p / "samples.json")["summary"]
        else:
            save(p / "samples.json", verdict)
        f = v["sampling"]["filters"][0]
        b[p.name] = dict(
            **verdict["summary"],
            bandwidth=f["bw_hz"],
            revision=v["revision"],
            instrument=read(p / "request.json")["phases"][0]["instrument"],
            cycle=v["cycle"]["ok"],
            parts=read(p / "erc.json")["boards"][0]["parts"],
        )
    save(O / "B/comparison.json", b)
    c = {}
    for kind in ["series", "tab", "ideal"]:
        rows = []
        for m in meshes:
            path = O / "C" / kind / str(m[0])
            z = read(end(path) / "thermal.json")
            h = read(path / "history.json")
            assert h[-1]["converged"] and len(h) >= 2
            assert len({t["revision"] for t in h}) == 1
            rows.append(
                dict(
                    mesh=m,
                    rise_k=z["metrics"]["rise_k"],
                    observation=z["observation"],
                    input_w=h[-1]["entry_w"],
                    heat_w=z["metrics"]["heat_w"],
                    peak_density=z["metrics"]["peak_a_mm2"],
                    iterations=len(h),
                    input_c=h[-1]["entry_c"],
                    drop_v=z["metrics"]["max_drop_v"],
                )
            )
        top = max(r["rise_k"] for r in rows)
        span = top - min(r["rise_k"] for r in rows)
        req = verify(
            dict(rise_k=R["rise_k"], thermal_span=0.5),
            dict(metrics=dict(rise=top, span=span)),
            [
                binding(k, "thermal", "temperature", "max", "K", "metrics", ptr)
                for k, ptr in [("rise_k", "/rise"), ("thermal_span", "/span")]
            ],
        )
        c[kind] = dict(rows=rows, rise=top, span=span, request=req, result=run(req))
    save(O / "C/comparison.json", c)
    print([(n, row["combined"]) for n, row in b.items()])


def closure():
    f = {}
    for name in ["F", "F/revised", "F/revised/hotspot"] + (
        ["F/follow"] if (O / "F/follow/report.json").exists() else []
    ):
        d = O / name
        z = read(d / "report.json")
        pts = read(d / "points.json")
        assert tally(pts) == z["points"] and len(pts) == 1080
        rows = []
        for t in [*(d / "cases").glob("*"), *(d / "mesh").glob("*")]:
            hist = read(t / "history.json")
            assert hist[-1]["converged"] and hist[-1]["error_k"] < 0.15
            for i, h in enumerate(hist):
                p = t / str(i)
                thermal = read(p / "heat-input.json")["conditions"]
                assert thermal["refine"]["contact_um"] == h["mesh"][2]
                v = read(p / "result.json")
                assert (
                    v["cycle"]["ok"]
                    and v["cycle"]["ledger"]["balanced"]
                    and v["revision"] == h["revision"]
                )
                if i:
                    q = read(p / "request.json")
                    assert q["temp_c"] == hist[i - 1]["proxy_c"]
                rows.append(
                    dict(
                        case=t.name,
                        step=i,
                        ratio=v["cycle"]["max_ratio"],
                        balance=abs(v["cycle"]["ledger"]["error_j"]),
                        peak=max(v["peaks_v"]),
                        rise=h["metrics"]["rise_k"],
                        proxy=h["proxy_c"],
                        drop=h["metrics"]["max_drop_v"],
                        heat=h["metrics"]["heat_w"],
                        observation=read(p / "thermal.json")["observation"],
                    )
                )
        f[name] = dict(
            cycles=len(rows),
            worst_periodic_ratio=max(x["ratio"] for x in rows),
            worst_ledger_j=max(x["balance"] for x in rows),
            worst_stress_v=max(x["peak"] for x in rows),
            windows=Counter(x["status"] for x in pts),
            phase=[
                Counter(x["status"] for x in pts if x["phase"] == p) for p in range(3)
            ],
            observed=sum(x["observable"] for x in pts),
            violations=sum(abs(x["phase_error_a"]) > 0.1 for x in pts),
            rows=rows,
        )
    save(O / "closure.json", f)


if __name__ == "__main__":
    for k in sys.argv[1:]:
        globals()[k]()
