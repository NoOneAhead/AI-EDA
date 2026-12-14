"""Circuit transformation templates. Every port goes back to the router."""

from baseline_028 import *
from boards_027 import stage, control, zone, at, near, header
from system_027 import assemble_pair
from cycles_027 import execute
from copy import deepcopy
import re, time, json


def remove(b, *refs):
    for r in refs:
        del b.parts[r]
        for block in b.blocks.values():
            if r in block:
                block.remove(r)
        for pins in [b.nc, *b.connections.values()]:
            pins[:] = [v for v in pins if v.split(".")[0] != r]


def move(b, term, dest):
    (src,) = [pins for pins in b.connections.values() if term in pins]
    src.remove(term)
    b.connections.setdefault(dest, []).append(term)


def channels(b, kind, c):
    if kind == "low":
        return
    b.head.append("footprint SO8D = soic(8,1.27mm,5.4mm,1.55mm,0.6mm)")
    for i in range(3):
        a, r = "A" + str(i), "RS" + str(i)
        if kind in ["inline", "hall"]:
            out = "LINE" + str(i)
            b.head[9] = b.head[9].replace("RET" + str(i), out)
            move(b, f"P{i}.1", out)
            remove(b, a, r)
            b.connections["GND"].extend(b.connections.pop(f"RET{i}"))
            if kind == "inline":
                b.add(
                    "bridge",
                    r,
                    "SHUNT",
                    "WSK2512R0100FEA",
                    zone(32 + 34 * i, 26, 13),
                    f"{out} SW{i} KP{i} KN{i}",
                )
                b.add(
                    "bridge",
                    a,
                    "SO8D",
                    c["amp"]["mpn"],
                    zone(22 + 34 * i, 15, 11),
                    f"FN{i} GND VREF GND OUT{i} V5 VREF FP{i}",
                )
                for name, k, pin in [
                    ("RP", 3, 8),
                    ("RN", 4, 1),
                    ("CF", 3, 8),
                    ("RO", 1, 5),
                    ("CO", 1, 5),
                ]:
                    key = f"{name}{i}"
                    b.parts[key] = (
                        b.parts[key]
                        .replace(f"{a}.{k}", f"{a}.{pin}")
                        .replace('"22n"', '"1n"')
                    )
            else:
                remove(b, f"RP{i}", f"RN{i}", f"CF{i}")
                b.add(
                    "bridge",
                    a,
                    "SO8D",
                    c["amp"]["mpn"],
                    zone(28 + 34 * i, 24, 14),
                    f"{out} {out} SW{i} SW{i} GND VREF OUT{i} V5",
                )
                for name, k, pin in [("RO", 1, 7), ("CO", 1, 7), ("CA", 6, 8)]:
                    key = f"{name}{i}"
                    b.parts[key] = b.parts[key].replace(f"{a}.{k}", f"{a}.{pin}")
        elif kind == "dual" and i == 2 or kind == "bus" and i != 0:
            # Keep the third low-side current path and terminate unused Kelvin pair.
            remove(b, a, "CA" + str(i), f"RP{i}", f"RN{i}", f"CF{i}")
            b.add("bridge", a, "R0805", "CRCW0805100KFKEA", near(r), f"KP{i} KN{i}")
            move(b, f"RO{i}.1", "VREF")
            for key in (f"RO{i}", f"CO{i}"):
                b.parts[key] = b.parts[key].split("|")[0] + "| " + near(f"J{i}", 3)
        elif kind == "bus":
            remove(b, a)
            b.head[9] += ",SENSEIN"
            move(b, "JPRE.1", "SENSEIN")
            move(b, "RPRE.1", "SENSEIN")
            move(b, "RS0.3", "AUXP")
            move(b, "RS0.4", "AUXN")
            b.add(
                "bridge", "RTAP", "R0805", "CRCW0805100KFKEA", near("RS0"), "AUXP AUXN"
            )
            b.add(
                "bridge",
                "RBUS",
                "SHUNT",
                "WSK2512R0100FEA",
                zone(15, 71),
                "RAW SENSEIN KP0 KN0",
            )
            b.add(
                "bridge",
                a,
                "SO8D",
                c["amp"]["mpn"],
                zone(34, 66, 12),
                "FN0 GND VREF GND OUT0 V5 VREF FP0",
            )
            for name, k, pin in [
                ("RP", 3, 8),
                ("RN", 4, 1),
                ("CF", 3, 8),
                ("RO", 1, 5),
                ("CO", 1, 5),
            ]:
                key = f"{name}{i}"
                b.parts[key] = (
                    b.parts[key]
                    .replace(f"{a}.{k}", f"{a}.{pin}")
                    .replace('"22n"', '"1n"')
                )
    b.connections = {n: x for n, x in b.connections.items() if x}


