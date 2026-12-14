"""Sensitivity only: extra point-to-ambient heat path through a hypothetical sink."""

from mesh_021 import plan, solve
from run_022 import OUT22, write

_, board, q = next(z for z in plan("A") if z[0] == "area")
rows = []
for contact in [0.5, 5.0, 20.0]:
    cfg = dict(
        q,
        thermal_um=1050,
        raster_um=46,
        refine=dict(pin="N0_U2.IN", radius_um=3300, factor=8),
        sinks=[
            dict(
                pin="N0_U2.IN",
                basis="hypothetical point path to ambient, not measured",
                sink_k_w=20.0,
                contact_k_w=contact,
            )
        ],
    )
    r = solve(cfg, board, False)
    rows.append(dict(input=cfg["sinks"], result=r))
    print(
        contact, r.get("status"), (r.get("observation") or {}).get("pad_c"), flush=True
    )
    write(OUT22 / "contacts.json", rows)
