"""Unqualified operating-point screens, mesh sensitivity, domain migration and independent faults."""

from common_024 import run, OUT, read, save, SRC, sha, EXE, env, power, Path
from cam_024 import audit
from legs_024 import part
from tempfile import TemporaryDirectory
from shutil import copytree
from itertools import product


def migration():
    q = power(
        Path("examples/coupon6.board").read_text(),
        conditions=env([("G1.1", "G2.1", 1), ("G2.2", "G1.2", 1)]),
    )
    configs = {"coupon6": q}
    for k in "ABCDEF":
        configs["route23-" + k] = dict(
            op="power_board", board=read(f"examples/route23/{k}.json")["board"]
        )
    results = {}
    for k, z in configs.items():
        with TemporaryDirectory() as temp:
            path = Path(temp) / "out"
            a = run(dict(z, detail=False), path, strict=False)
            if a.get("ok"):
                try:
                    a["audit"] = audit(path)
                except Exception as e:
                    a["audit"] = dict(status="failed", error=repr(e))
            print(
                k,
                a.get("ok"),
                a.get("error"),
                a.get("audit", {}).get("status"),
                flush=True,
            )
            results[k] = a
    save(OUT / "migration.json", results)
    assert results["coupon6"]["audit"]["status"] == "consistent"


def faults():
    rows = []
    for mode in [
        "extra-drill",
        "missing-drill",
        "missing-copper",
        "reversed-polarity",
        "open-contour",
        "bad-digest",
    ]:
        with TemporaryDirectory() as t:
            d = Path(t) / "test"
            copytree(OUT / "C/cam", d)
            f = next(d.glob("*.drl")) if "drill" in mode else d / "L1.gbr"
            rows0 = f.read_text().splitlines()
            for i, s in enumerate(rows0):
                if s.startswith("X"):
                    if mode == "extra-drill":
                        rows0.insert(i, s)
                    if mode == "missing-drill":
                        del rows0[i]
                    if mode == "missing-copper":
                        rows0 = rows0[:5] + ["M02*"]
                    if mode == "open-contour":
                        rows0[i] = s.replace("D02", "D01")
                    if mode == "reversed-polarity":
                        rows0 = [r.replace("LPD", "LPC") for r in rows0]
                    if mode == "bad-digest":
                        rows0.append("")
                    break
            f.write_bytes(("\n".join(rows0) + "\n").encode())
            if mode != "bad-digest":
                v = read(d / "manifest.json")
                v["sha256"][f.name] = sha(f)
                save(d / "manifest.json", v)
            try:
                audit(d)
            except (AssertionError, ValueError):
                rows.append(mode)
            else:
                raise RuntimeError(mode)
    save(OUT / "faults.json", dict(rejected=rows, rehash_except="bad-digest"))


def study():
    z = read(SRC / "C.json")
    rows = []
    for h, g in [(1600, 1400), (1300, 1200), (900, 900), (700, 800)]:
        q = dict(z, conditions=dict(z["conditions"], h_um=h, thermal_um=g))
        a = run(q)
        b = a["results"][0]
        assert a["revision"] == read(OUT / "C/report.json")["revision"]
        rows.append(
            dict(
                h=h,
                thermal=g,
                metrics=b["metrics"],
                numeric=b["numeric"],
                sharing=b["sharing"],
            )
        )
    save(OUT / "C/sensitivity.json", dict(engine=sha(EXE), rows=rows))


def industrial():
    board = read(SRC / "E.json")["board"]
    components = {x["id"]: x for x in board["parts"]}
    assert (
        components["U3"]["bind"]["5"] == "VB"
        and components["U3"]["bind"]["6"] == "LOOP"
    )
    assert components["U6"]["bind"] == dict(zip("12345", "OV GND VB TH V33".split()))

    def r(key):
        x = components["R" + str(key)]["mpn"].split("_")[1]
        return float(x[:-1]) * (1000 if x[-1] == "k" else 1)

    def divider(v, hi, lo):
        return v * r(lo) / (r(hi) + r(lo))

    th = divider(3.3, 13, 14)
    rows = []
    for bus, vin, ma in product(
        [18, 24, 27.225, 30, 40], [0, 5, 10, 12], [4, 12, 20, 24]
    ):
        vb = divider(bus, 10, 11)
        ai = divider(vin, 1, 9)
        cs = ma / 1000 * r(12)
        rows.append(
            dict(
                bus_v=bus,
                analog_v=vin,
                loop_ma=ma,
                vb=vb,
                lp_v=ai,
                loop_v=cs,
                shunt_w=cs * ma / 1000,
                ov="at_threshold"
                if abs(vb - th) < 1e-8
                else "high"
                if vb > th
                else "low",
                rail_screen="outside" if max(vb, ai, cs) > 3.3 else "inside",
            )
        )
    assert any(v["ov"] == "high" and v["rail_screen"] == "outside" for v in rows)
    assert abs(th / divider(1, 10, 11) - 27.225) < 1e-9
    save(
        OUT / "E/ratings.json",
        dict(
            reference_v=th,
            threshold_v=th / divider(1, 10, 11),
            rows=rows,
            limits="Nominal passive DC only. Rail test is necessary but insufficient. No input surge clamp, PGA range, hysteresis, offset, isolation or response-time claim.",
            qualified=False,
        ),
    )
    amp = part("INA180A1IDBVR")
    rs = part("WSL2512R0100FEA")
    driver = part("UCC27211ADRMR")
    levels = []
    for i in [-3, 0, 1.5, 3, 6]:
        signal = amp["gain"] * rs["r_ohm"] * i
        levels.append(
            dict(
                amps=i,
                shunt_w=i * i * rs["r_ohm"],
                ideal_v=signal,
                positive_output=0 < signal < 5,
            )
        )
    for k in "CDF":
        a = read(OUT / k / "report.json")
        declared = a["conditions"]["switching"]
        s = a["summary"]
        assert all(v["junction_c"] is None for v in s["switches"].values())
        total = sum(v["subtotal_w"] for v in s["switches"].values())
        assert (
            abs(
                sum(v for k, v in s["loss_w"].items() if k.startswith(("Q", "U")))
                - total
            )
            < 1e-9
        )
        checks = []
        for ref, v in declared.items():
            m = part(v["mpn"])
            assert 0 < v["bus_v"] < m["max_v"]
            assert driver["vdd_v"][0] <= v["gate_v"] <= driver["vdd_v"][1]
            checks.append(
                dict(
                    part=ref,
                    mpn=v["mpn"],
                    static_bus_v=v["bus_v"],
                    headroom_v=m["max_v"] - v["bus_v"],
                    assumed_driver_rail_v=v["gate_v"],
                    missing=s["switches"][ref]["missing"],
                )
            )
        save(
            OUT / k / "ratings.json",
            dict(
                checks=checks,
                sense=levels,
                switch_and_gate_w=total,
                qualified=False,
                blockers=[
                    "negative current clips without offset",
                    "two-terminal shunt, shared return, no separate Kelvin verification",
                    "24 V bus transient, switching energy, SOA, Cboot effective charge, device temperatures and connector ratings not qualified",
                    "period averaged device terms and DC conductor snapshot are different time bases",
                ],
            ),
        )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires assertions")
    industrial()
    faults()
    study()
    migration()
