use super::*;
use std::fmt::Write;
const NC: &str = "-";
const CAP: &str = "C2012X7R2A104K125AA";
const BULK: &str = "C2012X7R1C105K125AA";
const R100: &str = "ERA6AEB104V";
const R10: &str = "CRCW080510K0FKEA";
const J: &str = "TSW-102-07-G-D";

#[derive(Default)]
struct Circuit {
    bom: Map<String, V>,
    nets: Map<String, Vec<String>>,
    nc: Vec<String>,
    ports: Vec<String>,
    parts: String,
    anchors: String,
    zones: Map<String, String>,
    test: Vec<String>,
}
impl Circuit {
    fn part(&mut self, id: &str, mpn: &str, zone: &str, wires: &[&str]) -> Res<()> {
        let d = catalog::load(mpn, false)?;
        ensure(
            wires.len() == d.pins.len() && !self.bom.contains_key(id),
            &format!("pin count or duplicate {id}"),
        )?;
        let range = self.zones.get(zone).ok_or("E_SYSTEM missing zone")?;
        writeln!(self.parts, "{id} = device(\"{mpn}\") | auto({range})").unwrap();
        let mut pins = Map::new();
        for (i, ((pin, _), wire)) in d.pins.iter().zip(wires).enumerate() {
            let label = if d.pins.len() == 2 || mpn.starts_with("TSW-") {
                (i + 1).to_string()
            } else {
                pin.clone()
            };
            let pad = format!("{id}.{label}");
            if *wire == NC {
                self.nc.push(pad)
            } else {
                self.nets.entry(wire.to_string()).or_default().push(pad);
            }
            pins.insert(pin, json!({"pad":i+1,"net":wire}));
        }
        self.bom.insert(
            id.into(),
            json!({"mpn":mpn,"sha256":d.digest,"zone":zone,"pins":pins}),
        );
        Ok(())
    }
    fn bypass(&mut self, id: &str, mpn: &str, net: &str, pad: &str) -> Res<()> {
        self.part(id, mpn, "local", &[net, "GND"])?;
        writeln!(self.anchors, "bypass {id}.1 = {pad}").unwrap();
        Ok(())
    }
    fn wire(&mut self, pad: &str, role: &str) {
        self.ports.push(format!("pin {pad} = {role}"))
    }
    fn channel(&mut self, i: usize) -> Res<()> {
        let z = format!("afe{i}");
        let edge = format!("input{i}");
        let [input, clamp, mid, bias, sum, out, adc] =
            ["IN", "CLAMP", "MID", "REF", "SUM", "OUT", "ADC"].map(|k| format!("{k}{i}"));
        let name = |k: &str| format!("X{i}_{k}");
        self.part(&name("J"), J, &edge, &[&input, "GND", NC, "GND"])?;
        self.wire(&format!("{}.1", name("J")), "output");
        self.part(&name("RP"), "CRCW080533R0FKEA", &z, &[&input, &clamp])?;
        self.part(&name("D"), "BAT54SLT1G", &z, &["GND", "VCC", &clamp])?;
        self.part(&name("RH"), R100, &z, &["VREF", &mid])?;
        self.part(&name("RL"), R100, &z, &[&mid, "GND"])?;
        self.part(&name("CM"), BULK, &z, &[&mid, "GND"])?;
        self.part(&name("RI"), "ERA6AEB473V", &z, &[&clamp, &sum])?;
        self.part(&name("RF"), R100, &z, &[&out, &sum])?;
        self.part(&name("CF"), "C0805C103F5GACTU", &z, &[&out, &sum])?;
        self.part(
            &name("U"),
            "TLV9002IDR",
            &z,
            &[&bias, &bias, &mid, "GND", &bias, &sum, &out, "VCC"],
        )?;
        self.bypass(&name("CB"), CAP, "VCC", &format!("{}.VDD", name("U")))?;
        self.part(&name("RD"), "CRCW0805330RFKEA", &z, &[&out, &adc])?;
        self.part(&name("CD"), "C0805C270K5GACTU", &z, &[&adc, "GND"])?;
        self.test.extend([input, adc]);
        Ok(())
    }
    fn digital(&mut self, fw: &V, link: &str, end: bool) -> Res<()> {
        let m = "STM32F103C8T6";
        let d = catalog::load(m, false)?;
        let mut by_pin = Map::from([("NRST", "NRST"), ("BOOT0", "BOOT0")]);
        for (net, pin) in fw["pins"].as_object().unwrap() {
            let role = match net.as_str() {
                "SWDIO" => "io",
                "RUN" | "DIR" | "TX" => "output",
                _ => "input",
            };
            self.wire(&format!("U1.{}", s(pin)), role);
            ensure(by_pin.insert(s(pin), net).is_none(), "pin collision")?;
        }
        let nets = d
            .pins
            .iter()
            .map(|(pin, _)| match pin.as_str() {
                "VDDA" | "VBAT" | "VDD_1" | "VDD_2" | "VDD_3" => "VCC",
                "VSSA" | "VSS_1" | "VSS_2" | "VSS_3" => "GND",
                a => *by_pin.get(a).unwrap_or(&NC),
            })
            .collect::<Vec<_>>();
        self.part("U1", m, "mcu", &nets)?;
        for (i, b) in d.bypass.iter().enumerate() {
            self.bypass(
                &format!("C{}", i + 1),
                match b.value.as_str() {
                    "100nF" => CAP,
                    "1uF" => BULK,
                    "10uF" => "C2012X5R1A106K085AB",
                    _ => return Err(err("MCU bypass")),
                },
                "VCC",
                &format!("U1.{}", b.power),
            )?;
        }
        self.part(
            "J2",
            "TSW-103-07-G-D",
            "debug",
            &["VCC", "GND", "SWDIO", "SWCLK", "NRST", "GND"],
        )?;
        self.wire("J2.4", "output");
        self.part("S1", "B3U-1000P", "debug", &["NRST", "GND"])?;
        self.part("C8", CAP, "local", &["NRST", "GND"])?;
        self.part("R1", R10, "mcu", &["VCC", "NRST"])?;
        self.part("R2", R10, "mcu", &["BOOT0", "GND"])?;
        self.part("R3", R10, "mcu", &["BOOT1", "GND"])?;
        for (i, net) in ["GND", "RUN"].iter().enumerate() {
            let mid = format!("LED{i}");
            self.part(
                &format!("R{}", 4 + i),
                "CRCW08051K00FKEA",
                "debug",
                &["VCC", &mid],
            )?;
            self.part(
                &format!("D{}", 1 + i),
                "APT2012SRCPRV",
                "debug",
                &[net, &mid],
            )?;
        }
        self.part(
            "U3",
            link,
            "bus",
            &["RX", "DIR", "DIR", "TX", "GND", "A", "B", "VCC"],
        )?;
        self.bypass("CB", CAP, "VCC", "U3.VCC")?;
        self.part("R6", R10, "bus", &["DIR", "GND"])?;
        self.part("J3", J, "bus_edge", &["A", "B", "GND", "GND"])?;
        if end {
            self.part("RT", "CRCW0805120RFKEA", "bus", &["A", "B"])?
        }
        Ok(())
    }
    fn power(&mut self) -> Res<()> {
        self.part("J1", J, "supply", &["VIN", "GND", NC, "GND"])?;
        self.wire("J1.1", "source(5V)");
        self.wire("J1.2", "ground");
        self.part(
            "U2",
            "TLV75533PDBVR",
            "supply",
            &["VIN", "GND", "VIN", NC, "VCC"],
        )?;
        for (id, net, pad) in [("CP", "VIN", "U2.IN"), ("CQ", "VCC", "U2.OUT")] {
            self.bypass(id, "C2012X7R1C225K085AB", net, pad)?
        }
        self.part(
            "V1",
            "REF3433IDBVR",
            "reference",
            &["GND", "GND", "VIN", "VIN", "VREF", "VREF"],
        )?;
        self.bypass("CR", CAP, "VIN", "V1.IN")?;
        self.bypass("CS", BULK, "VREF", "V1.OUT_F")
    }
}

