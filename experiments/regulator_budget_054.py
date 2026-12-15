"""Independent, conditional DC corner budgets. No executable or field solve required."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from math import isclose, isfinite
from pathlib import Path

TI = "TPS7A2033PDBVR"
ADI = "ADP151AUJZ-3.3-R7"
FREE = "TLV73333PDBVR"
BULK = "C2012X7R1E475K125AB"
UF = {
    BULK: 4.7,
    "C2012X7R1E105K125AB": 1.0,
    "C2012X7R2A104K125AA": 0.1,
    "C1005X7R1H103K050BB": 0.01,
}
SOURCES = {
    TI: [
        "https://www.ti.com/lit/ds/symlink/tps7a20.pdf",
        "SBVS338H §§5.3,5.5,6.3.2,7.1.2",
    ],
    ADI: [
        "https://www.analog.com/media/en/technical-documentation/data-sheets/ADP151.pdf",
        "Rev J tables 1,2,5, p.12 and pp.22–23",
    ],
    FREE: ["https://www.ti.com/lit/ds/symlink/tlv733p.pdf", "Rev C §§6.3,6.5, p.16"],
    BULK: [
        "https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no=" + BULK,
        "Electrical characteristics, reflow land pattern, reference-only characteristic curves",
    ],
    "X7R": [
        "https://product.tdk.com/en/system/files/dam/doc/product/capacitor/ceramic/mlcc/specification/mlccspec_commercial_general_midvoltage_en.pdf",
        "GC11010030 pp.7–8 tests 4,5,7. No voltage applied for Class 2 TC.",
    ],
}
# Device, joint limits (min/max offset in mV), VIN range, Iout range, nominal
# capacitor table condition in uF. ADP current bounds are both strict.
MODELS = {
    TI: ((-49.5, 49.5), (3.6, 6), (1, 300), False),
    ADI: ((-82.5, 49.5), (3.7, 5.5), (0.1, 200), True),
}


def need(ok, why):
    if not ok:
        raise ValueError(why)


def unique(seq):
    rows = list(seq)
    need(len(rows) == 1, "absent or duplicate")
    return rows[0]


def digest(raw):
    return sha256(raw).hexdigest()


def canonical(value):
    return digest(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    )


def budget(drop_mv, offset_mv):
    """Signed D = Vsource - Vsink. Include negative transfer at the top corner."""
    negative, positive = drop_mv
    need(
        all(isfinite(x) for x in (negative, positive, *offset_mv))
        and negative <= positive
        and offset_mv[0] <= offset_mv[1],
        "invalid interval",
    )
    lo = 3300 + offset_mv[0] - positive
    hi = 3300 + offset_mv[1] - negative
    return dict(
        terminal_mv=[lo, hi],
        remaining_mv=[lo - 3201, 3399 - hi],
        extra_absolute_error_mv=min(lo - 3201, 3399 - hi),
        max_permitted_regulator_offset_mv=[-99 + positive, 99 + negative],
    )


def retention(uf, min_uf):
    need(isfinite(uf) and uf > 0 and isfinite(min_uf) and min_uf > 0, "capacitance")
    return min_uf / (0.90 * 0.85 * uf)


def land(part):
    package = part["package"]
    pads = sorted(package["sites"])
    need([p[0] for p in pads] == ["1", "2"], "two terminals")
    a, z = [p[3] for p in pads]
    first, last = [package["lands"][p[4]] for p in pads]
    need(
        a[1] == z[1]
        and first["rect"]
        and last["rect"]
        and first["size"] == last["size"],
        "rectangular lands",
    )
    width, depth = first["size"]
    gap = abs(z[0] - a[0]) - width
    return dict(
        gap_um=gap,
        land_um=[width, depth],
        reflow_recommended=900 <= gap <= 1200
        and 700 <= width <= 900
        and 900 <= depth <= 1200,
    )


def local(d):
    p = d["supply_audit"]
    source = p["regulation"]["limits"]
    need(
        source["tolerance_input_v"] == [3.6, 6]
        and source["tolerance_load_ma"] == [1, 300]
        and source["tolerance_enable_v"] == 1
        and source["tolerance_caps_uf"] == [1, 1]
        and source["loaded_ground_max_ua"] is None
        and source["c_out_effective_uf"] == [0.47, 200]
        and source["c_out_esr_max_mohm"] == 100
        and source["junction_c"] == [-40, 125]
        and source["output_tolerance"] == 0.015,
        "unreviewed conditions",
    )
    bom = d["schematic"]["bom"]
    topo = {p: n for n, pads in d["schematic"]["nets"].items() for p in pads}
    parts = {part["id"]: part for part in d["board"]["parts"]}
    need(
        len(parts) == len(d["board"]["parts"])
        and len(topo) == sum(map(len, d["schematic"]["nets"].values())),
        "duplicate",
    )
    regs = {r: v["bind"]["5"] for r, v in parts.items() if v["mpn"] == TI}
    need(len(regs) == 2 and set(regs.values()) == {"VCC", "VEXT"}, "split supply")
    result = {}
    for reg, rail in regs.items():
        need(
            parts[reg]["bind"] == {"1": "VIN", "2": "GND", "3": "VIN", "5": rail}
            and bom[reg] == TI,
            "enable or pin map",
        )
        need(
            all(topo[reg + "." + k] == v for k, v in parts[reg]["bind"].items()),
            "schematic vs board",
        )
        pins = {}
        for key, net in [("1", "VIN"), ("5", rail)]:
            pad = unique(a for a, b, *_ in d["bypass"] if b == reg + "." + key)
            ref, num = pad.split(".")
            v = parts[ref]
            need(
                v["mpn"] == bom[ref] == BULK
                and num == "1"
                and topo[pad] == net
                and topo[ref + ".2"] == "GND"
                and v["bind"] == {"1": net, "2": "GND"},
                "wrong bypass",
            )
            pins[key] = dict(id=ref, mpn=BULK, uf=UF[BULK], connection=net, **land(v))
        board = {}
        for pin in d["schematic"]["nets"][rail]:
            r, _ = pin.split(".")
            if r.startswith("C"):
                need(
                    parts[r]["bind"] == {"1": rail, "2": "GND"}
                    and topo[r + ".2"] == "GND"
                    and bom[r] == parts[r]["mpn"]
                    and bom[r] in UF,
                    "unreviewed parallel capacitance",
                )
                board[r] = UF[bom[r]]
        load = unique(
            x
            for x in p["domains"]
            if x["net"] == rail and x["name"] in ("preload", "external_bias")
        )
        r = unique(load["feed"]).split(".")[0]
        need(
            parts[r]["mpn"] == bom[r] == "CRCW08052K20FKEA"
            and parts[r]["bind"] == {"1": rail, "2": "GND"}
            and load["returns"] == [r + ".2"],
            "preload",
        )
        need(load["source"] == [reg + ".5", reg + ".2"], "preload supply")
        total = sum(board.values())
        result[rail] = dict(
            reg=reg,
            local=pins,
            preload=r,
            parallel_caps_uf=board,
            parallel_nominal_uf=total,
            before_bias_high_uf=total * 1.10 * 1.15,
            room_before_bias_uf=200 - total * 1.10 * 1.15,
            enable_tie_recommended=parts[reg]["bind"]["1"] == parts[reg]["bind"]["3"],
            accuracy_fixture_enable_v=source["tolerance_enable_v"],
            actual_enable_net=parts[reg]["bind"]["3"],
            local_caps_equal_accuracy_fixture=all(x["uf"] == 1 for x in pins.values()),
            local_retention_needed=retention(UF[BULK], 0.47),
            effective_uf=None,
            esr_mohm=None,
            external_cap_uf=None,
        )
    return result


def corner(power, ledger, replay, key):
    facts = {x["name"]: x for x in power[key]}
    solved = {x["name"]: x for x in replay[key]["domains"]}
    need(
        facts.keys() == solved.keys()
        and len(solved) == len(replay[key]["domains"]) == len(power[key]),
        "domains",
    )
    need(
        power["input_connector_v"] == [4.75, 5.25]
        and power["regulation"]["rail_v"] == 3.3
        and power["regulation"]["output_tolerance"] == 0.03,
        "voltage spec",
    )
    for record in solved.values():
        low, high = record["interval_mv"]
        need(
            isfinite(low)
            and isfinite(high)
            and low <= 0 <= high
            and isclose(
                max(abs(low), abs(high)),
                record["variable_ma_case_mv"],
                rel_tol=1e-9,
                abs_tol=1e-10,
            ),
            "copper interval or magnitude",
        )
    out = {}
    for rail, item in ledger.items():
        reg = item["reg"]
        down = [v for v in facts.values() if v["net"] == rail]
        inp = unique(
            v for v in facts.values() if v["feed"] == [reg + ".1"] and v["net"] == "VIN"
        )
        need(
            inp["returns"] == [reg + ".2"]
            and all(v["source"] == [reg + ".5", reg + ".2"] for v in down),
            "wrong regulator",
        )
        current = sum(v["current_a"] for v in down) * 1e3
        need(
            isclose(inp["current_a"] * 1e3 - current, 2.00025, abs_tol=1e-9),
            "ground stress",
        )
        low, high = solved[inp["name"]]["interval_mv"]
        vin = (4.75 - high / 1e3, 5.25 - low / 1e3)
        limits = [solved[x["name"]]["interval_mv"] for x in down]
        drop = (min(x[0] for x in limits), max(x[1] for x in limits))
        row = {}
        for model, (offset, inputs, loads, strict) in MODELS.items():
            fixed = budget(drop, offset)
            # Conditional self-consistency in the regulated DC state, not startup.
            floor = fixed["terminal_mv"][0] / (2200 * 1.01 * 1.0055)
            inside = (
                (loads[0] < floor <= current < loads[1])
                if strict
                else (loads[0] <= floor <= current <= loads[1])
            )
            row[model] = dict(
                **fixed,
                regulated_preload_floor_ma=floor,
                conditional_load_window=inside,
                conditional_input_window=inputs[0] <= vin[0] <= vin[1] <= inputs[1],
                local_retention_needed=retention(
                    UF[BULK], 0.7 if model == ADI else 0.47
                ),
                actual_board_qualified=False,
            )
        out[rail] = dict(
            reg=reg,
            dc_pressure_demand_ma=current,
            vin_v=vin,
            signed_drop_mv=drop,
            models=row,
            status="UNKNOWN",
            scope="Conditional signed copper drop. ADP151 uses the same copper and demand solely to budget a replacement.",
        )
    return out


def inspect(src, report, routes):
    raw = src.read_bytes()
    d = json.loads(raw)
    raw_report = report.read_bytes()
    c = json.loads(raw_report)
    candidate = c["candidate"]
    need(
        c["source_sha256"] == digest(raw)
        and c["board"] == d["key"]
        and c["parent_routes"] == canonical(d["routes"])
        and candidate["routes"] == canonical(json.loads(routes.read_bytes()))
        and candidate["status"] == "ok"
        and c["geometry"]["geometry_drc"],
        "identity",
    )
    ledger = local(d)
    need(
        [x["replay"]["grid_um"] for x in c["dc"]] == [500, 400]
        and len(candidate["matrices"]) == len(set(candidate["matrices"])) == 2,
        "two grids",
    )
    grids = []
    for block, matrix in zip(c["dc"], candidate["matrices"], strict=True):
        replay = block["replay"]
        need(
            replay["refine"] == 4
            and replay["board"] == c["board"]
            and 0 <= replay["residual_a"] < 1e-7,
            "grid condition",
        )
        grids.append(
            dict(
                grid_um=replay["grid_um"],
                matrix=matrix,
                **{
                    name: corner(d["supply_audit"], ledger, replay, name)
                    for name in ("domains", "declared_domains")
                },
            )
        )
    return dict(
        board=c["board"],
        source=digest(raw),
        routes=candidate["routes"],
        prior=digest(raw_report),
        sources=SOURCES,
        supply=ledger,
        grids=grids,
        qualified=False,
        measured=False,
        status="UNKNOWN",
        gaps=[
            "EN and local capacitances differ from accuracy fixture",
            "effective capacitance and ESR over bias/temperature/age plus external C",
            "loaded ground current and enable current over line/load",
            "actual junction temperatures and simultaneous load limits",
            "startup and transient response",
        ],
        scope="Reads a previously independently checked matrix report. No new matrix or thermal solve. The original report must be regenerated from authenticated inputs. TI IG+EN 2.00025mA pressure only. No transferable release credit.",
    )


if __name__ == "__main__":
    cli = ArgumentParser()
    for key in ("source", "checked", "routes", "out"):
        cli.add_argument("--" + key, type=Path, required=True)
    a = cli.parse_args()
    data = inspect(a.source, a.checked, a.routes)
    with a.out.open("x", encoding="utf8") as f:
        json.dump(data, f, indent=2, allow_nan=False)
    for row in data["grids"]:
        print(
            row["grid_um"],
            [
                (
                    rail,
                    r["models"][TI]["remaining_mv"],
                    r["models"][ADI]["remaining_mv"],
                )
                for rail, r in row["domains"].items()
            ],
        )
