"""Offline ML23 metadata controls. Run from the repo with the same
Gerbonara + Shapely setup as readback_034. No generated project required.
Optional --cam names one or more read-only CAM directories.
"""

import argparse
import json
from pathlib import Path
import readback_034 as rb


def controls(n):
    drill = f"PTH_L1-L{n}.drl"
    films = {
        "L1.gbr": "Copper,L1,Top",
        f"L{n}.gbr": f"Copper,L{n},Bot",
        "Mask1.gbr": "Soldermask,Top",
        f"Mask{n}.gbr": "Soldermask,Bot",
        "Paste1.gbr": "Paste,Top",
        f"Paste{n}.gbr": "Paste,Bot",
        "Outline.gbr": "Profile,NP",
    }
    films.update({f"L{i}.gbr": f"Copper,L{i},Inr" for i in range(2, n)})
    film = b"%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\n%ADD10C,0.500*%\nG01*\nD10*\nX1000000Y2000000D03*\nM02*\n"
    src = {k: film for k in films}
    src[drill] = (
        b"M48\nMETRIC\nT01C0.390\nT02C0.410\nG90\n%\nM71\nT01\nX1.000Y2.000\nT02\nX2.000Y3.000\nM30\n"
    )
    good = {}
    bad = {}

    def trial(k, fn, payload, code=None, marker=None):
        at = marker or (b"METRIC\n" if fn == drill else b"%MOMM*%\n")
        raw = src[fn].replace(at, at + payload.encode("ascii") + b"\n", 1)
        if raw == src[fn]:
            raise AssertionError(("missing insertion", k))
        try:
            actual = list(rb.signals({**src, fn: raw}, fn))
        except ValueError as exc:
            if not code or str(exc).split()[0] != code:
                raise
            bad[k] = code
        else:
            expected = list(rb.signals(src, fn))
            if code or not expected or actual != expected:
                raise AssertionError(("incorrect verdict", k))
            good[k] = len(actual)

    for fn, role in films.items():
        polarity = "Negative" if fn.startswith("Mask") else "Positive"
        trial(fn, fn, f"%TF.FileFunction,{role}*%\n%TF.FilePolarity,{polarity}*%")
    trial("type", drill, ";TYPE=PLATED")
    trial("drill_TF", drill, f"; #@! TF.FileFunction,Plated,1,{n},PTH,Drill")
    trial("signal", "L1.gbr", "G04 #@! TF.FileFunction,Copper,L1,Top,Signal*")
    trial("non_plated", drill, ";TYPE=NON_PLATED", "E_PTH_PLATING")
    trial("second_tool", drill, ";TYPE=NON_PLATED", "E_PTH_PLATING", b"T01C0.390\n")
    trial("late_comment", drill, ";TYPE=NON_PLATED", "E_PTH_PLATING", b"M71\n")
    trial("overwritten", drill, ";TYPE=NON_PLATED\n;TYPE=PLATED", "E_PTH_PLATING")
    trial("optional", drill, ";TYPE=OPTIONAL", "E_PTH_PLATING")
    trial("npth", drill, ";Layer: Drill NPTH", "E_PTH_PLATING")
    trial(
        "TF_no_plating",
        drill,
        f"; #@! TF.FileFunction,NonPlated,1,{n},NPTH",
        "E_PTH_PLATING",
    )
    trial(
        "span", drill, f"; #@! TF.FileFunction,Plated,1,{6 - n},PTH,Drill", "E_CAM_ROLE"
    )
    trial("side", "L1.gbr", "%TF.FileFunction,Copper,L1,Bot*%", "E_CAM_ROLE")
    trial("layer", "L1.gbr", f"%TF.FileFunction,Copper,L{n},Bot*%", "E_CAM_ROLE")
    trial(
        "double",
        "L1.gbr",
        "%TF.FileFunction,Legend,Top*%\n%TF.FileFunction,Copper,L1,Top*%",
        "E_CAM_ROLE",
    )
    trial("legacy", "L1.gbr", "G04 #@! TF.FileFunction,Legend,Top*", "E_CAM_ROLE")
    trial("outline", "Outline.gbr", "%TF.FileFunction,Copper,L1,Top*%", "E_CAM_ROLE")
    trial("mask_layer", "Mask1.gbr", "%TF.FileFunction,Soldermask,Bot*%", "E_CAM_ROLE")
    trial(
        "paste_layer", "Paste1.gbr", "%TF.FileFunction,Soldermask,Top*%", "E_CAM_ROLE"
    )
    trial("negative", "L1.gbr", "%TF.FilePolarity,Negative*%", "E_CAM_POLARITY")
    trial("mask_flip", "Mask1.gbr", "%TF.FilePolarity,Positive*%", "E_CAM_POLARITY")
    trial(
        "overwrite_polarity",
        "L1.gbr",
        "G04 #@! TF.FilePolarity,Negative*\n%TF.FilePolarity,Positive*%",
        "E_CAM_POLARITY",
    )
    return dict(accepted=good, rejected=bad)


def read_roles(cam):
    files = rb.contents(cam)
    n, drill, req = rb.stack_info(rb.read(files["process.json"])["copper_um"])
    return dict(
        layers=n,
        drill=drill,
        counts={
            k: sum(1 for _ in rb.signals(files, k))
            for k in sorted(req)
            if k.endswith((".drl", ".gbr"))
        },
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cam", type=Path, action="append", default=[])
    args = ap.parse_args()
    print(
        json.dumps(
            dict(
                reader_sha256=rb.sha(Path(rb.__file__).read_bytes()),
                controls={n: controls(n) for n in (2, 4)},
                CAM={str(p): read_roles(p) for p in args.cam},
            ),
            indent=2,
        )
    )
