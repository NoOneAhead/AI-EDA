"""Independent nodal elimination + dense matrix exponential long integrations.
The complementary conductances sum exactly to a constant, including on ramps.
No shared internal state or numerical routines with the Rust solver."""

from cycles_027 import np, periodic, run, save, O, P, ThreadPoolExecutor
from scipy.linalg import expm
from scipy.signal import lfilter


def case(name, index):
    phases = {"bridge": 2, "three": 3}.get(name, 1)
    pwm = name in ["buck", "half", "bridge", "three"]
    T = 50e-6
    e = 4 + index
    L = (65 + index * 5) * 1e-6
    C = (1.4 + index * 0.1) * 1e-6
    R = 4 + index * 0.2
    ron = 0.08
    roff = 1e5
    wire = 1 / (1 / ron + 1 / roff)
    parts = []

    def part(id, kind, a, b, value=0, **kw):
        parts.append(dict(id=id, type=kind, p=a, n=b, value=value, **kw))

    if pwm:
        part("dc", "V", "rail", "0", e)
    events = []
    for j in range(phases):
        t = T * (0.05 + j * 0.13)
        rise = T * 0.01
        w = T * (0.38 + 0.02 * index)
        u = [[0, 0], [t, 0], [t + rise, 1], [t + w, 1], [t + w + rise, 0], [T, 0]]
        events.append(u)
        x = f"x{j}"
        y = f"y{j}"
        p = f"p{j}"
        if pwm:
            part("drv" + str(j), "V", p, "0", pwl=u)
            for a, b, h, n in [("rail", x, p, "0"), (x, "0", "0", p)]:
                side = "H" if h == p else "L"
                part(
                    side + str(j),
                    "S",
                    a,
                    b,
                    cp=h,
                    cn=n,
                    ron=ron,
                    roff=roff,
                    threshold=0.5 if h == p else -0.5,
                    slope_v=0.12,
                )
        else:
            part("src", "V", x, "0", pwl=[[t, e * s] for t, s in u])
        back = "0" if phases == 1 else "neutral"
        if name == "RC":
            part("R0", "R", x, y, R)
            part("C0", "C", y, back, C)
        elif name == "buck":
            part("ind", "L", x, y, L)
            part("R0", "R", y, back, R)
            part("C0", "C", y, back, C)
        else:
            part("Lw" + str(j), "L", x, y, L)
            part("R" + str(j), "R", y, "out" if name == "RLC" else back, R)
            if name == "RLC":
                part("C0", "C", "out", back, C)
    q = periodic(
        dict(
            parts=parts,
            step_s=200e-9,
            min_s=1e-14,
            atol=3e-8,
            rtol=1e-5,
            method="trbdf2",
            conditioned=phases > 1,
        )
    )
    q["pss"].update(
        abs=1e-7,
        rel=1e-6,
        energy_rel=1e-3,
        energy_j=1e-11,
        charge_c=1e-12,
        flux_wb=1e-11,
    )
    n = 25000
    t = np.arange(n) * T / n
    u = np.stack([np.interp(t, *np.transpose(z)) for z in events])
    if pwm:
        gs = 0.5 * (
            (1 + np.tanh((u - 0.5) / 0.12)) / ron
            + (1 - np.tanh((u - 0.5) / 0.12)) / roff
        )
        src = e * wire * gs
    else:
        src = e * u
    m = src - src.mean(0) if phases > 1 else src
    if name == "RC":
        a = [[-1 / (R * C), 1 / (R * C)], [0, 0]]
    elif name == "RLC":
        a = [[-R / L, -1 / L, 1 / L], [1 / C, 0, 0], [0, 0, 0]]
    elif name == "buck":
        a = [[-wire / L, -1 / L, 1 / L], [1 / C, -1 / (R * C), 0], [0, 0, 0]]
    else:
        a = [[-(R + (wire if pwm else 0)) / L, 1 / L], [0, 0]]
    g = expm(np.array(a) * T / n)
    # Integrate 64 complete periods, with ZOH at interval centres.
    f = np.tile((m + np.roll(m, -1, axis=1)) * 0.5, 64)

    def long(row):
        if len(a) == 2:
            return lfilter([0, g[0, 1]], [1, -g[0, 0]], f, axis=-1)[:, -n:]
        h = g[:2, :2]
        b = g[:2, 2]
        d = np.trace(h)
        return lfilter(
            [0, b[row], (h @ b)[row] - d * b[row]],
            [1, -d, np.linalg.det(h)],
            f,
            axis=-1,
        )[:, -n:]

    i = (m - long(0)) / R if name == "RC" else long(0)
    load = long(1) / R if name == "buck" else i
    ref = dict(load_w=(R * load**2).sum(0).mean(), rms_a=np.sqrt(np.mean(load[0] ** 2)))
    if pwm:
        drain = src - wire * i
        ref.update(
            input_w=np.mean(((e - drain) * gs * e).sum(0)),
            device_w=np.mean((e - drain[0]) ** 2 * gs[0]),
        )
    else:
        ref["input_w"] = np.mean(i * src)
    return q, ref


def solve(pair):
    name, i = pair
    q, ref = case(name, i)
    v = run(q, strict=False)
    cmp = {}
    if "cycle" in v:
        a = v["cycle"]["ledger"]
        b = a["branches"]
        got = dict(
            load_w=sum(t["w"] for n, t in b.items() if n.startswith("R")),
            rms_a=b["R0"]["rms_a"],
            input_w=a["net_w"],
        )
        if "H0" in b:
            got["device_w"] = b["H0"]["w"]
        cmp = {k: abs(got[k] / x - 1) for k, x in ref.items()}
    if i == 0:
        save(P / f"A-{name}.json", q)
    item = dict(
        kind=name,
        index=i,
        reference=ref,
        relative=cmp,
        ok=v.get("ok") is True and bool(max(cmp.values(), default=9) < 0.02),
        error=v.get("error"),
    )
    v.pop("wave", None)
    save(O / f"A/{name}/{i}.json", dict(query=q, result=v, comparison=item))
    if not item["ok"]:
        print(item, flush=True)
    return item


def main():
    with ThreadPoolExecutor(4) as pool:
        rows = list(
            pool.map(
                solve,
                [
                    (n, i)
                    for n in ("RC", "RL", "RLC", "buck", "half", "bridge", "three")
                    for i in range(6)
                ],
            )
        )
    save(O / "A/independent.json", rows)


if __name__ == "__main__":
    main()
