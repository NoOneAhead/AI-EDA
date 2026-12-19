"""Verify a precision edit on the exact child, independently of native grades.

The thermal solve and graph extraction remain native. The sparse DC solve,
port reduction, hot trace resistance and endpoint corners are recomputed here.
"""
from functools import lru_cache
from hashlib import sha256
import gzip
import json
import math
import time

import numpy as np

import general_fab_061
import precision_erc
from common_024 import enc, read, run, sha
from contract_051 import PASS, need
from reference_047 import channel_errors, solve
from wire_guard_060 import offline, Transfer


PROFILE = dict(
    source=[["UR.7"], ["UR.3", "UR.4", "UR.5", "UR.8"]],
    ports=[["U1.30", "U1.29"], ["CRO.1", "CRO.2"], ["CRD.1", "CRD.2"]],
)
NETS = ("GND", "VREF")


def wire_ohm(d, source):
    """Reconstruct the series resistance from the actual fabricator geometry."""
    board = d["board"]
    copper, dielectric = board["copper"], board["dielectric"]
    rules = board["rules"]
    need(not rules.get("pair_width_um"), "unsupported shared trace width")
    routes = {r["net"]: r for r in d["routes"]}
    hot = source["electrical"]["temperature_c"][1]
    rho = 0.01724 * (1 + 0.00393 * (hot - 20))

    def ohm(net):
        route = routes[net]
        nominal = rules["width_um"].get(net, board["line"])
        total = 0.0
        for i, (a, b, layer) in enumerate(route["lines"]):
            width = route.get("width_um", {}).get(str(i), nominal)
            total += math.dist(a, b) / (width * copper[layer - 1])
        for via in route["vias"]:
            lo, hi = via["first"] - 1, via["last"]
            depth = sum(copper[lo:hi]) + sum(dielectric[lo:hi-1])
            wall = math.pi / 4 * (via["tool"] ** 2 - via["finished"] ** 2)
            total += depth / wall
        return total * rho

    return [ohm(f"IN{i}") + ohm(f"AIN{i}") for i in range(1, source["channels"] + 1)]


def capture(path, d, factor, revision, engine, exe):
    query = dict(
        op="rail_audit", board=d["board"], routes=d["routes"],
        conditions=dict(d["recommended_conditions"], plane_refinement=factor),
        detail=True, electric_nets=list(NETS)
    )
    binding = dict(
        engine=engine, revision=revision, factor=factor,
        input_sha256=sha256(enc(query)).hexdigest()
    )
    if exe is not None:
        need(not path.exists() and sha(exe) == engine, "fresh mesh capture")
        wire = []
        start = time.perf_counter()
        run(query, exe=exe, wire=wire)
        cost = dict(
            calls=1, request_bytes=len(wire[0].encode()), reply_bytes=len(wire[1].encode()),
            wall_s=time.perf_counter()-start, input_tokens=None, output_tokens=None,
        )
        if bpe := offline():
            cost["input_tokens"], cost["output_tokens"] = (
                len(bpe.encode_ordinary(text)) for text in wire
            )
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(gzip.compress(enc(dict(binding=binding, cost=cost, response=wire[1])), mtime=0))
    with gzip.open(path, "rb") as f:
        raw = f.read(16_000_001)
    need(len(raw) <= 16_000_000, "oversized precision mesh")
    data = json.loads(raw)
    cost = data["cost"]
    need(
        data["binding"] == binding and cost["calls"] == 1
        and cost["request_bytes"] == len(enc(query))
        and cost["reply_bytes"] == len(data["response"].encode())
        and cost["wall_s"] > 0,
        "precision mesh binding",
    )
    verify_counts(enc(query), data["response"].encode(), cost)
    return json.loads(data["response"]), dict(**binding, sha256=sha(path), cost=cost)


@lru_cache(maxsize=1)
def token_cache():
    # Keep only SHA-256 keys, never the large graphs or an acceptance result.
    return {}


def verify_counts(request, response, cost):
    counts = (cost["input_tokens"], cost["output_tokens"])
    meter = Transfer(offline())
    meter.cache = token_cache()
    meter.count((request, response), counts)


