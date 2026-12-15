"""Independent same-copper sensitivity replay for the contact sweep. No mesh or thermal qualification."""

from collections import Counter
from math import ceil
from bank_pressure.selection import identity
from thermal_corner_053 import bind
from thermal_gate_055 import read, sample
from supply_trials_056 import need
from common_024 import save
import bank_heat_057 as heat
import compact_heat_058 as compact
import refined_056 as refine
import flux_057 as flux


EXTRA = (
    (250, 7, "refined"),
    (250, 7, "flux"),
    (200, 7, "refined"),
    (200, 7, "flux"),
    (200, 6, "slices"),
    (200, 6, "refined"),
    (200, 6, "flux"),
)


def conditions(q, pitch, h, model):
    c = q["conditions"]
    text = c["basis"].split(" | request-sha256=")[0]
    duty = dict(
        c,
        pitch_um=pitch,
        h_w_m2k=h,
        heat_model="refined" if model == "flux" else model,
        basis=text + f" Side thermal sensitivity {model}, {pitch} um, h={h}.",
    )
    if model == "flux":
        duty["flux_parents"] = flux.PARENTS
    return bind(dict(q, conditions=duty))


def inventory(summary, i):
    return sorted(
        {
            summary["rows"][i]["metrics"][str(p)]["side"]["rise_k"]["argmax"]
            for p in (250, 500)
        }
    )


def inputs(pkg, trials, previous, data, *, scratch=None):
    wires = []

    def observe(*args):
        wires.append(args[-2])

    summary = compact.reconstruct(
        pkg, trials, previous, data, scratch=scratch, observe=observe
    )
    return summary, list(jobs(pkg, trials, data, summary, wires))


def jobs(pkg, trials, data, summary, wires):
    src, obj, book = heat.inputs(pkg, trials)
    need(
        summary["archive"] == identity(data) and data["trials"] == identity(obj),
        "archive mismatch",
    )
    need(len(wires) == len(summary["rows"]) == 4, "missing layouts")
    for i, run in enumerate(wires):
        need(
            identity(run) == summary["rows"][i]["routes"]["side"], "wrong side geometry"
        )
    for n, m, q in heat.generate(src, obj, book, dict(pitch=250)):
        i, k = divmod(n, 16)
        pair = data["responses"]["250"]["side"][n]
        c = dict(q["conditions"], basis=pair["answer"]["basis"])
        q = dict(q, conditions=c, routes=wires[i])
        need(
            identity(q) == pair["request"] and m["index"] == k and m["layout"] == i,
            "old conditions",
        )
        m = dict(m, route=identity(wires[i]))
        yield ("full", i, k, (200, 7, "slices"), m, conditions(q, 200, 7, "slices"))
        if k in inventory(summary, i):
            for spec in EXTRA:
                yield ("local", i, k, spec, m, conditions(q, *spec))


def collect(summary, whole, local):
    batches = {}
    for label, folder in (("full", whole), ("local", local)):
        task = read(folder / "task.json")
        need(
            task["engine"] == summary["engine"] and task["mode"] == "side_fine_thermal",
            "worker binding",
        )
        rows = []
        need(
            {p.name for p in folder.glob("case-*")}
            == {f"case-{i}" for i in range(len(task["cases"]))},
            "worker folders",
        )
        for i, case in enumerate(task["cases"]):
            root = folder / f"case-{i}"
            z = read(root / "request.json")
            need(case["case"] == i and case["request"] == identity(z), "worker request")
            rows.append(dict(request=identity(z), answer=read(root / "answer.json")))
        batches[label] = rows
    return dict(
        schema="BranchFine/1",
        archive=summary["archive"],
        engine=summary["engine"],
        responses=batches,
    )


