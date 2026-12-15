"""Attach per-revision pressure evidence. No candidate can replace the primary design."""

from pathlib import Path
from types import SimpleNamespace
import json
from common_024 import enc, sha, save
from thermal_gate_055 import read, need
from clock_service_056 import audit as service
from clock_shunts_056 import run as shunts
from mcu_leakage_056 import assess as leakage
from bias_window_056 import assess as bias
import surface_056
import refined_056
import supply_copper_056

HERE = Path(__file__).resolve().parent


def generate(pkg, root, engine, execute=None):
    doc = read(pkg / "source.json")
    receipt = read(pkg / "receipt.json")
    need(
        sha(pkg / "source.json") == receipt["entries"]["source.json"]
        and receipt["board"] == doc["key"],
        "unbound evidence",
    )
    folder = root / "physical"
    if execute is not None:
        need(sha(execute) == engine, "diagnostic executable")
        folder.mkdir()
    data = {}

    def bind(name, observed):
        path = folder / (name + ".json")
        if execute is not None:
            save(path, observed)
        need(json.loads(enc(observed)) == read(path), name + " mismatch")
        data[name] = sha(path)

    windows = bias(doc, read(root / "loads.json"), read(root / "audit/mcu_io.json"))
    bind("contacts", windows)
    demand = leakage(doc)
    bind("leakage", demand)
    fitted = service(pkg, mutate=True)
    bind("service", fitted)
    from m20_interface_056 import audit as interface

    mate = interface(pkg, mutate=True)
    need(
        mate["identity"] == fitted["identity"] and not mate["socket_installed"],
        "cross-package contact proof",
    )
    bind("interface", mate)
    choices = []
    for name, extra in (
        ("simple", None),
        ("mounted_pressure", HERE / "clock_pressure_056.json"),
    ):
        args = SimpleNamespace(
            package=pkg,
            exe=execute,
            extension=Path("library/timing/shunts.json"),
            board_profile=extra,
            vendor_pdf=None,
            request=None,
            profile=None,
        )
        proof = shunts(args)
        target = folder / (name + ".json")
        if execute is None:
            archived = read(target)
            need(
                archived["native_checked"]
                and archived["exe"] == engine
                and archived.get("frozen_replay")
                and archived.get("native_rejected"),
                "shunt native run",
            )
            need(
                {k: archived[k] for k in proof if k != "native_checked"}
                == json.loads(
                    enc({k: v for k, v in proof.items() if k != "native_checked"})
                ),
                "shunt calculation",
            )
            proof = archived
        bind(name, proof)
        choices.append(
            {
                k: proof[k]
                for k in (
                    "profile",
                    "decision",
                    "current",
                    "proposal",
                    "compared",
                    "eligible",
                )
            }
        )
    change = supply_copper_056.review(pkg, folder / "supply", engine, execute)
    bind("alternate", change)
    detail = refined_056.review(pkg, folder / "fine", engine, execute)
    bind("mesh", detail)
    parts = surface_056.review(pkg, folder / "sample", engine, execute)
    bind("temperature", parts)
    need(
        all(
            v["revision"] == receipt["revision"]
            and v["board"] == doc["key"]
            and v.get("routes_sha256", doc["timing"]["routes_sha256"])
            == doc["timing"]["routes_sha256"]
            for v in (change, detail, parts)
        ),
        "cross-revision field results",
    )
    return dict(
        schema="ControllerEvidence/1",
        revision=receipt["revision"],
        source_sha256=sha(pkg / "source.json"),
        routes_sha256=doc["timing"]["routes_sha256"],
        engine=engine,
        evidence=data,
        conditional=dict(
            interface={
                k: mate[k]
                for k in (
                    "terminals",
                    "board_pin_legend_checked",
                    "status",
                    "missing",
                    "socket_installed",
                )
            },
            service=fitted["scopes"],
            shunts=choices,
            reference_contact=dict(
                corners=windows["corners"],
                pass_static=windows["all_static_within"],
                switches_pcb_c=parts["switch_max_board_c"],
                air_c=parts["local_ambient_c"],
            ),
            leakage=dict(
                upper_ma=demand["operating_upper_ma"], unknown=demand["unknown"]
            ),
            mesh=dict(
                pressure_span_k=detail["span_k"],
                samples=[
                    {
                        k: r[k]
                        for k in ("pitch_um", "h_w_m2k", "cells", "rise_k", "passed")
                    }
                    for r in detail["data"]
                ],
                surface_exceeded=parts["failures"],
            ),
            alternate=[
                {k: v[k] for k in ("status", "connected", "failed_bypass", "expanded")}
                for v in change["trials"]
            ],
        ),
        measured=False,
        qualified=False,
    )