def injection(d, rail):
    """Re-assemble both supply and return currents from the declared loads."""
    exported = []
    for g in rail["conductors"]:
        if "conductance_s" not in g:
            need("nodes" not in g and "injection_a" not in g, "partial graph")
            continue
        net = g["net"]
        exported.append(net)
        pins = g["nodes"]
        need(set(pins) == set(d["schematic"]["nets"][net]), "precision mesh terminals")
        currents = np.zeros(len(g["injection_a"]))
        for load in d["recommended_conditions"]["loads"]:
            for side, sign in (("source", 1), ("sink", -1)):
                forward, back = load[side]
                for pin, sense in ((forward, sign), (back, -sign)):
                    if pin in pins:
                        currents[pins[pin]] += sense * load["amps"]
        need(len(g["conductance_s"]) == g["branches"]
             and np.allclose(currents, g["injection_a"], atol=1e-14, rtol=0),
             "precision mesh currents")
    need(sorted(exported) == list(NETS) and "heat_system" not in rail, "precision mesh scope")


def exact_hashes(folder, src, d):
    # Preserve the native number spellings when reconstructing the hashed model.
    text = (folder / "source.json").read_text(encoding="utf-8").strip()
    cursor = 1
    fields = {}
    decoder = json.JSONDecoder()
    for key in src:
        name, start = decoder.raw_decode(text, cursor)
        need(name == key and text[start] == ":", "precision field order")
        _, end = decoder.raw_decode(text, start + 1)
        fields[key] = text[start+1:end]
        cursor = end + 1
    need(text[0] == "{" and text[-1] == "}" and cursor == len(text), "precision source format")
    digest = sha256(fields.pop("edited_accuracy").encode()).hexdigest()
    for key in ("model_sha256", "key", "solution"):
        fields.pop(key)
    fields["stage"] = fields["status"] = '"netlist"'
    original = "{" + ",".join(f'"{k}":{v}' for k, v in fields.items()) + "}"
    model = sha256(original.encode()).hexdigest()
    need(
        src["model_sha256"] == model
        and d["precision"] == dict(model_sha256=model, assessment_sha256=digest),
        "precision model or assessment digest",
    )


def screen_transport(branch, *, frames=None):
    detail = read(branch / "summary.json")
    parent, child = (detail[k]["precision"] for k in ("opened", "updated"))
    need(detail["preview"]["precision"] == child, "changed precision on commit")
    states = {"opened": parent, "candidate": child, "updated": child, "restored": parent,
              "current": parent, "rejected": parent}
    observed = []
    if frames is None:
        frames = read(branch / "transport.json")
    for _, raw in frames:
        result = json.loads(raw)["result"]
        if result["isError"]:
            continue
        row = json.loads(result["content"][0]["text"])
        status = row["status"]
        if status in states:
            need(row["precision"] == states[status], "precision rollback or preview")
            observed.append(status)
        if status in ("updated", "candidate"):
            report = row["impact"]["screen"]
            need(report["before"]["precision"] == parent and report["after"]["precision"] == child,
                 "precision impact")
    need(set(states) <= set(observed), "incomplete precision sequence")
    return parent, child


