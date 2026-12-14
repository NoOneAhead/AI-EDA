"""Parameterised board sources. No routes, placement solutions or copper supplied."""

from cycles_027 import B, P, O, Path, read, save, run, sha
import re

LIB = Path("library/power/servo27")


def at(x, y):
    return f"at({x}mm,{y}mm)"


def zone(x, y, r=8):
    return f"auto({x - r}mm,{y - r}mm,{x + r}mm,{y + r}mm)"


def near(n, p=1):
    return f"near({n}.{p},max=9mm)"


def header(n):
    return f"header(1,{n},2.54mm,1.7mm,1.02mm)"


class Board:
    def __init__(self, lines):
        self.head = []
        self.parts = {}
        self.connections = {}
        self.nc = []
        self.blocks = {}
        for line in lines.splitlines():
            if line.startswith("net "):
                self.connections[line.split()[1]] = line.split("[")[1][:-1].split(",")
            elif " = part(" in line:
                self.parts[line.split()[0]] = line
            else:
                self.head.append(line)

    def add(self, block, ref, fp, mpn, loc, nets):
        assert ref not in self.parts, ref
        self.parts[ref] = f'{ref} = part("{fp}", "{mpn}") | {loc}'
        self.blocks.setdefault(block, []).append(ref)
        for i, n in enumerate(nets.split(), 1):
            term = f"{ref}.{i}"
            if n == "-":
                self.nc.append(term)
            else:
                self.connections.setdefault(n, []).append(term)

    def bypass(self, name, p=1, rail="V33"):
        self.add(
            "aux",
            "C" + name,
            "C0805",
            "C2012X7R2A104K125AA",
            near(name, p),
            rail + " GND",
        )

    def text(self):
        assert all(len(p) >= 2 for p in self.connections.values()), [
            k for k, v in self.connections.items() if len(v) < 2
        ]
        return (
            "\n".join(
                [
                    *self.head,
                    *self.parts.values(),
                    *(
                        f"net {k} = [{','.join(v)}]"
                        for k, v in self.connections.items()
                    ),
                    "nc = [" + ",".join(self.nc) + "]",
                ]
            )
            + "\n"
        )


def mates():
    return [(f"J{i}", 15 + 34 * i, 8, f"PH{i} PL{i} AMP{i} GND") for i in range(3)] + [
        ("JX", 106, 7, "V5 GND V33 GND VMON TEMP ARM INHIBIT")
    ]


def connector(b, power):
    for ref, x, y, pins in mates():
        n = len(pins.split())
        b.head.append(f"footprint MAT{ref} = " + header(n))
        b.add(
            "interface",
            ref,
            "MAT" + ref,
            ("TSW-1%02d-07-G-S" if power else "SSW-1%02d-01-G-S") % n,
            at(x, y),
            pins,
        )


