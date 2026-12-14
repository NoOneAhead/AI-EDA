"""Intersect actual supplier order codes with the manufacturer code grammar and permitted series."""

import re
import sqlite3

import fitz
from component21 import SRC, Path, digest, require, save


def generate(raw, dbpath):
    def source(key, pages, version):
        f = raw / (key + ".pdf")
        return dict(
            url=f.with_suffix(".pdf.url").read_text().strip(),
            sha256=digest(f),
            page=pages,
            version=version,
            method="manufacturer table",
        )

    docs = [
        source("crcw", [1, 2, 3, 11], "20035 14-Apr-2026"),
        source("e96", [1], "28372"),
        dict(
            url="https://cdfer.github.io/jlcpcb-parts-database/jlcpcb-components.sqlite3",
            sha256=digest(dbpath),
            method="v010 archived database, jlc_components.mfr + lcsc, no availability claim",
        ),
    ]
    require(
        docs[2]["sha256"]
        == "e7d6d5496ffb42c61b842ebfd058d57ec3bd0bc6d4c7ff508420b96939e03370",
        "new snapshot needs review",
    )
    p = fitz.open(raw / "e96.pdf")[0]

    def column(xs):
        return sorted(
            int(w[4])
            for w in p.get_text("words")
            if any(abs(w[0] - x) < 5 for x in xs)
            and w[4].isdigit()
            and 170 < w[1] < 710
        )

    a = column([91, 180, 269, 358])
    b = column([447])
    require(len(a) == 96 and len(b) == 24, "column calibration")
    sizes = {
        "0603": dict(
            land_um=[750, 750, 1000, 2250],
            dimensions=[[1500, 1550, 1650], [750, 850, 950], [400, 450, 500]],
            p70=0.10,
            volts=75,
        ),
        "0805": dict(
            land_um=[1000, 950, 1450, 2900],
            dimensions=[[1900, 2000, 2200], [1100, 1250, 1400], [400, 500, 600]],
            p70=0.125,
            volts=150,
        ),
    }
    sizes.update(
        {
            "1206": dict(
                land_um=[1500, 1050, 1800, 3600],
                dimensions=[[3000, 3200, 3300], [1450, 1600, 1750], [500, 550, 600]],
                p70=0.25,
                volts=200,
            ),
            "1210": dict(
                land_um=[1700, 1100, 2800, 3900],
                dimensions=[[3000, 3200, 3400], [2300, 2500, 2700], [500, 550, 600]],
                p70=0.5,
                volts=200,
            ),
        }
    )
    db = sqlite3.connect(dbpath.resolve().as_uri() + "?mode=ro", uri=True)
    orders = {}
    for m, lcsc in db.execute(
        "select mfr,min(lcsc) from jlc_components where mfr like 'CRCW%FKEA' and manufacturer like 'Vishay%' group by mfr"
    ):
        if (
            not re.fullmatch(r"CRCW(0603|0805|1206|1210)(\d{1,3}[RKM]\d{0,2})FKEA", m)
            or len(m) != 16
        ):
            continue
        c = m[8:12]
        # independent integer decoding of the decimal-point marker
        i = next(j for j, ch in enumerate(c) if not ch.isdigit())
        r = int(c[:i] + c[i + 1 :]) * 10.0 ** (i - 3 + "RKM".index(c[i]) * 3)
        if 10 <= r <= 1e6 and any(
            abs(r - k * 10.0**j) < 1e-8 for k in a + b for j in range(-1, 6)
        ):
            orders[m] = "C" + str(lcsc)
    save(
        SRC / "series.json",
        dict(maker="Vishay", sources=docs, e96=a, e24=b, sizes=sizes, orders=orders),
    )
    print(len(orders))


if __name__ == "__main__":
    generate(Path("build/k21/raw"), Path("build/v010/jlc.db"))
