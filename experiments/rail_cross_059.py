"""Numerically compare two verified polar runs with the same bounded source."""

from common_024 import sha, read
from mcu_matrix_055 import fingerprint, observations
from sheet_review.resolve import request, resolved, LEVELS, certify, SIDES
from sheet_review.plane import need
from sheet_review.port_bound import assemble
from sheet_review.rational import Exact
from sheet_review.intervals import sweep
import polar_ports_059 as ports


def compare(package, folder, second, oracle_sha, first_exe, second_exe):
    src = read(package / "source.json")
    oracle = folder / "reference.json"
    need(sha(oracle) == oracle_sha, "oracle hash")
    info = read(oracle)
    need(
        info["source"] == sha(package / "source.json")
        and info["package_sha256"] == sha(package / "receipt.json"),
        "source binding",
    )
    mesh = folder / f"mesh-{SIDES}.json"
    need(sha(mesh) == info["refinements"][str(SIDES)]["matrix_artifact"], "mesh hash")
    plate = read(mesh)
    need(plate["source"] == info["source"] and plate["n"] == SIDES, "plate binding")
    model = assemble(src, plate["planes"], 75)
    spans = {
        k: v.tolist() for k, v in sweep(src, model, structural=True, kind=Exact).items()
    }
    need(spans == info["finest_uv"], "reference changed")
    results = []
    for index, (root, exe) in enumerate(
        [(folder / "polar", first_exe), (second, second_exe)]
    ):
        grid = []
        evidence = []
        dc = []
        audit = []
        samples = []
        snapshots = []
        for pitch in LEVELS:
            path = root / str(pitch)
            q = request(src, pitch, "polar")
            need(
                fingerprint(q) == fingerprint(read(path / "request.json")),
                "snapshot request",
            )
            ans = read(path / "answer.json")
            point, report, anchor, item = resolved(
                src, path, q, "polar", exe, ans, model, spans
            )
            evidence.append(ports.inspect(src, plate["planes"], q, ans, anchor))
            dc.append(point)
            audit.append(report)
            grid.append(item)
            samples.append(observations(src, point, report))
            snapshots.append(ans)
        decision = certify(
            src,
            dc,
            audit,
            {k: [v[0], v[2]] for k, v in spans.items()},
            oracle_sha,
            grid,
            evidence,
        )
        if not index:
            original = snapshots
            initial = samples
        results.append(
            dict(
                engine=exe,
                decision=decision,
                errors_uv=[x["errors_uv"] for x in grid],
                matrices=[x["matrix_sha256"] for x in dc],
            )
        )
    differences = []
    for p, a, b, r, s in zip(
        LEVELS, original, snapshots, initial, samples, strict=True
    ):
        need(
            a["conductors"].keys() == b["conductors"].keys() and r.keys() == s.keys(),
            "coverage",
        )
        edges = {}
        for k, u in a["conductors"].items():
            v = b["conductors"][k]
            need(u["ports"] == v["ports"] and u["nodes"] == v["nodes"], "port change")
            peak = ratio = 0.0
            changed = 0
            for x, y in zip(u["conductance_s"], v["conductance_s"], strict=True):
                need(x[:2] == y[:2] and min(x[2], y[2]) > 0, "connectivity change")
                peak = max(peak, abs(x[2] - y[2]))
                ratio = max(ratio, abs(x[2] - y[2]) / min(x[2], y[2]))
                changed += int(x[2] != y[2])
            edges[k] = dict(
                links=len(u["conductance_s"]),
                delta_s=peak,
                relative=ratio,
                changed=changed,
                nodes=u["nodes"],
                iterations=[u["iterations"], v["iterations"]],
            )
        worst = max(r, key=lambda k: abs(r[k] - s[k]))
        differences.append(
            dict(
                pitch_um=p,
                edges=edges,
                worst=worst,
                discrepancy_uv=abs(r[worst] - s[worst]),
                observations=len(r),
            )
        )
    return dict(
        reference=oracle_sha,
        runs=results,
        differences=differences,
        scope="Two engineering replays, both independently compared to the same sheet enclosure. No workload or manufacturing qualification.",
    )
