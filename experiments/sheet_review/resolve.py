"""Choose a DC discretization from bounded independent observations.

The input to the oracle is the exported physical board. A saved solution, a
small linear residual or two similar voltages cannot stand in for the oracle.
"""

from functools import lru_cache
import json
import subprocess

from common_024 import enc, read, save, sha
from mcu_load_053 import envelope
from mcu_matrix_055 import evaluate_matrix, identities, observations, fingerprint
from mcu_supply_f0 import audit
from supply_review_052 import TransferFactors
from .board import make
from .intervals import sweep
from .plane import need
from .port_bound import assemble
from .rational import Exact
from .run import point, deviations, check_answer

TARGET_UV = 1.0
LEVELS = (500, 400)
SIDES = 128
PLAN = ("stair", "circle", "polar")


@lru_cache(maxsize=1)
def reference(raw, sides):
    # Never seed this cache from the directory under assessment. A cold
    # verifier repeats the independent energy bounds even on archived runs.
    sheets = make(json.loads(raw), sides)
    # Wall-clock values stay in the run log, outside the oracle digest.
    for sheet in sheets.values():
        for endpoint in sheet.values():
            for key in ("factor_s", "seconds"):
                del endpoint[key]
    return enc(sheets)


def bound(pkg, dest, execute):
    path = pkg / "source.json"
    doc = read(path)
    receipt = read(pkg / "receipt.json")
    need(
        receipt["entries"]["source.json"] == sha(path)
        and receipt["board"] == doc["key"]
        and receipt["qualified"] is False,
        "unbound physical source",
    )
    data = dict(
        n=SIDES,
        source=sha(path),
        planes=json.loads(reference(path.read_bytes(), SIDES)),
    )
    mesh = dest / f"mesh-{SIDES}.json"
    if execute:
        save(mesh, data)
    need(fingerprint(read(mesh)) == fingerprint(data), "stale independent mesh")
    ports = {}
    model = assemble(doc, data["planes"], 75, audit=ports)
    values = sweep(doc, model, structural=True, kind=Exact)
    spans = {k: v.tolist() for k, v in values.items()}
    return model, dict(
        source=sha(path),
        revision=receipt["revision"],
        package_sha256=sha(pkg / "receipt.json"),
        layers=doc["board"]["planes"],
        refinements={str(SIDES): dict(matrix_artifact=sha(mesh))},
        ports=ports,
        finest_uv=spans,
        qualified=False,
        scope="Isothermal 75 C. Ideal circular equipotential lands, insulated antipads, 1D strips and barrel segments. No package, material or operating guarantee.",
    )


def request(d, pitch, mode):
    q = dict(
        op="rail_envelope",
        board=d["board"],
        routes=d["routes"],
        domains=d["supply_audit"]["domains"],
        copper_c=75.0,
        max_drop_fraction=0.015,
        pitch_um=pitch,
        plane_refinement=4,
        contact_refine_max=5,
        detail=True,
        matrices=True,
    )
    if mode == "polar":
        del q["contact_refine_max"]
        q["polar_sheet"] = True
    elif mode == "circle":
        q["circular_land"] = True
    else:
        need(mode == "stair", "unknown discretization")
    return q


def snapshot(folder, q, execute):
    payload = enc(q)
    if execute is not None:
        folder.mkdir(parents=True)
        (folder / "request.json").write_bytes(payload)
        r = subprocess.run(
            [execute, "hdi", "-"], input=payload, capture_output=True, timeout=480
        )
        (folder / "answer.json").write_bytes(r.stdout)
        need(r.returncode == 0, ("native mesh rejected", r.stdout[:180]))
    need((folder / "request.json").read_bytes() == payload, "changed copper request")
    answer = read(folder / "answer.json")
    need(
        answer["ok"]
        and answer.get("polar_sheet", False) is q.get("polar_sheet", False),
        "wrong operator",
    )
    return answer


def resolved(d, folder, q, mode, engine, answer, model, spans):
    pitch = q["pitch_um"]
    if mode != "polar":
        check_answer(d, answer, pitch, mode == "circle")
    else:
        need(
            "contact_retries" not in answer and "circular_land" not in answer,
            "mixed operators",
        )
    with TransferFactors() as factors:
        if mode == "polar":
            from .ordered import capture

            scratch = {}
            item = audit(
                d,
                answer,
                factors=factors,
                transfer_hook=lambda pairs, rows, _: capture(d, pairs, rows, scratch),
            )
            need(scratch, "missing signed response")
            item["signed_gains"] = scratch
        else:
            item = audit(d, answer, factors=factors)
        dc = envelope(d, answer, factors=factors)
    need(0 <= dc["residual_a"] < 1e-7 and 0 <= item["residual_a"] < 1e-7, "residual")
    hashes = dict(
        matrix_sha256=sha(folder / "answer.json"),
        request_sha256=sha(folder / "request.json"),
        routes_sha256=fingerprint(d["routes"]),
    )
    item.update(engine=engine, **hashes)
    dc.update(
        exe_sha256=engine,
        refine=q["plane_refinement"],
        contact_refine_max=q.get("contact_refine_max"),
        nodes=sum(t["nodes"] for t in answer["conductors"].values()),
        **hashes,
    )
    values = observations(d, dc, item)
    direct = point(d, model, answer)
    need(direct.keys() == values.keys() == spans.keys(), "observation coverage")
    delta = max(abs(direct[k] - x) for k, x in values.items())
    need(delta < 1e-5, "terminal support")
    anchor = dict(
        pitch=pitch,
        sha=hashes["matrix_sha256"],
        request_sha256=hashes["request_sha256"],
        engine=engine,
        met={
            net: [g["nodes"], g["residual_a"], g.get("plane")]
            for net, g in answer["conductors"].items()
        },
    )
    result = dict(
        pitch_um=pitch,
        nodes=dc["nodes"],
        kcl_a=max(dc["residual_a"], item["residual_a"]),
        difference_uv=delta,
        errors_uv=deviations(spans, values),
        observations=len(values),
        conflicts=item["conflicts"],
        pending=item["unknown"],
        regulator=dc["regulators"],
        minimum_sample_uv=min(
            v for k, v in values.items() if k.startswith("margin/sample/")
        ),
        minimum_signed_uv=min(
            v for k, v in values.items() if k.startswith(("margin/", "differential/"))
        ),
    )
    return dc, item, anchor, result


