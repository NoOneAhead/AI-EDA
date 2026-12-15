"""Read only result files produced by the nominated binary; aggregate a compact report."""
import json
import os
import re
import subprocess
from pathlib import Path
from acceptance_029 import OUT, PE, read, frozen, sha
from common_024 import save

WORK = Path("build/s30")
RESULTS = Path(os.environ.get("ENDPOINTS30_OUT", WORK / "results"))
PRE = Path("output/v0.29.0")


def tests(profile):
    rows = (WORK / (profile + ".log")).read_text("utf8")
    assert "FAILED" not in rows and "test result: ok." in rows
    groups = re.findall(r"test result: ok. (\d+) passed; 0 failed; (\d+) ignored;", rows)
    assert len(groups) == 1 + len(list(Path("tests").glob("*.rs")))
    return [sum(int(j) for j, _ in groups), sum(int(j) for _, j in groups)]


def gate():
    if not __debug__ or OUT.resolve() != (WORK / "replay").resolve():
        raise RuntimeError("use CHECK29=build/s30/replay with assertions enabled")
    frozen()
    engine = sha(PE)
    assert subprocess.check_output([PE, "-V"]).strip() == b"aieda 0.30.0"
    assert tests("debug") == tests("release")
    files = {}

    def item(path):
        row = read(path)
        assert all(s["engine"] == engine for s in (row if isinstance(row, list) else [row]))
        files[path.relative_to(WORK).as_posix()] = sha(path)
        return row

    replay = item(OUT / "new.json")
    old = read(PRE / "new.json")
    assert len(replay["cases"]) == len(old["cases"]) == 70
    for before, after in zip(old["cases"], replay["cases"], strict=True):
        for k in ("key", "input", "routes", "length_um", "via", "expanded", "connected"):
            assert after[k] == before[k], (after["key"], k)
    for tier in ("1200", "20000"):
        assert replay[tier]["ok"] == 35 and replay[tier]["connected"] == 6220
    for name in ("bank4", "remapped"):
        cam = item(OUT / (name + ".json"))
        assert all(b["review"]["copper"]["status"] == "consistent" for b in cam["boards"])
    extra = item(OUT / "transfer.json")["cases"]
    assert len(extra) == 8 and all(c["candidate"]["ok"] for c in extra)
    assert item(OUT / "design.json")["compact"]["ok"]
    history = item(OUT / "history.json")
    assert not history["cases"]["failures"]
    assert history["replay"] == read(PRE / "history.json")["replay"]
    sessions = item(OUT / "mcp-new.json")
    brief = item(OUT / "brief.json")
    assert len(brief["cases"]) == 3 and len(brief["rejected"]) == 4
    fixed = item(RESULTS / "endpoints.json")
    assert len(fixed["cases"]) == 11 and sum("readback" in r for r in fixed["cases"]) == 5
    feedback = item(RESULTS / "feedback.json")
    assert feedback["baseline"] == old["engine"] and len(feedback["cases"]) == 10
    parts = item(RESULTS / "parts/summary.json")
    assert parts["readback"]["status"] == "PASS" and parts["after"]["qualification_sha256"] == sha(Path("library/qualification/parts.json"))
    for k in ("before", "after", "candidate", "readback", "hardware", "summary"):
        name = "results/parts/" + k + ".json"
        files[name] = sha(WORK / name)
    counts = {}
    for k in ("guided", "endpoints"):
        cases = [r[k] for r in fixed["cases"]]
        counts[k] = dict(boards=sum(not r["open"] for r in cases),
                         **{m:sum(r[m] for r in cases) for m in ("connected","nets","expanded","length_um","via")})
    assert counts["endpoints"]["connected"] >= counts["guided"]["connected"]
    placements = []
    for case in feedback["cases"]:
        v = case["result"]
        assert v["before"]["score_um"] >= v["after"]["score_um"]
        assert case["history"]["baseline"] == case["history"]["current"]
        placements.append({k: case[k] for k in ("name", "input_sha256", "source_sha256")} |
                          {k: v[k] for k in ("before", "after", "selected")})
    report = dict(engine=engine, baseline=old["engine"], tests=tests("release"), files=files,
                  stress={k:replay[k] for k in ("1200","20000")}, sessions=sessions,
                  fixed=counts, placement=placements, history=history["cases"],
                  parts=parts, field_measurements=None, holdout_success=None)
    save(RESULTS / "validation.json", report)
    print(json.dumps(counts), report["tests"], engine, flush=True)


if __name__ == "__main__":
    gate()