def stage(v=4, grid=0.2, width=0.4, copper=0.07, rg=30, high=30):
    base = read(B / "D/pcb4/0/request.json")["text"]
    b = Board(
        base.replace("48mm) | layers", "94mm) | layers")
        .replace("variant = 4", f"variant = {v}")
        .replace("grid=0.2mm", f"grid={grid}mm")
        .replace("width=0.4mm", f"width={width}mm")
        .replace("copper=0.07mm", f"copper={copper}mm")
        .replace("= BUS,GND", "= VIN,RAW,BUS,GND")
    )
    # Replace stimulus headers, preserve the six device footprints and original obligatory pins.
    for ref in ["JP", "J0", "J1", "J2", "JB"]:
        del b.parts[ref]
        for n in b.connections.values():
            n[:] = [t for t in n if not t.startswith(ref + ".")]
    b.blocks["bridge"] = list(b.parts)
    for i in range(3):
        for name, value in [("RH", high), ("RL", rg)]:
            b.parts[name + str(i)] = b.parts[name + str(i)].replace(
                '"30"', f'"{value}"'
            )
        b.parts[f"P{i}"] = b.parts[f"P{i}"].replace(
            '"HDR2", "HDR2"', '"TERM", "TSW-102-07-G-S"'
        )
        b.parts[f"A{i}"] = (
            b.parts[f"A{i}"].split(" | ")[0] + " | " + zone(20 + 34 * i, 13, 10)
        )
        b.parts[f"RS{i}"] = (
            b.parts[f"RS{i}"].split(" | ")[0] + " | " + zone(34 + 34 * i, 12, 9)
        )
    connector(b, True)
    b.head.extend(
        [
            "footprint TERM = " + header(2),
            "footprint JPWR = " + header(4),
            "footprint T14 = tssop(14,0.65mm,5.8mm,1.5mm,0.30mm)",
            "footprint T20 = tssop(20,0.65mm,5.8mm,1.5mm,0.30mm)",
            "footprint R25 = chip(5.5mm,1.6mm,3.2mm,6.4mm,3.2mm)",
            "footprint AX = header(1,2,5mm,1.8mm,1mm)",
            "footprint SMC = chip(6.6mm,2.4mm,3.3mm,8.2mm,6mm)",
            "footprint SMB = chip(4.4mm,2.3mm,2.4mm,5.8mm,4mm)",
            "footprint RT = chip(1.6mm,0.8mm,0.9mm,1.6mm,0.8mm)",
        ]
    )
    a = b.add
    a("input", "JB", "TERM", "TSW-102-07-G-S", at(9, 90), "VIN GND")
    a("input", "JPRE", "TERM", "TSW-102-07-G-S", at(22, 90), "RAW BUS")
    a("input", "DREV", "SMC", "STPS5L60S", zone(10, 75, 7), "RAW VIN")
    a("input", "DTV", "SMB", "SMBJ26A", zone(22, 76), "VIN GND")
    a("input", "RPRE", "R25", "CRCW251247R0FKEG", zone(23, 82, 6), "RAW BUS")
    a("input", "CBUS", "AX", "EEUFR1H221", at(10, 59), "BUS GND")
    a("input", "RBLEED", "R0805", "CRCW080510K0FKEA", zone(21, 57), "BUS GND")
    a("aux", "JP", "JPWR", "TSW-104-07-G-S", at(45, 90), "VDRV GND V5 GND")
    a("aux", "C5V", "C0805", "C2012X5R1A106K085AB", near("JP", 3), "V5 GND")
    a("aux", "CDRV", "C0805", "C2012X7R1C105K125AB", near("JP"), "VDRV GND")
    a("aux", "UREF", "SOT23_5", "TLV9001IDBVR", zone(54, 66), "VREF GND MID VREF V33")
    b.bypass("UREF", 5)
    for i, (net, src, hi, lo, x) in enumerate(
        [
            ("MID", "V33", "10k", "10k", 54),
            ("THH", "V33", "10k", "28.7k", 70),
            ("THL", "V33", "28.7k", "10k", 72),
            ("VMON", "BUS", "100k", "10k", 36),
            ("DMON", "VDRV", "40.2k", "10k", 43),
            ("AMON", "V5", "15k", "10k", 46),
            ("TEMP", "V33", "10k", "NTC", 93),
        ]
    ):
        for h, (val, pair) in enumerate([(hi, src + " " + net), (lo, net + " GND")]):
            a(
                "protection",
                f"RD{i}{h}",
                "RT" if val == "NTC" else "R0805",
                "NCP18XH103F03RB" if val == "NTC" else val,
                zone(x, 60 + 8 * h),
                pair,
            )
    for i, signals in enumerate([["AMP0", "AMP1"], ["AMP2", "VMON"], ["DMON", "AMON"]]):
        x, y = signals
        t = "THL" if i == 0 else "VREF"
        pins = f"TRIP TRIP V33 {x} THH THL {x} {y} THH {t} {y} GND TRIP TRIP"
        a(
            "protection",
            "K" + str(i),
            "T14",
            "TLV1704AIPWR",
            zone(68 + 16 * i, 60),
            pins,
        )
        b.bypass("K" + str(i), 3)
    a(
        "protection",
        "KT",
        "SOT23_5",
        "TLV1701AIDBVR",
        zone(101, 71),
        "TEMP GND THL TRIP V33",
    )
    b.bypass("KT", 5)
    a("protection", "POR", "SOT23", "TLV803EA29DBZR", zone(63, 78), "GND TRIP V33")
    b.bypass("POR", 3)
    a(
        "protection",
        "KL",
        "SOIC14",
        "SN74HCS74DR",
        zone(80, 78),
        "TRIP V33 ARM V33 - INHIBIT GND - - V33 GND GND V33 V33",
    )
    b.bypass("KL", 14)
    a(
        "protection",
        "KE",
        "T20",
        "SN74LVC244APWR",
        zone(99, 80),
        "INHIBIT PH0 - PL0 - PH1 LI2 PL1 HI2 GND PH2 LI1 PL2 HI1 GND LI0 GND HI0 INHIBIT V33",
    )
    b.bypass("KE", 20)
    for k, n in enumerate(["TRIP", "ARM", "INHIBIT"]):
        a(
            "protection",
            "RPULL" + str(k),
            "R0805",
            "4.7k",
            zone(84, 78),
            n + (" GND" if k == 1 else " V33"),
        )
    for i in range(3):
        for j, n in enumerate(["HI", "LI", "PH", "PL"]):
            a(
                "protection",
                f"RF{i}{j}",
                "R0805",
                "10k",
                zone(55 + 17 * i, 75 + 4 * (j % 2)),
                n + str(i) + " GND",
            )
    return b


