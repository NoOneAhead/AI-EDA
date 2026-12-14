"""Independent physical checks, semantic outcome checks and immutable release inventory."""

from evidence_028 import *
from transfer_028 import verify_lock
from baseline_028 import freeze as check_archive
from common_024 import EXE
import validate_024 as prior
import validate_027 as previous_gate
from xml.etree import ElementTree as xml
from zipfile import ZipFile
from io import BytesIO
import hashlib

FINAL = Path(os.getenv("WORK28", W / "finalcheck"))


def history():
    engine = sha(EXE)
    prior.WORK = FINAL
    prior.OUT = FINAL / "reg24"
    a = prior.history(engine)
    for n, total in [(24, 422), (25, 581), (26, 1315), (27, 1448), (28, None)]:
        p = O if n == 28 else FINAL / f"reg{n}"
        v = read(p / "cases.json")
        assert (
            v["engine"] == engine and not v["failures"] and v["total"] == len(v["rows"])
        )
        assert total == v["total"] if total else v["total"] >= 500
        a["targeted"][n] = dict(total=v["total"], passed=v["total"])
    prior.WORK = W
    a.update(
        engine=engine,
        debug=prior.rust("debug"),
        release=prior.rust("shiptests"),
        clippy="-D warnings",
        fmt="--all --check",
    )
    assert a["debug"] == a["release"] and "Finished" in (W / "clippy.log").read_text()
    p = FINAL / "results"
    h = read(p / "routing/stress.json")
    assert (
        h["engine"] == engine
        and h["high"]["passed"] >= 28
        and h["high"]["connected"] >= 6021
        and h["high"]["total"] == 6220
    )
    a["high"] = h["high"]
    heat = {}
    for key in ("fixed", "boundary", "independent", "cross"):
        g = read(p / f"history32/thermal-{key}.json")
        assert g["engine"] == engine and g["passed"] and max(g["spread_k"]) <= 0.5
        heat[key] = max(g["spread_k"])
    for pad, row in read(p / "C/grid.json").items():
        assert row["passed"] and row["span_k"] <= 0.5
        heat["C" + pad] = row["span_k"]
    assert (p / "keys26.json").is_file() and (p / "legacy.json").is_file()
    for k in ["routing", "history32"]:
        shutil.copytree(p / k, O / k, dirs_exist_ok=True)
    for k in ["keys26.json", "legacy.json", "C/grid.json"]:
        shutil.copyfile(p / k, O / k)
    a["thermal_k"] = heat
    save(O / "regression.json", a)
    print(a["debug"], a["high"], a["thermal_k"])


def boards():
    pairs = {}
    for k in ["F", "F/revised", "F/follow", "G"]:
        d = O / k
        query = read(d / "system.json")
        erc = run(query)
        assert (
            erc == read(d / "erc.json")
            and erc["ok"]
            and not erc["failures"]
            and not erc["qualified"]
        )
        qty = 0
        for b in erc["boards"]:
            p = d / b["id"]
            expected = read(p / "readback.json")
            a = inspect(p / "cam", expected["bottom"])
            assert a == expected and a["copper"]["source"] == b["revision"]
            assert b["required"] + b["nc"] == b["pads"] == a["copper"]["terminals"]
            assert a["placement"] == b["parts"] and a["copper"]["nets"] == b["nets"]
            assert (
                read(p / "thermal-request.json")["text"]
                == (p / "source.board").read_text()
            )
            qty += b["parts"]
        with (d / "mate.csv").open(encoding="utf8") as f:
            rows = list(csv.DictReader(f))
            assert len(rows) == 20 == sum(z["pins"] for z in erc["links"])
            assert (
                len({x["power"] for x in rows})
                == len({x["control"] for x in rows})
                == 20
            )
        with (d / "bom.csv").open(encoding="utf8") as f:
            assert len(list(csv.DictReader(f))) == qty
        pairs[k] = dict(
            boards=erc["boards"],
            parts=qty,
            pairs=len(rows),
            mechanical=read(d / "mechanical.json")["status"],
        )
    save(O / "assembly-check.json", pairs)
    print(pairs.keys())


