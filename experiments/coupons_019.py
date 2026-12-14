"""Parametric coupons. Port/keepout locations only. No copper or via coordinates supplied."""

import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from common_019 import OUT, call, digest, physics, save

TYPES = "microstrip stripline differential asymmetric step via termination stub branch parallel slot split decoupling plane antiresonance".split()


def make(kind, width=0.2, length=40, pitch=2.75):
    power = kind in TYPES[-3:]
    pair = kind in ["differential", "asymmetric", "parallel"]
    via = kind in ["via", "stripline"]
    plane = "PWR" if power or kind == "split" else "GND"
    inner = 0.3 if kind == "stripline" else 0.2
    src = f"""board {kind} = rect({length + 10}mm,30mm) | layers(6)
rules grid=0.125mm width={width}mm gap=0.2mm edge=0.4mm via=0.6mm drill=0.3mm angles=45 strategy=balanced
layer L1 signal ref=L2
layer L2 {"power net=PWR" if kind == "split" else "ground net=GND"}
layer L3 signal ref=L2 width={inner}mm
layer L4 ground net=GND
layer L5 {"power" if power or kind == "split" else "ground"} net={"AUX" if kind == "split" else plane if power else "GND"}
layer L6 signal ref=L5
dielectric L1 thickness=0.18mm er=4.2
dielectric L2 thickness=0.25mm er=4.2
dielectric L3 thickness=0.53mm er=4.2
dielectric L4 thickness=0.25mm er=4.2
dielectric L5 thickness=0.18mm er=4.2
"""
    nodes = {}

    def add(name, x, y, net):
        nonlocal src
        src += f'{name} = part("TP") | at({x}mm,{y}mm)\n'
        nodes.setdefault(net, []).append(name + ".1")

    a, b, cx = 5, length + 5, 5 + length / 2
    for i, x in enumerate([a, b]):
        add("G" + str(i), x, 12, "GND")
    if power:
        for i, x in enumerate([a, b, cx]):
            add("P" + str(i), x, 15, plane)
        add("G2", cx, 12, "GND")
        for i in range({"plane": 0, "decoupling": 1, "antiresonance": 2}[kind]):
            value = ["100nF", "2.2uF"][i]
            src += f'C{i} = part("C0805","{value}") | at({b - 3 - 6 * i}mm,18mm)\n'
            nodes[plane].append(f"C{i}.1")
            nodes["GND"].append(f"C{i}.2")
    else:
        add("A", a, 15, "SIG")
        if kind in ["step", "termination"]:
            v = "0R" if kind == "step" else "33R"
            src += f'R1 = part("R0805","{v}") | at({cx}mm,15mm)\n'
            nodes["SIG"].append("R1.1")
            nodes["END"] = ["R1.2"]
            if kind == "step":
                src += "class wide signal width=0.4mm gap=0.2mm = END\n"
            add("B", b, 15, "END")
        else:
            add("B", b, 15, "SIG")
        if pair:
            if kind == "parallel":
                pitch = 3
            add("A2", a, 15 + pitch, "NEG")
            add("B2", b, 15 + pitch + int(kind == "asymmetric") * 2, "NEG")
        if kind in ["stub", "branch"]:
            add("MID", cx, 15, "SIG")
            add("T", cx, 21, "SIG")
        if via:
            for j, x in enumerate(([cx] if kind == "via" else [a + 5, b - 5])):
                add(f"T{j}", x, 3, "W" + str(j))
                add(f"B{j}", x, 27, "W" + str(j))
                src += f"hard top W{j}\n"
            src += "path SIG layers=L1,L3 max_vias=4\n"
        if kind == "slot":
            src += f"zone GND L2 neck=0.2mm polygon=0mm,0mm;{b + 5}mm,0mm;{b + 5}mm,30mm;{cx + 1}mm,30mm;{cx + 1}mm,10mm;{cx - 1}mm,10mm;{cx - 1}mm,30mm;0mm,30mm\n"
        if kind == "split":
            for i, x in enumerate([a, b]):
                name = ["PWR", "AUX"][i]
                add("P" + str(i), x, 6, name)
                add("Q" + str(i), x, 9, name)
                u, v = [(0, cx - 1), (cx + 1, b + 5)][i]
                src += f"zone {name} L2 neck=0.2mm polygon={u}mm,0mm;{v}mm,0mm;{v}mm,30mm;{u}mm,30mm\n"
    for net, pins in nodes.items():
        src += "net " + net + " = [" + ",".join(pins) + "]\n"
    return src, nodes


