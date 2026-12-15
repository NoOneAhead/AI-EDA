"""Rebuild routed USB candidates. Inspect failed cases as well as complete artwork."""
import math
import os
import subprocess
import sys
import time
from pathlib import Path

import verify_031 as history
from common_024 import EXE, read, run, enc, save, sha, deepcopy
from usb_parts_032 import report
from cam_022 import verify
from link_032 import proof

ROOT = Path('build/s32')
OUT = ROOT/'results'
REQUEST = Path('examples/acceptance/usb.json')


def check_board(v, stub, folder):
    d, r = v["board"], v["result"]
    public = read("examples/acceptance/public.json")
    spec = next(c for c in public["projects"] if c["id"] == 5)
    assert d["size"] == [1000*k for k in spec["size_mm"]]
    assert len(d["copper"]) == spec["layers"]
    assert d["planes"] == {"2": "GND"}
    assert all(k >= round(1000*n) for k, n in zip(
        [d["line"], d["gap"]], public["common"]["minimum_trace_gap_mm"], strict=True))
    minimum = round(1000*public["common"]["min_finished_via_mm"])
    assert d["min_finished_um"] == minimum
    assert d["coupled"][0]["max_stub_um"] == stub
    assert v["link"] == read(REQUEST)["link"]
    assert v["link"]["min_ohm"] == 81 and v["link"]["max_ohm"] == 99
    assert v["link"]["max_skew_ps"] == 50
    assert not v["qualified"] and not v["measured"]
    assert v["electrical"]["current_limit"] == "unknown" and v["electrical"]["max_ma"] == 90
    assert r["expanded"] <= len(v["nets"])*d["budget"]
    route = dict(op="check", board=d, routes=r["routes"], link=v["link"], detail=True)
    checked = run(route)
    assert checked["geometry_drc"] and checked["open"] == r["open"]
    assert checked["ok"] == v["ok"]
    indexed = {p["id"]: p["net"] for p in r["pins"]}
    assert len(indexed) == len(r["pins"])
    assert indexed == ({k: n for n, pins in v["nets"].items() for k in pins}
                       | {k: "" for k in v["nc"]})
    holes = [h for path in r["routes"] for h in path["vias"]]
    assert holes and all(h["finished"] >= minimum and h["tool"]-2*h["plate"] == h["finished"]
                         and h["drill"] == "through" for h in holes)
    audit = report(folder/'candidate.json')
    assert not audit["assembly"]["issues"] and len(audit["rejected"]) >= 28
    dc = audit["dc"][audit["assembly"]["contract"]["interface"]]
    assert math.isclose(1e6*dc["sense_drive_at_vih_a"], v["electrical"]["sense_margin_at_vih_ua"])
    save(folder/'audit.json', audit)
    metrics = dict(selected=v["selected"], trials=v["trials"], errors=r["errors"],
                   assembly=audit["assembly"], negative_cases=len(audit["rejected"]),
                   current=v["electrical"], drill_count=len(holes), evidence=sha(folder/"audit.json"))
    if not v["ok"]:
        assert not (folder/'cam').exists() and v["cam"] is False and r["open"]
        return metrics
    assert not r["open"] and checked["link"]["metrics"] == v["link_metrics"]
    assert v["cam"] == "independent_check_required"
    metrics["cam"] = verify(folder/'cam', d, r["routes"])
    metrics["report"] = proof(d, r)
    pair = r["link"]["pairs"][0]
    metrics.update(geometry=pair["geometry"], stub_um=pair["stub_um"])
    assert all(sum(tap["length_um"] for tap in taps) == actual <= stub
               for taps, actual in zip(pair["stubs"], pair["stub_um"], strict=True))
    denied = {}
    for name in ("bore", "changed_tool", "contract", "tap", "corner", "impedance"):
        mutation = deepcopy(route)
        h = next(t for t in mutation["routes"] if t["vias"])["vias"][0]
        if name == "bore":
            h.update(finished=200, tool=240, land=400)
        if name == "changed_tool":
            h.update(finished=h["finished"]-20, tool=h["tool"]-20)
        if name == "contract":
            mutation["board"]["min_finished_um"] = h["finished"]+10
        if name == "tap":
            mutation["board"]["coupled"][0]["max_stub_um"] = min(pair["stub_um"])-1
        if name == "corner":
            mutation["link"]["corners"][0]["dielectric_scale"] = -1
        if name == "impedance":
            mutation["link"].update(min_ohm=100, max_ohm=101)
        row = run(mutation, strict=False)
        assert row.get("error") or row.get("ok") is False, name
        denied[name] = row.get("error") or row["link"]["status"]
    metrics["mutations"] = denied
    return metrics


