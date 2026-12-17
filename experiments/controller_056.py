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


def generate(pkg, root, engine, execute=None, *, generation=56, parallel=False):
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
    extra = {}
    if generation == 56:
        review = supply_copper_056.review
    elif generation >= 57:
        from supply_review_057 import review
        from clock_replay_057 import run as replay
        from mcu_probe_057 import assess as reference

        signed = read(root / "cold/cold.json")["runs"][0]["receipt"]
        live = replay(pkg, signed)
        boundary = live["result"]["summary"]
        need(
            boundary["mode"] == "explicit_package"
            and boundary["receipt_pinned"]
            and boundary["project"] is None
            and boundary["revision"] == receipt["revision"]
            and boundary["routes_sha256"] == doc["timing"]["routes_sha256"]
            and boundary["board"] == doc["key"],
            "clock subject",
        )
        bind("clock_replay", live)
        from clock_target_057 import run as target

        endpoint = target(pkg, signed)
        need(
            endpoint["identity"]["revision"] == receipt["revision"]
            and not endpoint["board_credit"]
            and len(endpoint["resource_rejections"])
            + len(endpoint["challenges"]["rejected"])
            == 35,
            "target-mode scope or checks",
        )
        bind("target_mode", endpoint)
        extra["external_clock"] = dict(
            window=endpoint["conditional_window"],
            scope=endpoint["exclusions"],
            board_credit=endpoint["board_credit"],
        )
        probes = reference(doc)
        need(
            probes["board_key"] == doc["key"] and not probes["qualified"],
            "probe witness",
        )
        bind("probe", probes)
        extra.update(clock_subject=boundary, probe=probes)
    else:
        raise ValueError("unknown diagnostics generation")
    # The alternate supply, resolution study, heat meshes, flux and
    # surface maps read the package and own disjoint output folders.
    # Defer publishing resolution evidence to preserve the serial order.
    from audit_batch import ordered
    from functools import partial

    pending = {}

    def resolution():
        from controller_059 import extend

        return extend(root, engine, execute, pending.__setitem__)

    def meshes():
        # The flux study reads every corresponding fine-grid pilot result.
        fine = refined_056.review(pkg, folder / "fine", engine, execute)
        if generation < 57:
            return fine, None
        from flux_057 import review as review_flux

        return fine, review_flux(pkg, folder / "flux", engine, execute)

    concurrent = parallel and execute is not None

    def bank(change):
        # Only the completed trial set and the verified probe are required.
        from mcu_limiter_057 import study

        upstream = study(
            pkg / "source.json",
            folder / "supply/network/trials.json",
            Path("library/mcu_fit56/parts.json"),
        )
        need(
            upstream["trials_sha256"] == change["response_sha256"]
            and upstream["accessory_source_configuration"]
            == extra["probe"]["configuration_sha256"]
            and not upstream["eligible_for_board"],
            "unbound upstream pressure",
        )
        if not concurrent:
            bind("upstream", upstream)
        from bank_heat_057 import review as branch_heat

        banks = branch_heat(
            pkg,
            folder / "supply/network/trials.json",
            folder / "bank-heat",
            engine,
            execute,
            compact=True,
        )
        for profile, row in zip(banks["layouts"], change["trials"], strict=True):
            need(
                profile["routes_sha256"] == row["repair"]["after"]
                and profile["board"] == row["repair"]["board"]
                and profile["trial"] == row["trial"]
                and profile["summary"]["corners"] == 16,
                "wrong alternative heat profile",
            )
        from bank_heat_controls_057 import controls as heat_controls

        guards = heat_controls(
            pkg, folder / "supply/network/trials.json", folder / "bank-heat"
        )
        need(
            len(guards["controls"]) == 23 and len(guards["thermal_controls"]) == 18,
            "thermal pressure coverage",
        )
        return upstream, banks, guards

    jobs = {"supply": partial(review, pkg, folder / "supply", engine, execute)}
    if generation >= 59:
        jobs["resolution"] = resolution
    jobs["mesh"] = meshes
    jobs["surface"] = partial(surface_056.review, pkg, folder / "sample", engine, execute)
    values = completed = None
    if concurrent:
        follow = (list(jobs).index("supply"), bank) if generation >= 57 else None
        results = ordered(list(jobs.values()), parallel=True, follow=follow)
        if follow is not None:
            completed = results.pop()
        values = dict(zip(jobs, results, strict=True))

    def take(key):
        return jobs[key]() if values is None else values.pop(key)

    change = take("supply")
    if generation >= 57:
        if completed is None:
            upstream, banks, guards = bank(change)
        else:
            upstream, banks, guards = completed
            bind("upstream", upstream)
        bind("branch_thermal", banks)
        bind("branch_controls", guards)
        extra["alternative_heat"] = [r["summary"] for r in banks["layouts"]]
        extra["repair"] = dict(
            network=change["numerical"],
            projections=[
                {k: row[k]["projection"] for k in ("initial", "repair")}
                for row in change["fabrication"]["results"]
            ],
            adopted=change["adopted"],
        )
    bind("alternate", change)
    detail, flux = take("mesh")
    bind("mesh", detail)
    if generation >= 57:
        need(
            flux["revision"] == receipt["revision"]
            and flux["board"] == doc["key"]
            and flux["routes_sha256"] == doc["timing"]["routes_sha256"],
            "stale flux",
        )
        bind("transport", flux)
        extra["transport"] = dict(
            qualified=flux["mesh_qualified"],
            span_k=flux["span_k"],
            data=[
                {
                    k: v[k]
                    for k in (
                        "pitch_um",
                        "h_w_m2k",
                        "selected",
                        "rise_k",
                        "delta_k",
                        "status",
                    )
                }
                for v in flux["data"]
            ],
        )
    parts = take("surface")
    bind("temperature", parts)
    if generation >= 59:
        extra.update(take("resolution"))
        for label, item in pending.items():
            bind(label, item)
    if generation >= 60:
        from controller_060 import review_control

        extra.update(review_control(root, engine, execute, bind, parallel=parallel))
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
        schema="ControllerEvidence/4" if generation >= 60 else "ControllerEvidence/3" if generation == 59 else (
            "ControllerEvidence/2" if generation in (57, 58) else "ControllerEvidence/1"
        ),
        revision=receipt["revision"],
        source_sha256=sha(pkg / "source.json"),
        routes_sha256=doc["timing"]["routes_sha256"],
        engine=engine,
        evidence=data,
        conditional=dict(
            **extra,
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
