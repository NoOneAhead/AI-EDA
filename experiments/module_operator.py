"""Paired operator replay on fixed inputs and on the original thermal corpus."""

from hashlib import sha256
from math import isfinite
from statistics import mean

from common_024 import enc, read, save, sha
import hardware_037 as hw
import module_capture as capture
import module_trials as trials


def inputs(api, stacked):
    if stacked:
        from module_values import series_changes

        return {
            "quad": api.second_bank(read("examples/composition/request.json")),
            "change_both": series_changes()[0]["change_both"],
        }
    cases = capture.thermal_plan(api)[0]
    return {k: cases[k] for k in ("quad30", "heavy30")}


def crossover(root, api, old, new, *, stacked=False):
    cases = inputs(api, stacked)
    folder = root / "pairs"
    bpe = hw.tokenizer()
    assert bpe is not None
    frozen = {
        kind: api.fingerprint(binary)
        for kind, binary in (("prior", old), ("next", new))
    }
    assert frozen["prior"] | {"executable": sha(new)} == frozen["next"]
    plan = dict(
        frozen=frozen,
        tokenizer=bpe.name,
        inputs={k: sha256(enc(cases[k])).hexdigest() for k in cases},
        order=["prior", "next", "next", "prior"],
    )
    if stacked:
        plan["stacked"] = True
    if not folder.exists():
        save(folder / "freeze.json", plan)
    assert read(folder / "freeze.json") == plan

    def project(name, kind, seq):
        q = cases[name]
        target = folder / str(seq) / name
        program = {"prior": old, "next": new}[kind]
        assert api.fingerprint(program) == frozen[kind]
        if not target.exists():
            result = trials._two_face_project(
                program, target, q, api, bpe, frozen[kind]
            )
            save(target / "result.json", result)
        row = read(target / "result.json")
        assert len(row["checks"]) == 6 and set(row["checks"].values()) == {"PASS"}
        assert api.fingerprint(program) == frozen[kind]
        assert read(target / "input.json") == q
        print(
            seq,
            kind,
            name,
            round(row["cost"]["cpu_s_sampled"], 2),
            round(row["cost"]["seconds"], 2),
            flush=True,
        )

    for seq, kind in enumerate(plan["order"]):
        for name in cases:
            project(name, kind, seq)
    if stacked:
        _fields(root, api, dict(prior=old, next=new))


def _hashes(folder):
    return {
        p.relative_to(folder).as_posix(): sha(p)
        for p in folder.rglob("*")
        if p.is_file()
    }


def _compare(a, b, key, deltas):
    # Compare the complete reports. Only thermal and electrical round-off
    # may differ. In particular the selected hotspot coordinates, cases,
    # board, netlist, route edits, budget decisions and flags must agree.
    assert type(a) is type(b), key
    if isinstance(a, dict):
        assert a.keys() == b.keys(), key
        for field in a:
            # This map is indexed by physical pad, with the unit on the
            # owning field. Retain the same per-voltage tolerance.
            label = field
            if key == "bias_port_offset_v":
                assert type(a[field]) is float
                label = key
            _compare(a[field], b[field], label, deltas)
    elif isinstance(a, list):
        for x, y in zip(a, b, strict=True):
            _compare(x, y, key, deltas)
    elif a != b:
        assert type(a) is float and isfinite(a) and isfinite(b), key
        units = "k" if key == "hotspot" else key.rsplit("_", 1)[-1]
        assert units in {"k", "v", "mv", "w"}, key
        delta = abs(a - b)
        limit = dict(k=1e-5, mv=1e-6, v=1e-9, w=1e-7)[units]
        assert delta < limit, (key, a, b, limit)
        deltas[units] = max(deltas.get(units, 0), delta)


def compare(before, after):
    left, right = _hashes(before), _hashes(after)
    assert left.keys() == right.keys()
    changed = sorted(k for k in left if left[k] != right[k])
    assert set(changed) <= {"receipt.json", "review.json", "source.json"}
    assert (
        read(before / "receipt.json")["revision"]
        == read(after / "receipt.json")["revision"]
    )
    deltas = {}
    for item in ("source.json", "review.json"):
        _compare(read(before / item), read(after / item), "root", deltas)
    return dict(files=len(left), changed=changed, max_abs=deltas)


