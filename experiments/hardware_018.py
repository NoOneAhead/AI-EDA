"""Reconcile the old hardware contracts and the new scanner/package projection."""

import json
import os
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from common_018 import ARCH, BASE, EXE, OUT, cli, digest, read, run, write


def check(domain, devices):
    key = domain["controller"]
    adc = domain["adc"]
    active = set()
    functions = read("library/mux/STM32F103C8T6.json")["groups"]["adc"]
    mux = {f["pins"][0]: int(f["unit"][3:]) for f in functions}
    for name, t in domain["pins"].items():
        assert (
            t["terminal"].startswith(key + ".") and devices[t["terminal"]] == t["net"]
        )
        assert t["terminal"] not in active
        active.add(t["terminal"])
    assert len(set(domain["dma1"].values())) == 3 and len(adc) == len(
        set(a["physical"] for a in adc)
    )
    for rank, a in enumerate(adc):
        p = domain["pins"]["ADC" + str(a["logical"])]
        assert (
            mux[p["pin"]] == a["physical"]
            and a["rank"] == rank
            and a["terminal"] == p["terminal"]
        )
        assert domain["sampling"]["order"][rank] == a["logical"]
    return len(adc)


def diagnose(path):
    a = read(path / "plan.json")
    d = read(path / "system.json")
    absent = set(d.get("dnp", []))
    dead = []
    current = set(d.get("net", {}).get("test", []))
    nets = {p["net"] for p in read(path / "cam/pins.json")}
    invalid = []
    missing = []
    for i, step in enumerate(a["steps"]):
        if current and step["purpose"] == "dc" and step["nets"][0] not in current:
            dead.append(i)
        if any(p and p.split(".")[0] in absent for p in step["pins"]):
            invalid.append(i)
        if any(n not in nets for n in step["nets"]):
            missing.append(i)
    return dict(count=len(a["steps"]), dnp=invalid, absent=missing, inactive_dc=dead)


def historical_reviews():
    """Verify every historical revision without rewriting the embedded seals."""
    root = Path("output/v0.12.0")
    keys = {}
    for name in read(root / "engineering.json")["cases"]:
        query = dict(op="snapshot", base=(root / "jobs" / name).as_posix())
        before, after = [
            cli(program, "review", query)["result"] for program in (BASE, EXE)
        ]
        assert before and after and before["revision"] == after["revision"], name
        keys[name] = after["revision"]
    assert keys["edge-25"] == read("examples/review/edge-conflict.json")["revision"]
    return keys


def main():
    base = Path(os.environ["AIEDA_FAMILY_OUT"])
    earlier = Path(os.environ["AIEDA_OUT"])
    log = read(base / "products.json")
    history = read(base / "cases.json")
    assert history["sha256"] == log["engine"] == digest(EXE)
    assert history["count"] == 198 and history["passed"] in (True, 198)
    data = dict(
        engine=digest(EXE),
        sealed_revisions=historical_reviews(),
        history={k: history[k] for k in ["count", "passed", "sha256"]},
        versions={k: version(k) for k in ("gerbonara", "shapely", "psutil")},
        interfaces={},
        plans={},
        trials={},
    )
    for k in log["runs"]:
        folder = base / k
        if (folder / "interfaces.json").is_file():
            interface = read(folder / "interfaces.json")
            devices = {p["id"]: p["net"] for p in read(folder / "cam/pins.json")}
            assert all(check(domain, devices) > 0 for domain in interface["domains"])
            data["interfaces"][k] = interface
        if (
            (folder / "plan.json").is_file()
            and "steps" in read(folder / "plan.json")
            and (ARCH / k / "plan.json").is_file()
        ):
            before, after = diagnose(ARCH / k), diagnose(folder)
            assert (
                not after["inactive_dc"] and not after["dnp"] and not after["absent"]
            ), (k, after)
            data["plans"][k] = dict(before=before, after=after)
        if k in ("4ch", "8ch", "cluster"):
            old = read(ARCH / k / "system.json")
            new = read(folder / "system.json")
            data["trials"][k] = dict(
                old=old.get("trials", old.get("node_trials")),
                new=new.get("trials", new.get("node_trials")),
                source_equal=digest(folder / "system.board")
                == digest(ARCH / k / "system.board"),
                geometry=new.get(
                    "geometry", new.get("verification", {}).get("geometry")
                ),
            )
            if k == "cluster":
                assert (
                    new["assembled"],
                    new["geometry"]["parts"],
                    new["geometry"]["nets"],
                ) == (532, 628, 286)
                data["cluster"] = dict(
                    assembled=532,
                    added=len(new["test"]),
                    reference=new["return_path"],
                    manufacture=new["manufacturing"],
                    pi=new["pi"]["results"]["metrics"],
                    cam=new["cam"],
                )
    p = dict(read("examples/system/controller.json"), reserve=[dict(unit="USART1")])
    with TemporaryDirectory() as root:
        folder = Path(root) / "remap"
        r, cost = run(
            EXE,
            ["system", "-"],
            json.dumps(dict(op="export", product=p, out=str(folder))),
        )
        assert r and r["status"] == "review_required", cost
        domain = read(folder / "interfaces.json")["domains"][0]
        check(domain, {p["id"]: p["net"] for p in read(folder / "cam/pins.json")})
        assert any(a["logical"] != a["physical"] for a in domain["adc"])
        assert all(
            a["physical"] == b["physical"]
            for a, b in zip(
                domain["adc"], read(folder / "system.json")["analysis"]["adc"]["scan"]
            )
        )
        data["remap"] = domain
    data["secondary"] = read(earlier / "validation.json")["counts"]
    assert data["secondary"]["passed"] == 154
    data["regression"] = read(earlier / "regression.json")
    inc = read(base / "incremental.json")
    assert all(v["equal"] for v in inc["results"])
    data["canonical"] = len(inc["results"])
    data["independent"] = read(base / "engineering.json")["results"]
    data["summary"] = {
        k: sum(len(v[t][k]) for v in data["plans"].values() for t in ["before"])
        for k in ("dnp", "absent", "inactive_dc")
    }
    write(OUT / "hardware.json", data)
    print(len(data["interfaces"]), len(data["plans"]), data["summary"])


if __name__ == "__main__":
    main()
