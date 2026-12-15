"""Negative controls for sharing the F0 connector and regulator pressure ports."""

from copy import deepcopy
from .intervals import Pressure
from .plane import need


def controls(src, model):
    good = Pressure(src, model, {})
    need(len(good.regs) == 2, "split board control")
    names = list(good.regs.values())
    first, other = names
    rejected = []

    def change(name, mut):
        s = deepcopy(src)
        m = deepcopy(model)
        mut(s, m)
        try:
            Pressure(s, m, {})
        except ValueError:
            rejected.append(name)
        else:
            raise AssertionError("accepted " + name)

    def row(s, mode, net):
        return next(
            x
            for x in s["supply_audit"][mode]
            if x["net"] == net and (net != "VIN" or x["feed"] == [first + ".1"])
        )

    for mode in ("domains", "declared_domains"):
        for key, value in [
            ("returns", [other + ".2"]),
            ("feed", [first + ".3"]),
            ("source", [good.connector[0], other + ".2"]),
        ]:
            change(
                mode + "_" + key,
                lambda s, m, k=key, v=value: row(s, mode, "VIN").update({k: v}),
            )
        change(
            mode + "_downstream",
            lambda s, m: row(s, mode, "VCC").update(
                source=[first + ".5", other + ".2"]
            ),
        )
    change(
        "wrong_enable_role",
        lambda s, m: s["terminal_map"].update({first + ".EN": first + ".1"}),
    )

    def swap(s, m):
        x, y = m["VIN"]["ids"], m["GND"]["ids"]
        x.remove(first + ".1")
        y.remove(first + ".2")
        x.append(first + ".2")
        y.append(first + ".1")
        x.sort()
        y.sort()

    change("physical_alias", swap)
    return rejected