def _row(folder, api, q, frozen):
    package = folder / "package"
    result = read(folder / "result.json")
    run = read(folder / "build.json")
    assert run["frozen"] == frozen and run["cost"] == result["cost"]
    reply = run["reply"]
    assert reply["written"] and reply["independent_review"] == "UNKNOWN"
    assert not reply["measured"] and not reply["qualified"] and not reply["production"]
    assert read(folder / "input.json") == q
    assert read(package / "request.json") == q["brief"]
    assert read(package / "receipt.json")["execution"]["common"] == q["common"]
    audit = api.audit(package)
    stored = read(folder / "audit.json")
    assert stored["seconds"] == result["independent_s"]
    assert (
        result["revision"]
        == reply["revision"]
        == audit["revision"]
        == stored["revision"]
    )
    assert audit["checks"] == stored["checks"]
    assert result["checks"] == {k: v["status"] for k, v in audit["checks"].items()}
    assert len(result["checks"]) == 6 and set(result["checks"].values()) == {"PASS"}
    cost = run["cost"]
    assert 0 < cost["peak_rss_sampled"] < q["common"]["budget"]["rss_mib"] * 2**20
    assert 0 < cost["seconds"] < q["common"]["budget"]["time_s"]
    assert all(
        cost[k] > 0
        for k in (
            "input_bytes",
            "input_tokens",
            "output_bytes",
            "output_tokens",
            "cpu_s_sampled",
        )
    )
    return dict(cost, independent_s=result["independent_s"])


def pairs(root, api):
    folder = root / "pairs"
    plan = read(folder / "freeze.json")
    cases = inputs(api, plan.get("stacked", False))
    before, after = [plan["frozen"][k] for k in ("prior", "next")]
    assert before["executable"] != after["executable"]
    assert before | {"executable": after["executable"]} == after
    assert plan["order"] == ["prior", "next", "next", "prior"]
    assert plan["inputs"] == {k: sha256(enc(cases[k])).hexdigest() for k in cases}
    results = {}
    for k in plan["inputs"]:
        runs = [folder / str(i) / k for i in range(4)]
        rows = [
            _row(p, api, cases[k], plan["frozen"][kind])
            for p, kind in zip(runs, plan["order"], strict=True)
        ]
        for field in ("input_bytes", "input_tokens"):
            assert len({r[field] for r in rows}) == 1
        for i, j in ((0, 3), (1, 2)):
            assert _hashes(runs[i] / "package") == _hashes(runs[j] / "package")
        old, new = runs[0] / "package", runs[1] / "package"
        comparison = compare(old, new)
        fields = (
            "cpu_s_sampled",
            "seconds",
            "peak_rss_sampled",
            "independent_s",
            "input_bytes",
            "output_bytes",
            "input_tokens",
            "output_tokens",
        )
        costs = {
            kind: {
                f: mean(r[f] for r, t in zip(rows, plan["order"]) if t == kind)
                for f in fields
            }
            for kind in ("prior", "next")
        }
        ratios = {f: costs["next"][f] / costs["prior"][f] for f in fields}
        results[k] = dict(comparison, means=costs, ratios=ratios)
    return results


def full(root, api, baseline):
    cases = capture.thermal_plan(api)[0]
    first = read(root / "pairs/freeze.json")["frozen"]
    new = root / "full"
    for side, folder in [("prior", baseline), ("next", new)]:
        assert read(folder / "freeze.json")["frozen"] == first[side]
    results = {}
    for k, q in cases.items():
        for path in (baseline, new):
            assert read(path / k / "input.json") == q
        record = compare(baseline / k / "package", new / k / "package")
        spans = {}
        count = 0
        for size in (200, 400):
            old, now = [read(p / k / f"mesh-{size}.json") for p in (baseline, new)]
            assert old["executable"] == first["prior"]["executable"]
            assert now["executable"] == first["next"]["executable"]
            assert old["revision"] == now["revision"]
            assert old["status"] == now["status"]
            for a, b in zip(old["rows"], now["rows"], strict=True):
                omit = {"seconds", "output_bytes", "output_tokens"}

                def stripped(row):
                    return {key: v for key, v in row.items() if key not in omit}

                _compare(stripped(a), stripped(b), "mesh", spans)
                count += 1
        assert count == 4 * len(
            read(new / k / "package/design.json")["mixed_cases"]["cases"]
        )
        results[k] = dict(record, mesh_rows=count, mesh_max=spans)
    return results


