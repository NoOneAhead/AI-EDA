"""M05 post-check. Read one baseline and the .58 same-copper terminal sweep."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from pathlib import Path
from math import fsum
import json

from common_024 import save, sha, enc
from bank_pressure.selection import identity
from thermal_gate_055 import read, sample
from thermal_corner_053 import bind
import bank_heat_057 as heat
import verify_side_058 as gate
import mesh_heat_058 as mesh
import flux_057 as flux
import film_058 as film
from film_058 import need


def envelope(src, conditions, area, case):
    accounting = film.ledger(src["supply_audit"], conditions)
    return dict(
        case=case,
        **accounting,
        cooling={
            str(h): film.budget(
                area, accounting["device_heat_w"], h, conditions["max_rise_c"]
            )
            for h in (6, 7)
        },
    )


def support(src, b, c):
    pins = film.sources(b, c["watts"])
    io = src["supply_audit"]["supply_groups"]["outputs"]
    injection = []
    for row in io:
        pair = [row["feed_sample"], row["return"]]
        amps = fsum(t["amps"] for t in c["loads"] if t["sink"] == pair)
        if amps > 0:
            injection.append(dict(pair=pair, signal=row["signal"], amps=amps))
    return dict(
        pins=pins,
        io_test_legs=injection,
        device_totals_w={
            id: fsum(v["power_w"] for k, v in pins.items() if k.rsplit(".", 1)[0] == id)
            for id in sorted({k.rsplit(".", 1)[0] for k in pins})
        },
    )


def record(reply, q, key, area, model, label, endpoint=None):
    c = q["conditions"]
    report = film.check(q, reply, key, area)
    return dict(
        label=label,
        model=model,
        endpoint=endpoint,
        pitch_um=c["pitch_um"],
        h=c["h_w_m2k"],
        request=identity(q),
        answer=identity(reply),
        **report,
    )


def baseline(pkg, physical):
    src, receipt, peak = flux.source(pkg)
    area = film.surface(src["board"], src["routes"])
    rows = []
    ref = read(physical / "mesh.json")
    flow = read(physical / "transport.json")
    need(
        all(
            m["revision"] == receipt["revision"]
            and m["board"] == src["key"]
            and m["routes_sha256"] == identity(src["routes"])
            and m["stress"] == peak["id"]
            and m["qualified"] is False
            and m["measured"] is False
            for m in (ref, flow)
        )
        and ref["engine"] == flow["engine"],
        "baseline manifest",
    )
    for (pitch, h), a, b in zip(flux.CASES, ref["data"], flow["data"], strict=True):
        pilot, q = flux.requests(src, peak, pitch, h)
        name = f"{pitch}-{h}.json"
        f0 = physical / "fine" / name
        f1 = physical / "flux" / name
        need(
            sha256(enc(pilot)).hexdigest()
            == a["request_sha256"]
            == b["pilot_request_sha256"]
            and sha256(enc(q)).hexdigest() == b["request_sha256"]
            and a["answer_sha256"] == b["pilot_sha256"] == sha(f0)
            and b["answer_sha256"] == sha(f1),
            "baseline transport",
        )
        old, ans = read(f0), read(f1)
        for z, r, model in [(pilot, old, "refined"), (q, ans, "flux")]:
            sample(
                src["board"],
                src["key"],
                z["conditions"],
                r,
                subcell=r["refined"]["hotspot_region_um"],
            )
            rows.append(record(r, z, src["key"], area, model, "baseline"))
    c = peak["conditions"]
    return dict(
        revision=receipt["revision"],
        engine=ref["engine"],
        board=src["key"],
        route=identity(src["routes"]),
        area=area,
        stress=peak["id"],
        support=support(src, src["board"], c),
        demand=[
            envelope(src, r["conditions"], area, r["id"])
            for r in src["physical"]["cases"]
        ],
        samples=rows,
    )


def arm_inputs(pkg, trials, previous, additional, responses, side):
    stamps, _, extra, fine = gate.load(pkg, trials, previous, additional, responses)
    status = read(side / "verification.json")
    need(
        status["schema"] == "SideVerification/1"
        and status["replay_ok"] is True
        and all(status["inputs"][k] == v for k, v in stamps.items())
        and status["qualified"] is False
        and all(
            sha(side / name) == status["outputs"][name]
            for name in ("thermal.json", "geometry.json", "fine.json")
        ),
        "side provenance",
    )
    geoms = read(side / "geometry.json")
    summary = read(side / "thermal.json")
    wires = [g["routes"]["side"] for g in geoms["rows"]]
    need(
        len(wires) == 4
        and all(
            summary[k] == geoms[k] == v
            for k, v in {
                "source": stamps["source"],
                "trials": stamps["trials"],
                "archive": identity(extra),
            }.items()
        ),
        "copper provenance",
    )
    for i, (m, g, r) in enumerate(
        zip(summary["rows"], geoms["rows"], wires, strict=True)
    ):
        need(
            m["index"] == g["index"] == i
            and m["trial"] == g["trial"]
            and m["board"] == g["board"]
            and identity(r) == m["routes"]["side"] == g["sha256"]["side"],
            "row provenance",
        )
    return extra, fine, summary, wires


def stress_rows(src, t, book, rows, wires, extra):
    for pitch in (500, 250):
        entries = extra["responses"][str(pitch)]["side"]
        need(len(entries) == 64, "contact sweep")
        for n, m, z in heat.generate(src, t, book, dict(pitch=pitch)):
            i, k = divmod(n, 16)
            pair = entries[n]
            ans = pair["answer"]
            text = ans["basis"].split(" | request-sha256=")[0]
            q = bind(
                dict(z, conditions=dict(z["conditions"], basis=text), routes=wires[i])
            )
            need(
                m["layout"] == i and m["index"] == k and identity(q) == pair["request"],
                "coarse basis",
            )
            item = rows[i]
            need(m["key"] == item["board"], "coarse board")
            proof = record(ans, q, item["board"], item["area"], "slices", "stored", k)
            need(
                abs(
                    proof["total_w"]
                    - proof["copper_w"]
                    - fsum(item["support"]["device_totals_w"].values())
                )
                < 1e-8,
                "contact power",
            )
            item["samples"].append(proof)


def verify(pkg, trials, previous, additional, responses, side, physical):
    extra, fine, summary, wires = arm_inputs(
        pkg, trials, previous, additional, responses, side
    )
    src, obj, book = heat.inputs(pkg, trials)
    parent = baseline(pkg, physical)
    rows = []
    cases = [r["id"] for r in src["physical"]["cases"]] + ["domain_pressure"]
    for t, r, wire, info in zip(
        obj["alternatives"], obj["layout"], wires, summary["rows"], strict=True
    ):
        access = r["repair"]["access"]
        b = access["board"]
        area = film.surface(b, wire)
        need(
            access["key"] == info["board"] and identity(t) == info["trial"],
            "trial provenance",
        )
        profiles = {}
        for name in cases:
            samples = list(
                heat.requests(src, t, r, book, dict(heat.DEFAULT, case=name))
            )
            cfg = samples[0][1]["conditions"]
            need(
                len(samples) == 16
                and all(z["conditions"]["watts"] == cfg["watts"] for m, z in samples),
                "terminal duty",
            )
            profiles[name] = cfg
        case = heat.DEFAULT["case"]
        rows.append(
            dict(
                trial=identity(t),
                route=identity(wire),
                board=access["key"],
                area=area,
                stress=case,
                support=support(src, b, profiles[case]),
                demand=[envelope(src, c, area, n) for n, c in profiles.items()],
                samples=[],
            )
        )
    stress_rows(src, obj, book, rows, wires, extra)
    seen = Counter()
    proof = {x["request"]: x for x in read(side / "fine.json")["observations"]}
    for label, i, k, spec, meta, q in mesh.jobs(pkg, trials, extra, summary, wires):
        pair = fine["responses"][label][seen[label]]
        seen[label] += 1
        ans = pair["answer"]
        key = identity(q)
        row = rows[i]
        need(
            key == pair["request"]
            and proof[key]["answer"] == identity(ans)
            and meta["key"] == row["board"]
            and proof[key]["layout"] == i
            and proof[key]["endpoint"] == k
            and spec
            == (
                q["conditions"]["pitch_um"],
                q["conditions"]["h_w_m2k"],
                proof[key]["model"],
            ),
            "fine basis",
        )
        row["samples"].append(
            record(ans, q, row["board"], row["area"], spec[2], label, k)
        )
    need(
        seen == {"local": 28, "full": 64}
        and len(proof) == sum(seen.values())
        and all(len(r["samples"]) == 55 for r in rows),
        "contact count",
    )
    all_cases = [a for r in [parent, *rows] for a in r["samples"]]
    flags = Counter()
    for r in [parent, *rows]:
        groups = {}
        for a in r["samples"]:
            key = f"{a['pitch_um']}/{a['h']}/{a['model']}"
            group = groups.setdefault(
                key, dict(center=Counter(), overlap=Counter(), screens=Counter())
            )
            group["center"][",".join(a["center_hits"]) or "none"] += 1
            group["overlap"][",".join(a["cell_hits"]) or "none"] += 1
            group["screens"][a["status"]] += 1
            flags[a["status"]] += 1
        r["by_mesh"] = groups
    missing = [
        n
        for n, v in src["supply_audit"]["demand"]["rails"].items()
        if v["upper_ma"] is None or v["missing"]
    ]
    unresolved = sorted(
        {
            net
            for t in obj["alternatives"]
            for net, r in t["power_banks"].items()
            if r["operating_max_ma"] is None or r["old_unresolved_contacts"]
        }
    )
    return dict(
        schema="FilmReview/1",
        verification_sha256=sha(side / "verification.json"),
        parent=parent,
        alternatives=rows,
        samples=len(all_cases),
        screens=flags,
        missing_current_bounds=dict(original=missing, alternatives=unresolved),
        max_reported_abs_balance_w=max(x["reported_abs_balance_w"] for x in all_cases),
        max_work_gap_w=max(x["terminal_work_gap_w"] for x in all_cases),
        limits=film.coverage(src["source"], all_cases, missing, unresolved),
        scope="Diagnostic only. Operating current bounds and calibrated package contact and ambient models are outside these inputs. Terminal work and area floor are recomputed, sink residual is reported from the archive. Body shadows are an adiabatic sensitivity only. No package, junction, production or measurement evidence.",
        qualified=False,
        measured=False,
        adopted=False,
    )


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    for k in (
        "pkg",
        "trials",
        "previous",
        "additional",
        "responses",
        "side",
        "physical",
        "out",
    ):
        p.add_argument(k, type=Path)
    args = vars(p.parse_args())
    out = args.pop("out")
    report = verify(**args)
    save(out, report)
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "samples",
                    "screens",
                    "max_work_gap_w",
                    "max_reported_abs_balance_w",
                    "qualified",
                )
            }
        )
    )
