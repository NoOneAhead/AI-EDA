"""Rebuild and cross-check the same fitted design for every controller analysis."""

from pathlib import Path
import sys
import os
import subprocess

from common_024 import EXE, read, save, sha
from pipeline_047 import run as pipeline
from verify_041 import python
from release_055 import cases, check, history

ROOT = Path("build/s58")
history.configure(ROOT)
PROJECT = history.OUT / "project58"
GENERATION = 58


def controller(*, split=False):
    from project_053 import project

    cases()
    python("test_surface_056")
    python("test_enclosure_056")
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "unittest",
            "discover",
            "-s",
            "experiments/bank_pressure",
            "-t",
            "experiments",
        ],
        check=True,
    )
    project(2, EXE.resolve(), PROJECT, generation=GENERATION, parallel=split)
    controls(split=split)


def controls(*, split=False):
    from refined_coupon_056 import sweep

    python("test_mcu_probe_057", PROJECT / "cold/initial/package/source.json")
    python(
        "test_mcu_limiter_057",
        PROJECT / "cold/initial/package/source.json",
        PROJECT / "physical/supply/network/trials.json",
        Path("library/mcu_fit56/parts.json"),
    )
    import flux_coupon_057
    import flux_limits_057

    save(
        PROJECT / "flux_coupon.json",
        flux_coupon_057.verify(EXE, Path(os.environ["AIEDA_056"])),
    )
    save(PROJECT / "flux_limits.json", flux_limits_057.verify(EXE))
    python("test_mcu_leakage_056", PROJECT / "cold/initial/package")
    save(PROJECT / "coupon.json", sweep(EXE, True, round_lands=GENERATION >= 68))
    from fit_controls_056 import negative

    guards = negative(
        EXE,
        PROJECT / "cold/initial/package/source.json",
        PROJECT / "physical/supply/network/trials.json",
    )
    assert len(guards["rejected"]) == 17
    save(PROJECT / "fit_controls.json", guards)
    save(PROJECT / "application_controls.json", review_inputs(write=True))
    if GENERATION >= 59:
        from controller_059 import controls as physics_controls

        save(PROJECT / "physics_controls.json", physics_controls(PROJECT, EXE))
    if GENERATION >= 60:
        from controller_060 import controls as control_checks

        package = PROJECT / "cold/initial/package"
        python("test_operating_060")
        subprocess.run([sys.executable, "-B", "experiments/test_choice_060.py"],
            env=dict(os.environ,SOURCE=str(package/"source.json"),SOURCE_SHA256=sha(package/"source.json")),
            check=True)
        python("test_thermal_bound_060")
        for method in ("applicability","joint","split","host","reachable","shunt","ramp"):
            python(f"test_clock_{method}_060","--package",package,
                   "--expect-receipt",sha(package / "receipt.json"))
        save(PROJECT / "control_checks.json", control_checks(PROJECT))
    if GENERATION>=61:
        import peer_061
        python("test_acceptance_stages")
        if GENERATION >= 62:
            python("test_interface_erc_062")
        if GENERATION >= 63:
            python("test_usb_signal")
        if GENERATION >= 65:
            python("test_process")
            python("test_transfer_factors")
        if GENERATION >= 66:
            python("test_port_fit")
        if GENERATION >= 67:
            python("test_usb_bus")
            python("test_reference_bridge")
        if split:
            peer_061.measure_project(PROJECT, EXE)
        else:
            peer_061.generate(PROJECT, EXE, generation=GENERATION)
            verify_phase_controls()


def verify_phase_controls():
    if GENERATION >= 65:
        for path in sorted((PROJECT / "peers").glob("*/cold/initial/package/receipt.json")):
            if read(path)["engine"] == "phase_bridge":
                python("test_phase_package", path.parent.parent)


def peers():
    import peer_061

    assert (PROJECT / "cold").is_dir()
    peer_061.generate(PROJECT, EXE, generation=GENERATION, include_primary=False)
    verify_phase_controls()


def cpu_groups():
    import psutil

    budget = read("examples/acceptance/public.json")["common"]["budget"]
    size = budget["logical_cpus"]
    allowed = sorted(psutil.Process().cpu_affinity())
    if len(allowed) < 2 * size:
        print("Insufficient separate CPUs, using the original release schedule.", flush=True)
        return None
    return allowed[:size], allowed[size:]