def audit(root, api):
    result = pairs(root, api)
    if read(root / "pairs/freeze.json").get("stacked") is True:
        return dict(pairs=result, fields=_fields(root, api))
    checked = capture.thermal_audit(root / "full", api)
    comparison = full(root, api, root.parent / "thermal-copper")
    for k in result:
        for i, folder in ((0, root.parent / "thermal-copper"), (1, root / "full")):
            left = root / "pairs" / str(i) / k / "package"
            assert _hashes(left) == _hashes(folder / k / "package")
    return dict(pairs=result, comparison=comparison, checks=checked)


def _fields(root, api, programs=None):
    """Replay the delivered peak with an independent CAM-built conductance matrix."""
    import gzip
    import json
    import module_heat as heat

    folder = root / "pairs"
    plan = read(folder / "freeze.json")
    bpe = hw.tokenizer() if programs else None
    checks = {}
    for name in plan["inputs"]:
        points = {}
        for i, method in enumerate(("prior", "next")):
            direct = method == "next"
            frozen = plan["frozen"][method]
            p = folder / str(i) / name
            package = p / "package"
            live = read(package / "design.json")
            rows = read(package / "review.json")["power"]["cases"]
            idx = max(range(len(rows)), key=lambda j: rows[j]["rise_k"])
            c = live["mixed_cases"]["cases"][idx]["conditions"]
            q = dict(heat.request(live, idx, c), detail=True, joule_map=True)
            assert len(q["board"]["copper"]) == 4 and c["heat_model"] == "slices"
            binding = dict(
                case=idx,
                input_sha256=sha256(enc(q)).hexdigest(),
                engine=frozen["executable"],
                receipt=sha(package / "receipt.json"),
            )
            spec = p / "heat.json"
            wire = p / "heat.json.gz"
            if programs and not spec.exists():
                exe = programs[method]
                assert api.fingerprint(exe) == frozen
                x, cost = api.measure(exe, q, None, bpe)
                assert api.fingerprint(exe) == frozen
                wire.write_bytes(gzip.compress(enc(x), mtime=0))
                save(spec, dict(**binding, cost=cost, response_sha256=sha(wire)))
            record = read(spec)
            assert all(record[k] == v for k, v in binding.items())
            assert sha(wire) == record["response_sha256"]
            x = json.loads(gzip.decompress(wire.read_bytes()))
            assert x["board"] == live["key"]
            assert not x["qualified"] and not x["measured"] and not x["mesh_qualified"]
            assert x["converged"] and abs(x["balance_w"]) < 1e-7
            assert (
                x["thermal"].get("method") == "nested_dissection_cholesky"
            ) == direct
            assert x["thermal"]["residual_inf"] <= 1e-10
            assert abs(x["max_rise_k"] - rows[idx]["rise_k"]) < 1e-6
            # Rebuild from the submitted copper, not from an exported matrix.
            refs = [
                heat.solve(package, q, x, j) for j in ([8, 16, 32] if direct else [8])
            ]
            assert refs[0]["same_cell"] and abs(refs[0]["delta_k"]) < 1e-5
            assert all(
                r["within_rise_limit"] and abs(r["balance_w"]) < 1e-7 for r in refs
            )
            for r in refs:
                del r["seconds"]
            points[method] = dict(
                case=idx, peak_k=x["max_rise_k"], cells=x["thermal"]["nodes"], refs=refs
            )
            if programs:
                print(
                    name,
                    method,
                    idx,
                    [round(r["delta_k"], 8) for r in refs],
                    flush=True,
                )
        assert points["prior"]["case"] == points["next"]["case"]
        assert points["prior"]["cells"] == points["next"]["cells"]
        checks[name] = points
    return checks
