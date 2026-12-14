"""Additional rail-pair current maps at fixed temperature. Do not sum independent returns."""

import numpy as np
from common_020 import OLD, OUT, read, save, solve
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve


def rail_map(k):
    if k in ["p00", "p06", "linear"]:
        d = OUT / "supplies" / k
        board = d / "source.board"
        r = read(d / "electrothermal.json")
    else:
        d = OUT / "cluster" / k
        board = OLD / "cluster" / k / "system.board"
        r = read(d / "peak.json")
    req = r["request"]
    t = req["tree"]
    if k in ["p00", "p06"]:
        root = t["stages"][0]
        rail = {
            "source": root["out"],
            "return": root["return"],
            "volts": root["out_v"],
            "loads": [
                dict(pin=i["pin"], amps=i["amps"], **{"return": i["return"]})
                for i in t["loads"]
            ],
        }
    else:
        rail = {
            "source": t["source"],
            "return": t["return"],
            "volts": t["vin_v"],
            "loads": [
                dict(
                    pin=i["pin"],
                    amps=r["tree"]["items"][i["id"]]["input_a"],
                    **{"return": i["return"]},
                )
                for i in t["stages"]
            ],
        }
    q = {
        n: req[n]
        for n in ("h_um", "plating_um", "seed_um", "port_diameter_um", "temp_c")
    }
    q.update(op="fem", rails=[rail], detail=True, field=True, matrix=len(k) > 1)
    a = solve(q, board)
    a["map_scope"] = (
        "Single isolated rail with its return, 40 degC. Other stages inactive. DC centroid-bin density, not the coupled field."
    )
    if q["matrix"]:
        drops = 0
        power = 0.0
        for net in a.pop("systems").values():
            s = net["grid"]
            y = np.array(s["rhs"])
            p = np.array(s["fixed"], float)
            free = np.isnan(p)
            p[free] = 0.0
            i, j, g = np.array(s["edges"]).T
            A = coo_matrix(
                (np.r_[g, -g, -g, g], (np.r_[i, i, j, j], np.r_[i, j, i, j])),
                (len(y), len(y)),
            ).tocsc()
            p[free] = spsolve(A[free][:, free], (y - A @ p)[free])
            drops = drops + p[net["loads"]]
            power += y @ p
        a["lu"] = dict(
            work_w=power,
            work_error_w=abs(power - a["metrics"]["loss_w"]),
            max_drop_error_v=float(max(abs(drops - [z["drop_v"] for z in a["ports"]]))),
        )
    save(d / "rail.json", a)
    print(k, a.get("lu"), a["numeric"]["nodes"], flush=True)


if __name__ == "__main__":
    for key in ["p00", "p06", "linear", *"ABCDE"]:
        rail_map(key)
