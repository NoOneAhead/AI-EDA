"""Reroute selected cross-section candidates. The as-drawn D result stays immutable."""

from run_023 import interface, call, ROOT, EX, save, check_cam, copy_cam, drill
from pathlib import Path
import tempfile


def run():
    d = interface()
    d.update(dielectric=[400, 182, 200])
    rows = []
    for target, label in [(90, "USB"), (100, "Ethernet"), (120, "CAN-RS485")]:
        candidates = []
        for w in range(240, 601, 10):
            deck = dict(d, line=w)
            base = dict(
                op="section",
                board=deck,
                basis="Design assumption, homogeneous Er 4.1, outer layers, continuous L2 ground",
                section=dict(level=3, er=4.1),
                net="A",
            )
            results = [call(dict(base, layer=layer))[0] for layer in (1, 4)]
            z = [v["metrics"]["diff_ohm"] for v in results]
            er = max(abs(x - target) for x in z)
            candidates.append((er, w, z))
        trials = []
        for err, w, z in sorted(candidates):
            req = dict(board=dict(d, line=w), detail=True)
            r, t = call(req)
            trials.append(
                dict(
                    width=w,
                    connected=r.get("connected"),
                    error=r.get("errors", r.get("error")),
                )
            )
            if r.get("ok"):
                with tempfile.TemporaryDirectory() as td:
                    path = Path(td) / "cam"
                    a, t = call(req, path=path)
                    assert a["routes"] == r["routes"]
                    check = check_cam(path, r)
                    assert all(not drill(f)["warnings"] for f in path.glob("*.drl"))
                    copy_cam(path, ROOT / "D" / label)
                # Recompute the selected forward models from the emitted board
                final = [
                    call(dict(base, board=r["board"], layer=layer))[0]
                    for layer in [1, 4]
                ]
                assert z == [v["metrics"]["diff_ohm"] for v in final]
                rows.append(
                    dict(
                        intent=label,
                        target=target,
                        scan=candidates,
                        selected=w,
                        trial=trials,
                        forward=final,
                        candidate=r,
                        cam=check,
                    )
                )
                save(EX / ("D-" + label + ".json"), dict(board=req["board"]))
                print(label, w, z, err, check["status"])
                break
        else:
            raise RuntimeError(trials)
    save(ROOT / "D/rerouted.json", rows)


if __name__ == "__main__":
    run()
