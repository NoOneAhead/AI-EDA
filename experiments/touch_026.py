"""Keep the legacy 113..124 results intact. Validate matrix indices with a nonreciprocal fixture."""

from robust_026 import *
from common_019 import physics
from cases_019 import one
import numpy as np
import skrf
import tempfile


def main():
    migration = []
    source = Path("examples/em19/oracles.json")
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "unequal.s2p"
        for r in read(source)["tests"][112:124]:
            assert r["id"].startswith("touchstone")
            p.write_text(r["q"]["text"])
            ref = skrf.Network(str(p))
            q = physics(None, r["q"])
            a = np.array(q["s"][0])
            s = a[:, :, 0] + 1j * a[:, :, 1]
            assert np.allclose(s, ref.s[0], atol=1e-12, rtol=0)
            m = deepcopy(r)
            m["expect"]["s.0.1.0"] = m["expect"].pop("s.0.0.1")
            check = one(m)
            assert check["ok"]
            migration.append(
                dict(
                    original=r,
                    observed=q["s"][0],
                    corrected=m["expect"],
                    verified=check,
                )
            )
        probe = "! Nonreciprocal full two-port\n# Hz S RI R 50\n"
        forward = "1 .1 -.01 .37 -.32 .028 .05 -.08 .02\n"
        reverse = "1 .1 -.01 .028 .05 .37 -.32 -.08 .02\n"
        p.write_text(probe + forward)
        ref = skrf.Network(str(p)).s[0]
        fixture = []
        for order, row in [("21_12", forward), ("12_21", reverse)]:
            text = f"[Version] 2.0\n{probe}[Number of Ports] 2\n[Two-Port Data Order] {order}\n[Number of Frequencies] 1\n[Network Data]\n{row}[End]\n"
            for fmt in ["RI", "MA", "DB"]:
                job = dict(
                    op="touchstone", ports=2, text=text, format=fmt, detail=True, hz=[1]
                )
                v = physics(None, job)
                p.write_text(v["touchstone"])
                err = np.max(abs(skrf.Network(str(p)).s[0] - ref))
                assert err < 1e-8
                fixture.append(
                    dict(request=job, export=v["touchstone"], s=v["s"], error=err)
                )
            assert "error" in physics(
                None, dict(job, order="12_21" if order == "21_12" else "21_12"), False
            )
    save(
        O / "A/order.json",
        dict(
            engine=sha(EXE),
            source=sha(source),
            oracle=skrf.__version__,
            migration=migration,
            nonreciprocal=fixture,
        ),
    )


if __name__ == "__main__":
    main()
