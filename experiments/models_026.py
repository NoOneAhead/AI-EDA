"""Replayable vendor audit and bounded fit. No PDF bytes or third-party models redistributed."""

from common_024 import read, save, Path, sha
import fitz
import sys
import numpy as np
from scipy.interpolate import PchipInterpolator
from scipy.optimize import least_squares

DB = Path("library/power")
P = Path("examples/field26")


def curve(sheet, rec, idx):
    paths = sheet.get_drawings()
    a, b, c, d = paths[rec["frame"]]["rect"]
    _, mx, _, my = rec["axes"]
    xy = {}
    for kind, *pts in paths[idx]["items"]:
        assert kind == "l"
        for x, y in pts:
            if a - 0.55 <= x <= c + 0.55 and b - 0.55 <= y <= d + 0.55:
                x = 0.0 if abs(x - a) < 0.55 else min(mx, mx * (x - a) / (c - a))
                y = 0.0 if abs(y - d) < 0.55 else min(my, my * (d - y) / (d - b))
                xy[round(x, 7)] = round(y, 7)
    assert len(xy) > 6
    return np.array(sorted(xy.items()))


def surface(m, doc, order):
    c = m["curves"]
    o = c["output"]
    v = doc[o["page"] - 1]
    samples = []
    for g, i in order:
        t = curve(v, o, i)
        sel = np.arange(len(t)) % 4 != 2
        samples.append((g, i, t, sel))

    def law(z, k, x):
        r, s, p = z[k * 3 : k * 3 + 3]
        a = x * 1000 / r
        return a / (1 + (a / s) ** p) ** (1 / p)

    def err(z):
        a = []
        for k, (g, _, t, sel) in enumerate(samples):
            x, y = t[sel].T
            a.extend((law(z, k, x) - y) / np.maximum(1.0, y * 0.03))
            r = np.interp(g, *np.array(c["r25"]["fit"]).T)
            ref = m["table"]["id_a"]
            a.append((law(z, k, r * ref / 1000) - ref) / (0.04 * ref))
        return np.array(a)

    rs = [np.interp(g, *np.array(c["r25"]["fit"]).T) for g, *_ in samples]
    init = np.array([[r, 280.0, 2.0] for r in rs]).ravel()
    limits = (
        np.array([[r * 0.55, 40, 0.75] for r in rs]).ravel(),
        np.array([[r * 1.7, 1200.0, 8.0] for r in rs]).ravel(),
    )
    opt = least_squares(
        err, init, bounds=limits, x_scale="jac", loss="soft_l1", max_nfev=2000
    )
    assert opt.success
    cov = (
        np.linalg.pinv(opt.jac.T @ opt.jac)
        * np.sum(opt.fun**2)
        / max(len(opt.fun) - len(opt.x), 1)
    )
    std = np.sqrt(np.maximum(0, np.diag(cov)))
    fits = []
    for k, (g, i, raw, sel) in enumerate(samples):
        y = law(opt.x, k, raw[:, 0]) - raw[:, 1]
        fits.append(
            dict(
                vgs=g,
                path=i,
                page=o["page"],
                units=["V", "A"],
                raw=raw.tolist(),
                holdout=np.where(~sel)[0].tolist(),
                train_rms_a=np.sqrt(np.mean(y[sel] ** 2)),
                held_rms_a=np.sqrt(np.mean(y[~sel] ** 2)),
                held_max_a=max(abs(y[~sel])),
                parameters=opt.x[k * 3 : k * 3 + 3].tolist(),
            )
        )
    return dict(
        rows=fits,
        law="Vds / R with smooth current saturation, 25 C. R_mohm I_sat_A shape. Resistance temperature shape from the two R curves.",
        local_sigma=std.tolist(),
        condition=np.linalg.cond(opt.jac),
        correlation=(cov / np.maximum(np.outer(std, std), 1e-20)).tolist(),
        bounds=np.array(limits).tolist(),
        scope="Jacobian sensitivity only, no production statistics. Shape and saturation may trade; never extrapolate SOA.",
    )


