"""One-variable-at-a-time sensitivity. Deliberate scenarios, not statistical confidence intervals."""

from common_020 import EXE, OUT, digest, read, save, solve


def main():
    rows = []
    for key in ["p00", "p06"]:
        d = OUT / "supplies" / key
        for name, value in [
            ("edge_s", 8e-9),
            ("edge_s", 24e-9),
            ("h_w_m2k", 7),
            ("h_w_m2k", 14),
            ("plating_um", 15),
            ("plating_um", 25),
            ("l_h", 8e-6),
            ("l_h", 12e-6),
            ("core_w", 0.05),
            ("high_ohm_alpha_k", 0.0),
            ("dcr_ohm_alpha_k", 0.0),
            ("esr_ohm_alpha_k", 0.002),
            ("esr_ohm_alpha_k", -0.002),
            ("c_f", 16e-6),
            ("c_f", 36e-6),
        ]:
            q = read(d / "request.json")
            q["field"] = False
            if name in q:
                q[name] = value
            else:
                q["tree"]["stages"][0][name] = value
            q["basis"] += (
                " Sensitivity only. Override " + name + " in SI units as named."
            )
            a = solve(q, d / "source.board")
            row = dict(
                board=key,
                name=name,
                level=value,
                metrics=a["metrics"],
                state=a["tree"]["items"]["U1"]["state"]["metrics"],
                numeric=a["numeric"],
                trace=a["trace"],
                efficiency=a["metrics"]["external_w"] / a["tree"]["metrics"]["input_w"],
                status=a["status"],
            )
            rows.append(row)
            print(key, name, value, row["metrics"]["rise_k"], row["status"], flush=True)
    pairs = list(zip(rows[: len(rows) // 2], rows[len(rows) // 2 :]))
    save(
        OUT / "supplies/sensitivity.json",
        dict(
            engine=digest(EXE),
            cases=rows,
            delta_k=[a["metrics"]["rise_k"] - b["metrics"]["rise_k"] for a, b in pairs],
            scope="Synthetic OAT scenarios in the named field units, no probability or guarantee. The assumed 50 mW of core heat tests sensitivity only.",
        ),
    )


if __name__ == "__main__":
    main()