def replay_mesh(d, source, rail, wires, row=None):
    need(
        rail["board"] == d["key"] and rail["ok"] is rail["converged"] is True
        and rail["measured"] is rail["qualified"] is False
        and rail["thermal_margin_k"] >= 0, "precision mesh state",
    )
    injection(d, rail)
    try:
        z, v, checks = solve(dict(rail, port_matrix=PROFILE))
    except AssertionError as exc:
        raise ValueError("precision circuit solve") from exc
    delta, mv = channel_errors(source, wires, {}, v)
    limit = source["electrical"]["budget"]["limit_mv"]
    need(max(mv) <= limit, "precision errors exceed limit")
    if row is not None:
        voltage = row["rail"]
        matrix = voltage["port_matrix"]
        need(
            all(voltage[k] == rail[k] for k in ("board", "ok", "converged"))
            and voltage["port_volts"].keys() == rail["port_volts"].keys()
            and max(abs(v - rail["port_volts"][p]) for p, v in voltage["port_volts"].items()) < 1e-11
            and abs(voltage["thermal_margin_k"] - rail["thermal_margin_k"]) < 1e-6
            and abs(voltage["max_rise_k"] - rail["max_rise_k"]) < 1e-6
            and all(matrix[k] == PROFILE[k] for k in PROFILE)
            and np.max(np.abs(z - matrix["ohm"])) < 1e-8
            and row["within"] is True and row["pulse"] is None
            and row["max_rise_k"] == voltage["max_rise_k"]
            and abs(row["reference_delta_uv"] - delta * 1e6) < 1e-4
            and abs(row["worst_mv"] - max(mv)) < 1e-7,
            "precision mesh replay",
        )
        for i, (ch, value, wire) in enumerate(zip(row["channels"], mv, wires, strict=True), 1):
            need(
                ch["channel"] == i and abs(ch["error_mv"] - value) < 1e-7
                and abs(ch["series_ohm"] - wire) < 1e-11
                and abs(ch["ground_uv"] - 1e6 * (v[f"J{i}.2"] - v["U1.1"])) < 1e-4,
                "precision channel replay",
            )
    return dict(
        checks=checks, z_ohm=z.tolist(), worst_mv=max(mv),
        channel_errors_mv=mv, reference_delta_uv=delta * 1e6, rise_k=rail["max_rise_k"]
    )


def replay(branch, kind, pkg, summary, engine, exe):
    d = read(pkg / "design.json")
    source = read(pkg / "source.json")
    revision = read(pkg / "receipt.json")["revision"]
    limit = source["electrical"]["budget"]["limit_mv"]
    wires = wire_ohm(d, source)
    result = []
    assessment = source.get("edited_accuracy")
    if kind == "child":
        exact_hashes(pkg, source, d)
        need(
            source["stage"] == "edit" and source["status"] == "review_only"
            and source["solution"] == {k: d[k] for k in ("key", "board", "routes")}
            and assessment["board"] == d["key"] and assessment["ok"] is True
            and assessment["measured"] is assessment["qualified"] is False
            and assessment["conditions"] == {"detail": True}
            and assessment["extra_leak_na"] == assessment["extra_ref_ppm"] == 0
            and [row["factor"] for row in assessment["meshes"]] == [1, 4]
            and assessment["channels"] == assessment["meshes"][1]["channels"]
            and summary["grid_delta_uv"] == assessment["estimated_grid_delta_uv"]
            and all(summary[k] == assessment[k] for k in summary if k != "grid_delta_uv"),
            "precision child assessment",
        )
    else:
        need(assessment is None, "unexpected precision parent")
    for j, factor in enumerate([1, 4]):
        path = branch / f"accuracy/{kind}{factor}.json.gz"
        rail, binding = capture(path, d, factor, revision, engine, exe)
        row = assessment["meshes"][j] if assessment is not None else None
        data = replay_mesh(d, source, rail, wires, row)
        result.append(dict(**data, matrix=binding))
    worst = max(r["worst_mv"] for r in result)
    diff = abs(result[0]["worst_mv"] - result[1]["worst_mv"])
    need(
        summary["guaranteed"] is summary["ripple_verified"] is False
        and summary["limit_mv"] == limit and summary["status"] == "conditional"
        and abs(summary["worst_mv"] - worst) < 1e-7
        and abs(summary["margin_uv"] - 1e3 * (limit - worst)) < 1e-4
        and abs(summary["grid_delta_uv"] - 1e3 * diff) < 1e-4
        and abs(summary["reference_delta_uv"] - result[-1]["reference_delta_uv"]) < 1e-4,
        "precision summary",
    )
    return dict(revision=revision, board=d["key"], screen=summary, wires_ohm=wires, meshes=result)


