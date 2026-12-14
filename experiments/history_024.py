"""Historical inputs stay read-only. Redirect all result files to the new evidence tree."""

from common_024 import OUT, EXE, read, save, Path
import subprocess
import sys
import os
import history_023 as h
import cases_023 as c


def historical():
    assert "0.24.0" in subprocess.check_output([EXE, "--version"]).decode()
    work = Path("build/s24")
    for n, env in [(19, "AIEDA_EM_OUT"), (20, "AIEDA_PWR_OUT")]:
        subprocess.run(
            [sys.executable, f"experiments/cases_0{n}.py"],
            env=dict(os.environ, **{env: str(work / f"reg{n}")}),
            check=True,
        )
    c.ROOT = work / "reg23"
    c.main()
    assert len(c.rows) == 523
    save(OUT / "regression23.json", read(c.ROOT / "cases.json"))
    old = h.write
    try:
        h.write = lambda path, data: save(OUT / path.name, data)
        h.run()
    finally:
        h.write = old
    for n in [19, 20]:
        v = read(work / f"reg{n}/cases.json")
        assert v["passed"] == {19: 248, 20: 336}[n]
        save(OUT / f"regression{n}.json", v)


if __name__ == "__main__":
    historical()
