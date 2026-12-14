"""Test-only second implementation of the current surface, via algebraic controlled sources."""

import oracle_025 as legacy
from robust_026 import *
from oracle_026 import work
import subprocess, numpy as np, tempfile


def channel(e):
    m = e["mpn"]
    tab = read(f"library/power/dynamic25/{m}.json")["curves"]
    fit = read(f"library/power/dynamic26/{m}.json")["output"]["rows"]
    z = e["id"]
    u = e["gate"]
    p = e["p"]
    s = e["n"]
    g = f"v({u},{s})"
    v = f"v({p},{s})"
    rows = []

    def b(name, expr):
        node = name + z
        rows.append(f"B{node} {node} 0 v={expr}")
        return f"v({node})"

    def pw(name, pts):
        return b(name, legacy.pwl(g, pts))

    x = [pw(k, tab[k]["fit"]) for k in ("id25", "id125", "r25", "r125")]
    t = (e["temp_c"] - 25) / 100
    i = b("lim", f"max(0,{x[0]}*{1 - t}+{x[1]}*{t})")
    rd = b("rd", f"({x[2]}*{1 - t}+{x[3]}*{t})*{0.001 * e['r_scale']}")
    y = b("pre", f"{i}*tanh({v}/sqrt(0.0036+pow({rd}*{i},2)))")
    a, sat, h = [
        pw("param" + str(j), [(r["vgs"], r["parameters"][j]) for r in fit])
        for j in range(3)
    ]
    r = b("fit", f"{rd}*{a}/max(1e-3,{x[2]})")
    k = b("blend", f"max(0,min(1,({g}-{fit[0]['vgs'] - 0.45})/.45))")
    w = b("weight", f"{k}*{k}*(3-2*{k})")
    # During DC Newton only, intermediate source nodes may still be zero.
    # Bounds are below all identified fits. No shunts or capacitance changes.
    r = f"max(1e-6,{r})"
    h = f"max(.25,{h})"
    sat = f"max(1,{sat})"
    r2 = b("rf", f"{r}*pow(1+pow(abs({v})/({r}*{sat}),{h}),1/{h})")
    rows.append(f"B{z} {p} {s} i={y}*(1-{w})+{w}*{v}/max(1e-6,{r2})+{v}*1e-10")
    return rows


def deck(d, scale, step):
    text = legacy.translate(
        dict(parts=[e for e in d["parts"] if e["type"] != "channel"])
    )
    eq = [l for e in d["parts"] if e["type"] == "channel" for l in channel(e)]
    text = (
        text.replace(".control", "\n".join(eq) + "\n.control")
        .replace("itl4=60", "itl4=240")
        .replace("0 0.2n", f"0 {step}n")
    )
    return (
        "\n".join(
            (
                l.replace(" v=", f" v={scale}*(") + ")"
                if l.startswith("Bq")
                else l.replace(" 0 1n", " 0 " + str(1000 // scale) + "p")
                if l.startswith("Cq")
                else l
            )
            for l in text.splitlines()
        )
        + "\n"
    )


def compare(args):
    scale, step, parts = args
    text = deck(parts, scale, step)
    f = O / f"oracle/worst-{scale}-{step}.cir"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(text.encode("ascii"))
    with tempfile.TemporaryDirectory() as td:
        out = subprocess.run(
            [Path(sys.argv[1]).resolve(), "-b", f.resolve()],
            cwd=td,
            capture_output=True,
            timeout=300,
        )
        path = Path(td) / "ref.dat"
        row = dict(scale=scale, step_ns=step, sha256=sha(f))
        if out.returncode or b"aborted" in out.stderr or not path.exists():
            row.update(failure=out.stderr.decode(errors="replace")[-700:])
        else:
            a = np.loadtxt(path)
            assert abs(a[-1, 0] - 1.95e-6) < 1e-13 and np.isfinite(a).all()
            row.update(work(a))
            row.update(id_a=max(a[:, 3]), gate_v=max(a[:, 2]))
        print(row, flush=True)
        return row


def worst():
    screen = read(C / "screen.json")
    i = screen["robust"]
    j = screen["trials"][i]["worst"]
    q = read(C / f"check/{i}-{j}.json")["trial"]["query"]
    a = run(q, strict=False)
    with ThreadPoolExecutor(4) as t:
        rows = list(
            t.map(
                compare,
                [
                    (scale, step, a["deck"])
                    for step in (0.2, 0.1, 0.05, 0.025)
                    for scale in (10, 1000)
                ],
            )
        )
    save(
        O / "oracle/worst.json",
        dict(
            engine=sha(EXE),
            key=a["key"],
            i=i,
            j=j,
            native=work(np.array(a["wave"])),
            reference=rows,
        ),
    )


if __name__ == "__main__":
    worst()