def sizing(z, step):
    board = z["board"]
    layers = len(board["copper"])
    w, h = board["size"]
    need(w % step == h % step == 0, "nondivisor")
    count = w * h * layers // (step * step)
    holes = sum(len(r["vias"]) for r in z["routes"])
    cap = min(300000, 32000000 // max(holes, 1))
    if count > 300000:
        return dict(dense=count, admissible=False, reason="base_mesh_budget")
    cells, active, empty = refine.mesh(z, dict(z["conditions"], pitch_um=step))
    nodes = layers * len(cells)
    return dict(
        dense=count,
        active=active,
        empty=empty,
        nodes=nodes,
        cap=cap,
        holes=holes,
        admissible=nodes <= cap,
        flux_room=(cap - nodes) // (layers * ceil(step / 50) ** 2),
    )


def point(src, t, book, m, z, ans, pilot=None):
    record = heat.validate(src, t, book, m, z, ans)
    meta = dict(
        hotspot=record["hotspot"],
        rise_k=record["rise_k"],
        status=record["status"],
        margin_k=record["thermal_margin_k"],
        power_w=record["device_w"],
        copper_w=record["copper_w"],
        balance_w=record["heat_balance_w"],
        nodes=ans["thermal"]["nodes"],
        residual=ans["thermal"]["residual_inf"],
        load_margin_mv=record["worst_load"]["margin_mv"],
        iterations=record["iterations"],
        request=identity(z),
        answer=identity(ans),
        converged=record["converged"],
    )
    c = z["conditions"]
    if not record["converged"]:
        return meta
    if c["heat_model"] == "refined":
        parent = dict(z, key=m["key"])
        if "flux_parents" in c:
            need(pilot is not None, "missing pilot")
            qa, old = pilot
            proof = flux.verify(parent, qa, z, old, ans)
            meta.update(
                flux_parent_count=proof["selected"],
                delta_k=proof["delta_k"],
                controls=proof["controls"],
            )
        else:
            proof = refine.validate(z, m["key"], ans, refine.mesh(z, c))
        meta.update(
            region_um=proof["region_um"],
            wall_error=proof["wall_error"],
            mapping_error=proof["heat_error_w"],
        )
    else:
        sample(z["board"], m["key"], c, ans)
    return meta


def review(pkg, trials, summary, generated, archive):
    src, obj, book = heat.inputs(pkg, trials)
    batches = archive["responses"]
    labels = {"full", "local"}
    need(
        set(batches) == labels
        and archive["schema"] == "BranchFine/1"
        and archive["engine"] == summary["engine"]
        and archive["archive"] == summary["archive"],
        "fine archive identity",
    )
    n = Counter(x[0] for x in generated)
    need(
        n == Counter({k: len(v) for k, v in batches.items()})
        and n["full"] == 64
        and n["local"]
        == sum(len(inventory(summary, i)) for i in range(4)) * len(EXTRA),
        "fine coverage",
    )
    seen = Counter()
    records = []
    pilots = {}
    for label, i, k, spec, m, z in generated:
        pitch, h, model = spec
        pair = batches[label][seen[label]]
        seen[label] += 1
        need(pair["request"] == identity(z), "different replay")
        ans = pair["answer"]
        key = (i, k, pitch, h)
        if model == "refined":
            pilots[key] = z, ans
        entry = point(src, obj["alternatives"][i], book, m, z, ans, pilots.get(key))
        records.append(
            dict(
                label=label,
                layout=i,
                endpoint=k,
                pitch=pitch,
                h=h,
                model=model,
                **entry,
            )
        )
    out = []
    for i in range(4):
        population = [r for r in records if r["layout"] == i]
        full = [r for r in population if r["label"] == "full"]
        key = summary["rows"][i]
        need(
            {r["endpoint"] for r in full} == set(range(16)) and len(full) == 16,
            "missing endpoints",
        )
        hi = max(full, key=lambda r: r["rise_k"])
        spread = [
            key["metrics"][str(k)]["side"]["rise_k"]["max"] for k in (500, 250)
        ] + [hi["rise_k"]]
        tested = inventory(summary, i)
        extra = [r for r in population if r["label"] == "local"]
        statuses = dict(Counter(r["status"] for r in population))
        out.append(
            dict(
                index=i,
                geometry=key["routes"]["side"],
                status=statuses,
                screened_full=sum(r["status"] == "screened" for r in full),
                peak_k=spread,
                endpoint_200=hi["endpoint"],
                selected=tested,
                missing_worst=[] if hi["endpoint"] in tested else [hi["endpoint"]],
                decreasing_spread=abs(spread[1] - spread[2])
                <= abs(spread[0] - spread[1]),
                convergence_qualified=False,
                max_flux_shift_k=max(
                    (abs(x["delta_k"]) for x in extra if "delta_k" in x), default=None
                ),
            )
        )
    return dict(
        source=identity(archive),
        engine=summary["engine"],
        inventory=dict(n),
        by_layout=out,
        observations=records,
        scope="Original 16 endpoint denominator for slices at 200 um. Local refinement and h=6 only at selected 500/250 endpoints. Fixed power stress, EP heat, zero bias and enable, no continuous thermal boundary, junction or production qualification.",
        mesh_qualified=False,
        qualified=False,
        measured=False,
        adopted=False,
    )


def audit(pkg, trials, previous, data, archive, *, scratch=None, controls=False):
    old, reconstructed = inputs(pkg, trials, previous, data, scratch=scratch)
    result = review(pkg, trials, old, reconstructed, archive)
    if controls:
        import mesh_controls_058 as tests

        result["negative_tests"] = tests.verify(
            pkg, trials, old, reconstructed, archive
        )
    return result


if __name__ == "__main__":
    from pathlib import Path
    from argparse import ArgumentParser

    p = ArgumentParser(description=__doc__)
    for k in ("package", "trials", "previous", "side", "fine", "summary"):
        p.add_argument(k, type=Path)
    p.add_argument("--collect", nargs=2, type=Path)
    p.add_argument("--scratch", type=Path)
    p.add_argument("--controls", action="store_true")
    args = p.parse_args()
    old, generated = inputs(
        args.package,
        args.trials,
        read(args.previous),
        read(args.side),
        scratch=args.scratch,
    )
    if args.collect:
        need(not args.fine.exists(), "protect existing archive")
        archive = collect(old, *args.collect)
        save(args.fine, archive)
    else:
        archive = read(args.fine)
    result = review(args.package, args.trials, old, generated, archive)
    if args.controls:
        import mesh_controls_058 as tests

        result["negative_tests"] = tests.verify(
            args.package, args.trials, old, generated, archive
        )
    save(args.summary, result)
    print(result["inventory"], result["by_layout"])
