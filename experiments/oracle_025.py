"""Development-only independent integration. No invocation from the product."""

from common_024 import read, save, run, Path, sha
import numpy as np
import subprocess
import os
import tempfile
import sys

OUT = Path(os.getenv("POWER25_OUT", "output/v0.25.0"))
SRC = Path("examples/pulse25")


def pwl(z, points):
    x, y = np.array(points).T
    pts = [(x[0] - 100, y[0])] + list(points) + [(x[-1] + 100, y[-1])]
    return "pwl(" + z + "," + ",".join(f"{a:.13g},{b:.13g}" for a, b in pts) + ")"


def translate(d):
    rows = [
        "offline independent DPT comparison",
        ".options reltol=1e-5 abstol=1e-9 vntol=1e-7 method=gear maxord=2 itl4=60",
    ]
    for e in d["parts"]:
        k = e["type"]
        id = e["id"]
        if k == "K":
            rows.append(f"K{id} L{e['a']} L{e['b']} {e['value']}")
            continue
        p, n = e["p"], e["n"]
        pair = p + " " + n
        v = f"v({p},{n})"

        def current(x):
            rows.append(f"B{id} {pair} i={x}")

        def charge(x):
            # Drive a 1 nF capacitor with Q in nC. Reflect its current onto the two physical terminals.
            rows.extend(
                [
                    f"Bq{id} q{id} 0 v={x}",
                    f"Vq{id} q{id} c{id} 0",
                    f"Cq{id} c{id} 0 1n",
                    f"Fq{id} {pair} Vq{id} 1",
                ]
            )

        if k in ("V", "R", "L", "C"):
            rows.append(f"{k}{id} {pair} {e['value']}")
        elif k == "drive":
            wave = " ".join(f"{x} {y}" for x, y in e["pwl"])
            rows.append(f"Vcmd{id} cmd{id} 0 pwl({wave})")
            current(f"v(cmd{id})*{e['limit_a']}*tanh({v}/{e['limit_a'] * e['ohm']})")
        elif k == "body":
            y = f"(({v}-{e['knee_v']})/0.018)"
            expr = f"(max({y},0)+ln(1+exp(-abs({y}))))*{0.018 / e['rd_ohm']}"
            current(expr)
            if e["tau_s"]:
                charge(expr + "*" + str(1e9 * e["tau_s"]))
        elif k == "channel":
            table = read("library/power/dynamic25/" + e["mpn"] + ".json")["curves"]
            assert e["temp_c"] == 25 and e["r_scale"] == 1
            g = f"v({e['gate']},{n})"
            for name, curve in [("lim", "id25"), ("rd", "r25")]:
                rows.append(
                    f"B{name}{id} {name}{id} 0 v=" + pwl(g, table[curve]["fit"])
                )
            current(
                f"v(lim{id})*tanh({v}/sqrt(0.0036+pow(0.001*v(rd{id})*v(lim{id}),2)))+{v}*1e-10"
            )
        elif k == "CQ":
            # Independently integrate piecewise linear dQ/dV using a truncated power basis.
            x, c = np.array(e["cv"]).T
            slopes = np.diff(c) * 1e9 / np.diff(x)
            expr = [f"{c[0] * 1e9:.15g}*{v}"]
            for b, w in zip(x, np.diff(np.r_[0.0, slopes, 0.0])):
                if abs(w) > 1e-12:
                    expr.append(f"+({w * 0.5:.15g})*pow(max(0,{v}-{b:.13g}),2)")
            charge("".join(expr))
        else:
            raise ValueError(k)
    rows += [
        ".control",
        "set wr_singlescale",
        "set numdgt=15",
        "tran 0.05n 1.95u 0 0.2n",
        "wrdata ref.dat v(d,s) v(g,s) i(Vdrain) i(Llo_gate) v(sw) i(Lload) v(hg,sw) i(Vhi_recovery)",
        "quit",
        ".endc",
        ".end",
    ]
    return "\n".join(rows) + "\n"


