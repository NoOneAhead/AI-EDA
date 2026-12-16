"""Independent numerical checks for a signed, fixed-load control candidate.

Validate internal consistency of a stored response, without treating the echoed
request key or an untrusted simulation as a qualification or a fresh solve.
"""

from copy import deepcopy
from math import fsum
from hashlib import sha256
from common_024 import enc
from thermal_corner_053 import bind
from thermal_gate_055 import read, sample, number
from bank_heat_057 import check_iterations
from feedback_power_060 import ports, near
from check_mcu_export_053 import check_answer
from stack_parts_051 import deck_key


def need(test, reason):
    if not test:
        raise ValueError("E_SCREEN " + reason)


def pressure(q, answer, key):
    """Preserve the original check_answer return shape and limit decisions."""
    need(
        set(q) == {"op", "detail", "board", "routes", "conditions"}
        and q["op"] == "rail_audit"
        and q["detail"] is True,
        "request kind",
    )
    c = q["conditions"]
    mark = " | request-sha256="
    name, sep, _ = c["basis"].rpartition(mark)
    need(
        sep
        and name
        and mark not in name
        and bind(dict(q, conditions=dict(c, basis=name)))["conditions"]["basis"]
        == c["basis"],
        "request seal",
    )
    need(key == deck_key(q["board"]) and answer["board"] == key, "board")
    need(
        c["heat_model"] in ("point", "land", "slices")
        and "feedback" not in answer
        and "refined" not in answer,
        "fixed heat domain",
    )
    need(
        type(answer["pitch_um"]) is int
        and type(answer.get("plane_refinement", 1)) is int,
        "numeric grid",
    )
    # Reuse full native geometry, hotspot, area-mean, KCL, per-net copper
    # power and per-port checks. In particular, the signed feed and return
    # voltages must individually match differences *within the same net*.
    sample(q["board"], key, c, answer)
    check_iterations(q["board"], c, answer)
    tail = answer["iteration_log"][-1]
    need(
        tail["change_k"] < 0.01
        and tail["change_a"] is not None
        and tail["change_a"] < 1e-6,
        "false convergence",
    )
    for final, logged in (
        ("max_rise_k", "rise_k"),
        ("balance_w", "heat_error_w"),
        ("copper_w", "copper_w"),
    ):
        near(answer[final], tail[logged], "last " + logged)
    near(
        answer["hotspot"][2],
        number(c["ambient_c"]) + number(answer["max_rise_k"]),
        "hot temperature",
    )
    near(
        answer["thermal_margin_k"],
        c["max_rise_c"] - answer["max_rise_k"],
        "thermal margin",
    )
    # Uniform PCB lattice with exactly six possible face neighbours. The
    # dielectric remains conducting even where copper is absent on one face.
    nx, ny = (d // c["pitch_um"] for d in q["board"]["size"])
    nz = len(q["board"]["copper"])
    need(
        answer["thermal"]["nonzero"]
        == 7 * nx * ny * nz - 2 * (nx * ny + ny * nz + nx * nz),
        "thermal nonzeros",
    )
    loads = c["loads"]
    amps = [x["amps"] for x in loads]
    ports(q, answer, amps)
    net = {
        p["id"] + "." + k: v for p in q["board"]["parts"] for k, v in p["bind"].items()
    }
    for row in answer["conductors"]:
        solver = row["solver"]
        n, nz, branches = solver["nodes"], solver["nonzero"], row["branches"]
        need(
            all(type(k) is int for k in (solver["iterations"], n, nz, branches))
            and 0 <= solver["iterations"] <= 4000
            and n >= 1
            and n <= nz <= n + 2 * branches
            and (nz - n) % 2 == 0
            and 0 <= number(solver["residual_inf"]) <= 1e-10
            and 0 <= number(solver["initial_inf"]),
            "conductor solver",
        )
        # In a passive resistor network a single edge cannot carry more
        # than the total supplied current. Include every node's KCL residual.
        name = row["net"]
        total = fsum(
            t["amps"] for t in loads if any(net[k] == name for k in t["source"])
        )
        need(
            0 <= number(row["peak_branch_a"]) <= total + n * row["kcl_a"] + 1e-10,
            "conductor peak",
        )
    rail_ok = True
    for t, x in zip(answer["terminals"], loads, strict=True):
        dv = number(t["feed_mv"]) + number(t["return_mv"])
        near(
            t["drop_margin_mv"],
            x["voltage_v"] * c["max_drop_fraction"] * 1000 - abs(dv),
            "rail drop",
            1e-10,
        )
        rail_ok = rail_ok and t["drop_margin_mv"] >= 0
    ok = rail_ok and answer["max_rise_k"] <= c["max_rise_c"]
    need(answer["ok"] is ok, "rail screen")
    return check_answer(q, answer, key)


def screen(leaf, q, key):
    """Return exactly the pressure fields expected by control_decision_060."""
    request = leaf / "request.json"
    response = leaf / "answer.json"
    rq = request.read_bytes()
    rs = response.read_bytes()
    need(rq == enc(q) + b"\n", "unbound pressure")
    v = read(response)
    need(rs == enc(v) + b"\n", "uncanonical response")
    row = pressure(q, v, key)
    need(rq == request.read_bytes() and rs == response.read_bytes(), "changed pressure")
    return dict(
        **row,
        minimum_drop_margin_mv=min(t["drop_margin_mv"] for t in v["terminals"]),
        request=sha256(rq).hexdigest(),
        answer=sha256(rs).hexdigest(),
    )


def controls(q, answer, key):
    """Exercise mutations on one valid pressure answer, in memory only."""
    expected = pressure(q, answer, key)
    rejected = {}

    def bad(label, edit):
        request = deepcopy(q)
        response = deepcopy(answer)
        edit(request, response)
        try:
            pressure(request, response, key)
        except ValueError as error:
            rejected[label] = str(error)
        else:
            raise AssertionError("unblocked " + label)

    def fake(a, rise):
        a["max_rise_k"] = rise
        a["hotspot"][2] = q["conditions"]["ambient_c"] + rise
        a["thermal_margin_k"] = q["conditions"]["max_rise_c"] - rise

    bad("cool_without_heat", lambda p, a: fake(a, 0.0))
    bad("boolean_rise", lambda p, a: fake(a, True))
    bad("temperature_not_logged", lambda p, a: fake(a, answer["max_rise_k"] + 0.0001))
    bad("hotspot_edge", lambda p, a: a["hotspot"].__setitem__(0, [0, 0]))
    bad("over_budget", lambda p, a: a.update(iterations=9999))
    bad("empty_log", lambda p, a: a.update(iteration_log=[]))
    bad(
        "terminal_port",
        lambda p, a: a["port_volts"].__setitem__(
            a["terminals"][0]["sink"][0],
            1 + answer["port_volts"][a["terminals"][0]["sink"][0]],
        ),
    )
    bad("thermal_residual", lambda p, a: a["thermal"].update(residual_inf=100))
    bad(
        "lattice",
        lambda p, a: a["thermal"].update(nonzero=answer["thermal"]["nonzero"] + 2),
    )
    bad(
        "iteration_loss",
        lambda p, a: a["iteration_log"][-1].update(copper_w=a["copper_w"] + 0.0001),
    )
    bad("thermal_stop", lambda p, a: a["iteration_log"][-1].update(change_k=0.01))
    bad("conductor_peak", lambda p, a: a["conductors"][0].update(peak_branch_a=1e8))
    bad("kcl", lambda p, a: a["conductors"][0].update(kcl_a=0.1))
    bad("network", lambda p, a: a["conductors"][0]["solver"].update(iterations=4001))
    bad("joule", lambda p, a: a["conductors"][0]["joule_w"].update(sheet=100))
    bad("stale_request_token", lambda p, a: p["routes"].reverse())

    def sign(_, v):
        t = v["terminals"][0]
        t["feed_mv"] += 100
        t["return_mv"] -= 100

    bad("redistributed_drop", sign)
    need(pressure(q, answer, key) == expected, "control isolation")
    return rejected
