"""Verify two D-clock reports and reconstruct trial energies independently."""

from argparse import ArgumentParser
from decimal import Decimal, localcontext
from hashlib import sha256
from pathlib import Path
from math import isfinite
import json


def require(test, label):
    if not test:
        raise ValueError(label)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def energy(source, case, point):
    # Instead of the script's mask slab formula, split each vertical integral
    # into bottom and top pieces using their exact power-antiderivatives.
    D = Decimal
    with localcontext() as ctx:
        ctx.prec = 45
        pi = D("3.1415926535897932384626433832795028841971694")
        perm = D(str(case["mask_er"]))
        h = D(str(source["face_um"])) / 1000
        copper = D(str(source["copper_um"])) / 1000
        er = D(str(source["face_er"]))
        s, p, H, q = [D(str(point[k])) for k in ("radius_mm", "p", "height_mm", "q")]
        require(
            0 < s <= D(str(source["pair_gap_um"])) / 2000 and H > 0 and min(p, q) >= 1,
            "inadmissible support",
        )
        split = max(D(0), 1 - D(str(case["cover_um"])) / (H * 1000))

        def integral(e):
            exponent = e + 1
            return ((perm * (1 - split**exponent)) + split**exponent) / exponent

        top0 = H * integral(2 * q)
        top1 = q * q / H * integral(2 * q - 2)
        power = 0
        for item in source["features"]:
            A = D(str(item["sum_area_mm2"]))
            P = D(str(item["sum_perimeter_mm"]))
            N = D(item["count"])
            require(
                item["l2_void_clearance_um"] >= 0
                and D(str(item["clearance_um"])) >= 1000 * s,
                "invalid clearance",
            )

            def annulus(e):
                return P * s / (e + 1) + 2 * pi * N * s * s * (
                    1 / (e + 1) - 1 / (e + 2)
                )

            tail = annulus(2 * p)
            grad = p * p / (s * s) * annulus(2 * p - 2)
            power += (
                (A + tail) * top1
                + tail * er / h
                + grad * (top0 + er * h / 3 + copper * perm)
            )
        return float(power * D("0.008855") / 4)


def examine(input_path, source, report):
    require(digest(input_path) == report["input_sha256"], "input_sha256")
    require(
        digest(Path(__file__).with_name("d_clock.py")) == report["script_sha256"],
        "script_sha256",
    )
    require(
        report["revision"] == source["revision"]
        and report["route_sha256"] == source["routes_sha256"],
        "board identity",
    )
    require(
        report["guaranteed"] is False and report["measured"] is False, "claim elevation"
    )
    expected = {
        (1.0, 0.0),
        (3.5, 20.0),
        (4.45, 20.0),
        (4.45, 40.0),
        (5.0, 60.0),
        (4.45, 3000.0),
        (5.0, 3000.0),
    }
    require(
        len(report["cases"]) == len(expected)
        and {(v["mask_er"], v["cover_um"]) for v in report["cases"]} == expected,
        "case coverage",
    )
    count = 0
    errors = []
    levels = [x["grid"] for x in report["cases"][0]["levels"]]
    require(
        levels
        and all(2 <= v <= 64 for v in levels)
        and all(j == 2 * i for i, j in zip(levels, levels[1:])),
        "grid range",
    )
    for case in report["cases"]:
        previous = float("inf")
        require([x["grid"] for x in case["levels"]] == levels, "nested grid")
        for point in case["levels"]:
            n = point["grid"]
            require(point["trials"] == n * (n + 1) ** 2, "trials")
            count += point["trials"]
            require(0 < point["upper_pf"] <= previous + 1e-12, "trial refinement")
            previous = point["upper_pf"]
            errors.append(abs(energy(source, case, point) - previous))
    require(count == report["trials"] and max(errors) < 1e-10, "energy")
    scan = report["negative_resistance_scan"]
    require(
        len(scan) == 201
        and all(
            z["points"] == 162
            and abs(z["mutual_pf"] - i * source["anchor_pf"] / 200) < 1e-12
            and z["max_relative_error"] < 1e-10
            for i, z in enumerate(scan)
        ),
        "gain scan",
    )
    require(
        set(report["rejected"])
        == {"count", "clearance_um", "overflow", "l2_void_clearance_um"},
        "controls",
    )
    require(
        report["workers"] > 0
        and isfinite(report["elapsed_s"])
        and report["elapsed_s"] > 0,
        "timing",
    )
    return max(errors)


def pair(input_path, arm, local):
    data = json.loads(input_path.read_bytes())
    ignore = ["machine", "python", "workers", "elapsed_s"]
    runs = []
    proof = []
    for path in [arm, local]:
        q = json.loads(path.read_bytes())
        proof.append(
            dict(
                sha256=digest(path),
                decimal_energy_max_difference_pf=examine(input_path, data, q),
                **{k: q[k] for k in ignore},
            )
        )
        runs.append(q)
    require(
        proof[0]["machine"].lower() in ("aarch64", "arm64")
        and proof[1]["machine"].lower() in ("amd64", "x86_64"),
        "machine pair",
    )
    x, y = runs
    diff = []
    for a, b in zip(x["negative_resistance_scan"], y["negative_resistance_scan"]):
        diff.append(abs(a.pop("max_relative_error") - b.pop("max_relative_error")))
    for item in runs:
        for key in ignore:
            item.pop(key)
    require(x == y and max(diff) < 1e-28, "numerical mismatch")
    return dict(
        arm64=proof[0],
        x86_64=proof[1],
        input_sha256=x["input_sha256"],
        script_sha256=x["script_sha256"],
        revision=x["revision"],
        route_sha256=x["route_sha256"],
        trials=x["trials"],
        residual_differences=sum(e > 0 for e in diff),
        max_residual_difference=max(diff),
        results=[
            dict(
                mask_er=c["mask_er"],
                cover_um=c["cover_um"],
                upper_pf=[v["upper_pf"] for v in c["levels"]],
                ratio_at_bound=c["if_all_board"]["ratio_min"],
            )
            for c in x["cases"]
        ],
        crossings_pf=x["ratio_five_crossings_pf"],
        measured=False,
        guaranteed=False,
    )


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("--input", required=True, type=Path)
    p.add_argument("--arm64", required=True, type=Path)
    p.add_argument("--amd64", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    doc = pair(args.input, args.arm64, args.amd64)
    with args.out.open("x", encoding="utf8", newline="\n") as h:
        json.dump(doc, h, indent=2, allow_nan=False)
        h.write("\n")
    print(
        doc["revision"],
        doc["max_residual_difference"],
        doc["arm64"]["decimal_energy_max_difference_pf"],
    )
