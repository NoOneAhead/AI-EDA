"""Rebuild HDI power-contact dry checks, including original open and added-copper variants."""

import argparse
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def read(path):
    return json.loads(path.read_text("utf8"))


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", "utf8")


def check(ok, detail):
    if not ok:
        raise RuntimeError(detail)


def recipes(root):
    examples = root / "examples/acceptance"
    usb = read(examples / "usb.json") | {"detail": True}
    check(usb["max_stub_um"] == 4000, "original USB case changed")
    return {
        "can485": read(examples / "can485.json") | {"detail": True},
        "usb4000": usb,
        "usb8000": usb | {"max_stub_um": 8000},
        "usblaunch": usb | {
            "link": usb["link"] | {"full_trunk": True},
            "launch": {"via_pitch_um": 1000, "outer_um": 75},
        },
    }


def unchanged(q, result):
    # The operation may only add terminal declarations and a prefix-preserving
    # spur per new contact. In particular, no return, pair, via or lock changes.
    before, after = q["board"].copy(), result["board"].copy()
    expected = sorted(before.pop("probes") + [x["net"] for x in result["added"]])
    check(after.pop("probes") == expected and after == before, "board modified")
    by_net = {x["net"]: x for x in result["added"]}
    for old, new in zip(q["routes"], result["routes"], strict=True):
        change = by_net.get(old["net"])
        want = copy.deepcopy(old)
        if change:
            want["probe"] = [change["at"], change["layer"]]
            if change["from"] != change["at"]:
                want["lines"].append([change["from"], change["at"], change["layer"]])
        check(want == new, ("old route changed", old["net"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--exe", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    for k in ("can485", "usb4000", "usb8000", "usblaunch"):
        ap.add_argument("--" + k, type=Path, help="optional source result for replay")
    args = ap.parse_args()
    root, exe, out = args.root.resolve(), args.exe.resolve(), args.out.resolve()
    sys.path.insert(0, str(root / "experiments"))
    from cam_022 import verify

    lib = root / "library"
    hd = read(lib / "hdi/index.json")["entries"] | read(lib / "hdi/parts23.json")
    env = dict(os.environ, AIEDA_LIBRARY=str(lib), RAYON_NUM_THREADS="2")
    out.mkdir(parents=True, exist_ok=False)
    summary = {}
    for name, specification in recipes(root).items():
        folder = out / name
        folder.mkdir()
        times = {}

        def run(tag, q, export=None, reject=None):
            cmd = [exe, "hdi", "-"] + (["--out", export] if export else [])
            save(folder / (tag + "-request.json"), q)
            start = time.monotonic()
            p = subprocess.run(cmd, cwd=root, input=json.dumps(q).encode(), env=env,
                               capture_output=True, timeout=180)
            (folder / (tag + ".json")).write_bytes(p.stdout)
            times[tag] = dict(elapsed_ms=round((time.monotonic()-start)*1000, 3),
                              bytes=len(p.stdout), code=p.returncode)
            z = json.loads(p.stdout)
            if reject:
                check(p.returncode != 0 and reject in z.get("error", ""), (name, tag, reject))
            else:
                check(p.returncode == 0, (name, tag, z.get("error")))
            return z

        path = getattr(args, name)
        if path:
            src = read(path)
            save(folder / "source-replay.json", src)
        else:
            src = run("source", specification)
        status = src.get("status", src.get("stage"))
        screening = None
        if name == "can485" and status == "screen_failed":
            # Preserve the rejected thermal case. Independently replay the same
            # copper as a geometry-only review, never export the failed source.
            stopped = run("screened-dry-access", dict(op="power_access",
                          board=src["solution"]["board"], routes=src["solution"]["routes"]))
            check(not stopped["cam"], "screened CAM")
            screening = src
            src = run("geometry-only-source", {k: v for k, v in specification.items()
                                                if k != "screening"})
            check(src["ok"] and src["key"] == screening["key"]
                  and src["solution"]["routes"] == screening["solution"]["routes"],
                  "thermal and geometry branches have different routed copper")
        if name == "can485":
            q = {k: src["solution"][k] for k in ("board", "routes")}
            rails = ["GND", "V33", "VIN"]
        else:
            q = dict(board=src["board"], routes=src["result"]["routes"], link=src["link"])
            rails = ["GND", "VBUS", "VDD"]
            check(q["link"] == specification["link"]
                  and q["board"]["coupled"][0]["max_stub_um"] == specification["max_stub_um"],
                  "USB requirement change")
        q.update(op="power_access", detail=True)
        base = run("base", q)
        check(base["nets"] == rails and base["missing"] == rails, "missing rails")
        check(not base["added"] and base["routes"] == q["routes"], "audit modified route")
        fab = folder / "cam"
        z = run("result", q | {"repair": True}, fab)
        unchanged(q, z)
        row = summary[name] = dict(status=z["status"], source_status=status,
                                   geometry_review_only=True, rails=rails, checks=z["checks"],
                                   before=base["missing"], missing=z["missing"], open=z["open"],
                                   additions=z["added"], calls=times, measured=False, qualified=False)
        if not src["ok"]:
            check(name == "usb4000" and not z["ok"] and z["status"] == "input_open"
                  and not z["added"] and not fab.exists(), "unsafe open design export")
            continue

        check(z["ok"] and not z["qualified"] and not z["measured"] and not z["missing"]
              and z["cam"] and sorted(p["net"] for p in z["contacts"]) == rails, name)
        solved = q | {"board": z["board"], "routes": z["routes"]}
        replay = run("cold", solved | {"op": "check"})
        check(replay["ok"] and replay["geometry_drc"], "cold DRC")
        again = run("again", solved | {"repair": True, "detail": False})
        check(again["ok"] and not again["added"] and again["contacts"] == z["contacts"]
              and "routes" not in again and "board" not in again, "operation not idempotent")
        row["cam"] = verify(fab, z["board"], z["routes"], hd)
        check(row["cam"]["nets"] == len(z["routes"]), "independent CAM")
        row["branch_um"] = sum(change["added_um"] for change in z["added"])
        row["margin_um"] = min(p["margin_um"] for p in z["contacts"])
        # A/B search only. Both designs are screened with the same fixture.
        zero = run("reserve-zero", q | {"repair": True, "search_reserve_um": 0})
        unchanged(q, zero)
        check(zero["fixture"] == z["fixture"] and zero["ok"], "reserve comparison")
        row["zero_reserve_branch_um"] = sum(a["added_um"] for a in zero["added"])

        target = z["contacts"][0]
        bad_fixture = {"no_access": [[target["layer"], target["at"], [1000, 1000]]]}
        rejected_cam = folder / "blocked-cam"
        rejected = run("blocked", solved | {"fixture": bad_fixture, "repair": True}, rejected_cam)
        check(not rejected["ok"] and not rejected_cam.exists()
              and rejected["blocked"][target["net"]] == "retain_inaccessible_probe",
              "probe exclusion")
        check(not run("tip", solved | {"fixture": {"tip_um": 400}})["ok"], "tip size")
        if name == "can485":
            if screening is not None:
                redo = run("repaired-thermal", dict(op="rail_audit", board=z["board"],
                           routes=z["routes"], conditions=screening["recommended_conditions"]))
                row["thermal"] = {
                    "baseline_rise_k": screening["coupled"]["max_rise_k"],
                    "repaired_rise_k": redo["max_rise_k"], "repaired_ok": redo["ok"],
                    "status": redo["status"],
                }
            cold = run("bottom-only", q | {"fixture": {"face": "bottom"}, "repair": True})
            check(not cold["ok"] and cold["blocked"].get("VIN") == "no_anchor",
                  "VIN has no bottom copper")
            row["bottom_missing"] = cold["missing"]
        if name == "usblaunch":
            metrics = replay["link"]["metrics"]["full_trunk"]
            check(metrics == z["verification"]["link"]["metrics"]["full_trunk"]
                  and metrics == src["link_metrics"]["full_trunk"]
                  and not metrics["failed_pair_corners"], "trunk changed")
            row["full_trunk"] = metrics
            run("missing-link", {k: v for k, v in solved.items() if k != "link"},
                reject="original link spec")
            run("disabled-trunk", solved | {"link": solved["link"] | {"full_trunk": False}},
                reject="full_trunk")
            broken = copy.deepcopy(solved)
            gnd = next(r for r in broken["routes"] if r["net"] == q["board"]["ground"])
            # Remove local reference copper while preserving plated through returns.
            gnd["lines"] = [s for s in gnd["lines"] if s[2] != len(q["board"]["copper"])-1]
            rejected_cam = folder / "no-return-cam"
            bad = run("no-return", broken | {"repair": True}, rejected_cam)
            check(not bad["ok"] and bad["status"] == "link_failed" and not bad["open"]
                  and not bad["checks"] and not rejected_cam.exists(), "lost local reference")
            row["missing_return_trunk"] = bad["verification"]["link"]["metrics"]["full_trunk"]
    save(out / "summary.json", summary)
    print(json.dumps({k: v["status"] for k, v in summary.items()}))


if __name__ == "__main__":
    main()
