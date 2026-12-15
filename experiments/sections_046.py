"""Direct crosscheck of all unique escape and coupled cross-sections, both plug orientations."""

from common_024 import read, sha, save
from section_reference import reference
from pathlib import Path
import json
import argparse


def check(source, dest):
    candidate = read(source)["candidate"]
    access = candidate["access"]
    rows = {}
    coverage = []
    for scan in candidate["screens"]:
        actual = scan["candidate"]
        assert actual["routes"] == access["routes"]
        assert actual["link"] == access["link"]
        side = scan["orientation"]
        g = scan["audit"]["link"]
        fine = scan["refined_audit"]["link"]
        assert g["ok"] and fine["ok"] and not g["protocol"]
        assert g["routes_sha256"] == fine["routes_sha256"]
        conditions = g["conditions"]
        assert all(
            conditions[k] == actual["link"][k]
            for k in ("corners", "min_ohm", "max_ohm")
        )
        lo, hi = conditions["min_ohm"], conditions["max_ohm"]
        sections = []
        for pair, f_pair in zip(g["pairs"], fine["pairs"], strict=True):
            assert len(pair["corners"]) == len(conditions["corners"])
            for idx, (corner, f_corner) in enumerate(
                zip(pair["corners"], f_pair["corners"], strict=True)
            ):
                t = corner["full_trunk"]
                assert t["ok"] and t["sections"]
                for s, f in zip(
                    t["sections"], f_corner["full_trunk"]["sections"], strict=True
                ):
                    sec = s["section"]
                    assert {
                        k: v for k, v in f["section"].items() if k != "mesh_um"
                    } == sec
                    assert (
                        0 < f["mesh_um"] < s["mesh_um"]
                        and f["section"]["mesh_um"] == f["mesh_um"]
                    )
                    assert all(
                        s.get(k) == f.get(k)
                        for k in ("length_um", "layer", "pitch_um", "reference_layer")
                    )
                    assert s["estimate"] in ("parallel", "twice_isolated")
                    assert (s["estimate"] == "parallel") == ("gap_um" in sec)
                    key = json.dumps(sec, sort_keys=True)
                    if key not in rows:
                        vals = [
                            float(reference(sec, step)) for step in (2.0, 1.0, 0.75)
                        ]
                        rows[key] = dict(
                            id=len(rows),
                            section=sec,
                            direct=vals,
                            native=s["diff_ohm"],
                            refined=f["diff_ohm"],
                            deviation_ohm=abs(vals[-1] - f["diff_ohm"]),
                            smallest_margin_ohm=min(min(vals) - lo, hi - max(vals)),
                        )
                    row = rows[key]
                    assert abs(row["native"] - s["diff_ohm"]) < 1e-8
                    assert abs(row["refined"] - f["diff_ohm"]) < 1e-8
                    sections.append((idx, row["id"]))
        assert sections
        coverage.append(
            dict(
                orientation=side,
                board=g["board_key"],
                routes=g["routes_sha256"],
                sections=sections,
            )
        )
    assert [v["orientation"] for v in coverage] == ["primary", "reverse"]
    assert coverage[0]["routes"] == coverage[1]["routes"]
    assert coverage[0]["board"] != coverage[1]["board"]
    result = dict(
        source=sha(source),
        runs=coverage,
        unique=len(rows),
        sections=list(rows.values()),
        step_um=[2, 1, 0.75],
        minimum_margin_ohm=min(s["smallest_margin_ohm"] for s in rows.values()),
        max_deviation_ohm=max(s["deviation_ohm"] for s in rows.values()),
        scope="Independent sparse solve with shared boundaries and local geometry assumptions. No physical error bound.",
        qualified=False,
        measured=False,
    )
    save(dest, result)
    print(
        result["unique"],
        result["minimum_margin_ohm"],
        result["max_deviation_ohm"],
        flush=True,
    )
    assert result["minimum_margin_ohm"] >= 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    check(args.source, args.out)
