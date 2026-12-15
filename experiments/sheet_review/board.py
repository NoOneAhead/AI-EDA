"""Reassemble terminal models from the board, independent of FV connectivity."""

from .plane import planes, need
from .disk_fast import bracket
from .components import terminal_matrix, actual, sym, passive
from common_024 import read, sha, save
import numpy as np


def make(src, sides):
    refs = {}
    for layer, net, sheet in planes(src["board"], src["routes"]):
        need(net not in refs, "multiple planes per net")
        sections = bracket(sheet, sides, 12000 / sides)
        refs[net] = sections
    return refs


def assemble(src, refs, temp):
    model = {}
    for layer, net, sheet in planes(src["board"], src["routes"]):
        values = {}
        for key in ("lo", "hi"):
            sheet_z = refs[net][key]["z"]
            ids, z = terminal_matrix(
                src, net, temp, [(layer, sheet, np.array(sheet_z))]
            )
            values[key] = passive(z, len(ids) - 1)
        # Small eigenmodes shared by both strip graphs have exactly zero
        # width in exact arithmetic. Expand both sides before testing order.
        spread = np.eye(len(ids) - 1) * 1e-13
        low, high = values["lo"] - spread, values["hi"] + spread
        need(np.linalg.eigvalsh(high - low)[0] >= 0, "inverted terminal bracket")
        model[net] = dict(ids=ids, lo=low, hi=high)
    need(refs.keys() == model.keys(), "extra plane")
    for net in src["supply_audit"]["domains"]:
        for name in [net["net"], "GND"]:
            if name in model:
                continue
            ids, z = terminal_matrix(src, name, temp, [])
            z = passive(z, len(ids) - 1)
            model[name] = dict(ids=ids, lo=z, hi=z)
    return model


def native(answer, model):
    out = {}
    need(model.keys() == answer["conductors"].keys(), "native net identity")
    for name, domain in answer["conductors"].items():
        ids, z = actual(domain)
        need(ids == model[name]["ids"], "native pin identity")
        out[name] = sym(z)
    return out


def numerical(project, folder, sides):
    path = project / "cold/initial/package/source.json"
    src = read(path)
    data = make(src, sides)
    dest = folder / f"mesh-{sides}.json"
    save(dest, dict(n=sides, source=sha(path), planes=data))
    model = assemble(src, data, 75)
    print(
        sides,
        [
            (k, len(v["ids"]), max(np.diag(v["hi"] - v["lo"])) * 1e6)
            for k, v in model.items()
        ],
        flush=True,
    )
