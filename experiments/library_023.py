"""Independent extension, pins and example land geometry traced to supplier PDFs."""

import hashlib
import json
from pathlib import Path
from library_022 import pkg, land, write

ROOT = Path("library/hdi")
CAN = "TCAN332DR"
RS = "SN65HVD72DR"
AMP = "TLV9002IDR"
ADC = "ADS1015IDGSR"
LDO = "TLV75533PDBVR"
MCU = "STM32F103C8T6"


def entries():
    return json.loads((ROOT / "parts23.json").read_bytes())


def build():
    parts = {}
    refs = json.loads(Path("knowledge/data23/sources.json").read_bytes())
    for mpn, file, pages, names in [
        (CAN, "tcan332", [4, 45], "TXD GND V33 RXD NC CANL CANH NC"),
        (RS, "sn65hvd72", [4, 38], "R RE DE D GND A B V33"),
        (AMP, "tlv9002", [8, 88], "OUT1 IN1- IN1+ GND IN2+ IN2- OUT2 V33"),
        (ADC, "ads1015", [3, 48], "ADDR ALERT GND AIN0 AIN1 AIN2 AIN3 V33 SDA SCL"),
        (LDO, "tlv755p", [3, 45], "VIN GND EN NC V33"),
    ]:
        fp = Path("build/s23/raw") / (file + ".pdf")
        src = refs[fp.name]
        assert pages == src["pdf_pages"]
        if fp.exists():
            assert hashlib.sha256(fp.read_bytes()).hexdigest() == src["sha256"]
        kind, pitch, span, w, h, body, height = (
            "SOIC8",
            1270,
            5400,
            1550,
            600,
            [6000, 5000],
            1750,
        )
        if mpn == ADC:
            kind, pitch, span, w, h, body, height = (
                "DGS10",
                500,
                4400,
                1450,
                300,
                [5000, 3200],
                1100,
            )
        if mpn == LDO:
            kind, pitch, span, w, h, body, height = (
                "DBV5",
                950,
                2600,
                1100,
                600,
                [3100, 3100],
                1450,
            )
        sites = []
        rows = 5 if mpn == ADC else 3 if mpn == LDO else 4
        for i, n in enumerate(names.split()):
            role = dict(
                GND="ground",
                VIN="power",
                V33="source" if mpn == LDO else "power",
                NC="nc",
                RXD="output",
                R="output",
                OUT1="output",
                OUT2="output",
            ).get(n, "signal")
            j = i if i < rows else 2 * rows - 1 - i
            if mpn == LDO and i >= 3:
                j = 2 if i == 3 else 0
            sites.append(
                [
                    str(i + 1),
                    n,
                    role,
                    [
                        span // 2 * (-1 if i < rows else 1),
                        (rows - 1 - 2 * j) * pitch // 2,
                    ],
                    "a",
                ]
            )
        parts[mpn] = pkg(
            kind, *body, height, {"a": land(w, h, 70, 20)}, sites, src, court=400
        )
    parts["ML23"] = dict(
        json.loads((ROOT / "index.json").read_bytes())["entries"]["ML"]
    )
    parts["ML23"]["evidence"] = dict(
        parts["ML23"]["evidence"],
        revision="internal 23.1",
        scope="Fixed endpoint review. Reuses conservative ML limits, no vendor signoff.",
    )
    for x in sorted(Path("knowledge/data23").glob("holdout*.json")):
        parts.update(json.loads(x.read_bytes()))
    write(ROOT / "parts23.json", parts)
    (ROOT / "parts23.sha256").write_bytes(
        (
            hashlib.sha256((ROOT / "parts23.json").read_bytes()).hexdigest() + "\n"
        ).encode()
    )


if __name__ == "__main__":
    build()
