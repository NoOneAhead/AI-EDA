"""Development-only independent Gear integration. No change to any electrical element."""

from pathlib import Path
from common_024 import read, save, sha, run
import numpy as np, sys, subprocess, tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT = Path("output/v0.26.0/oracle")
OLD = Path("output/v0.25.0")


def work(a):
    t = a[:, 0]
    u = np.r_[1.3e-6, t[(t > 1.3e-6) & (t < 1.46e-6)], 1.46e-6]
    v, i = (np.interp(u, t, a[:, j]) for j in (1, 3))
    return dict(
        steps=len(t),
        peak_v=max(a[:, 1]),
        work_nj=np.trapezoid(v * i, u) * 1e9,
        exact_linear_nj=(
            np.trapezoid(v * i, u) - np.sum(np.diff(v) * np.diff(i) * np.diff(u)) / 6
        )
        * 1e9,
    )


def test(pair):
    scale, step, print_ns = pair
    deck = OLD / f"oracle/C-s{scale}.cir"
    text = (
        deck.read_text()
        .replace("0.05n 1.95u", str(print_ns) + "n 1.95u")
        .replace("0 0.2n", "0 " + str(step) + "n")
        .replace("itl4=60", "itl4=240")
    )
    dest = ROOT / f"C-{scale}-{step}-{print_ns}"
    result = dict(print_ns=print_ns, scale=scale, step_ns=step, source=sha(deck))
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        (p / "in.cir").write_bytes(text.encode())
        out = subprocess.run(
            [Path(sys.argv[1]).resolve(), "-b", "in.cir"],
            cwd=p,
            capture_output=True,
            timeout=350,
        )
        if out.returncode or b"aborted" in out.stderr or not (p / "ref.dat").exists():
            result.update(
                failed=True, reason=out.stderr.decode(errors="replace")[-520:]
            )
        else:
            x = np.loadtxt(p / "ref.dat")
            assert abs(x[-1, 0] - 1.95e-6) < 1e-13 and np.isfinite(x).all()
            result.update(work(x))
            if step <= 0.05:
                np.savez_compressed(str(dest) + ".npz", samples=x)
    print(str(result)[:240], flush=True)
    return result


if __name__ == "__main__":
    ROOT.mkdir(exist_ok=True, parents=True)
    sets = [(s, h, 0.05) for s in (10, 1000) for h in (0.2, 0.1, 0.05, 0.025)]
    extra = [
        (10, h, 0.05)
        for h in (
            0.125,
            0.09,
            0.08,
            0.075,
            0.07,
            0.065,
            0.0625,
            0.06,
            0.055,
            0.045,
            0.04,
            0.035,
            0.03,
        )
    ] + [(1000, h, 0.05) for h in (0.08, 0.07, 0.06, 0.04, 0.03)]
    fine = [
        (10, h, t)
        for h in (0.05, 0.025)
        for t in (0.01, 0.015, 0.02, 0.025, 0.035, 0.04, 0.06, 0.08, 0.1, 0.12)
    ]
    with ThreadPoolExecutor(4) as pool:
        for name, grid in [("gear", sets), ("additional", extra), ("fine", fine)]:
            save(ROOT / (name + ".json"), list(pool.map(test, grid)))