def audit(branch, pkg, engine, exe, root):
    need(__debug__, "enable sparse reference assertions")
    parent = read(pkg / "receipt.json")
    cold = branch / "cold"
    a, b = screen_transport(branch)
    original, child = (read(folder / "source.json") for folder in (pkg, cold))
    for key in ("book_lands", "package_revisions", "laminate", "stock_provenance", "drill_design",
                "electrical", "conditions", "mode", "schematic", "recommended_conditions", "channels"):
        need(original[key] == child[key], "changed precision basis")
    erc = precision_erc.audit(cold, mutate=False, parent=parent, root=root)
    fab = general_fab_061.audit(cold, mutate=False, parent=parent, root=root, require_pressure=True)
    need(
        erc["erc"] is True and erc["status"] == erc["m14"]["status"] == PASS
        and erc["revision"] == fab["identity"]["revision"]
        and erc["routes_sha256"] == fab["identity"]["routes_sha256"]
        and fab["connected"] is True
        and fab["geometry_drc"]["status"] == fab["l2"]["status"] == fab["cam"]["status"] == PASS
        and all(fab["checks"][k]["status"] == PASS for k in ("M09", "M10", "M11")),
        "precision child structural verification",
    )
    return dict(
        status="conditional", structural=PASS, manufacturing=PASS, bypass=PASS,
        parent=replay(branch, "parent", pkg, a, engine, exe),
        child=replay(branch, "child", cold, b, engine, exe),
        application=erc["application"]["status"], operating=erc["operating"],
        fabrication=fab, m14=erc["m14"],
        scope="Independent DC solve on exported graphs. Native mesh and heat. No ripple, full-temperature or hardware qualification.",
    )


def controls(branch, engine, reject):
    from copy import deepcopy

    folder = branch / "cold"
    d = read(folder / "design.json")
    source = read(folder / "source.json")
    row = source["edited_accuracy"]["meshes"][0]
    wires = wire_ohm(d, source)
    path = branch / "accuracy/child1.json.gz"
    receipt = read(folder / "receipt.json")
    rail, _ = capture(path, d, 1, receipt["revision"], engine, None)
    reject("foreign_mesh", lambda: capture(path, d, 1, receipt["parent"], engine, None))
    bad = deepcopy(rail)
    g, = [g for g in bad["conductors"] if g["net"] == "GND"]
    g["injection_a"] = [0.0] * len(g["injection_a"])
    reject("missing_current", lambda: replay_mesh(d, source, bad, wires, row))
    bad = deepcopy(rail)
    bad["port_volts"]["U1.30"] += 0.001
    reject("changed_mesh_port", lambda: replay_mesh(d, source, bad, wires, row))
    bad = deepcopy(row)
    bad["channels"][0]["series_ohm"] += 0.1
    reject("changed_series", lambda: replay_mesh(d, source, rail, wires, bad))
    bad = deepcopy(d)
    bad["precision"]["model_sha256"] = "0" * 64
    reject("changed_precision_model", lambda: exact_hashes(folder, source, bad))
    frames = read(branch / "transport.json")
    for frame in frames:
        if json.loads(frame[0])["params"]["arguments"]["query"]["op"] != "review_undo":
            continue
        outer = json.loads(frame[1])
        if not outer["result"]["isError"]:
            content = outer["result"]["content"][0]
            item = json.loads(content["text"])
            item["precision"]["margin_uv"] += 1
            content["text"] = enc(item).decode()
            frame[1] = enc(outer).decode()
    reject("bad_precision_state", lambda: screen_transport(branch, frames=frames))


def guard_cases(parent, child, job):
    # A boundary test of software behavior only. The interval can be much
    # smaller than the two-grid discrepancy. Do not count it as design slack.
    lo, hi = parent["worst_mv"], child["worst_mv"]
    middle = round((lo + hi) / 2, 10)
    need(lo < middle < hi, "edit needs a measurable increase for the boundary control")
    brief = job["brief"]
    original = f'{parent["limit_mv"]:g} mV'
    need(brief["text"].count(original) == 1, "unambiguous input limit")
    text = brief["text"].replace(original, f"{middle} mV")
    narrow = dict(job, brief=dict(brief, text=text))
    return dict(old=job, guard=job, bound=narrow), middle


