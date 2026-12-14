"""Second design iteration from measured voltage failures. Preserve first generation."""

from complete_028 import *

stress = "charge-25.2-1.47"


def screen_v():
    d = O / "F"
    x = read(d / "choice.json")
    z = read(d / "cases" / stress / "0/result.json")
    signal = max(z["peaks_v"])
    r = verify(
        dict(block_v=58),
        dict(peak=dict(v=signal)),
        [
            binding(
                "block_v",
                "power",
                "voltage",
                "max",
                "V",
                "peak",
                "/v",
                parts=["QH0", "QH1", "QH2"],
                ports=["BUS"],
            )
        ],
    )
    state = dict(x["state"], gate=60.4)
    pool = [
        dict(
            id=str(g),
            when="voltage",
            operation="replace_part",
            estimate=dict(gate_rate_scale=60.4 / g),
            risk="loss, residual dead-time, sampling",
            edits=[dict(path="/gate", to=g)],
        )
        for g in (43, 75, 91, 110, 62, 64.9, 66.5, 68, 71.5)
    ]
    req = proposal(state, r, pool)
    req["dependencies"]["/gate"] = ["circuit"]
    ans = run(req)
    save(d / "voltage/branches.json", dict(request=req, result=ans))

    def one(b):
        new = apply(state, b)
        p = d / "voltage" / b["candidate"]
        s = build(p, None, new)
        q = convert(
            read(D / stress / "60.4/0/request.json"),
            s["boards"][0]["text"],
            new["sense"],
        )
        q["pss"]["initial"] = initial(z)
        if not (p / "result.json").exists() or q != read(p / "request.json"):
            execute(q, p, True)
        v = read(p / "result.json")
        if not v.get("cycle", {}).get("ok"):
            return None
        h = v["cycle"]["ledger"]["heat_w"]
        max_v = max(v["peaks_v"])
        w = audit(list(samples(stress, v)), 108)["summary"]
        print(b["candidate"], signal, max_v, h, w["combined"], flush=True)
        request = deepcopy(r)
        request["evidence"]["peak"]["v"] = max_v
        return dict(
            id=b["candidate"],
            verification=request,
            metrics=dict(missed=108 - w["combined"], peak=max_v, heat=h),
        )

    with ThreadPoolExecutor(4) as p:
        opts = list(filter(None, p.map(one, ans["branches"])))
    if opts:
        k = select(d / "voltage/rank.json", opts, ["missed", "heat", "peak"])
        best = next(y for y in opts if y["id"] == k)
        save(
            d / "voltage/choice.json",
            dict(state=dict(state, gate=float(k)), id=k, opt=best),
        )


if __name__ == "__main__":
    screen_v()
