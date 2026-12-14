"""Quarantined intake after Rust freeze. No traces, search hints or free ends."""

from pathlib import Path
from freeze_021 import core
from boards_023 import board, part, passive, contacts, land, pkg
from stress_023 import read, save, ROOT

MPN = "TMP75AIDR"


def unknown():
    d = board(46000, 36000, 6, ["GND", "V33"], False)
    d.update(process="ML23", budget=65000)
    for i, (x, y, r) in enumerate(
        [(8500, 9000, 0), (37500, 9000, 90), (37500, 27000, 180), (8500, 27000, 270)]
    ):
        mask = ["V33" if i & bit else "GND" for bit in [4, 2, 1]]
        part(
            d,
            "U" + str(1 + i),
            MPN,
            x,
            y,
            dict(zip("12345678", ["SDA", "SCL", "ALERT", "GND", *mask, "V33"])),
            rot=r,
        )
        u, v = 2800, 4000
        for _ in range(r // 90):
            u, v = -v, u
        passive(d, "C" + str(1 + i), "10n", x + u, y + v, "V33", "GND", r)
    for i, s in enumerate(["SDA", "SCL", "ALERT"]):
        passive(d, "R" + str(i + 1), "4k7", 19800 + 3200 * i, 7200, s, "V33", 90)
    contacts(d, "J1", 23000, 1900, ["GND", "SDA", "SCL", "ALERT", "V33"])
    d["rules"] = dict(fixed=["J1", "U1", "U2", "U3", "U4"])
    return d


if __name__ == "__main__":
    assert core() == read(ROOT / "freeze-before.json")
    src = dict(
        url="https://www.ti.com/lit/ds/symlink/tmp75.pdf",
        sha256="30ddeda575764440fc4354326dd4eb17459839ca37eaee3593a0e5fb5c0cbc06",
        revision="SBOS288M",
        pdf_pages=[3, 21, 25, 30],
        scope="Table 5-1, D0008A example. Engineering mask, paste and courtyard. No qualification.",
    )
    pins = [
        [
            str(i + 1),
            k,
            dict(GND="ground", VDD="power").get(k, "signal"),
            [
                -2700 if i <= 3 else 2700,
                [1905, 635, -635, -1905][i if i < 4 else 7 - i],
            ],
            "a",
        ]
        for i, k in enumerate(["SDA", "SCL", "ALERT", "GND", "A2", "A1", "A0", "VDD"])
    ]
    save(
        Path("knowledge/data23/holdout.json"),
        {
            MPN: pkg(
                "SOIC8",
                6000,
                5000,
                1750,
                {"a": land(1550, 600, 70, 20)},
                pins,
                src,
                court=400,
            )
        },
    )
    save(
        ROOT / "holdout-intake.json",
        dict(core=core()["sha256"], source=src, board=unknown()),
    )
