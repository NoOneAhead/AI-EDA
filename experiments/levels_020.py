"""Input/temperature envelope and cascaded 24 V -> separate 5 V acquisition boards."""

import copy
from itertools import product

from cluster_020 import BASE
from common_020 import EXE, OLD, OUT, digest, read, save, solve
from scipy.integrate import quad
from scipy.optimize import brentq

BUCK = OUT / "supplies/p06"
FAMILY = OLD.parent / "v0.17.0"


def crosscheck(s, u, v, current):
    # Solve periodic current by shooting the turn-on duration (DCM) or valley current (CCM).
    t = 1 / s["hz"]
    up = (v - u) / s["l_h"]
    dn = u / s["l_h"]

    def wave(on, zero):
        peak = zero + on * up
        return lambda x: zero + x * up if x < on else max(0.0, peak - (x - on) * dn)

    def avg(on, zero):
        return (
            quad(
                wave(on, zero),
                0,
                t,
                points=[on, min(t, on + (zero + up * on) / dn)],
                epsabs=1e-18,
            )[0]
            / t
        )

    on = brentq(lambda z: z * up - (t - z) * dn, 0, t, xtol=1e-21)
    zero = 0.0
    if avg(on, 0) > current:
        on = brentq(lambda z: avg(z, 0) - current, 0, on, xtol=1e-21)
    else:
        zero = brentq(lambda z: avg(on, z) - current, 0, 2 * current)
    w = wave(on, zero)
    peak = w(on)
    stop = min(t, on + peak / dn)
    rms = (
        quad(lambda x: w(x) ** 2, 0, t, points=[on, stop], epsabs=1e-18)[0] / t
    ) ** 0.5
    charge = quad(
        lambda x: max(0, w(x) - current),
        0,
        t,
        points=[(current - zero) / up, on, on + (peak - current) / dn],
        epsabs=1e-18,
    )[0]
    return dict(
        peak_a=peak,
        rms_a=rms,
        ripple_pp_v=charge / s["c_f"] + (peak - zero) * s["esr_ohm"],
        duty=on / t,
    )


def power(amps, vin=24, ambient=30):
    q = read(BUCK / "request.json")
    q.update(ambient_c=ambient, field=False)
    t = q["tree"]
    t["vin_v"] = vin
    t["loads"][0]["amps"] = amps
    r = solve(q, BUCK / "source.board")
    m = r["metrics"]
    a = r["tree"]["items"]["U1"]
    b = r["tree"]["items"]["load"]
    e = a["state"]
    ref = crosscheck(t["stages"][0], a["out_v"], vin, a["output_a"])
    err = max(abs(e["metrics"][k] - u) for k, u in ref.items())
    p = r["tree"]["metrics"]["input_w"]
    row = dict(
        amps=amps,
        vin_v=vin,
        ambient_c=ambient,
        mode=e["mode"],
        reference=ref,
        max_abs=err,
        terminal_v=b["terminal_v"],
        input_w=p,
        efficiency=m["external_w"] / p,
        balance_w=p - m["external_w"] - m["heat_w"],
        metrics=m,
        switching=e["metrics"],
        terms=e["terms_w"],
        trace=r["trace"],
        numeric=r["numeric"],
        status=r["status"],
    )
    return row


def cascade(boards):
    inputs = []
    for k in boards:
        f = FAMILY / k / "system.board"
        q = solve(dict(op="profile", mode="peak"), f)
        inputs.append((k, f, q, solve(dict(q, op="tree"))["metrics"]["input_a"]))
    supply = power(sum(i for _, _, _, i in inputs))
    p = supply["input_w"]
    out = supply["metrics"]["external_w"]
    rows = {}
    use = 0.0
    for k, f, q, i in inputs:
        # Preserve the 5 V catalogue operating point as provenance, recompute the rail.
        assert 4.75 < supply["terminal_v"] < 5.25
        t = copy.deepcopy(q)
        t["vin_v"] = supply["terminal_v"]
        r = solve(dict(BASE, tree=t, field=True), f)
        assert r["numeric"]["converged"]
        save(OUT / f"cascade/{'-'.join(boards)}/{k}.json", r)
        a = r["tree"]["items"]
        ref = a["V1"]
        rails = sum(v.get("local_w", 0) for v in a.values() if v["kind"] == "load")
        leaves = sum(
            v["in_v"] * v["input_a"] for v in a.values() if v["kind"] == "load"
        )
        use += leaves
        rows[k] = dict(
            board=digest(f),
            input_a=i,
            metrics=r["metrics"],
            ldo_w=a["U2"]["local_w"],
            reference_w=ref["local_w"],
            reference_in_v=ref["terminal_v"],
            reference_rail_v=ref["out_v"],
            reference_max_drop_v=max(
                (v["drop_v"] for v in a.values() if v["parent"] == "V1"), default=None
            ),
            leaf_nominal_w=leaves,
            leaf_local_w=rails,
            source=t["source"],
            hotspot=r["critical"]["temperature"],
        )
    total = sum(v["metrics"]["heat_w"] for v in rows.values())
    return dict(
        buck=supply,
        consumers=rows,
        heat_w=total + supply["metrics"]["heat_w"],
        balance_w=out - total,
        input_w=p,
        leaf_nominal_w=use,
        efficiency_to_rails=use / p,
    )


def main():
    rows = []
    for v, i, a in product([18, 24, 30], [0.1, 0.5, 1, 1.2], [-10, 25, 50]):
        row = power(i, v, a)
        print(v, i, a, row["max_abs"], row["status"], flush=True)
        rows.append(row)
    save(
        OUT / "supplies/envelope.json",
        dict(
            engine=digest(EXE),
            rows=rows,
            scope="Independent scalar shooting and current/charge quadrature for ideal fixed-frequency triangles. 1.2 A sustained stress screen, not approved duty. PFM and loop unknown.",
        ),
    )
    parts = [cascade([k]) for k in ["4ch", "8ch"]]
    shared = cascade(["4ch", "8ch"])
    compare = {}
    for name, variants in [("shared", [shared]), ("grouped", parts)]:
        watts = sum(x["input_w"] for x in variants)
        compare[name] = dict(
            input_w=watts,
            efficiency_to_rails=sum(x["leaf_nominal_w"] for x in variants) / watts,
            balance_w=sum(x["balance_w"] for x in variants),
            variants=variants,
        )
    save(
        OUT / "cascade/comparison.json",
        dict(
            engine=digest(EXE),
            cases=compare,
            interface="BUCK.J2.1 and .2 -> each board J1.1 and .2, zero harness impedance, spatially separate thermal boundaries. VIN only at buck. No shared PCB coordinates.",
            noise="Ideal rail ripple only. DCM at fixed frequency. PFM, reference accuracy, loop, PSRR, mutual EMI and cable transients unknown.",
            authorization="Protected industrial variant blocked",
        ),
    )
    print([(n, v["input_w"], v["balance_w"]) for n, v in compare.items()])


if __name__ == "__main__":
    main()