def review_inputs(write=False):
    if GENERATION >= 60:
        import mcu_io_060 as endpoints
    else:
        import mcu_io_058 as endpoints
    import application_controls_058 as apps
    import clock_bypass_058 as bypass
    import clock_bypass_controls_058 as controls
    import fraction_plate_058 as plate
    import json
    from common_024 import enc

    package = PROJECT / "cold/initial/package"
    receipt = sha(package / "receipt.json")
    params = package, receipt
    cases = apps.run(
        package,
        read(PROJECT / "audit/electrical.json")["m02"],
        read(PROJECT / "cold/initial/input.json")["common"],
    )
    assert len(cases["rejected"]) == 33
    ports = endpoints.controls(*params)
    clock = controls.run(*params)
    sheet = plate.run()
    assert ports["total"] == 60 and ports["individual_omissions"] == 238
    assert clock["total"] == 40 and len(sheet["controls"]) == 11
    for k, data in (
        ("endpoints", endpoints.audit(*params)),
        ("oscillator", bypass.generate(*params)),
        ("coupon_plate", sheet),
    ):
        path = PROJECT / "physical" / (k + ".json")
        if write:
            save(path, data)
        assert read(path) == json.loads(enc(data))
    checks = dict(contacts=ports, clock=clock, ratings=cases)
    if GENERATION >= 60:
        from test_contact_path_060 import controls as contact_path
        from test_shared_pclk_060 import controls as clock_pair

        checks["clock_pair"] = clock_pair(*params)
        assert checks["clock_pair"]["actual"] == read(PROJECT/"contract.json")["records"]["M08"]["evidence"]["shared_clock"]
        checks["series"] = contact_path(*params)
        assert checks["series"]["real"] == read(PROJECT/"contract.json")["records"]["M08"]["evidence"]["contact_path"]
    return json.loads(enc(checks))


def field():
    history.legacy.field()
    controller()


def gate(version=None):
    if version is None:
        version = f"0.{GENERATION}.0"
    check(version, PROJECT, GENERATION)
    if GENERATION >= 59:
        from controller_059 import gate as check_physics

        check_physics(PROJECT, EXE)
    if GENERATION >= 60:
        from controller_060 import controls as control_checks

        assert read(PROJECT / "contract.json")["diagnostics"]["schema"] == "ControllerEvidence/4"
        assert read(PROJECT / "control_checks.json") == control_checks(PROJECT)
    report = read(PROJECT / "contract.json")
    records = report["records"]
    controls = read(PROJECT / "coupon.json")
    assert controls["executable_sha256"] == sha(EXE)
    assert len(controls["rejected"]) == 16
    if GENERATION >= 68:
        disc = controls["circular"]
        assert "curved_face" in controls["rejected"] and disc["rejected_square"] is True
        assert disc["field_error_k"] < 1e-5 and disc["status"] == "limit_exceeded"
    assert {c["pitch_um"] for c in controls["cases"]} == {100, 125, 200, 250, 500}
    assert all(c["field_error_k"] < 1e-5 for c in controls["cases"])
    folder = PROJECT / "physical"
    assert len(read(PROJECT / "score_controls.json")["rejected"]) == 19
    controls = read(folder / "branch_controls.json")
    assert len(controls["controls"]) == 23 and len(controls["thermal_controls"]) == 18
    diags = report["diagnostics"]
    assert diags == read(folder / "summary.json")
    assert (
        diags["engine"] == report["engine"] and diags["revision"] == report["revision"]
    )
    assert (
        records["M07"]["evidence"]["service_audit"]
        == read(folder / "service.json")["scopes"]
    )
    assert len(read(folder / "service.json")["rejected"]) == 22
    interface = read(folder / "interface.json")
    assert len(interface["rejected"]) == 20
    assert interface["board_pin_legend_checked"]
    assert records["M08"]["evidence"]["contact_audit"]["corners"] > 0
    assert all(len(r["controls"]) == 12 for r in read(folder / "mesh.json")["data"])
    assert records["M02"]["evidence"]["application"]["binding"]["receipt"] == sha(
        PROJECT / "cold/initial/package/receipt.json"
    )
    assert read(PROJECT / "application_controls.json") == review_inputs()
    from mcu_io_058 import summary

    assert records["M08"]["evidence"]["endpoints"] == summary(
        read(folder / "endpoints.json")
    )
    field = read(folder / "transport.json")
    assert all(len(r["controls"]) == 24 and r["selected"] > 0 for r in field["data"])
    coupon = read(PROJECT / "flux_coupon.json")
    assert coupon["engine"] == sha(EXE) and coupon["legacy_compared"]
    assert coupon["field_error_k"] < 1e-5 and coupon["selected"] == 72
    assert read(PROJECT / "flux_limits.json")["full"]["selected"] == 0
    clk = read(folder / "clock_replay.json")
    assert len(clk["integrated_rejections"]) == 25
    assert records["M07"]["evidence"]["clock_subject"] == clk["result"]["summary"]
    assert records["M03"]["evidence"]["probe_profile"] == read(folder / "probe.json")
    change = read(folder / "alternate.json")
    proof = change["numerical"]
    cases = len(change["trials"])
    assert not change["adopted"] and cases > 0
    assert proof["cases"] == proof["analyzed"] == proof["two_grid_cut_count"] == cases
    assert proof["matrix_replays"] == 2 * cases
    assert all(
        row["repair"]["projection"] == "WITHIN_DECLARED_PROJECTION"
        for row in change["fabrication"]["results"]
    )
    for t in change["trials"]:
        assert (
            t["status"] == "ROUTED_GEOMETRY_ONLY"
            and t["final"]["status"] == "CONNECTED"
        )
        assert not t["repair"]["aperture_rollback"] and len(t["repair_controls"]) == 9
        assert not t["connectivity"]["open"]


