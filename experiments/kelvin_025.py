"""Preserve the D failure. Enumerate a separate routing problem with four-terminal lands."""

from common_024 import SRC, read, save, Path, run, ThreadPoolExecutor
import os

P = Path("examples/pulse25")
OUT = Path(os.getenv("POWER25_OUT", "output/v0.25.0"))


def redesign(index, shift=0):
    q = read(SRC / "D.json")
    s = (
        q["text"]
        .replace("variant = 0", f"variant = {index}")
        .replace("sot(5,", "sot(6,")
        .replace("INA180A1IDBVR", "INA181A1IDBVR")
    )
    s = s.replace("WSL2512R0100FEA", "WSK2512R0100FEA").replace(
        "chip(5.71mm,1.65mm,3.68mm,6.35mm,3.18mm)",
        "lands(-2985 635 2290 2030,2985 -635 2290 2030,-2985 -1270 1700 760,2985 1270 1700 760)",
    )
    s = s.replace('JP = part("HDR3", "HDR3")', 'JP = part("HDR4", "HDR4")')
    refs = ["JP.4"]
    for i in range(3):
        x = 9 + 34 * i
        s = (
            s.replace(f",A{i}.4,", ",")
            .replace(f",A{i}.3]", "]")
            .replace(f",A{i}.5,", f",A{i}.6,")
            .replace(f"near(A{i}.5", f"near(A{i}.6")
        )
        s = s.replace(
            f"auto({x + 4}mm,10mm,{x + 14}mm,17mm)",
            f"auto({x + 5 + shift}mm,7mm,{x + 14 + shift}mm,16mm)",
        )
        s += f"net KP{i} = [RS{i}.3,A{i}.3]\nnet KN{i} = [RS{i}.4,A{i}.4]\n"
        refs.append(f"A{i}.5")
        q["loops"][4 * i + 3]["paths"] = [
            [f"RS{i}.3", f"A{i}.3"],
            [f"A{i}.4", f"RS{i}.4"],
        ]
        q["conditions"]["devices"][f"RS{i}"]["basis"] = (
            "WSK2512R0100FEA 10mOhm, external 3A duty"
        )
    s += "net VREF = [" + ",".join(refs) + "]\n"
    return dict(q, text=s)


def phase(q, i):
    loops = q["loops"][4 * i : 4 * i + 4] + [
        dict(
            kind="low_gate",
            paths=[
                [f"U{i}.8", f"RL{i}.1"],
                [f"RL{i}.2", f"QL{i}.4"],
                [f"QL{i}.1", f"U{i}.7"],
            ],
        )
    ]
    return dict(
        op="peec",
        loops=loops,
        switch_net=f"SW{i}",
        reference="GND",
        text=q["text"],
        plating_um=20,
        detail=True,
    )


def trial(args):
    q = redesign(*args)
    rows = []
    for i in range(3):
        a = run(phase(q, i), strict=False)
        if not a.get("ok"):
            return dict(args=args, error=str(a)[:210])
        rows.append(
            dict(
                sense_h=a["l_h"][3][3],
                coupling_h=a["l_h"][3][0],
                power_h=a["l_h"][0][0],
                sense_r=a["r_ohm"][3][3],
                pin_paths=[p[0] for p in a["paths"][3]["paths"]],
            )
        )
    inductances = [x["sense_h"] for x in rows]
    return dict(
        args=args,
        legs=rows,
        span=(max(inductances) - min(inductances)) / max(inductances),
        worst_m=max(abs(x["coupling_h"]) for x in rows),
    )


if __name__ == "__main__":
    with ThreadPoolExecutor(5) as ex:
        a = list(ex.map(trial, [(i, j) for j in (0, 2, 4, 6) for i in (0, 4)]))
    save(OUT / "D/search.json", a)
    print([r.get("span", r.get("error")) for r in a])
    valid = [v for v in a if "legs" in v]
    if valid:
        winner = min(valid, key=lambda r: (r["span"], r["worst_m"]))
        print(winner)
        save(P / "D.json", redesign(*winner["args"]))
