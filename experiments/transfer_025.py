"""Apply the stated horizontal scale of each capacitance panel to normalized 60-division data."""

from curves_025 import model
from common_024 import read, save, Path, sha
import sys

for name, cfg in read("examples/pulse25/transfer.json").items():
    v = model(name, cfg, Path(sys.argv[1]))
    axis = read("examples/pulse25/axes.json")[name]
    factor = axis["capacitance_v_full_scale"] / 60
    for k in ("ciss", "coss", "crss"):
        rec = v["curves"][k]
        rec["axes"][1] *= factor
        for rows in ["fit", "raw"]:
            rec[rows] = [[x * factor, y] for x, y in rec[rows]]
    v["regression"]["parameters"][2] *= factor
    v["regression"]["condition_units"] = "60 divisions before horizontal conversion"
    v["calibration"] = axis
    p = Path("library/power/dynamic25") / (name + ".json")
    save(p, v)
    p.with_suffix(".sha256").write_bytes((sha(p) + "\n").encode())
    print(name, sha(p))