def protect(b, kind):
    if kind == "series":
        return
    remove(b, "DREV")
    if kind == "ideal":
        b.add(
            "input",
            "QIN",
            "QPOWER",
            "CSD18540Q5B",
            zone(12, 75, 9),
            "VIN VIN VIN PG RAW RAW RAW RAW RAW",
        )
        b.add(
            "input",
            "DIR",
            "CSA",
            "LM74700QDBVRQ1",
            zone(20, 70, 10),
            "PUMP GND VIN RAW PG VIN",
        )
        b.add("input", "CPUMP", "C0805", "C2012X7R2A104K125AA", near("DIR"), "PUMP VIN")
    else:
        b.add("input", "DREV", "AX", "STPS10L60D", zone(10, 75, 7), "VIN RAW")


def internal(b):
    remove(b, "JP")
    b.head.append("footprint SIP3 = " + header(3))
    for ref, mpn, x, out in [
        ("PS5", "TSR1-2450", 45, "V5"),
        ("PS12", "TSR1-24120", 66, "V12"),
    ]:
        b.add("aux", ref, "SIP3", mpn, zone(x, 85, 7), "BUS GND " + out)
        b.add("aux", "I" + ref, "C0805", "C2012X7R2A104K125AA", near(ref), "BUS GND")
    b.add("aux", "REG", "SIP3", "LM2940T-10.0/NOPB", zone(91, 85, 8), "V12 GND VDRV")
    b.add("aux", "IREG", "C0805", "C2012X7R1C105K125AB", near("REG"), "V12 GND")
    b.add("aux", "OREG", "AX", "EEUFR1E470", zone(99, 84, 9), "VDRV GND")
    for name, ref in [("C5V", "PS5"), ("CDRV", "REG")]:
        b.parts[name] = b.parts[name].split("|")[0] + "| " + near(ref, 3)


def board(
    sense="inline",
    entry="series",
    aux="external",
    caps=1,
    v=4,
    fixture=False,
    width=0.4,
    weight=0.105,
    branch=0.4,
    cin=1,
    cout=1000,
    gate=60.4,
):
    b = stage(v=v, copper=weight, width=width, rg=gate, high=gate)
    ctrl = control()
    channels(b, "inline" if sense == "fast" else sense, models(sense))
    if sense == "fast":
        for i in range(3):
            b.parts[f"CO{i}"] = b.parts[f"CO{i}"].replace('"1n"', '"100p"')
    if sense == "inline":
        for j in range(3):
            if cin != 1:
                b.parts[f"CF{j}"] = b.parts[f"CF{j}"].replace('"1n"', f'"{cin}n"')
            if cout != 1000:
                b.parts[f"CO{j}"] = b.parts[f"CO{j}"].replace('"1n"', f'"{cout}p"')
    protect(b, entry)
    if branch != width:
        heavy, group = b.head[9].split(" = ")
        special = [
            k
            for k in group.split(",")
            if k.startswith(("LINE", "SW")) or k in ["RAW", "VIN"]
        ]
        b.head[9] = (
            heavy + " = " + ",".join(k for k in group.split(",") if k not in special)
        )
        b.head.append(
            f"class feed power width={branch}mm gap=0.15mm = " + ",".join(special)
        )
    if aux == "internal":
        internal(b)
    for j in range(2, caps + 1):
        b.add(
            "input",
            "CBUS" + str(j),
            "AX",
            "EEUFR1H221",
            zone(12 + 14 * (j - 1), 59, 7),
            "BUS GND",
        )
    if fixture:
        for z in [b, ctrl]:
            holes = [
                dict(
                    id=f"MT{j}",
                    type="NPTH",
                    at=[x * 1000, y * 1000],
                    diameter=3200,
                    guard=5800,
                )
                for j, (x, y) in enumerate(fixture)
            ]
            z.head.append(
                "manufacture " + json.dumps(dict(holes=holes), separators=(",", ":"))
            )
            for x, y in fixture:
                for typ in ["place", "route"]:
                    z.head.append(
                        f"keepout {typ} {x - 3}mm,{y - 3}mm,{x + 3}mm,{y + 3}mm"
                    )
    for name in (
        list(b.parts) if sense not in ("low", "dual") or aux == "internal" else []
    ):
        if "| near(" in b.parts[name]:
            b.parts[name] = b.parts.pop(name)
    return b, ctrl