def control(v=4, grid=0.125):
    b = Board(f"""board ctrl = rect(122mm,72mm) | layers(6)
rules grid={grid}mm width=0.2mm gap=0.15mm edge=0.4mm via=0.6mm drill=0.3mm angles=45 strategy=balanced
variant = {v}
layer L1 signal ref=L2
layer L2 ground net=GND
layer L3 signal ref=L2
layer L4 signal ref=L5
layer L5 power net=V33
layer L6 signal ref=L2
class rail power width=0.25mm gap=0.15mm = V33,GND,V5
footprint MCU = lqfp(48,0.5mm,8.5mm,1.2mm,0.3mm)
footprint REG = sot(5,0.95mm,2.60mm,1.10mm,0.60mm)
footprint H3 = {header(3)}
footprint H4 = {header(4)}
footprint H5 = {header(5)}
footprint H8 = {header(8)}
footprint X8 = chip(4.3mm,1.9mm,2.6mm,6.2mm,3.7mm)
footprint OP = soic(4,2.54mm,9.4mm,2.2mm,1.3mm)
footprint R25 = chip(5.5mm,1.6mm,3.2mm,6.4mm,3.2mm)""")
    connector(b, False)
    a = b.add
    a(
        "controller",
        "MC",
        "MCU",
        "STM32F103C8T6",
        zone(61, 32, 12),
        "V33 - - - XI XO RST GND V33 AMP0 AMP1 AMP2 VMON TEMP AIN - - DIN DOUT BOOT1 TX RX GND V33 INHIBIT PL0 PL1 PL2 PH0 PH1 PH2 CR CT SWD GND V33 SWC - - - DE EA EB BOOT0 EZ - GND V33",
    )
    for i in [1, 9, 24, 36, 48]:
        b.bypass("MC", i) if i == 1 else a(
            "controller",
            "CM" + str(i),
            "C0805",
            "C2012X7R2A104K125AA",
            near("MC", i),
            "V33 GND",
        )
    a("controller", "CAV", "C0805", "C2012X7R1C105K125AB", near("MC", 9), "V33 GND")
    a("controller", "X1", "X8", "ABM7-8.000MHZ-18", near("MC", 5), "XI XO")
    for i, n in enumerate(["XI", "XO"]):
        a(
            "controller",
            "CX" + str(i),
            "C0805",
            "C0805C270K5GACTU",
            near("X1", i + 1),
            n + " GND",
        )
    a("controller", "JDBG", "H5", "TSW-105-07-G-S", at(75, 68), "V33 GND SWD SWC RST")
    a("controller", "JARM", "H3", "TSW-103-07-G-S", at(109, 68), "V33 ARM GND")
    a("controller", "CRESET", "C0805", "C2012X7R2A104K125AA", near("MC", 7), "RST GND")
    for i, (p, n) in enumerate(
        [
            (7, "V33 RST"),
            (44, "BOOT0 GND"),
            (20, "BOOT1 GND"),
            (41, "DE GND"),
            (19, "DOUT GND"),
            (33, "CT V33"),
        ]
    ):
        a("controller", "RC" + str(i), "R0805", "10k", near("MC", p), n)
    a("aux", "UREG", "REG", "TLV75533PDBVR", zone(99, 21), "V5 GND V5 - V33")
    for j, net in [(1, "V5"), (5, "V33")]:
        a(
            "aux",
            f"CReg{j}",
            "C0805",
            "C2012X7R1C225K085AB",
            near("UREG", j),
            net + " GND",
        )
    a("encoder", "JENC", "H8", "TSW-108-07-G-S", at(14, 68), "V5 GND AP AN BP BN ZP ZN")
    a(
        "encoder",
        "ENC",
        "SOIC16",
        "AM26LV32EIDR",
        zone(18, 48, 10),
        "AN AP EA V33 EB BP BN GND ZN ZP EZ GND - V33 GND V33",
    )
    b.bypass("ENC", 16)
    for i, n in enumerate("ABZ"):
        a(
            "encoder",
            f"RT{i}",
            "R0805",
            "120",
            near("JENC", 3 + 2 * i),
            n + "P " + n + "N",
        )
        a(
            "encoder",
            f"CF{i}",
            "C0805",
            "22p",
            near("ENC", [1, 7, 9][i]),
            n + "P " + n + "N",
        )
    a("encoder", "CJENC", "C0805", "C2012X7R1C105K125AB", near("JENC"), "V5 GND")
    a(
        "communication",
        "CAN",
        "SOIC8",
        "SN65HVD230DR",
        zone(26, 25),
        "CT GND V33 CR - CANL CANH GND",
    )
    a(
        "communication",
        "RS",
        "SOIC8",
        "THVD1450DR",
        zone(41, 47),
        "RX DE DE TX GND BUSA BUSB V33",
    )
    for name, pins, p, x in [("CAN", "CANH CANL", 3, 35), ("RS", "BUSA BUSB", 8, 50)]:
        b.bypass(name, p)
        a("communication", "J" + name, "H3", "TSW-103-07-G-S", at(x, 68), pins + " GND")
        a("communication", "R" + name, "R0805", "120", near("J" + name), pins)
    a("analog", "JADC", "H3", "TSW-103-07-G-S", at(6, 27), "V33 EXT GND")
    a("analog", "RA", "R0805", "1k", near("MC", 15), "EXT AIN")
    a("analog", "CA", "C0805", "1n", near("MC", 15), "AIN GND")
    a("digital", "JIO", "H4", "TSW-104-07-G-S", at(93, 68), "FIELD RTN SINK COM")
    a("digital", "DI", "OP", "VO617A-3X017T", zone(90, 46, 11), "DIAN RTN GND DIN")
    a("digital", "DO", "OP", "VO617A-3X017T", zone(108, 45, 10), "DOAN GND COM SINK")
    a("digital", "RI", "R25", "4.7k", near("JIO"), "FIELD DIAN")
    a("digital", "RO", "R0805", "470", near("DO"), "DOUT DOAN")
    a("digital", "RDI", "R0805", "10k", near("DI", 4), "V33 DIN")
    return b
