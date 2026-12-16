"""Synthetic fixtures for the verifier only. Never write to the review directory."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from hashlib import sha256

from common_024 import enc
from application_058 import archive, context, evaluate, need, fingerprint


def fixtures(ctx):
    docs = {}
    for ref, pins in ctx["physical"].items():
        p = ctx["parts"][ref]
        row = dict(
            mpn=p["mpn"],
            pvt="full_rated_input_load_temperature",
            review_sha256="a" * 64,
        )
        docs[ref] = row
        if ref == ctx["mcu"]:
            row.update(
                mode="simultaneous_interfaces_and_reset",
                startup="vdda_first_vddio2_requires_vdd",
                injection="bounded_all_states",
                logic="guaranteed_operating_corners",
                voltage={
                    k: [3.24, 3.36]
                    for k in ("VDD_1", "VDD_2", "VDDA", "VDDIO2", "VBAT")
                },
                vdda_minus_vdd_mv={k: [0.0, 0.32] for k in ("VDD_1", "VDD_2")},
                ground_spread_mv=2,
                vdd_spread_mv=1,
                minimum_fall_us_per_v=22,
                pd_mw=135,
                junction_max_c=65,
                rise_k=17,
                pin_ma={
                    k: ([0, 0] if v is None else [-1.0, 1.0]) for k, v in pins.items()
                },
            )
        else:
            contacts = {}
            for k, v in pins.items():
                window = {
                    "VCC": [3.25, 3.34],
                    "VEXT": [3.22, 3.35],
                    "VIN": [4.75, 5.25],
                    "GND": [-0.01, 0.01],
                }.get(v, [0.0, 3.35])
                contacts[k] = dict(
                    net=v,
                    v=window,
                    a=[0, 0] if v is None else [-0.2, 0.2],
                    hot_limit_a=0.3,
                    limit_c=[0, 85],
                    hot_c=51,
                    rise_k=6,
                    pair_mohm_max=60,
                )
                if k in ctx["active"][ref]:
                    contacts[k].update(low_v=[0.0, 0.3], high_v=[2.9, 3.35])
            row.update(
                mate=p["conditions"]["mate_candidate"],
                coverage=dict(
                    ambient_c=list(ctx["ambient"]),
                    input_v=list(ctx["vin"]),
                    available_external_ma=ctx["external_ma"],
                ),
                mated_working_vdc=6,
                orientation="verified_pin_map",
                alignment="worst_case_clear",
                joint_rating="installed_array_all_returns",
                derating_basis="simultaneous_hot",
                ground_model="signed_including_external_offsets",
                mechanical_margin_um=2,
                contacts=contacts,
                allowed_loss_mw=90,
                insulation_mohm_min=500,
            )
    return docs


def run(pkg, erc, rules):
    c = context(pkg, erc, rules)
    data = fixtures(c)
    m = c["mcu"]
    ref = next(r for r, pins in c["physical"].items() if "VIN" in pins.values())
    need(
        all(v["status"] == "PASS" for v in evaluate(c, data)["components"].values()),
        "positive control",
    )
    need(len(evaluate(c, {})["missing"]) == len(data), "absence")
    rejected = []

    def bad(label, mutate, fail=None):
        altered = deepcopy(data)
        mutate(altered)
        try:
            result = evaluate(c, altered)
        except ValueError:
            need(fail is None, label)
        else:
            need(fail and result["failed"] == [fail], label)
        rejected.append(label)

    def pin(**args):
        return lambda obj: obj[ref]["contacts"]["1"].update(args)

    def chip(**args):
        return lambda obj: obj[m].update(args)

    bad("incomplete_header", lambda x: x[ref]["contacts"].pop("1"))
    bad("mismatch", lambda x: x[ref].update(mate="not installed"))
    bad("unrated", lambda x: x[ref].update(derating_basis="nominal"))
    bad("alignment", lambda x: x[ref].update(mechanical_margin_um=0))
    bad("understated_contact", pin(pair_mohm_max=0))
    bad("reversed_power", pin(net="GND"))
    bad("duty", pin(a=[0.0, 0.001]))
    bad("hot", pin(hot_c=81, rise_k=36), ref)
    bad("short", pin(a=[0.0, 0.8]), ref)
    bad("load", pin(hot_limit_a=3.1))
    bad("insulation", lambda x: x[ref].update(insulation_mohm_min=50), ref)
    bad("missing_pad", lambda x: x[m]["pin_ma"].pop("1"))
    bad("power_up", chip(startup="common_net"))
    bad("temperature_only", chip(pvt="ambient"))
    bad("timing", chip(minimum_fall_us_per_v=19.999), m)
    bad(
        "transient_drop",
        lambda x: x[m]["vdda_minus_vdd_mv"]["VDD_1"].__setitem__(0, -0.0001),
        m,
    )
    bad("spread", chip(ground_spread_mv=50.001), m)
    bad("current", lambda x: x[m]["pin_ma"].update({"24": [0, 120]}), m)
    bad("power", chip(pd_mw=371), m)
    bad("infinite", chip(junction_max_c=float("inf")))
    bad("bool", chip(pd_mw=True))
    bad("omitted_feed", lambda x: x[m]["voltage"].pop("VBAT"))
    bad(
        "nc_current",
        lambda x: x[m]["pin_ma"].update(
            {next(pin for pin, v in c["physical"][m].items() if v is None): [0, 1]}
        ),
    )
    with (
        TemporaryDirectory() as tmp,
        patch("application_058.REVIEW_DIR", Path(tmp)),
        patch("application_058.REVIEWED", {}) as registry,
    ):

        def put(raw, suffix):
            key = sha256(raw).hexdigest()
            (Path(tmp) / (key + suffix)).write_bytes(raw)
            return key

        binding = c["binding"]
        subject = fingerprint(binding)
        token = put(b"test only", ".evidence")
        docs = {
            k: put(
                enc(
                    dict(
                        subject=subject,
                        reference=k,
                        grade="reviewed_joint_operating_envelope",
                        locator="test",
                        basis_sha256=token,
                        ratings=v,
                    )
                ),
                ".json",
            )
            for k, v in data.items()
        }
        manifest = put(
            enc(dict(schema="FittedApplication/1", binding=binding, components=docs)),
            ".json",
        )
        need(not archive(binding), "unreviewed manifest")
        registry[subject] = manifest
        need(set(archive(binding)) == set(data), "valid test manifest")
        for k in binding:
            need(not archive(dict(binding, **{k: "f" * 64})), "binding " + k)
            rejected.append("stale_" + k)
        (Path(tmp) / (token + ".evidence")).write_bytes(b"tampered")
        try:
            archive(binding)
        except ValueError:
            rejected.append("altered_evidence")
        else:
            raise AssertionError("altered archive")
    return dict(
        rejected=rejected,
        scope="Synthetic verifier controls only. No installed evidence.",
    )