def comparison(oracle, key):
    q = read(SRC / (key + ".json"))
    assert q["stop_s"] == 1.95e-6 and q["temp_c"] == 25
    ans = run(dict(q, detail=True, rtol=0.0005, atol=0.00005, max_steps=175000))
    native = np.array(ans["wave"])
    text = translate(ans["deck"])
    # Keep the failed unregularized comparison as evidence. The external
    # oracle alone can use explicit high-resistance shunts, never the product.
    shunt = os.getenv("ORACLE_SHUNT")
    if shunt:
        assert float(shunt) >= 1e12
        text = text.replace("itl4=60", "itl4=160 rshunt=" + shunt)
        key = key + "-r" + shunt
    # A different unit for the auxiliary variable is algebraically neutral.
    # I = (1 nF / s) d(s * Q_nC)/dt. Physical parts are unchanged.
    scale = int(os.getenv("ORACLE_SCALE", "1"))
    if scale != 1:
        assert scale in (10, 100, 1000) and not shunt
        text = (
            "\n".join(
                (
                    line.replace(" v=", f" v={scale}*(") + ")"
                    if line.startswith("Bq")
                    else line.replace(" 0 1n", " 0 " + str(1000 // scale) + "p")
                    if line.startswith("Cq")
                    else line
                )
                for line in text.splitlines()
            )
            + "\n"
        )
        key += f"-s{scale}"
    dest = OUT / "oracle"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / (key + ".cir")).write_bytes(text.encode("ascii"))
    with tempfile.TemporaryDirectory() as td:
        path = Path(td)
        (path / "run.cir").write_bytes(text.encode("ascii"))
        p = subprocess.run(
            [oracle, "-b", "run.cir"], cwd=td, capture_output=True, timeout=240
        )
        if p.returncode or b"aborted" in p.stderr or not (path / "ref.dat").exists():
            save(
                dest / (key + "-failure.json"),
                dict(
                    status="failed",
                    stderr=p.stderr.decode(errors="replace"),
                    exit=p.returncode,
                ),
            )
            raise RuntimeError(
                (p.returncode, p.stderr[:450], p.stderr[-240:], p.stdout[-180:])
            )
        x = np.loadtxt(path / "ref.dat")
    assert abs(x[-1, 0] - q["stop_s"]) < 1e-13 and np.all(np.isfinite(x))
    np.save(dest / (key + ".npy"), x, allow_pickle=False)
    columns = []
    for j in range(1, 9):
        y = native[:, j]
        z = x[:, j]
        t = np.linspace(0, q["stop_s"], 50001)
        diff = np.interp(t, native[:, 0], y) - np.interp(t, x[:, 0], z)
        columns.append(
            dict(
                name=ans["columns"][j],
                native_max=y.max(),
                oracle_max=z.max(),
                rms=np.sqrt(np.mean(diff**2)),
                max_abs=max(abs(diff)),
            )
        )

    def work(a, lo, hi):
        t = a[:, 0]
        u = np.r_[lo, t[(t > lo) & (t < hi)], hi]
        return np.trapezoid(np.interp(u, t, a[:, 1]) * np.interp(u, t, a[:, 3]), u)

    out = dict(
        aux_scale=scale,
        shunt_ohm=shunt,
        oracle=next(
            s
            for s in subprocess.check_output([oracle, "-v"], text=True).splitlines()
            if "ngspice-" in s
        ),
        steps=len(x),
        native=len(native),
        columns=columns,
        work=[
            [work(a, lo, hi) for a in [native, x]]
            for lo, hi in zip(q["pulse_s"][1:3], q["pulse_s"][2:])
        ],
        deck_sha=sha(dest / (key + ".cir")),
        scope="Independent Gear integration of same reduced constitutive laws, not device validation.",
    )
    save(dest / (key + ".json"), out)
    print(key, len(x), columns[0], out["work"])


if __name__ == "__main__":
    for key in sys.argv[2:] or ["B", "C"]:
        comparison(Path(sys.argv[1]).resolve(), key)