def build(name, spec, root):
    f = DB / "dynamic25" / (name + ".json")
    m = read(f)
    path = root / (name.lower() + ".pdf")
    assert sha(path) == m["pdf_sha256"]
    doc = fitz.open(path)
    fits = surface(m, doc, spec["paths"])
    c = m["curves"]["coss"]
    x, y = np.array(c["fit"]).T
    p = PchipInterpolator(x, y)
    test = np.array(c["raw"])[c["holdout"]]
    assert x[0] == 0 and x[-1] >= 30
    # Independent shape fit. A typical small-signal table value is one
    # extra condition, Qoss is reserved for the integral comparison.
    support = np.unique(np.r_[x, np.linspace(0, 30, 61)])
    correction = m["table"]["coss_pf"] - p(30.0)
    v = p(support) + correction * np.exp(-(((support - 30.0) / 4) ** 2))
    assert min(v) > 0

    def integral(x, y):
        z = np.unique(np.r_[x[x < 30], 30.0])
        return np.trapezoid(np.interp(z, x, y), z) * 1e-3

    pred = integral(support, v)
    ref = m["table"]["qoss_nc"]
    # Alternate hypothesis for unobserved differential charge. It uses
    # the tabular target, and must NEVER be scored as an independent test.
    shape = np.exp(-support / 5) * np.maximum(1 - support / 30, 0) ** 2
    u = v + (ref - pred) * shape / integral(support, shape)
    assert np.all(u > 0)

    def diff(t):
        return float(max(abs(np.interp(test[:, 0], support, t) - test[:, 1])))

    old = integral(x, y)
    d = dict(
        unit="pF,V,nC",
        at_v=30.0,
        input_min_v=float(x[0]),
        last_v=float(x[-1]),
        small_signal_correction_pf=correction,
        old_nc=old,
        pchip_nc=p.integrate(0.0, 30.0) * 0.001,
        full_digitized_nc=integral(*np.array(c["raw"]).T),
        predicted_nc=pred,
        old_rel=old / ref - 1,
        predicted_rel=pred / ref - 1,
        reference_nc=ref,
        alternate_nc=integral(support, u),
        linearized_stroke_nc=pred * c["half_stroke_y"],
        fit_holdout_pf=diff(v),
        alternate_holdout_pf=diff(u),
        independent_target="Typical Qoss 30V Vgs=0. AC curve frequency unspecified; 30V 1MHz typical Coss only. Charge scenario includes table as input.",
    )
    m26 = dict(
        format=1,
        mpn=name,
        base_sha=sha(f),
        package=name[-3:],
        source=m["source"],
        revision=m["revision"],
        pdf_sha256=m["pdf_sha256"],
        output=fits,
        coss=dict(
            graph=np.stack([support, v], 1).tolist(),
            charge=np.stack([support, u], 1).tolist(),
        ),
        audit=d,
        recovery=dict(
            qrr_nc=m["table"]["qrr_nc"],
            trr_ns=spec["trr_ns"],
            if_a=m["table"]["id_a"],
            slope_a_us=300,
            vds=30,
            vsd_typical_v=0.8,
            page=m["table_page"],
            unknown=[
                "Irr wave shape",
                "temperature and slew surface",
                "diffusion lifetime",
            ],
        ),
        missing=m["gaps"],
    )
    f = DB / "dynamic26" / (name + ".json")
    save(f, m26)
    f.with_suffix(".sha256").write_bytes((sha(f) + "\n").encode())
    print(
        name,
        round(old / ref - 1, 4),
        round(pred / ref - 1, 4),
        [round(t["held_max_a"], 2) for t in fits["rows"]],
    )


if __name__ == "__main__":
    for name, spec in read(P / "audit.json").items():
        build(name, spec, Path(sys.argv[1]))