def guard_exercise(folder, job, step, exe, *, reject_open=False, reject_preview=False):
    import subprocess
    from common_024 import save
    from transport_060 import Recorder, branch

    need(not folder.exists(), "fresh guard file")
    with subprocess.Popen([exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        proxy = Recorder(proc)
        c = branch.Client(proxy)
        try:
            opened = c.call(dict(op="review_open", package=job), reject_open)
            if opened:
                rev = opened["revision"]
                proposal = dict(step, **{"from": rev})
                preview = c.call(dict(op="review_move", step=proposal, preview=True))
                need(preview["ok"] is not reject_preview, "unexpected preview")
                if preview["ok"]:
                    c.call(dict(preview["next"], expected="f" * 64), True)
                    c.call(c.call(preview["next"])["next"])
                c.get(rev)
                c.call(dict(op="review_close", revision=rev))
        finally:
            proc.stdin.close()
    need(proc.returncode == 0, "guard process")
    save(folder, dict(engine=sha(exe), frames=proxy.frames, rows=c.rows))


def guards(folder, directory, engine, previous, *, exe=None, before=None):
    from acceptance_stages import totals
    from branch_048 import bound_files
    from peer_061 import inspect_calls
    from wire_guard_060 import same

    job = read(directory / "cold/initial/input.json")
    b = directory / "branch"
    step, = read(b / "replay.json")["moves"]
    parent, child = screen_transport(b)
    cases, limit = guard_cases(parent, child, job)
    cost = {}
    for name, spec in cases.items():
        file = folder / f"{name}.json"
        if exe is not None:
            guard_exercise(file, spec, step, before if name == "old" else exe,
                           reject_open=name == "old", reject_preview=name == "bound")
        data = read(file)
        need(data["engine"] == (previous if name == "old" else engine), "guard engine")
        call, stream = inspect_calls(data)
        opening = dict(op="review_open", package=spec)
        if name == "old":
            call(opening, True, denial="E_HDI precision review requires post-edit ADC reassessment")
        else:
            opened = call(opening)
            rev = opened["revision"]
            move = dict(step, **{"from": rev})
            preview = call(dict(op="review_move", step=move, preview=True))
            need(preview["head"] == rev and preview["committed"] is False, "guard head")
            if name == "bound":
                fail = "E_HDI precision edit outside limits "
                need(preview["ok"] is False and preview["revision"] == rev and preview["rejection"].startswith(fail),
                     "precision preview accepted")
                denied = json.loads(preview["rejection"][len(fail):])
                for result, ref, status in ((opened["precision"], parent, "conditional"), (denied, child, "fail")):
                    need(result == dict(ref, limit_mv=limit, margin_uv=(limit-ref["worst_mv"])*1000,
                                        status=status), "precision limit arithmetic")
                need(opened["precision"]["margin_uv"] > 0 > denied["margin_uv"], "boundary sign")
            else:
                bound_files(opened, directory / "cold/initial/package")
                bound_files(preview, b / "cold")
                commit = preview["next"]
                need(same(commit, dict(op="review_move", step=step, expected=preview["revision"])), "guard command")
                call(dict(commit, expected="f"*64), True, denial="E_HDI unexpected candidate revision")
                updated = call(commit)
                bound_files(updated, b / "cold")
                need(updated["precision"] == preview["precision"] == child
                     and updated["committed"] is True and updated["delta"] == preview["delta"]
                     and preview["impact"] == read(b / "summary.json")["preview"]["impact"]
                     and updated["next"] == dict(op="review_undo", revision=updated["revision"]), "guarded commit")
                restored = call(updated["next"])
                bound_files(restored, directory / "cold/initial/package")
                need(opened["precision"] == restored["precision"] == parent, "guard restore")
            same_head = call(dict(op="review_read", revision=rev))
            need(all(same_head[k] == opened[k] for k in (
                "board", "revision", "precision", "design_sha256", "receipt_sha256", "manifest_sha256"
            )), "guard changed parent")
            need(call(dict(op="review_close", revision=rev))["status"] == "closed", "close")
        need(next(stream, None) is None, "extra guard frames")
        cost[name] = totals(data["rows"], "query_bytes", "reply_bytes", "query_tokens", "reply_tokens", "ms")
    return dict(cost=cost, boundary_test_mv=limit, measured=False, guaranteed=False)
