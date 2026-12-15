"""Compare three independent routing policies without modifying netlists, rules or budgets."""

from argparse import ArgumentParser
from pathlib import Path
from common_024 import EXE, run, save, read, sha


def main(source, out):
    out.mkdir(parents=True, exist_ok=False)
    report = {
        "exe_sha256": sha(EXE),
        "cases": {},
        "limits": "Three independently budgeted trials per layout; union is post hoc. Geometry and native CAM only.",
        "measured": False,
        "qualified": False,
    }
    counts = {}
    for usb in ["micro_ab", "micro_b"]:
        for place in ["initial", "edge", "distributed"]:
            name = usb + "-" + place
            case = out / name
            q = read(source)
            q.update(usb_port=usb, placement_policy=place)
            built = run(q, strict=False)
            save(case / "source.json", q)
            if "request" not in built:
                report["cases"][name] = {
                    "error": built.get("error", "assembly unavailable")
                }
                save(case / "failure.json", built)
                continue
            r = built["request"]
            r["op"] = "arrange"
            save(case / "layout.json", r)
            result = run(r, strict=False)
            save(case / "placement.json", result)
            if "board" not in result:
                report["cases"][name] = {
                    "error": result.get("error", "layout infeasible")
                }
                continue
            d = result["board"]
            assert result["tried"] <= r["placement"]["budget"] and len(
                d["parts"]
            ) == len(r["board"]["parts"])
            rows = {}
            report["cases"][name] = {
                "layout_key": result["key"],
                "parts": len(d["parts"]),
                "positions": result["tried"],
                "policies": rows,
            }
            for mode, step in [
                ("reserve", None),
                ("channel", None),
                ("channel", 10000),
            ]:
                policy = mode + str(step or "")
                req = dict(
                    op="solve",
                    solver="mixed",
                    board=d,
                    bus_prune=True,
                    bus_access=mode,
                    detail=True,
                )
                if step:
                    req["mixed_bin_um"] = step
                dst = case / policy
                save(dst / "request.json", req)
                v = run(req, strict=False)
                save(dst / "result.json", v)
                if "error" in v:
                    rows[policy] = {"ok": False, "error": v["error"]}
                    continue
                assert not v["measured"] and not v["qualified"]
                assert sum(v["diagnostic"]["work"].values()) == v["expanded"]
                assert max(v["diagnostic"]["work"].values()) <= d["budget"]
                assert (
                    v["expanded"] + v["diagnostic"]["remaining"]
                    == v["nets"] * d["budget"]
                )
                replay = run(dict(op="check", board=d, routes=v["routes"]))
                assert replay["open"] == v["open"] and replay["ok"] == v["ok"]
                if v["ok"]:
                    cam = run(req, dst / "CAM")
                    assert cam["routes"] == v["routes"]
                rows[policy] = {
                    k: v[k]
                    for k in [
                        "ok",
                        "connected",
                        "nets",
                        "via",
                        "length_um",
                        "expanded",
                        "search_us",
                        "open",
                        "errors",
                        "coupled",
                    ]
                }
                counts[policy] = counts.get(policy, 0) + int(v["ok"])
                print(
                    name,
                    policy,
                    v["connected"],
                    v["nets"],
                    v["expanded"],
                    v["open"],
                    flush=True,
                )
    report["counts"] = counts
    report["union"] = sum(
        any(v["ok"] for v in item.get("policies", {}).values())
        for item in report["cases"].values()
    )
    save(out / "summary.json", report)
    print(counts, report["union"])


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument(
        "--source", type=Path, default=Path("examples/acceptance/ether.json")
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    main(args.source, args.out)
