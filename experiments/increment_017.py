"""Paired MCP and fresh-process builds. A failing candidate cannot replace its base."""

import os
import shutil
import tempfile
from pathlib import Path

from common_016 import product
from common_017 import EXE, OUT, Probe, definition, digest, family, go, read, write


def change(k, **attrs):
    m = definition(k)
    m.update(attrs)
    return dict(definitions={k: m})


def trials():
    def swap(module, index, mpn):
        v = change(module)
        v["definitions"][module]["parts"][index]["mpn"] = mpn
        return v

    x = change("input")
    x["definitions"]["input"]["parts"][0]["pins"][2] = "GND"
    return [
        ("resistor", swap("led", 0, "CRCW08051K80FKEA")),
        ("capacitor", swap("ldo", 1, "C2012X7R1C225K125AB")),
        ("module wiring", x),
        ("component move", dict(moves={"R5": [85000, 61000, 0]})),
        ("connector move", dict(moves={"J1": [76875, 13750, 90]})),
        (
            "MCU allocation",
            dict(product=dict(product("A"), reserve=[dict(unit="USART1")])),
        ),
        ("add channel", dict(product=dict(product("A"), channels=5))),
        ("expand", dict(product=product("C"), trial=1)),
        ("shared power", swap("ldo", 2, "C2012X7R1C225K125AB")),
        ("process", dict(manufacture=dict(profile="fine"))),
        ("probe", dict(probe_um=450)),
        ("case", dict(case_um=12000)),
        ("device footprint", {}),
        ("module version", change("led", version="1.0.1")),
        ("shared dependency", change("ldo", version="1.0.2")),
        (
            "changed current",
            dict(
                power={
                    "op": "power",
                    "pitch_um": 200,
                    "temp_c": 40.0,
                    "plating_um": 20,
                    "rails": [
                        {
                            "source": "U2.OUT",
                            "return": "U2.GND",
                            "volts": 3.3,
                            "loads": [
                                {"pin": "U1.VDDA", "return": "U1.VSSA", "amps": 0.04}
                            ],
                        }
                    ],
                }
            ),
        ),
        ("malformed change", dict(product=dict(product("A"), channels=13))),
    ]


def test():
    source = dict(product=product("A"), probe_um=400, case_um=11000)
    out = {"engine": digest(EXE), "results": []}
    with tempfile.TemporaryDirectory() as root:
        lib = Path(root) / "library"
        shutil.copytree("library", lib)
        before = os.environ.get("AIEDA_LIBRARY")
        os.environ["AIEDA_LIBRARY"] = str(lib)
        p = Probe(EXE)
        try:
            a, cost = family(p, op="build", design=source, physical=True)
            assert cost["ok"], a
            out["base"] = a
            out["cold_ms"] = cost["ms"]
            f = lib / "CRCW08051K00FKEA.json"
            sig = f.with_suffix(".sha256")
            original, seal = f.read_bytes(), sig.read_bytes()
            for idx, (name, changes) in enumerate(trials(), 1):
                if idx == 13:
                    device = read(f)
                    device["geometry"] = device["geometry"].replace("2.20mm", "2.30mm")
                    assert device != read(f)
                    write(f, device)
                    sig.write_text(digest(f) + "\n", encoding="ascii")
                args = dict(
                    op="build",
                    design={**source, **changes},
                    physical=idx in (10, 11, 12, 14, 15, 16),
                )
                fast, stats = family(p, **args, base=a["rev"], preview=True)
                cold, t = go(args)
                if idx == 13:
                    f.write_bytes(original)
                    sig.write_bytes(seal)
                reference = family(p, op="query", field="/geometry_hash")[0]["value"]
                assert reference == a["geometry"], name
                if stats["ok"]:
                    equal = bool(cold) and all(
                        fast[x] == cold[x]
                        for x in [
                            "geometry",
                            "rev",
                            "parts",
                            "nets",
                            "vias",
                            "status",
                            "pi",
                        ]
                    )
                else:
                    equal = cold is None and fast.get("code", "E_") in t.get(
                        "error", ""
                    )
                row = dict(
                    id=idx,
                    name=name,
                    fast=fast,
                    cold=cold or t.get("error"),
                    ok=stats["ok"],
                    warm_ms=stats["ms"],
                    cold_ms=t["ms"],
                    ratio=t["ms"] / stats["ms"],
                    equal=equal,
                )
                out["results"].append(row)
                write(OUT / "incremental.json", out)
                print(
                    idx,
                    name,
                    stats["ok"],
                    equal,
                    round(row["ratio"], 2),
                    fast.get("error", ""),
                    flush=True,
                )
            # One true local reroute. Board geometry is checked globally for each outcome.
            sample = trials()[3][1]
            local, stats = family(
                p,
                op="build",
                base=a["rev"],
                design=dict(source, **sample),
                local=True,
                preview=True,
            )
            out["local"] = {
                "warm": local,
                "cost": stats,
                "cold_geometry": (
                    out["results"][3]["cold"] if out["results"][3]["ok"] else {}
                ).get("geometry"),
            }
            assert (
                stats["ok"]
                and local["local"]
                and out["local"]["cold_geometry"] == local["geometry"]
            )
            out["local"]["bit_identical"] = True
            out["small_moves"] = []
            for ref, pose in [
                ("R5", [84750, 60750, 0]),
                ("J1", [75750, 13750, 90]),
                ("D2", [88125, 61250, 90]),
            ]:
                patch = dict(source, moves={ref: pose})
                warm, w = family(
                    p, op="build", base=a["rev"], design=patch, local=True, preview=True
                )
                cold, c = go(dict(op="build", design=patch))
                equal = (
                    cold is None
                    and not w["ok"]
                    and warm.get("code", "E_") in c["error"]
                ) or (
                    bool(cold)
                    and w["ok"]
                    and all(
                        warm[key] == cold[key]
                        for key in ("geometry", "rev", "status", "nets", "vias")
                    )
                )
                out["small_moves"].append(
                    dict(
                        ref=ref,
                        pose=pose,
                        warm=warm,
                        cold=cold or c["error"],
                        warm_ms=w["ms"],
                        cold_ms=c["ms"],
                        equal=equal,
                    )
                )
                assert equal
            cp = Path(root) / "snapshot.json"
            _, c = family(p, op="checkpoint", file=str(cp))
            assert c["ok"]
            r, t = go(dict(op="resume", file=str(cp)))
            assert r and r["rev"] == a["rev"] and r["geometry"] == a["geometry"]
            altered = read(cp)
            altered["design"]["probe_um"] = 800
            write(cp, altered)
            assert go(dict(op="resume", file=str(cp)))[0] is None
            b, c = family(p, op="build", edit={"/probe_um": 455})
            assert c["ok"] and b["reused"] == 45
            bad, c = family(p, op="build", edit={"/unknown": 0})
            assert not c["ok"]
            assert (
                family(p, op="query", field="/geometry_hash")[0]["value"]
                == a["geometry"]
            )
            assert family(p, op="undo")[0]["rev"] == a["rev"]
            out.update(
                checkpoint="reproduced",
                tamper="rejected",
                undo="restored",
                preview="isolated",
                peak_bytes=p.rss,
            )
            write(OUT / "incremental.json", out)
            assert all(t["equal"] for t in out["results"])
            assert out["results"][15]["fast"]["pi"] != a["pi"]
        finally:
            p.close()
            if before is None:
                os.environ.pop("AIEDA_LIBRARY")
            else:
                os.environ["AIEDA_LIBRARY"] = before


if __name__ == "__main__":
    test()
