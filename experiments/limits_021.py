"""Read-only engineering gate after the synthesis selector. Keep the original rejected case."""

import re

from boards_021 import OUTPUT, supply
from common_020 import solve
from component21 import read, require, save


def evaluate(folder):
    q = read(folder / "intent.json")
    s = read(folder / "synthesis.json")
    b = read(folder / "report.json")
    eta = s["metrics"]["external_efficiency"]
    contracts = {
        "efficiency": dict(
            minimum=q["min_efficiency"],
            observed=eta,
            status="pass" if eta >= q["min_efficiency"] else "fail",
        ),
        "rise_k": dict(
            limit=q["max_rise_k"],
            observed=b["electrothermal"]["metrics"]["rise_k"],
            scope="500 um board peak at nominal input",
            status="pass"
            if b["electrothermal"]["metrics"]["rise_k"] <= q["max_rise_k"]
            else "fail",
        ),
        "height_mm": dict(limit=q["max_height_mm"], observed=None, status="unknown"),
    }
    ripple = s["metrics"].get("ripple_pp_v")
    contracts["ripple_v"] = dict(
        limit=q["ripple_v"],
        observed=ripple,
        status="unknown"
        if ripple is None
        else "pass"
        if ripple <= q["ripple_v"]
        else "fail",
    )
    sweep = []
    if s["topology"] == "ldo":
        for v in [q["vin_min_v"], q["vin_v"], q["vin_max_v"]]:
            for amps in [q["min_a"], q["amps"], q["peak_a"]]:
                t = solve(dict(q, vin_v=v, amps=amps))
                e = t["metrics"]["external_efficiency"]
                ref = q["out_v"] * amps / (v * (amps + q["assumptions"]["iq_a"]))
                require(abs(e - ref) < 1e-12, "LDO independent power budget")
                sweep.append(
                    dict(
                        vin_v=v, load_a=amps, eta=e, meets_min=e >= q["min_efficiency"]
                    )
                )
    return dict(
        selected=s["selected"],
        numerical=b["software"],
        approved=False,
        criteria=contracts,
        failed=[k for k, x in contracts.items() if x["status"] == "fail"],
        ldo_sweep=sweep,
        scope="Nominal power estimate; corners recompute the ideal LDO power budget only. No thermal or assembly release.",
    )


def run():
    supply("ldo4")

    def normalized(name):
        code = (OUTPUT / "B" / name / "source.board").read_text()
        return re.sub(r"(?m)^pin J1.1 = source\([0-9.]+V\)$", "VIN", code)

    require(
        normalized("ldo") == normalized("ldo4"), "changed geometry in inlet control"
    )
    data = {k: evaluate(OUTPUT / k) for k in ("A/p06", "B/ldo", "B/buck", "B/ldo4")}
    require(data["B/ldo"]["failed"] == ["efficiency"], "missing failure")
    require(all(v["meets_min"] for v in data["B/ldo4"]["ldo_sweep"]), "alternate inlet")
    save(OUTPUT / "criteria.json", data)


if __name__ == "__main__":
    run()
