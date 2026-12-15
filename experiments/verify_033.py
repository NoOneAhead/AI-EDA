"""Integrate the same Windows build across the historic, SI and electrothermal suites."""

from pathlib import Path
import os
import subprocess
import sys

import verify_032 as previous
from common_024 import EXE, read, save, sha
from transceivers_033 import report
from cam_022 import verify

ROOT = Path("build/s33")
OUT = ROOT / "results"
CAN = OUT / "bus"
FOLD = OUT / "fold"
RAIL = OUT / "rail"


def suite():
    env = dict(os.environ, AIEDA_EXE=str(EXE), RAIL33_OUT=str(RAIL), FOLD_OUT=str(FOLD))

    def script(name, *args):
        print(name, flush=True)
        subprocess.run(
            [sys.executable, "-B", f"experiments/{name}_033.py", *args],
            env=env,
            check=True,
        )

    script("can485", "--exe", EXE, "--out", CAN)
    carrier = read(CAN / "carrier.json")
    save(CAN / "audit.json", report(CAN / "carrier.json"))
    # Replay both the raw routes and their cleaned version on the same placement.
    raw = read(CAN / "raw-routes.json")
    assert raw["board"] == carrier["solution"]["board"]
    carrier["solution"] = raw
    save(CAN / "before.json", carrier)
    save(CAN / "before-audit.json", report(CAN / "before.json"))
    script("fold")
    script("rails")


def gate(version="0.33.0"):
    previous.gate(version)
    audit = read(CAN / "audit.json")
    start = read(CAN / "before-audit.json")
    v = read(OUT / "validation.json")
    v["carrier"] = read(CAN / "summary.json")
    board = read(CAN / "carrier.json")
    sol = board["solution"]
    assert audit["sha256"] == sha("library/can485/parts.json")
    assert audit["assembly"]["sha256"] == sha(CAN / "carrier.json")
    assert start["assembly"]["sha256"] == sha(CAN / "before.json")
    assert (
        len(audit["rejected"]) >= 34
        and not board["measured"]
        and not board["qualified"]
    )
    assert sol["open"] == [] and sol["geometry_drc"]
    hd = read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")
    v["bus_cam"] = verify(CAN / "geometry-cam", sol["board"], sol["routes"], hd)
    rail = read(RAIL / "result.json")
    assert rail["query"] == sha(RAIL / "request.json") and rail["source"] == sha(
        "examples/acceptance/can485.json"
    )
    assert rail["board"] == board["key"] == v["carrier"]["board"]
    assert set(rail["cases"]) == {"250", "500", "1000"}
    assert all(
        not x["ok"] and x["status"] == "limit_exceeded" for x in rail["cases"].values()
    )
    assert len(rail["negative"]) >= 11
    folded = read(FOLD / "results.json")
    assert folded["engine"] == rail["engine"] == v["engine"] == sha(EXE)
    assert folded["source"] == sha("examples/acceptance/usb.json")
    assert not folded["original"]["ok"] and not folded["stock"]["ok"]
    assert (
        folded["launch"]["ok"]
        and folded["launch"]["metrics"]["full_trunk"]["failed_pair_corners"] == 0
    )
    assert len(folded["negative"]) >= 6
    assert len(folded["coupons"]) == 8
    v["transfer_link"] = dict(
        routed=sum(r["ok"] for r in folded["coupons"]), total=len(folded["coupons"])
    )
    assert v["transfer_link"]["routed"] >= 3
    assert v["carrier"]["executable_sha256"] == sha(EXE)
    for tag in ("original", "stock", "launch"):
        assert folded[tag]["candidate"] == sha(FOLD / tag / "candidate.json")
    launch = read(FOLD / "launch/candidate.json")
    baseline = read("output/v0.32.0/original/candidate.json")
    replay = read(FOLD / "original/candidate.json")
    assert baseline["result"]["routes"] == replay["result"]["routes"]
    assert baseline["trials"] == replay["trials"]
    assert launch["nets"] == baseline["nets"] and launch["bom"] == baseline["bom"]
    assert (
        launch["board"]["coupled"][0]["max_stub_um"]
        == baseline["board"]["coupled"][0]["max_stub_um"]
    )
    assert (
        verify(FOLD / "launch/cam", launch["board"], launch["result"]["routes"])
        == folded["cam"]
    )
    for p in [
        FOLD / "results.json",
        RAIL / "result.json",
        CAN / "audit.json",
        CAN / "before-audit.json",
        CAN / "summary.json",
        CAN / "geometry-cam/manifest.json",
        FOLD / "launch/cam/manifest.json",
    ]:
        v["files"][p.relative_to(ROOT).as_posix()] = sha(p)
    save(OUT / "validation.json", v)
    print("SI/PI and negative controls verified", v["engine"])


if __name__ == "__main__":
    if (
        not __debug__
        or len(sys.argv) != 2
        or sys.argv[1] not in ("all", "current", "gate")
    ):
        raise SystemExit("python experiments/verify_033.py all|current|gate")
    previous.history.WORK = previous.ROOT = ROOT
    previous.history.OUT = previous.OUT = OUT
    previous.history.REPLAY = ROOT / "replay"
    if sys.argv[1] == "all":
        previous.history.suite()
        previous.suite()
    if sys.argv[1] != "gate":
        suite()
    if sys.argv[1] != "current":
        gate()
