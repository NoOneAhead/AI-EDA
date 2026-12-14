from common_024 import BASE, base, read, deepcopy, OUT, SRC, run, save, sha
from cam_024 import audit


def replay():
    q = base()
    original = read(BASE.parent / "envelope.json")["rows"]
    goal = read(BASE / "intent.json")
    cfg = q.pop("conditions")
    cases = []
    for r in original:
        z = deepcopy(cfg)
        z["ambient_c"] = r["ambient_c"]
        z["tree"]["vin_v"] = r["vin_v"]
        z["tree"]["loads"][0]["amps"] = r["amps"]
        cases.append(z)
    q["cases"] = cases
    save(SRC / "A.json", q)
    d = OUT / "A"
    d.mkdir(parents=True, exist_ok=True)
    v = run(q, d / "cam")
    assert len(v["results"]) == 36
    rows = []
    for r, a in zip(original, v.pop("results")):
        m = a["metrics"]
        tree = a["tree"]
        state = tree["items"]["U1"]["state"]
        rail = tree["items"]["load"]["terminal_v"]
        eff = m["external_w"] / tree["metrics"]["input_w"]
        ripple = state["metrics"]["ripple_pp_v"]
        check = dict(
            thermal=m["rise_k"] <= goal["max_rise_k"],
            efficiency=eff >= goal["min_efficiency"],
            ripple=ripple < goal["ripple_v"],
            within_feedback_band=abs(rail - goal["out_v"])
            <= goal["out_v"] * goal["feedback_tolerance"],
            converged=a["numeric"]["converged"],
        )
        rows.append(
            dict(
                vin_v=r["vin_v"],
                amps=r["amps"],
                ambient_c=r["ambient_c"],
                mode=state.get("mode"),
                rail_v=rail,
                error_v=rail - goal["out_v"],
                ripple_v=ripple,
                efficiency=eff,
                check=check,
                metrics=m,
                paths=a["paths"],
                numeric=a["numeric"],
                loss=state["terms_w"],
                us=a["compute_us"],
                trace=a["trace"],
            )
        )
        print(
            r["vin_v"],
            r["amps"],
            r["ambient_c"],
            rail,
            eff,
            m["rise_k"],
            all(check.values()),
            flush=True,
        )
    v.pop("ir")
    save(
        d / "envelope.json",
        dict(
            **v,
            source=sha(BASE / "source.board"),
            goals=goal,
            rows=rows,
            passing=sum(all(z["check"].values()) for z in rows),
        ),
    )
    save(d / "verified.json", audit(d / "cam"))
    print("CAM verified", flush=True)


if __name__ == "__main__":
    replay()