def qualify(d, solved, reports, pairs, ref, grids):
    # The magnitude screen is only meaningful if signs are preserved AND
    # successive worst-error intervals are strictly ordered, outwards.
    trial = dict(
        grade="independent_certified_dc_enclosure",
        artifact_sha256=ref,
        target_abs_uv=TARGET_UV,
        locator="independent energy bounds, both grids",
        independent_uv=pairs,
    )
    try:
        check = evaluate_matrix(d, solved, reports, trial)
    except ValueError as exc:
        return dict(eligible=False, reason=str(exc))
    need(len(check) == len(grids) >= 2, "grid coverage")
    for row, entry in zip(grids, check, strict=True):
        err = row["errors_uv"]
        if err["max_possible"] > TARGET_UV:
            return dict(eligible=False, reason="outward rounding")
        if row["pitch_um"] != entry["pitch_um"] or row["observations"] != len(pairs):
            raise ValueError("wrong observation domain")
    if any(
        a["errors_uv"]["min_possible"] <= b["errors_uv"]["max_possible"]
        for a, b in zip(grids, grids[1:])
    ):
        return dict(eligible=False, reason="overlapping error bounds")
    return dict(eligible=True, reason="both grids within tolerance, strict contraction")


def certify(d, solved, reports, pairs, token, grids, rows):
    from .ordered import replay

    raw = qualify(d, solved, reports, pairs, token, grids)
    revised, proofs = replay(d, reports, rows, pairs)
    decision = qualify(d, solved, revised, pairs, token, grids)
    for dc, proof, row, final in zip(solved, proofs, grids, revised, strict=True):
        values = observations(d, dc, final)
        row["graph_minimum_signed_uv"] = min(
            v for k, v in values.items() if k.startswith(("margin/", "differential/"))
        )
        row["graph_identity"] = proof["matrix"]
    return dict(**decision, raw_verdict=raw, zero_proofs=proofs)


def review(project, engine, execute=None):
    import polar_ports_059
    import polar_omission_059

    pkg = project / "cold/initial/package"
    d = read(pkg / "source.json")
    out = project / "physical/accuracy"
    if execute is not None:
        need(sha(execute) == engine, "wrong executable")
        out.mkdir(parents=True)

    def artifact(name, data):
        p = out / name
        if execute is not None:
            save(p, data)
        need(fingerprint(read(p)) == fingerprint(data), "replay drift " + name)
        return p

    model, ref = bound(pkg, out, execute)
    ref["loads_sha256"] = sha(project / "loads.json")
    oracle = artifact("reference.json", ref)
    spans = ref["finest_uv"]
    pairs = {k: [a, b] for k, (a, _, b) in spans.items()}
    trials = []
    selected = None
    for mode in PLAN:
        solved, reports, grids, anchors = [], [], [], []
        for pitch in LEVELS:
            q = request(d, pitch, mode)
            old = mode == "stair"
            folder = (project if old else out / mode) / str(pitch)
            y = snapshot(folder, q, None if old else execute)
            dc, item, anchor, result = resolved(
                d, folder, q, mode, engine, y, model, spans
            )
            if old:
                receipt = read(folder / "report.json")
                need(
                    all(receipt[k] == x for k, x in item.items()), "stale initial solve"
                )
            solved.append(dc)
            reports.append(item)
            anchors.append(anchor)
            grids.append(result)
            del y
        identity = identities(d, ref["source"], solved)
        verdict = qualify(d, solved, reports, pairs, sha(oracle), grids)
        trial = dict(mode=mode, binding=identity, grids=grids, **verdict)
        if mode == "polar":
            study = artifact("polar/study.json", anchors)
            params = (project, out / mode, oracle)
            pins = (sha(oracle), sha(study))
            ports = polar_ports_059.verify(*params, out, *pins)
            omission = polar_omission_059.verify(*params, *pins)
            trial["audits"] = dict(
                ports=sha(artifact("ports.json", ports)),
                omission=sha(artifact("omission.json", omission)),
            )
            verdict = certify(
                d, solved, reports, pairs, sha(oracle), grids, ports["rows"]
            )
            trial.update(verdict)
        trials.append(trial)
        if verdict["eligible"]:
            selected = mode
            break
    if execute is not None:
        need(sha(execute) == engine, "engine changed during selection")
    return dict(
        schema="RailResolution/1",
        revision=ref["revision"],
        source=ref["source"],
        receipt=ref["package_sha256"],
        reference=sha(oracle),
        engine=engine,
        target_uv=TARGET_UV,
        trials=trials,
        chosen=selected,
        covered=bool(selected),
        domain="Signed port and load observations under recorded isothermal inputs only",
        changed_copper=False,
        operating_bound=False,
        qualified=False,
        measured=False,
    )