def panel():
    # Each grade has an explicit scope. A successful sub-check alone never grants system approval.
    summary = {}

    def section(which, criteria, evidence):
        rules = []
        limits = {}
        for name, unit, method, limit, key in criteria:
            limits[name] = limit
            rules.append(
                binding(
                    name,
                    which,
                    name,
                    method,
                    unit,
                    "data",
                    "/" + key,
                    source="v0.28 offline validation contract",
                    condition="saved board and declared boundary",
                )
            )
        q = verify(limits, dict(data=evidence), rules)
        row = run(q)
        save(O / which / "gate.json", dict(request=q, result=row))
        summary[which] = row["summary"]

    a = read(O / "A/audit.json")
    section(
        "A",
        [
            ("joint", "count", "min", a["thick"]["total"], "thick/combined"),
            ("span", "K", "max", 0.5, "span"),
            ("rise", "K", "max", R["rise_k"], "heat_peak"),
            ("trips", "count", "max", 0, "faults/fail"),
        ],
        a,
    )
    b = read(O / "B/comparison.json")
    winner = read(O / "B/rank.json")["result"]["summary"]["selected"]
    section(
        "B",
        [
            ("joint", "count", "min", b[winner]["total"], "combined"),
            ("bandwidth", "Hz", "min", 100000, "bandwidth"),
        ],
        b[winner],
    )
    entry = read(O / "C/rank.json")["result"]["summary"]["selected"]
    summary["C"] = read(O / "C/comparison.json")[entry]["result"]["summary"]
    d = read(O / "D/summary.json")["all"]
    section(
        "D",
        [
            ("failure", "count", "max", 0, "counts/FAIL"),
            ("unresolved", "count", "max", 0, "counts/UNKNOWN"),
            ("shared", "path", "max", 0, "common"),
        ],
        d,
    )
    e = read(O / "E/long.json")
    section(
        "E",
        [
            ("rail", "A", "min", 0, "tree/margin_a"),
            ("rms", "A", "max", R["rms_a"], "rms"),
            ("peak", "A", "max", R["peak_a"], "peak"),
            ("dwell", "s", "min", R["peak_s"], "dwell"),
            ("startup", "waveform", "min", 1, "measured"),
        ],
        dict(
            tree=read(O / "E/selected.json")["summary"],
            rms=max(e["rated"]["rms_a"]),
            peak=max(e["rated"]["peak_a"]),
            dwell=max(e["pulse"]["continuous_dwell_s"]),
        ),
    )
    summary["F"] = read(O / "verification.json")["summary"]
    g = O / "G"
    chosen = read(g / "choice.json")
    peak = read(g / "trials" / chosen["id"] / "storage.json")["result"]["summary"]
    inp = read(P / "new.json")
    hist = read(g / "cases" / inp["requirements"]["id"] / "history.json")
    sample = read(g / "samples.json")["summary"]
    section(
        "G",
        [
            ("bus", "V", "max", inp["ceiling_v"], "bus/peak_v"),
            ("rise", "K", "max", R["rise_k"], "thermal/metrics/rise_k"),
            ("switch", "V", "max", 58, "max_v"),
            ("joint", "count", "min", sample["total"], "sampling/combined"),
            ("failures", "count", "max", 0, "fault/counts/FAIL"),
            ("grid", "K", "max", 0.5, "span"),
        ],
        dict(
            bus=peak,
            thermal=hist[-1],
            max_v=max(z for t in hist for z in t["peaks_v"]),
            sampling=sample,
            fault=read(g / "faults.json")["result"]["summary"],
        ),
    )
    assert read(g / "baseline.json")["result"]["summary"]["status"] == "FAIL"
    save(O / "gates.json", summary)
    print({k: s["status"] for k, s in summary.items()})


