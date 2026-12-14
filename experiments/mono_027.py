"""Mechanical alternative with no interposer. Preserve local coordinates and body regions."""

import re
from common_024 import read, save, run, power
from pathlib import Path

O = Path("output/v0.27.0")


def merge():
    io = {"J0", "J1", "J2", "JX"}
    req = read("examples/system27/requirements.json")
    nets = {}
    nc = []
    out = []
    count = 0
    custom = set()
    for p, pre in [("E/power", ""), ("D", "CTL")]:
        for l in (O / p / "source.board").read_text().splitlines():
            if not l:
                continue
            first = l.split()[0]
            if first in ("net", "nc"):
                pins = [
                    pre + x
                    for x in l.split("[")[1].rstrip("]").split(",")
                    if x.split(".")[0] not in io
                ]
                if first == "nc":
                    nc += pins
                else:
                    n = l.split()[1]
                    nets.setdefault(pre + n if n.startswith("BOOT") else n, []).extend(
                        pins
                    )
            elif first == "footprint":
                custom.add(pre + l.split()[1])
                out.append(l.replace("footprint ", "footprint " + pre))
            elif " = part(" in l:
                if first in io:
                    continue
                count += 1
                tag = pre if pre + l.split(chr(34))[1] in custom else ""
                l = pre + l.replace('part("', 'part("' + tag).replace(
                    "near(", "near(" + pre
                )
                if pre and "near(" not in l:
                    a, b = l.rsplit("(", 1)
                    xy = b.rstrip(")").split(",")
                    for j in range(1, len(xy), 2):
                        xy[j] = f"{float(xy[j][:-2]) + 94:g}mm"
                    l = a + "(" + ",".join(xy) + ")"
                out.append(l)
            elif not pre:
                out.append(
                    l.replace(
                        "stage = rect(122mm,94mm)", "integrated = rect(122mm,166mm)"
                    ).replace("grid=0.2mm", "grid=0.125mm")
                )
            elif first == "class":
                out.append(l.replace(",GND,", ","))
    out.extend(f"net {n} = [{','.join(p)}]" for n, p in nets.items())
    out.append("nc = [" + ",".join(nc) + "]")
    s = "\n".join(out) + "\n"
    (O / "E/integrated.board").write_bytes(s.encode())
    q = dict(power(s), detail=False)
    v = run(q, strict=False)
    r = dict(
        status="envelope_blocked",
        domain="preserve both local layout regions; no compact repack attempted",
        dimensions_mm=[122, 166],
        height_excess_mm=166 - req["max_height_mm"],
        nets=len(nets),
        nc=len(nc),
        terminals=sum(map(len, nets.values())),
        components=count,
        removed_mated_only=40,
        route=v,
    )
    save(O / "E/monolithic.json", r)
    print(str(r)[:460])


def ramp():
    out = {}
    for k in ["trap", "trbdf2", "be"]:
        d = read(O.parent / f"v0.26.0/F/{k}.json")
        q = d["request"]
        for mode in (False, True):
            a = dict(q, conditioned=True) if mode else q
            v = run(a, strict=False)
            out[k + ("-conditioned" if mode else "")] = dict(
                request=a, result=v, equals_original=v == d["result"]
            )
            print(k, mode, v.get("error", v.get("ok")))
    save(O / "A/ramp.json", out)


if __name__ == "__main__":
    ramp()
    merge()
