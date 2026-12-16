"""Match each 75 C domain matrix to its own unmodified physical conductors."""

from collections import defaultdict
from fit_fab_057 import digest
from sheet_review.plane import planes, need
from polar_ports_059 import conductors, mesh


def inspect(q, answer):
    board = q["board"]
    nets = defaultdict(list)
    for part in board["parts"]:
        for pin, net in part["bind"].items():
            nets[net].append(part["id"] + "." + pin)
    expected = {row["net"] for row in q["domains"]} | {board["ground"]}
    src = dict(board=board, routes=q["routes"], schematic=dict(nets=dict(nets)))
    graphs = answer["conductors"]
    need(
        set(graphs) == expected
        and expected <= set(nets)
        and not answer.get("contact_retries")
        and q["copper_c"] == answer["copper_c"] == 75
        and q["polar_sheet"] is answer["polar_sheet"] is True,
        "unexpected conductor set or method",
    )
    surfaces = {net: (layer, s) for layer, net, s in planes(board, q["routes"])}
    need(set(surfaces) == set(board["planes"].values()) <= expected, "plane coverage")
    details = {}
    for name, g in graphs.items():
        pairs, sheet, row = conductors(src, name, g)
        need(
            bool(sheet) == (name in surfaces) and 0 <= g["residual_a"] < 1.0e-7,
            "sheet domain or equation residual",
        )
        if sheet:
            layer, shape = surfaces[name]
            _, metrics = mesh(
                g["plane"],
                layer,
                shape,
                pairs,
                sheet,
                q["pitch_um"],
                q["plane_refinement"],
            )
            row["sheet"] = metrics
        details[name] = row
    return dict(
        geometry=digest(q["routes"]),
        terminals=details,
        method="metal_graph_and_contact_rims",
        scope="Independent trace, port, via and plane boundary checks. Interior P1 conductances solved as supplied.",
    )
