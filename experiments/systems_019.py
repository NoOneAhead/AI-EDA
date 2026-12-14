"""Controlled cluster ablation. Rebuild each board from source and inspect regenerated copper."""

import math
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from cluster_019 import candidates, emquery, root
from common_019 import EXE, OUT, A, call, digest, physics, read, refine, save
from engineer_018 import THERMAL
from verify_011 import verify


def identity(x):
    return (x["net"], x["layer"], x["ref"], tuple(x["a"]), tuple(x["b"]))


def examine(f, key):
    base = OUT / "cluster" / key
    base.mkdir(parents=True, exist_ok=True)
    (base / "system.board").write_bytes(f.read_bytes())
    t = time.perf_counter()
    info = call("eval", f)
    assert (
        info["nets"] == 286
        and info["layers"] == 6
        and info["constraints"]["hard"] == "pass"
    )
    stack = call("stack", f)
    emc = physics(f, emquery())
    pcb = call("pcb", f, {})
    assert emc["metrics"]["selected"] == len(emc["cuts"])
    save(base / "emc.json", emc)
    print(key, "cuts", len(emc["cuts"]), emc["metrics"], flush=True)
    cap = call("inspect", f, "N0_C5")
    target = call("inspect", f, "N0_U1")

    def bypass_len():
        return min(
            math.dist(a["at_um"], b["at_um"])
            for a in cap["pins"]
            for b in target["pins"]
            if a.get("net") == b.get("net") and a.get("net") != "GND"
        )

    thermal = physics(
        f,
        dict(
            THERMAL,
            watts={
                f"N{i}_{k}": v for i in range(4) for k, v in THERMAL["watts"].items()
            },
        ),
        False,
    )
    mfg = call(
        "manufacture",
        f,
        dict(op="manufacturing_check", profile="economy"),
        strict=False,
    )
    record = dict(
        board=digest(f),
        engine=digest(EXE),
        stack=stack,
        info=info,
        pcb=pcb,
        em=emc["metrics"],
        summary=emc["classification"],
        thermal=thermal,
        manufacture=mfg,
        capacitor=cap,
        adc_cuts=sum("_ADC" in p["net"] for p in emc["cuts"]),
    )
    try:
        record["capacitor_to_mcu_um"] = bypass_len()
    except ValueError:
        record["capacitor_to_mcu_um"] = None
    with TemporaryDirectory() as temp:
        folder = Path(temp) / "cam"
        if mfg.get("status") in ("pass", "review_required"):
            record["package"] = call(
                "manufacture",
                f,
                dict(op="manufacturing_package", profile="economy"),
                "--out",
                folder,
            )
            record["readback"] = call("manufacturing_verify", folder)
            record["external"] = verify(folder)
        else:
            record["blocked_package"] = call(
                "manufacture",
                f,
                dict(op="manufacturing_package", profile="economy"),
                "--out",
                folder,
                strict=False,
            )
            if (folder / "manifest.json").is_file():
                record["readback"] = call("manufacturing_verify", folder)
                record["external"] = verify(folder)
        record["cam"] = {x.name: digest(x) for x in folder.glob("*.gbr")}
        for file in folder.glob("*"):
            if file.name in [
                "ir.json",
                "routes.json",
                "stack.json",
                "board.json",
            ] and key in ["A", "E"]:
                (base / ("cam_" + file.name)).write_bytes(file.read_bytes())
    record["seconds_before_dc"] = time.perf_counter() - t
    save(base / "validation.json", record)
    pi = refine(f, field=key in ("A", "E"))
    save(base / "pi.json", pi)
    print(
        key,
        "PI",
        pi.get("status"),
        pi.get("metrics", pi.get("error")),
        record["manufacture"].get("status"),
        flush=True,
    )
    return record, emc, pi


def main():
    cases = candidates()
    save(OUT / "cluster" / "search.json", cases)
    keep = lambda r: not r["error"] and r["count"] > 0
    # Lexicographic geometry screening among variants with the specified changes.
    pick = lambda names: min(
        (r for r in cases if keep(r) and r["name"][0] in names),
        key=lambda r: (r["reroute"], r["count"], r["extra"], r["adc"], r["name"]),
    )["name"]
    candidates_by_id = {
        "A": A,
        "B": root / "B.board",
        "C": root / "C.board",
        "D": root / (pick("L") + ".board"),
        "E": root / (pick("MQ") + ".board"),
    }
    q = dict(
        op="stackup",
        schedules=[[180, 250, t, 250, 180] for t in [470, 500, 530, 550]]
        + [[h, 250, 890 - 2 * h, 250, h] for h in [160, 200]],
        symmetric=True,
        height_um=1600,
        target_ohm=50,
        layer=1,
        width_um=200,
        detail=True,
    )
    save(OUT / "cluster" / "stackup.json", physics(A, q))
    summary = {}
    allcuts = {}
    for k, file in candidates_by_id.items():
        rec, r, pi = examine(file, k)
        allcuts[k] = r["cuts"]
        summary[k] = dict(
            name=file.stem,
            cuts=len(r["cuts"]),
            adc=rec["adc_cuts"],
            reroute=r["classification"].get("check_reroute", 0),
            peak=r["metrics"]["peak_ohm"],
            unknown=r["metrics"]["unknown"],
            over=r["metrics"]["over_budget"],
            length=rec["info"]["length_um"],
            vias=rec["info"]["vias"],
            thermal=rec["thermal"].get("metrics"),
            dc=pi.get("metrics"),
            status=pi.get("status"),
            steps=[p.get("max_step") for p in pi.get("coarser", []) + [pi]],
            wall=rec["seconds_before_dc"] + pi.get("compute_us", 0) * 1e-6,
            eco=rec["manufacture"].get("status"),
            capacitor_to_mcu_um=rec["capacitor_to_mcu_um"],
        )
        save(OUT / "cluster" / "summary.json", summary)
    assert {identity(x) for x in allcuts["A"]} == {
        identity(x)
        for x in read(Path("output/v0.18.0/returns.json"))["current"]["cuts"]
    }
    tracking = []
    for x in allcuts["A"]:
        row = dict(
            source=x["id"], net=x["net"], priority=x["action"] == "check_reroute"
        )
        for k, vs in allcuts.items():
            same = [c for c in vs if c["net"] == x["net"]]
            row[k] = dict(
                retained=any(identity(x) == identity(v) for v in vs),
                on_net=[v["id"] for v in same],
                remaining=len(same),
                peak=max(
                    (v["peak_ohm"] for v in same if v["peak_ohm"] is not None),
                    default=None,
                ),
            )
        tracking.append(row)
    save(OUT / "cluster" / "tracking.json", tracking)
    assert sum(x["priority"] for x in tracking) == 35
    assert sum(x["priority"] and "_ADC" in x["net"] for x in tracking) == 17


if __name__ == "__main__":
    main()
