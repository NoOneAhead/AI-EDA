"""Development-only checks. No third-party models distributed or called by the kernel."""

from cycles_027 import *
from zipfile import ZipFile
import re, urllib.request
from scipy.linalg import solve


def vendor(path, fetch=False):
    book = {}
    for id in ["043", "054", "048", "058", "129", "082"]:
        url = "https://www.ti.com/lit/zip/slpm" + id
        p = path / ("slpm" + id + ("a" if id == "129" else "") + ".zip")
        if fetch and not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(urllib.request.urlopen(url, timeout=40).read())
        z = ZipFile(p)
        f = next(f for f in z.namelist() if f.lower().endswith(".lib"))
        name = Path(f).stem.upper()
        v = z.read(f).decode("latin1").lower()
        origin = read(B / "B/models.json")[name]["audit"]["audit"]
        assert "xcgd" in v and "xcds" in v

        def integral(s):
            a = re.split(r"\.subckt\s+" + s + r"\s+", v)[1].split(".ends")[0]
            x, y = np.array(
                re.findall(r"\+\s*\(\s*([.\d+-]+)\s+([\de+.\-]+)\s*\)", a), float
            ).T
            t = np.linspace(0, origin["at_v"], 30001)
            assert x[0] == 0 and np.all(np.diff(x) > 0) and t[-1] <= x[-1]
            return np.trapezoid(np.interp(t, x, y), t) * 1e9, np.trapezoid(
                t * np.interp(t, x, y), t
            ) * 1e9

        g, d = integral("cgd"), integral("cds")
        parasitics = {
            s: float(
                next(w.split()[3] for w in v.splitlines() if w.startswith(s + " "))
            )
            for s in ["lgg", "l", "ldd", "rgg"]
        }
        book[name] = dict(
            vendor=url,
            sha256=sha(p),
            graph_nc=origin["predicted_nc"],
            table_nc=origin["reference_nc"],
            at_v=origin["at_v"],
            vendor_pair_nc=g[0] + d[0],
            pair_nj=g[1] + d[1],
            delta=(g[0] + d[0]) / origin["reference_nc"] - 1,
            package=parasitics,
            independent=False,
        )
    save(
        "library/power/servo27/second-model.json",
        dict(
            data=book,
            scope="Aggregate of two Vds controlled capacitance terms. Excludes junction and intrinsic model terms. Vendor macro-model parameters, not measured package extraction or independent Qoss validation. No TI netlists redistributed.",
        ),
    )


def grid():
    for k in sorted(Path("library/power/dynamic26").glob("*.json")):
        q = dict(
            op="dynamic_model",
            detail=True,
            mpn=k.stem,
            bias_v=[
                [d, g]
                for d in [0, 1, 3, 6, 12, 24, 30, 36, 48]
                for g in [-1, 0, 1, 3, 4, 6, 10]
            ],
        )
        for mode in ["graph", "charge"]:
            q["compact"] = mode
            v = run(q)
            save(O / f"A/bias/{k.stem}-{mode}.json", dict(request=q, result=v))


def axes():
    board = read(O / "E/mid/56/2/request.json")
    from boards_027 import stage
    from common_024 import power

    g = run(power(board["text"]))["ir"]
    track = max(
        (s for s in g["tracks"] if s[0] == "SW0" and s[1] == 1),
        key=lambda s: np.linalg.norm(np.subtract(s[3], s[2])),
    )
    length = float(np.linalg.norm(np.subtract(track[3], track[2])) * 1e-6)
    h = g["copper_um"][0] * 1e-6
    width = track[4] * 1e-6
    freq = [0, 20000, 200000, 2e6, 20e6, 50e6]
    rows = []
    for mesh in [1, 2, 3]:

        def bar(x, y, w, t=h):
            return dict(
                x_m=x, y_m=y, width_m=w, thickness_m=t, columns=6 * mesh, rows=mesh
            )

        def via(x):
            return dict(
                x_m=x,
                y_m=0,
                inner_m=0.00015,
                thickness_m=0.00002,
                columns=8 * mesh,
                rows=mesh,
            )

        for name, n, ports in [
            ("strip", 0.02, [[bar(0, 0, 0.001)]]),
            ("pair", 0.02, [[bar(0, 0, 0.001)], [bar(0.0012, 0, 0.001)]]),
            ("foil", 0.02, [[bar(0, 0, 0.001), bar(0, 0.0002, 0.001)]]),
            ("wall", 0.0016, [[via(0)], [via(0.0008)]]),
            (
                "stage",
                length,
                [
                    [bar(0, 0, width)],
                    [bar(0, -h - g["dielectric_um"][0] * 1e-6, width * 4)],
                ],
            ),
        ]:
            q = dict(
                op="axial",
                detail=True,
                deck=mesh == 1,
                length_m=n,
                ports=[{"sections": p} for p in ports],
                temp_c=25,
                hz=freq,
            )
            v = run(q, strict=False)
            if "error" in v:
                rows.append(dict(name=name, mesh=mesh, error=v["error"]))
                print(name, v, flush=True)
                save(O / f"A/field/{name}{mesh}.json", dict(request=q, result=v))
                continue
            L = np.array(v["l_h"])
            R = np.diag(v["r_ohm"])
            A = np.eye(len(ports))[np.array(v["geometry"])[:, 0].astype(int)]
            j = np.array([1, -1])[: len(ports)]
            diffs = []
            data = []
            # Independent augmented current constraints, no port admittance inverse.
            for z in v["rows"]:
                M = np.block(
                    [
                        [R + 2j * np.pi * z["hz"] * L, -A],
                        [A.T, np.zeros((len(j), len(j)))],
                    ]
                )
                x = solve(M, np.r_[np.zeros(len(R)), j])
                zm = np.array(z["z"])
                val = (zm[:, :, 0] + 1j * zm[:, :, 1]) @ j
                diffs.append(float(max(abs(val - x[-len(j) :])) / max(abs(val))))
                data.append(
                    [
                        z["hz"],
                        (j @ val).real,
                        (j @ val).imag,
                        float(max(abs(x[: len(R)]))),
                    ]
                )
            if name == "stage":
                v["projection"] = dict(
                    track=track,
                    revision=read(O / "E/mid/56/2/result.json")["revision"],
                    reference="L2 finite window 4 widths, not the whole plane",
                )
            save(O / f"A/field/{name}{mesh}.json", dict(request=q, result=v))
            if mesh == 1:
                save(P / f"field-{name}.json", q)
            geom = np.array(v["geometry"])
            dc = sum(
                v["rho"]
                * n
                / np.sum(geom[geom[:, 0] == i, 3] * geom[geom[:, 0] == i, 4])
                for i in range(len(j))
            )
            thickness = h if name != "wall" else 0.00002

            def slab(f):
                if not f:
                    return dc
                x = (
                    (1 + 1j)
                    * thickness
                    / 2
                    * np.sqrt(np.pi * f * 4e-7 * np.pi / v["rho"])
                )
                return dc * (x / np.tanh(x)).real

            rows.append(
                dict(
                    name=name,
                    mesh=mesh,
                    dc=dc,
                    series=data,
                    slab=[slab(f) for f in freq],
                    cells=v["cells"],
                    residual=max(diffs),
                )
            )
    save(O / "A/field.json", rows)
