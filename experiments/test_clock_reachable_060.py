"""Regression for the live proof path. All synthetic inputs exist in memory only."""

import argparse
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.append(str(Path("experiments").resolve()))
import clock_service_056 as svc  # noqa:E402

# Some legacy imports prepend experiments to sys.path. Restore the overlay.
sys.path.insert(0, str(HERE))
import clock_replay_057 as replay  # noqa:E402
from clock_applicability_060 import fitted_domain  # noqa:E402
from test_clock_applicability_060 import fixture  # noqa:E402

fit = svc.fitted
need = svc.need


@contextmanager
def memory_files(blobs):
    """Use the real parsers, digests, interval checks and projection code."""
    original = Path.read_bytes

    def read(p):
        if p.name in ("source.json", "receipt.json", "fitted_clock.json"):
            key = p.resolve()
            if key in blobs:
                return blobs[key]
        return original(p)

    with patch.object(Path, "read_bytes", read):
        yield


def refreshed(source, origin):
    """Synthetic metadata only. No package, receipt, or registry is emitted."""
    proof = fit.recompute(source)
    t = source["timing"]
    t["contract"]["fitted_proof"] = proof
    t["unknown"] = list(proof["missing"])
    t["contract"]["not_verified"] = proof["missing"] + proof["violations"]
    signal = source["signal_check"]
    signal["unverified"] = list(t["contract"]["not_verified"])
    bus = proof["m07"]
    signal["service"].update(status=bus["status"], guaranteed_hz=bus["guaranteed_hz"])
    signal["failures"] = [x for x in signal["failures"] if x != "physical_service"]
    if bus["status"] == "FAIL":
        signal["failures"].append("physical_service")
    signal["status"] = "failed" if signal["failures"] else "conditional"
    before = deepcopy(origin)
    before["signal_check"] = signal
    before["entries"]["source.json"] = replay.checksum(source)
    return before


def installed_fixture(t):
    library = svc.read(fit.LIB / "hse" / "parts.json")
    part = t["current"]["mpn"]
    source = (
        svc.read(fit.LIB / "mcu_carrier" / "parts.json")
        if part in library["interfaces"]["imports"]["mcu_carrier"]
        else library
    )
    return fitted_domain(
        t, library["parts"][t["contract"]["crystal"]], source["parts"][part]
    )


def isolated_service_projection(reject):
    """No board, registry entry or physical solution. Test only the final projection."""
    target = 400000
    state = dict(status="PASS", guaranteed_hz=target, finite_edge_shortfall_hz=0)
    synthetic = dict(
        binding={"bus_hz": target},
        source={"unit_test": True},
        bounds={"period_ns": [2500, 2500, 0]},
        m06={"status": "PASS"},
        m07=state,
        missing=[],
        violations=[],
    )
    signal = dict(
        service=dict(status="PASS", target_hz=target, guaranteed_hz=target), failures=[]
    )
    fit._service_projection(synthetic, signal)
    for name, change in {
        "unverified source": dict(source=None, bounds={}),
        "residual": dict(m07=state | {"finite_edge_shortfall_hz": 1}),
        "oscillator": dict(m06=dict(status="UNKNOWN")),
        "missing": dict(missing=["missing"]),
        "negative": dict(violations=["violation"]),
        "wrong target": dict(binding=dict(bus_hz=target - 1)),
        "zero rate": dict(m07=state | {"guaranteed_hz": None}),
    }.items():
        reject(
            "projection " + name,
            lambda: fit._service_projection(synthetic | change, signal),
        )