def usb():
    q = read(REQUEST)
    assert q["max_stub_um"] == 4000
    summary = dict(engine=sha(EXE), request=sha(REQUEST), cases={}, blind=None,
                   scope="Geometry and quasi-TEM trunk only. No USB certification or measured boards.")
    for label, stub in [("original", q["max_stub_um"]), ("exploration", 8000)]:
        folder = OUT/label
        folder.mkdir(parents=True)
        query = dict(q, max_stub_um=stub)
        start = time.perf_counter()
        v = run(dict(query, detail=True), folder/'cam')
        duration = time.perf_counter()-start
        save(folder/'candidate.json', v)
        brief = run(query)
        assert all(v[k] == x for k, x in brief.items() if k != "cam")
        save(folder/'brief.json', brief)
        record = check_board(v, stub, folder)
        record.update(ok=v["ok"], max_stub_um=stub, coarse_seconds=duration,
                      request_bytes=len(enc(query)), summary_bytes=len(enc(brief)),
                      full_bytes=len(enc(v)), engine=sha(EXE))
        summary["cases"][label] = record
        print(label, v["ok"], v["trials"][-1], record["summary_bytes"], flush=True)
    save(OUT/'usb.json', summary)


def suite():
    env = dict(os.environ, LINK32_OUT=str(OUT/'link.json'), AIEDA_EXE=str(EXE))
    for script, args in (("link_032", []), ("arrange_032", ["--exe", EXE, "--out", OUT/"arrange"])):
        subprocess.run([sys.executable, "-B", f"experiments/{script}.py", *args], env=env, check=True)
    usb()


def gate(version="0.32.0"):
    history.gate(version)
    v = read(OUT/'validation.json')
    link = read(OUT/'link.json')
    usb = read(OUT/'usb.json')
    place = read(OUT/'arrange/summary.json')
    assert v["engine"] == sha(EXE) == usb["engine"] == link["executable_sha256"]
    assert len(link["results"]) >= 11 and link["negative"]
    assert all(k["verified"]["status"] == "consistent" for k in link["results"].values())
    assert place["coupons"] and not place["qualified"]
    assert usb["request"] == sha(REQUEST)
    assert set(usb["cases"]) == {"original", "exploration"}
    assert usb["cases"]["exploration"]["cam"]["status"] == "consistent"
    assert "1 passed; 0 failed;" in (ROOT/"ablation.log").read_text("utf8")
    for label, case in usb["cases"].items():
        folder = OUT/label
        assert case["assembly"]["sha256"] == sha(folder/"candidate.json")
        assert case["evidence"] == sha(folder/"audit.json")
        if case["ok"]:
            a = read(folder/"candidate.json")
            assert verify(folder/"cam", a["board"], a["result"]["routes"]) == case["cam"]
    for name in ("link.json", "usb.json", "arrange/summary.json"):
        v["files"]["results/"+name] = sha(OUT/name)
    v["files"]["ablation.log"] = sha(ROOT/"ablation.log")
    save(OUT/"validation.json", v)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2 or sys.argv[1] not in ("all", "current", "gate"):
        raise SystemExit("python experiments/verify_032.py all|current|gate")
    history.WORK, history.OUT, history.REPLAY = ROOT, OUT, ROOT/'replay'
    if sys.argv[1] == "all":
        history.suite()
    if sys.argv[1] != "gate":
        suite()
    if sys.argv[1] != "current":
        gate()