def analyze(file, k):
    hz = [i * 2e7 for i in range(101)]
    if k in TYPES[-3:]:
        q = dict(
            op="fem",
            detail=True,
            plating_um=20,
            h_um=1000,
            transfer=True,
            rails=[
                dict(
                    source="P0.1",
                    volts=1.8,
                    loads=[
                        {"pin": f"P{i}.1", "return": f"G{i}.1", "amps": 0.05}
                        for i in [1, 2]
                    ],
                    **{"return": "G0.1"},
                )
            ],
        )
        dc = physics(file, q)
        caps = [
            dict(port=0, farads=c, esr_ohm=0.03, esl_h=0.7e-9, mount_h=1e-9)
            for c in [1e-7, 2.2e-6][
                : {"plane": 0, "decoupling": 1, "antiresonance": 2}[k]
            ]
        ]
        r = physics(
            None,
            dict(
                op="multiport",
                r_ohm=dc["r_ohm"],
                l_h=[[1e-9, 0], [0, 1e-9]],
                caps=caps,
                source_r_ohm=0.02,
                source_l_h=2e-9,
                hz=[1e3 * 10 ** (j / 24) for j in range(121)],
                z0=50,
                detail=True,
                refine=3,
            ),
        )
        return dict(dc=dc, ports=["P1-G1", "P2-G2"], result=r), r.pop("touchstone")
    q = {
        "op": "path",
        "from": "A.1",
        "to": "B.1",
        "detail": True,
        "plating_um": 20,
        "z0": 50,
        "hz": hz,
        "format": "RI",
        "allow_unloaded": True,
    }
    if k in ["step", "termination"]:
        q["series"] = ["R1"]
    if k in ["parallel", "differential", "asymmetric"]:
        q["pair"] = {"from": "A2.1", "to": "B2.1"}
    r = physics(file, q)
    if k in ["stub", "branch"]:
        paths = [
            physics(file, dict(q, **{"from": x, "to": y}))["metrics"]["length_um"]
            for x, y in [("A.1", "B.1"), ("A.1", "T.1"), ("T.1", "B.1")]
        ]
        ab, at, bt = paths
        left = (ab + at - bt) / 2
        stub = at - left
        assert stub > 1000 and r["metrics"]["off_path_edges"] > 0, (k, paths)

        def part(d, kind="line"):
            return dict(
                kind=kind,
                z_ohm=r["metrics"]["min_ohm"],
                delay_s=d * r["metrics"]["delay_s"] / ab,
            )

        s = part(stub, "stub")
        if k == "branch":
            s["load_ohm"] = 50
        r["branch_approx"] = physics(
            None,
            dict(
                op="sparam",
                z0=50,
                hz=hz,
                chain=[part(left), s, part(ab - left)],
                detail=True,
                format="RI",
            ),
        )
    resp = r.get("branch_approx", r.get("four_port", r["response"]))
    return dict(
        ports=["A", "A2", "B", "B2"] if "four_port" in r else ["A", "B"], result=r
    ), resp.pop("touchstone")


def main():
    index = []
    for k in TYPES:
        src, nodes = make(k)
        dest = OUT / "coupons" / k
        dest.mkdir(parents=True, exist_ok=True)
        file = dest / "input.board"
        file.write_text(src, newline="\n")
        info = call("eval", file, strict=False)
        print(k, info.get("error", info.get("vias")), flush=True)
        if not info.get("nets"):
            continue
        a, ts = analyze(file, k)
        n = len(a["ports"])
        (dest / f"expected.s{n}p").write_text(ts, newline="\n")
        readback = physics(None, dict(op="touchstone", ports=n, text=ts))
        a.update(
            stack=call("stack", file), nets=nodes, measured=False, readback=readback
        )
        with TemporaryDirectory() as t:
            cam = Path(t) / "export"
            call("export", file, "--out", cam)
            a["verify"] = call("verify", cam)
            for x in cam.iterdir():
                if x.suffix in [".gbr", ".drl"]:
                    shutil.copyfile(x, dest / x.name)
        (dest / "measurement.csv").write_text(
            "coupon,instrument,calibration_id,fixture_plane,temp_c,hz,from_port,to_port,real,imag,uncertainty\n"
        )
        save(dest / "analysis.json", a)
        index.append(
            dict(
                name=k,
                ports=n,
                info=info,
                metrics=a["result"]["metrics"],
                files={x.name: digest(x) for x in sorted(dest.iterdir())},
            )
        )
    save(OUT / "coupons" / "index.json", index)
    assert len(index) == len(TYPES)


if __name__ == "__main__":
    main()
