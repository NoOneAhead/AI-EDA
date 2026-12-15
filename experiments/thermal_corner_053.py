"""Frozen additions to the controller heat screen. No change to package copper."""

from pathlib import Path
import argparse
from common_024 import read, run, save, sha
from contract_051 import need

SCENARIOS = ((200, 7, 1), (200, 7, 2), (200, 8, 1), (200, 9, 1))


def bind(query):
    # A numeric field such as h is absent from old replies. Rust echoes
    # basis verbatim, so tag each solve before execution, including copper.
    from hashlib import sha256
    from json import dumps

    c = query["conditions"]
    payload = dumps(query, sort_keys=True, separators=(",", ":"), allow_nan=False)
    token = sha256(payload.encode()).hexdigest()
    return dict(
        query, conditions=dict(c, basis=c["basis"] + " | request-sha256=" + token)
    )


def conditions(package):
    d = read(package / "design.json")
    r = read(package / "receipt.json")
    s = read(package / "source.json")
    need(
        d["key"] == r["board"] == s["key"]
        and d["routes"] == s["routes"]
        and sha(package / "design.json") == r["entries"]["design.json"]
        and sha(package / "source.json") == r["entries"]["source.json"],
        "heat package",
    )
    stress = max(
        s["physical"]["cases"], key=lambda row: sum(row["conditions"]["watts"].values())
    )
    c = stress["conditions"]
    for pitch, h, k in SCENARIOS:
        adjusted = dict(
            c, heat_model="slices", h_w_m2k=h, pitch_um=pitch, plane_refinement=k
        )
        yield (
            stress["id"],
            bind(
                dict(
                    op="rail_audit",
                    board=d["board"],
                    routes=d["routes"],
                    conditions=adjusted,
                )
            ),
        )


def audit(package, folder, engine):
    rows = []
    receipt = read(package / "receipt.json")
    for i, (name, q) in enumerate(conditions(package)):
        job = folder / str(i)
        f = job / "answer.json"
        r = read(f)
        c = q["conditions"]
        need(
            read(job / "request.json") == q
            and r["board"] == receipt["board"]
            and r["converged"]
            and r["pitch_um"] == c["pitch_um"]
            and r.get("plane_refinement", 1) == c["plane_refinement"]
            and abs(r["balance_w"]) < 1e-5
            and r["heat_model"] == c["heat_model"]
            and not r["measured"]
            and not r["qualified"],
            "temperature domain or energy balance",
        )
        from check_mcu_export_053 import check_answer

        check_answer(q, r, receipt["board"])
        delta = c["max_rise_c"] - r["max_rise_k"]
        need(
            abs(delta - r["thermal_margin_k"]) < 1e-6
            and (delta >= 0 or r["ok"] is False)
            and c["max_rise_c"] > 0
            and abs(c["ambient_c"] + r["max_rise_k"] - r["hotspot"][2]) < 1e-6,
            "thermal margin",
        )
        rows.append(
            dict(
                sha256=sha(f),
                request=sha(job / "request.json"),
                case=name,
                ambient_c=c["ambient_c"],
                h_w_m2k=c["h_w_m2k"],
                pitch_um=c["pitch_um"],
                refine=c["plane_refinement"],
                balance_w=r["balance_w"],
                hotspot=r["hotspot"],
                rise_k=r["max_rise_k"],
                margin_k=delta,
                status="FAIL" if delta < 0 else "within_model",
            )
        )
    return dict(
        board=receipt["board"],
        revision=receipt["revision"],
        engine=engine,
        receipt=sha(package / "receipt.json"),
        rows=rows,
        minimum_margin_k=min(x["margin_k"] for x in rows),
        scope="Extra boundary sensitivities, not guaranteed airflow or junction temperatures. Negative margins are retained.",
        production=None,
        measured=False,
        qualified=False,
    )


def compare_export(package, folder, engine, *, execute_with=None):
    """Hold supply currents and geometry fixed, vary only the static heat allocation."""
    from mcu_export_053 import generate
    from check_mcu_export_053 import mutations, check_answer

    src = read(package / "source.json")
    design = read(package / "design.json")
    pairs = []
    for i, (pitch, h, k) in enumerate(SCENARIOS):
        base, alt, evidence = generate(src, design, h, pitch, k)
        base, alt = bind(base), bind(alt)
        job = folder / str(i)
        child = job / "export"
        need(base == read(job / "request.json"), "different stress baseline")
        if execute_with is not None:
            need(
                not child.exists() and sha(execute_with) == engine,
                "fresh paired output",
            )
            save(child / "request.json", alt)
            save(child / "answer.json", run(alt, exe=execute_with, strict=False))
        need(alt == read(child / "request.json"), "different heat allocation")

        def result(path, request, mode):
            return dict(
                mode=mode,
                request_sha256=sha(path / "request.json"),
                answer_sha256=sha(path / "answer.json"),
                **check_answer(request, read(path / "answer.json"), src["key"]),
            )

        before = result(job, base, "original")
        after = result(child, alt, "CMOS_high_export")
        need(
            base["routes"] == alt["routes"] == design["routes"]
            and base["conditions"]["loads"] == alt["conditions"]["loads"],
            "changed load or copper in static export comparison",
        )
        # The solver updates copper resistivity at each local temperature.
        # check_answer independently recomputes the two I * (dV+ + dV-) sums.
        pairs.append(
            dict(
                original=before,
                conditional=after,
                evidence=evidence,
                copper_delta_w=after["copper_w"] - before["copper_w"],
            )
        )
    return dict(
        engine=engine,
        receipt=sha(package / "receipt.json"),
        pairs=pairs,
        rejected=mutations(src, design),
        qualified=False,
        measured=False,
        scope="Same copper and currents. Conditional allocation only. Preserve original pressure.",
    )


def execute(package, folder, exe):
    need(not folder.exists() and __debug__, "fresh thermal output")
    for n, (_, query) in enumerate(conditions(package)):
        work = folder / str(n)
        save(work / "request.json", query)
        r = run(query, exe=exe, strict=False)
        save(work / "answer.json", r)
        print(n, r.get("max_rise_k"), r.get("thermal_margin_k"), flush=True)
    save(folder / "summary.json", audit(package, folder, sha(exe)))
    save(
        folder / "export.json",
        compare_export(package, folder, sha(exe), execute_with=exe),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--exe", type=Path, required=True)
    args = p.parse_args()
    execute(args.package, args.out, args.exe.resolve())