// Search space consists of movable groups. Connector banks follow the number of
// strips that fit the outline. Only mounting keepouts are fixed mechanical inputs.
pub fn compose(p: &V, fw: &V, n: usize, link: &str, trial: usize) -> Res<V> {
    let w = num(&p["max_mm"][0]);
    let h = num(&p["max_mm"][1]);
    let mut c = Circuit {
        test: "VIN GND VCC VREF NRST DIR TX RX"
            .split_whitespace()
            .map(String::from)
            .collect(),
        ..Default::default()
    };
    c.zones.insert("local".into(), String::new());
    let mut zone = |k: &str, x: f64, y: f64, a: f64, b: f64| {
        c.zones.insert(
            k.into(),
            format!(
                "{:.3}mm,{:.3}mm,{:.3}mm,{:.3}mm",
                x * w,
                y * h,
                a * w,
                b * h
            ),
        );
    };
    let split = [0.59, 0.56, 0.62, 0.55][trial / 8 % 4];
    zone("supply", 0.69, 0.01, 0.94, 0.28);
    zone("reference", 0.32, 0.1, 0.60, 0.90);
    zone("mcu", split - 0.08, 0.27, 0.85, 0.74);
    zone("bus", 0.76, 0.44, 0.98, 0.85);
    zone("bus_edge", 0.87, 0.4, 1., 0.88);
    zone("debug", 0.50, 0.74, 0.90, 1.);
    for i in 0..n {
        let row = if (trial / 8).is_multiple_of(2) {
            i
        } else {
            n - 1 - i
        };
        let mid = 0.08 + 0.84 * (row as f64 + 0.5) / n as f64;
        let span = (0.65 / n as f64).max(0.15);
        zone(
            &format!("input{i}"),
            0.,
            (mid - span).max(0.),
            0.14,
            (mid + span).min(1.),
        );
        zone(
            &format!("afe{i}"),
            0.095,
            (mid - span).max(0.),
            split,
            (mid + span).min(1.),
        );
    }
    c.power()?;
    c.digital(fw, link, p["bus"]["role"] == "end")?;
    for i in 0..n {
        c.channel(i)?
    }
    let (x, y) = (
        (w * 1e3).round() as i32 - 4000,
        (h * 1e3).round() as i32 - 4000,
    );
    let holes=[[4000,4000],[x,4000],[4000,y],[x,y]].iter().enumerate().map(|(i,at)|json!({"id":format!("H{i}"),"at":at,"diameter":3200,"guard":7000,"type":"NPTH"})).collect::<Vec<_>>();
    let mech = json!({"holes":holes,"test":{"mode":"bed","face":"top","nets":c.test,"add":c.test}});
    let pair_rule = if p["bus"]["role"] == "end" {
        "hard match A,B max=8mm"
    } else {
        "hard diff A,B max=8mm spacing=4mm"
    };
    let mut src = format!(
        "board acquisition = rect({w:.3}mm,{h:.3}mm) | layers(4)\nmanufacture {mech}\nlayer L1 signal ref=L2\nlayer L2 ground net=GND\nlayer L3 power net=VCC\nlayer L4 signal ref=L3\ndielectric L1 thickness=0.18mm er=4.2\ndielectric L2 thickness=1.10mm er=4.2\ndielectric L3 thickness=0.18mm er=4.2\nrules cluster=bypass grid=0.125mm width=0.200mm gap=0.200mm edge=0.400mm via=0.600mm drill=0.300mm angles=45 strategy=balanced\nvariant = {}\nclass rail power width=0.250mm gap=0.200mm = VIN,VCC,GND\npath A,B priority=120 max_vias=4\n{pair_rule}\npath SWCLK priority=90 max_vias=4\n",
        trial % 8
    );
    for i in 0..n {
        writeln!(
            src,
            "path ADC{i} priority=100 max_vias=6\nhard length ADC{i} max={w:.3}mm"
        )
        .unwrap()
    }
    src += &c.parts;
    src += &c.anchors;
    for r in &c.ports {
        writeln!(src, "{r}").unwrap()
    }
    for (net, pads) in &c.nets {
        writeln!(src, "net {net} = [{}]", pads.join(",")).unwrap()
    }
    writeln!(src, "nc = [{}]", c.nc.join(",")).unwrap();
    Ok(
        json!({"source":src,"bom":c.bom,"nets":c.nets,"test":c.test,"zones":c.zones,"holes":holes,"trial":trial}),
    )
}