def main(generation):
    global ROOT, PROJECT, GENERATION
    GENERATION = generation
    suffix = os.environ.get("AIEDA_RELEASE_RUN", "")
    if suffix and (not suffix.isascii() or not suffix.isalnum() or len(suffix) > 12):
        raise SystemExit("invalid AIEDA_RELEASE_RUN")
    ROOT = Path(f"build/s{generation}{suffix}")
    history.configure(ROOT)
    PROJECT = history.OUT / f"project{generation}"
    script = Path(__file__).name if generation>=61 else f"release_{generation:03}.py"
    actions = {
        f.__name__: f
        for f in (
            history.legacy.old.history,
            history.features,
            history.delivery,
            history.matrices,
            history.precision,
            history.legacy.old.ports,
            field,
            controller,
            controls,
            gate,
        )
    }
    separate = generation >= 63 and os.environ.get("AIEDA_SPLIT_RELEASE") == "1"
    if separate:
        actions.update(primary=lambda: controller(split=True),
                       legacy_field=history.legacy.field, peers=peers)
    if not __debug__ or len(sys.argv) != 2 or sys.argv[1] not in (*actions, "all"):
        raise SystemExit(
            f"python -B experiments/{script} all|" + "|".join(actions)
        )
    if sys.argv[1] == "all":
        from verify_050 import check as verify
        from verify_080 import decode

        assert callable(verify) and callable(decode)
        pipeline(ROOT, f"0.{generation}.0", script, gate,
                 groups=cpu_groups() if separate else None)
    else:
        if separate and "AIEDA_RELEASE_CPUS" in os.environ:
            import psutil

            cpus = list(map(int, os.environ.pop("AIEDA_RELEASE_CPUS").split(",")))
            proc = psutil.Process()
            assert cpus and set(cpus) <= set(proc.cpu_affinity())
            proc.cpu_affinity(cpus)
            assert sorted(proc.cpu_affinity()) == cpus
        actions[sys.argv[1]]()


if __name__ == "__main__":
    # Historical scripts retain their entry points. New versions use the package version.
    if "--current" in sys.argv[1:]:
        sys.argv.remove("--current")
        os.environ["AIEDA_CURRENT_RELEASE"]="1"
    if os.environ.get("AIEDA_CURRENT_RELEASE")=="1":
        from contract_053 import latest_generation

        minor = latest_generation()
        if minor < 61:
            raise SystemExit("unrecognized release series")
        main(minor)
    else:
        main(58)