def exercise(package, trusted_receipt):
    package = package.resolve()
    ordinary = replay.run(package, trusted_receipt)
    original = ordinary["result"]["summary"]
    need(
        original["receipt_pinned"] and original["mode"] == "explicit_package",
        "active identity",
    )
    archive = replay.run()
    baseline = archive["result"]["summary"]
    need(
        baseline["M06"] == baseline["M07"] == "UNKNOWN"
        and baseline["mounted_service_hz"] is None,
        "history changed",
    )
    origin = svc.read(package / "source.json")
    receipt = svc.read(package / "receipt.json")
    proof = fit.audit(origin, True)
    allowed = installed_fixture(origin["timing"])
    tested = []
    rejected = []

    def reject(label, call):
        try:
            call()
        except (ValueError, KeyError):
            rejected.append(label)
        else:
            raise AssertionError(label)

    reject("wrong receipt", lambda: replay.reference(package, "0" * 64))
    isolated_service_projection(reject)
    simulated = fixture(allowed, proof["rated_only"])
    for name, changes, states in [
        ("partial", {"drive_load_pf": [1, 1, 0]}, ("UNKNOWN", "UNKNOWN")),
        ("oscillator", {}, ("PASS", "UNKNOWN")),
        ("driver", {"drive_uw": [1, 200, 0]}, ("FAIL", "UNKNOWN")),
        ("protocol", {"high_ns": [300, 500, 0]}, ("PASS", "FAIL")),
    ]:
        synthetic = dict(
            source=dict(
                kind="validated_interval_model",
                scope="installed_pvt_self_clocked",
                sha256="b" * 64,
                url="https://example.invalid/synthetic",
                locator="in-memory unit test only",
            ),
            binding=proof["binding"],
            bounds=simulated | changes,
        )
        deck = fit.canonical(
            {
                "schema": "ClockSources/1",
                "rated": proof["binding"]["rated"],
                "reviewed": [synthetic],
            }
        )
        blobs = {fit.REGISTRY.resolve(): deck}
        with (
            memory_files(blobs),
            patch.object(fit, "APPROVED", sha256(deck).hexdigest()),
        ):
            reject("old proof " + name, lambda: fit.audit(origin, True))
            src = deepcopy(origin)
            rec = refreshed(src, receipt)
            blobs[package / "source.json"] = replay.canonical(src)
            blobs[package / "receipt.json"] = replay.canonical(rec)
            if package == replay.PUBLIC_PACKAGE.resolve():
                raise ValueError("use a non-archival work package for memory controls")
            fake_digest = replay.checksum(rec)
            reject(
                "inherited receipt " + name,
                lambda: replay.reference(package, trusted_receipt),
            )
            reject(
                "archive switch " + name,
                lambda: fit.audit(src, True, published_056=True),
            )
            if name == "oscillator":
                # Rotating the live registry must not rewrite the archive.
                rerun = replay.run()
                replay.same(
                    rerun["result"]["summary"], baseline, "archive adopted current row"
                )
            out = replay.run(package, fake_digest)
            report = out["result"]["summary"]
            need(
                (report["M06"], report["M07"]) == states and report["project"] is None,
                "current state " + name,
            )
            need(
                report["mounted_service_hz"] is None
                and report["finite_edge_shortfall_hz"]
                == original["finite_edge_shortfall_hz"],
                "false rate credit",
            )
            need(len(out["integrated_rejections"]) == 25, "injection count")
            need(
                report["remaining"] == src["signal_check"]["unverified"],
                "dropped negative or missing",
            )
            need(report["reviewed"]["registry_sha256"] == fit.APPROVED, "wrong source")
            need(
                report["reviewed"]["bounds_sha256"]
                == replay.checksum(src["timing"]["contract"]["fitted_proof"]["bounds"]),
                "wrong scope",
            )
            need(
                len(svc.audit(package, mutate=True)["rejected"]) == 22,
                "service controls",
            )
            bad = deepcopy(src)
            bad["timing"]["contract"]["fitted_proof"]["m07"].update(
                status="PASS", guaranteed_hz=400000
            )
            bad["signal_check"]["service"].update(status="PASS", guaranteed_hz=400000)
            reject("false board credit " + name, lambda: fit.audit(bad, True))
            tested.append(name)

    replay.verify(ordinary, replay.run(package, trusted_receipt))
    return dict(
        synthetic_only=tested,
        projection_only=True,
        rejected=rejected,
        reference=dict(
            revision=original["revision"],
            M06=original["M06"],
            M07=original["M07"],
            receipt=original["receipt_sha256"],
            project=original["project"],
            mounted_service_hz=original["mounted_service_hz"],
            finite_edge_shortfall_hz=original["finite_edge_shortfall_hz"],
            integrated_controls=len(ordinary["integrated_rejections"]),
            archival_controls=len(archive["integrated_rejections"]),
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--expect-receipt", required=True)
    args = parser.parse_args()
    fit.LIB = Path("library").resolve()
    fit.REGISTRY = fit.LIB / "timing" / "fitted_clock.json"
    print(json.dumps(exercise(args.package, args.expect_receipt), allow_nan=False))