def traces():
    m = read(O / "traces.json")
    path = Path("dist") / m["asset"]
    assert sha(path) == m["sha256"]
    totals = Counter()
    with ZipFile(path) as z:
        for k, item in m["files"].items():
            data = z.read((O / k).as_posix())
            assert hashlib.sha256(data).hexdigest() == item["sha256"]
            if item["included_in_full"]:
                assert sha(O / k) == item["sha256"]
            ref = read(O / k.replace("trace.npz", "result.json"))
            with np.load(BytesIO(data), allow_pickle=False) as rows:
                for key in rows.files:
                    a = rows[key]
                    assert np.isfinite(a).all() and a.ndim == 2 and len(a) > 1
                    assert np.min(np.diff(a[:, 0])) >= 0
                    if key == "power":
                        assert a.shape[1] == len(ref["columns"])
                        for i, phase in enumerate([0, 1, 2]):
                            for j, role in enumerate(["low", "high"]):
                                v = a[:, ref["columns"].index(f"{phase}_{role}_vds_v")]
                                assert math.isclose(
                                    max(abs(v.max()), abs(v.min())),
                                    ref["peaks_v"][2 * i + j],
                                    rel_tol=1e-8,
                                ), (k, role, v.min(), v.max(), ref["peaks_v"])
                    totals[key] += len(a)
        for k, d in m["companion"].items():
            assert sha(O / k) == d
    save(
        O / "wavecheck.json",
        dict(archive=m["sha256"], bundles=len(m["files"]), points=totals),
    )
    print(totals)


def acceptance():
    check_archive()
    verify_lock()
    a = read(O / "regression.json")
    assert a["engine"] == sha(EXE) == read(O / "bench.json")["engine"]
    old = read(O / "A/replay.json")
    assert old["engine"] == read(B / "inventory.json")["engine"]
    assert (
        all(r["same"] for r in old["rows"])
        and sum(x["points"] for x in old["rows"]) == 648 + 1080
    )
    a["delivery_replay"] = {}
    for name, count in [("contacts", 11), ("design", 25), ("transfer", 11)]:
        info = read(O / f"replication/{name}.json")
        assert info["engine"] == sha(EXE) and len(info["rows"]) == count
        a["delivery_replay"][name] = count
    assert len(read(O / "D/fmea.json")["rows"]) == 513
    assert sum(read(O / "D/summary.json")["legacy_dynamic"].values()) == 486
    assert read(O / "A/audit.json")["thick"]["combined"] == 266
    assert len(read(O / "A/accuracy.json")) == 24
    for folder in [O / "F", O / "F/revised", O / "F/follow"]:
        q = read(folder / "requirements.json")
        z = read(folder / "verification.json")
        assert run(q) == z and not z["unbound"]
        assert all(sha(p) == digest for p, digest in q["evidence"]["index"].items())
        assert R.items() <= q["requirements"].items()
    check = run(read(P / "qualify.json"))
    assert check == read(O / "verification.json")
    assert all(x["status"] == "PASS" or x["reason"] for x in check["checks"])
    assert set(read(O / "gates.json")) == set("ABCDEFG")
    a.update(
        frozen=read(O / "A/frozen.json")["checked"],
        requirements=check["summary"],
        gates=read(O / "gates.json"),
        assembly=read(O / "assembly-check.json"),
        waves=read(O / "wavecheck.json"),
        hardware_qualified=bool(check["summary"].get("physical_approval"))
        and check["summary"]["status"] == "PASS",
    )
    save(O / "acceptance.json", a)
    print(a["requirements"], a["delivery_replay"])


def inventory():
    for p in sorted(O.rglob("*.svg")):
        xml.parse(p)
    previous_gate.O = O
    previous_gate.inventory()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions required")
    for k in sys.argv[1:]:
        globals()[k]()