def models(kind):
    if kind == "fast":
        return read(LIB / "fast.json")
    if kind in ["inline", "bus"]:
        return read(LIB / "inline.json")
    if kind == "hall":
        return read(LIB / "hall.json")
    return {}


def convert(q, text, kind, caps=1):
    q = deepcopy(q)
    q["text"] = text
    gate = float(
        next(x for x in text.splitlines() if x.startswith("RL0 =")).split('"')[3]
    )
    q.update(rg_ohm=gate, rg_high_ohm=gate)
    m = q["monitor"]
    c = models(kind)
    if kind == "fast":
        kind = "inline"
        m["filters"][0]["cout_f"] = 100e-12
    if c:
        m.update(c)
        m["filters"][0].update(
            cin_f=1e-9 if kind != "hall" else 0, rin_ohm=10 if kind != "hall" else 0
        )
        q["shunt_ohm"] = m["shunt"]["r"]
    if kind == "bus":
        q["supply_ohm"] += q["shunt_ohm"]
        q["feed_h"] += q["shunt_h"]
    for i, leg in enumerate(q["phases"]):
        b = leg["bind"]
        a = b["sense_amp"]
        leg["instrument"] = kind
        b.update(ground="GND", terminal=f"P{i}.1")
        loops = {z["kind"]: z for z in leg["loops"]}
        paths = loops["sense"]["paths"]
        if kind in ("inline", "hall"):
            loops["commutation"]["paths"][2:] = [[f"QL{i}.1", f"CIN{i}.2"]]
        if kind == "inline" or kind == "bus" and i == 0:
            paths[1][1] = a + ".8"
            paths[2][0] = a + ".1"
            if kind == "bus":
                b.update(sense_shunt="RBUS", feed="RAW", bus="SENSEIN")
                paths[0][0] = "RBUS.3"
                paths[-1][-1] = "RBUS.4"
        elif kind == "hall":
            b["sense_shunt"] = a
            loops["sense"]["paths"] = [
                [f"{a}.7", f"RO{i}.1"],
                [f"RO{i}.2", f"CO{i}.1"],
                [f"CO{i}.2", f"{a}.5"],
            ]
        elif kind == "dual" or kind == "bus":
            leg["instrument"] = "low" if kind == "dual" and i < 2 else "absent"
            if leg["instrument"] == "absent":
                leg["amp"] = dict(mpn="CRCW0805100KFKEA")
                loops["sense"]["paths"] = [
                    [f"RS{i}.3", f"A{i}.1"],
                    [f"A{i}.2", f"RS{i}.4"],
                ]
    q["reservoir"].update(c_f=220e-6 * caps, esr_ohm=0.035 / caps)
    if kind == "inline":
        for key, field in [("CO", "cout_f"), ("CF", "cin_f")]:
            match = re.search(key + r'0 = part\("C0805", "([0-9.]+)([np])"', text)
            if match:
                m["filters"][0][field] = (
                    float(match[1]) * dict(n=1e-9, p=1e-12)[match[2]]
                )
    return q


def trial(kind):
    x = O / "B" / kind
    b, ctrl = board(kind)
    s = assemble_pair(R, b, ctrl)
    save(x / "system.json", s)
    chk = run(s, strict=False)
    save(x / "erc.json", chk)
    print(kind, str(chk)[:190], flush=True)
    if chk.get("ok"):
        q = convert(read(D / "graph-24-1/60.4/0/request.json"), b.text(), kind)
        if kind == "fast":
            v = read(O / "B/inline/result.json")
            q["pss"]["initial"] = dict(names=v["cycle"]["names"], x=v["cycle"]["end"])
        execute(q, x, True)


if __name__ == "__main__":
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(trial, sys.argv[1:]))
