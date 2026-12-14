"""Review-only port transfer and conditional SOA envelope from the full trace."""

from engineering_025 import OUT, DB, read, save, np, run, P


def screen(path):
    f = OUT / path
    req = read(f / "request.json")
    ans = read(f / "result.json")
    m = read(DB / (req["mpn"] + ".json"))
    wave = np.load(f / "trace.npz")["si"]
    t = wave[:, 0]
    # A single-pulse segment is informative only on the plotted voltage interval.
    x, y = np.array(m["curves"]["soa10us"]["raw"]).T
    subset = (wave[:, 1] >= x[0]) & (wave[:, 1] <= x[-1]) & (wave[:, 3] >= 0)
    ratio = None
    if subset.any():
        limit = np.exp(np.interp(np.log(wave[subset, 1]), np.log(x), np.log(y)))
        ratio = float(max(wave[subset, 3] / limit))
    bins = np.array(ans["emi"]["bins_hz_v_a"])
    bins = bins[bins[:, 0] <= ans["emi"]["band_screen_hz"]]

    def peak(j):
        b = bins[np.argmax(bins[:, j])]
        return [b[0], b[j]]

    # Explicit external series branch at the bus. No LISN or calibrated detector.
    freq = np.geomspace(1e4, 1e8, 201)
    w = 2j * np.pi * freq
    zc = req["bulk_esr"] + 1 / (w * req["bulk_f"])
    zs = req["supply_ohm"]
    wire = ans["deck"]["parasitics"]
    branch = wire["power_ohm"] + w * wire["power_h"]
    z = zs * zc / (zs + zc)
    gain = np.abs(z / (branch + z))
    slope = max(abs(np.diff(wave[:, 5]) / np.diff(t)))
    cm = wire["ground_f"] * slope
    data = dict(
        scope="Bus transfer from imposed loop AC voltage, R source, series R+L PCB, C+ESR. No internal device, mutual, bias rolloff or LISN in this separate transfer.",
        coupled_f=wire["ground_f"],
        cm_dvdt_a=cm,
        dm_port_peak_bin_hz_a=peak(2),
        sw_peak_bin_hz_v=peak(1),
        band_hz=ans["emi"]["band_screen_hz"],
        resonance_candidate_hz=[
            freq[j]
            for j in range(1, len(freq) - 1)
            if gain[j - 1] < gain[j] > gain[j + 1]
        ],
        transfer_hz_zcap_ohm_bus_gain=np.column_stack([freq, abs(zc), gain]).tolist(),
        soa_single_10us=dict(
            inside_samples=int(subset.sum()),
            outside_or_reverse=int((~subset).sum()),
            voltage_interval=x[[0, -1]].tolist(),
            peak_ratio=ratio,
            qualified=False,
            scope="Low side signed port current contains displacement. Trace duration, fixed case, pulse repetition and avalanche differ. No extrapolation.",
        ),
        pulse_period_s=1 / req["hz"],
    )
    save(f / "risk.json", data)


def panels():
    q = read(P / "C.json")
    rows = []
    for radius, pitch in [
        (1e-4, 2e-4),
        (1e-4, 1e-4),
        (1e-4, 5e-5),
        (1e-4, 2.5e-5),
        (5e-5, 5e-5),
        (2e-4, 5e-5),
    ]:
        x = run(
            dict(q, op="peec", detail=False, radius_m=radius, panel_m=pitch),
            strict=False,
        )
        if "l_h" not in x:
            rows.append(dict(radius=radius, panel=pitch, failure=x))
            continue
        L = np.array(x["l_h"])
        assert np.max(abs(L - L.T)) == 0 and np.linalg.eigvalsh(L).min() > 0
        rows.append(
            dict(
                radius=radius,
                panel=pitch,
                paths=x["panels"],
                power_h=L[0, 0],
                gate_h=L[-1, -1],
                mutual_h=L[0, -1],
                smallest_eigen_h=np.linalg.eigvalsh(L).min(),
            )
        )
    save(OUT / "C/panels.json", rows)
    print(rows)


if __name__ == "__main__":
    for k in ("B/tol-4", "C/original", "C/optimized", "D/leg0", "D/leg1", "D/leg2"):
        screen(k)
    panels()
