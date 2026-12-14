"""Compile offline Component IR extensions from declared sites only."""

import hashlib
import json
from pathlib import Path

DATA = Path("knowledge/data22")
LIB = Path("library/hdi")
ST = "STM32F103VBH6"
TI = "TCA6416AZQSR"
QFN = "TCA6416ARTWR"


def load(name):
    return json.loads((DATA / (name + ".json")).read_bytes())


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(data, sort_keys=True, indent=1) + "\n").encode())


def land(x, y=0, exp=70, paste=0):
    return dict(
        size=[x, y or x],
        mask=[x + exp, (y or x) + exp],
        paste=[x - paste, (y or x) - paste],
        rect=bool(y),
        smd=exp < 0,
    )


def pkg(kind, x, y, h, lands, sites, source, court=150, tolerance=0):
    return dict(
        kind=kind,
        body=[x, y],
        height=h,
        lands=lands,
        sites=sites,
        source=source,
        court=court,
        tolerance=tolerance,
    )


def proc(n):
    return dict(
        buildup=n,
        min_line=86 if not n else 78,
        min_gap=86 if not n else 78,
        etch=1,
        mask_bridge=80,
        registration=20,
        ring=50,
        min_tool=240,
        laser_min=100,
        aspect_milli=8000,
        laser_aspect_milli=850,
        stagger=300,
        stacked=False,
        hole_gap=180,
        evidence=dict(
            as_of="2026-12-14",
            qualified=False,
            revision="internal 22.1",
            scope="Screen only, ENIG engineering assumptions. No joint process window confirmed.",
            sources=[
                [
                    "https://www.raypcb.com/hdi-pcb-capability/",
                    "HDI, 3 mil, laser 100/250, mechanical 10:1 reference",
                ],
                [
                    "https://www.chinahdipcb.com/capabilities/hdi-pcb-capabilities/",
                    "filled capped VIP reference",
                ],
                [
                    "https://jlcpcb.com/capabilities/Capabilities",
                    "ordinary BGA reference only, not HDI eligibility",
                ],
            ],
        ),
    )


def database():
    raw = load("st")
    sites = []
    for key, (name, _) in raw.items():
        role = "signal"
        if name.startswith(("VSS", "VREF-")):
            role = "ground"
        if name.startswith(("VDD", "VBAT", "VREF+")):
            role = "power"
        if name == "NC":
            role = "nc"
        sites.append(
            [
                key,
                name,
                role,
                [
                    (int(key[1:]) * 2 - 11) * 400,
                    3600 - 800 * "ABCDEFGHJK".index(key[0]),
                ],
                "ball",
            ]
        )
    st = pkg(
        "BGA",
        10150,
        10150,
        1700,
        {"ball": land(500)},
        sites,
        dict(
            url="https://www.st.com/resource/en/datasheet/stm32f103vb.pdf",
            revision="DS5319 Rev20",
            pin_table=5,
            pages={k: p for k, (_, p) in raw.items()},
            mechanical="Table 54/55 pp85-86, LFBGA100",
            pitch=800,
        ),
    )
    ref = dict(
        url="https://www.ti.com/lit/ds/symlink/tca6416a.pdf",
        revision="SCPS194F Table 5-1 p4",
        sha256="a7deab846f35a9f1377c260b3e517fbac90683416bab1aa28028b45e53fc292b",
    )
    ti = []
    q = []
    for name, _, i, k in load("ti"):
        role = (
            "power"
            if name.startswith("VCC")
            else "ground"
            if name == "GND"
            else "signal"
        )
        ti.append(
            [
                k,
                name,
                role,
                [("ABCDE".index(k[0]) - 2) * 500, (int(k[1]) - 3) * 500],
                "ball",
            ]
        )
        side, slot = divmod(int(i) - 1, 6)
        v = 1250 - slot * 500
        q.append(
            [
                i,
                name,
                role,
                [[-1900, v], [-v, -1900], [1900, -v], [v, 1900]][side],
                "hv"[side % 2],
            ]
        )
    ti.append(["B2", "absent", "missing", [-500, -500], ""])
    q.append(["25", "EP", "ground", [0, 0], "ep"])
    arr = pkg(
        "BGA",
        3100,
        3100,
        1000,
        {"ball": land(280, paste=20)},
        ti,
        dict(
            ref,
            mechanical="ZQS TI Rev D p43, 0.50 pitch, A1 lower left Fig 5-3. NSMD 280/350/260 engineering proposal. Legacy ordering option.",
            mirror="https://robu-prod-media.s3.ap-south-1.amazonaws.com/uploads/2024/12/2410010302_Texas-Instruments-TCA6416APWR_C130203.pdf",
            drawing_sha256="f394787ae88ea847446a42e4d2650457f9b5d6f8dff0e3ef935d180750e0b635",
            pitch=500,
        ),
    )
    qfn = pkg(
        "QFN",
        4100,
        4100,
        800,
        dict(
            h=land(600, 240, 140),
            v=land(240, 600, 140),
            ep=dict(
                land(2450, 2450, 140, 1370),
                paste_offsets=[[x, y] for x in [-640, 640] for y in [-640, 640]],
            ),
        ),
        q,
        dict(
            ref,
            mechanical="RTW0024B pp42-44. EP tied GND. Square corner approximation.",
        ),
    )
    result = dict(ML=proc(0), HDI1=proc(1), HDI2=proc(2))
    result.update({ST: st, TI: arr, QFN: qfn})
    for p in sorted(DATA.glob("extension-*.json")):
        for k, v in json.loads(p.read_bytes()).items():
            assert k not in result
            result[k] = v
    return result


def build():
    write(LIB / "index.json", dict(schema="component21.padstack/1", entries=database()))
    (LIB / "index.sha256").write_bytes(
        (hashlib.sha256((LIB / "index.json").read_bytes()).hexdigest() + "\n").encode()
    )


if __name__ == "__main__":
    build()
