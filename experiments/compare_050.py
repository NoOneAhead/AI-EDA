"""Secondary experiments. No sample from here enters the paired 0.4.0 comparison."""
import json
import os
import sys
import time
from pathlib import Path

from bench_040 import Probe, ROOT


def run(exe, text, label, explore=False):
    session = Probe(exe)
    try:
        start = time.perf_counter_ns()
        if explore:
            response, entry = session.call("explore", code=text, count=8)
        else:
            response, entry = session.call("eval", code=text)
        ok = entry["ok"]
        return dict(label=label, ok=ok, ms=(time.perf_counter_ns()-start)/1e6,
                    peak_bytes=session.rss, response=response)
    finally:
        session.close()


def main(exe):
    experiments = {}
    for name in ("stm32", "stm32-4"):
        source = (ROOT / "examples" / (name+".board")).read_text(encoding="utf-8")
        trials = experiments[name] = []
        for policy in ("quick", "balanced", "deep", "balanced heuristic=100", "balanced heuristic=180 via_cost=20000",
                       "balanced nodes=50000", "balanced time_ms=5"):
            trials.append(run(exe, source.replace("strategy=balanced", "strategy="+policy), policy))
        # No special access heuristic. Use all four layers for signal tracks
        # and route power as ordinary networks. This deliberately changes the stack.
        if name == "stm32-4":
            signals = "\n".join(s for s in source.splitlines() if not s.startswith("layer "))
            trials.append(run(exe, signals, "four_signal_layers_no_planes"))
        # Same 8 variant settings, sequential cold sessions vs one parallel batch.
        for i in range(8):
            trials.append(run(exe, source.replace("variant = 5", f"variant = {i}"), f"serial_{i}"))
        trials.append(run(exe, source, "parallel", True))
    return experiments


if __name__ == "__main__":
    os.environ["AIEDA_LIBRARY"] = str(ROOT / "library")
    print(json.dumps(main(Path(sys.argv[1]).resolve()), indent=2))
