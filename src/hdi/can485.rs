//! Dual-bus transceiver carrier with separate logic interfaces and removable
//! terminators. No implicit external controllers, cable model or isolation.
use super::*;
mod converter;
mod pickup;
pub(in crate::hdi) use pickup::connect as local_connection;
mod project;
pub(super) use project::project;
mod recovery;
mod surface;
use assembly::{Assembly, Assignment, Book, number, pins, port, simplify, text, verify_ports};
pub(super) use recovery::{receiver_stress, recover};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    size_um: Pt,
    layers: usize,
    supply_v: f64,
    input_tolerance: f64,
    logic_v: f64,
    can_bps: u64,
    rs485_bps: u64,
    termination_ohm: f64,
    termination_tolerance: f64,
    #[serde(default)]
    detail: bool,
    #[serde(default)]
    screening: Option<Screen>,
    buck_efficiency: Option<f64>,
    #[serde(default)]
    local_pickup: bool,
    converter_outer_um: Option<i32>,
    stock_entry: Option<u64>,
    #[serde(default)]
    balance_ground: bool,
    #[serde(default)]
    package_revisions: Map<String, String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Screen {
    can_ma: f64,
    rs485_ma: f64,
    ambient_c: f64,
    h_w_m2k: f64,
    ldo_iq_ma: f64,
    #[serde(default)]
    pitch_um: Option<i32>,
    #[serde(default)]
    spread_over_leads: bool,
    #[serde(default)]
    coupled: bool,
}

fn validate(r: &Request, book: &Book) -> Res<Value> {
    let Pt(w, h) = r.size_um;
    require(
        r.converter_outer_um.is_none_or(|h| {
            r.buck_efficiency.is_some() && r.local_pickup && (40..=710).contains(&h)
        }),
        "outer dielectric requires a local pickup converter and a valid symmetric stack",
    )?;
    require(
        r.op == "can485_design"
            && (20000..=150000).contains(&w)
            && (20000..=150000).contains(&h)
            && r.layers == 4
            && (0.0..1.0).contains(&r.input_tolerance)
            && r.supply_v > 0.0
            && r.logic_v > 0.0
            && r.termination_ohm > 0.0
            && r.termination_tolerance > 0.0
            && r.termination_tolerance < 1.0
            && r.can_bps > 0
            && r.rs485_bps > 0,
        "carrier dimensions, voltage, line rate or tolerance",
    )?;
    let o = &book.interfaces;
    let power = &o["power"];
    let vin = [
        r.supply_v * (1. - r.input_tolerance),
        r.supply_v * (1. + r.input_tolerance),
    ];
    let design: [f64; 2] = parse(&power["design_input_v"])?;
    require(
        vin[0] >= design[0] && vin[1] <= design[1],
        "carrier input voltage envelope",
    )?;
    let mut conversion = Value::Null;
    let out: [f64; 2] = if let Some(eta) = r.buck_efficiency {
        require(
            (0.5..=0.99).contains(&eta) && r.screening.as_ref().is_some_and(|s| s.coupled),
            "declare converter efficiency and coupled screening conditions",
        )?;
        conversion = converter::validate(book, vin, r.logic_v)?;
        parse(&conversion["initial_v"])?
    } else {
        let rated: [f64; 2] = parse(&power["input_v"])?;
        let rail = number(power, "output_v")?;
        let e = number(power, "output_tolerance")?;
        let band = [rail * (1. - e), rail * (1. + e)];
        require(
            (0.0..1.0).contains(&e)
                && rail == r.logic_v
                && vin[0] >= rated[0]
                && vin[1] <= rated[1]
                && vin[0] >= band[1] + number(power, "dropout_max_v")?,
            "LDO rated input, output or headroom",
        )?;
        let capacitor = book.get(text(power, "bypass_mpn")?)?;
        require(
            (number(&capacitor.parameters, "c_f")? * 1e6 - number(power, "bypass_uf")?).abs()
                < 1e-6
                && number(&capacitor.limits, "rated_v")? >= vin[1],
            "regulator bypass",
        )?;
        band
    };
    for (name, bps) in [("can", r.can_bps), ("rs485", r.rs485_bps)] {
        let c = &o[name];
        let range: [f64; 2] = parse(&c["voltage_v"])?;
        let part = book.get(text(c, "mpn")?)?;
        let pull = book.get(text(c, "bias_mpn")?)?;
        let cap = book.get(text(c, "bypass_mpn")?)?;
        let nominal = number(&pull.parameters, "r_ohm")?;
        let tolerance = number(&pull.parameters, "tolerance_pct")? / 100.;
        require(
            nominal == number(c, "bias_ohm")?
                && (0.0..1.0).contains(&tolerance)
                && nominal * (1. - tolerance) >= 1000.
                && nominal * (1. + tolerance) <= 10000.
                && number(&pull.limits, "rated_v")? >= out[1]
                && number(&pull.limits, "rated_w_70c")?
                    >= out[1] * out[1] / (nominal * (1. - tolerance))
                && (number(&cap.parameters, "c_f")? * 1e9 - number(c, "bypass_nf")?).abs() < 1e-6
                && number(&cap.limits, "rated_v")? >= out[1],
            "bias or bypass rating",
        )?;
        require(
            c["max_bps"].as_u64().is_some_and(|top| bps <= top)
                && part.limits["max_bps"].as_u64().is_some_and(|n| n >= bps)
                && out[0] >= range[0]
                && out[1] <= range[1],
            &format!("{name} rating"),
        )?;
    }
    let term = &o["termination"];
    let part = book.get(text(term, "resistor")?)?;
    for key in ["r_ohm", "tolerance_pct", "tcr_ppm_per_k"] {
        require(
            number(term, key)? == number(&part.parameters, key)?,
            "termination data mismatch",
        )?;
    }
    require(
        number(term, "rated_w_70c")? == number(&part.limits, "rated_w_70c")?,
        "termination power data mismatch",
    )?;
    let ohm = number(term, "r_ohm")?;
    let tol = number(term, "tolerance_pct")? / 100.;
    let tcr = number(term, "tcr_ppm_per_k")?;
    require(ohm > 0. && tol >= 0. && tcr >= 0., "terminator model")?;
    let range = [ohm * (1. - tol), ohm * (1. + tol)];
    require(
        range[0] >= r.termination_ohm * (1. - r.termination_tolerance)
            && range[1] <= r.termination_ohm * (1. + r.termination_tolerance),
        "terminator tolerance",
    )?;
    let stress = out[1] * out[1] / range[0];
    let rated_w = number(term, "rated_w_70c")?;
    require(
        stress <= rated_w,
        "terminator power under rail-limited differential voltage",
    )?;
    let mut states = vec![];
    for n in 0..4 {
        let connect = |bit| {
            if n & bit != 0 {
                json!(range)
            } else {
                Value::Null
            }
        };
        states.push(json!({"can_shunt":n&1!=0,"rs485_shunt":n&2!=0,
            "can_local_ohm":connect(1),"rs485_local_ohm":connect(2)}));
    }
    // At 25 C, per-pin leakage bound, undriven external logic port.
    let rx = &o["rs485"];
    let vin_low = number(rx, "v_il_max_v")?;
    let pull = book.get(text(rx, "bias_mpn")?)?;
    let max_pull = number(&pull.parameters, "r_ohm")?
        * (1. + number(&pull.parameters, "tolerance_pct")? / 100.);
    let low = 2. * number(rx, "input_leakage_abs_ua")? * 1e-6 * max_pull;
    require(low >= 0.0 && low < vin_low, "direction pull-down")?;
    let mut review = json!({"vin_v":vin,"logic_supply_v":out,
        "rate_bps":{"can":r.can_bps,"rs485":r.rs485_bps},
        "termination":{"resistor_ohm":range,"states":states,"rated_w_70c":rated_w,"tcr_ppm_per_k":tcr,
            "power_at_supply_bound_w":stress,"scope":"Initial component tolerance only. Header, shunt and copper resistance excluded."},
        "default":{"dir_high":"transmit","dir_low":"receive","power_up":"receive after supply is valid, external control high impedance",
            "dir_leakage_bound_v":low,"vil_max_v":vin_low,"can_tx":"pulled high, recessive when undriven"},
        "scope":"Nominal ratings and DC bias screen. Shared supply and reference. No isolation, protocol, startup waveform or cable validation."});
    if !conversion.is_null() {
        review["conversion"] = conversion;
        review["scope"] = json!(
            "Initial no-load band only. Unverified PSM, line, load, transient and power-stage behaviour."
        );
    } else {
        review["ldo_rated_ma"] = json!(number(power, "rated_ma")?);
    }
    Ok(review)
}

fn topology(book: &Book) -> Res<Assembly> {
    let cfg = &book.interfaces;
    let h = &cfg["headers"];
    let two = text(h, "two")?;
    let three = text(h, "three")?;
    let four = text(h, "four")?;
    let power = &cfg["power"];
    let can = &cfg["can"];
    let bus = &cfg["rs485"];
    let t = &cfg["termination"];
    let mut a = Assembly::default();
    port(
        &mut a,
        book,
        "JPWR",
        two,
        &[("VIN", "source"), ("GND", "source")],
    )?;
    port(
        &mut a,
        book,
        "JTEST",
        two,
        &[("V33", "passive"), ("GND", "passive")],
    )?;
    port(
        &mut a,
        book,
        "JLC",
        three,
        &[
            ("GND", "passive"),
            ("CAN_TX", "output"),
            ("CAN_RX", "input"),
        ],
    )?;
    port(
        &mut a,
        book,
        "JLR",
        four,
        &[
            ("GND", "passive"),
            ("RS_TX", "output"),
            ("RS_RX", "input"),
            ("RS_DIR", "output"),
        ],
    )?;
    port(
        &mut a,
        book,
        "JBC",
        three,
        &[
            ("CAN_H", "passive"),
            ("CAN_L", "passive"),
            ("GND", "passive"),
        ],
    )?;
    port(
        &mut a,
        book,
        "JBR",
        three,
        &[("RS_A", "passive"), ("RS_B", "passive"), ("GND", "passive")],
    )?;
    a.add(
        book,
        "UC",
        text(can, "mpn")?,
        pins(
            can,
            &[
                ("txd", "CAN_TX"),
                ("gnd", "GND"),
                ("vcc", "V33"),
                ("rxd", "CAN_RX"),
                ("negative", "CAN_L"),
                ("positive", "CAN_H"),
            ],
        )?,
    )?;
    a.add(
        book,
        "UR",
        text(bus, "mpn")?,
        pins(
            bus,
            &[
                ("rxd", "RS_RX"),
                ("re_n", "RS_DIR"),
                ("de", "RS_DIR"),
                ("txd", "RS_TX"),
                ("gnd", "GND"),
                ("positive", "RS_A"),
                ("negative", "RS_B"),
                ("vcc", "V33"),
            ],
        )?,
    )?;
    let switching = cfg.get("buck").is_some();
    if switching {
        converter::add(&mut a, book)?;
    } else {
        a.add(
            book,
            "UP",
            text(power, "ldo")?,
            pins(
                power,
                &[
                    ("input", "VIN"),
                    ("ground", "GND"),
                    ("enable", "VIN"),
                    ("output", "V33"),
                ],
            )?,
        )?;
    }
    let mut add =
        |id: &str, mpn: &str, pins: &[&str]| a.add(book, id, mpn, Assignment::ordered(pins));
    add("CC", text(can, "bypass_mpn")?, &["V33", "GND"])?;
    add("CR", text(bus, "bypass_mpn")?, &["V33", "GND"])?;
    if !switching {
        add("CIN", text(power, "bypass_mpn")?, &["VIN", "GND"])?;
        add("COUT", text(power, "bypass_mpn")?, &["V33", "GND"])?;
    }
    add("RPC", text(can, "bias_mpn")?, &["V33", "CAN_TX"])?;
    add("RPR", text(bus, "bias_mpn")?, &["V33", "RS_TX"])?;
    add("RDIR", text(bus, "bias_mpn")?, &["RS_DIR", "GND"])?;
    for (r, j, pos, neg, mid) in [
        ("RTC", "JTC", "CAN_H", "CAN_L", "CTERM"),
        ("RTR", "JTR", "RS_A", "RS_B", "RTERM"),
    ] {
        add(r, text(t, "resistor")?, &[pos, mid])?;
        add(j, text(t, "jumper")?, &[mid, neg])?;
    }
    for part in a.bom.values().collect::<Set<_>>() {
        book.get(part)?
            .screen(150, 80, 250)
            .map_err(|e| format!("{e} {part}"))?;
    }
    Ok(a)
}

fn placement(a: &Assembly, r: &Request, columns: bool, spacing: i32) -> Value {
    let Pt(w, h) = r.size_um;
    let mut edge = json!({});
    let mut window = json!({});
    let mut rotation = json!({});
    let mut near = vec![
        json!(["CIN.1", "UP.1", 5200]),
        json!(["COUT.1", "UP.5", 5200]),
    ];
    if r.buck_efficiency.is_some() {
        near = vec![
            json!(["CIN.1", "UP.2", 3600]),
            json!(["COUT.1", "UP.6", 4800]),
            json!(["LP.1", "UP.7", 4000]),
            json!(["COUT.1", "LP.2", 4000]),
        ];
    }
    let mut distance = vec![];
    let side = if columns {
        ["top", "bottom", "left", "right"]
    } else {
        ["left", "right", "top", "bottom"]
    };
    let board_span = if columns { h } else { w };
    let inset = (board_span / 8).clamp(4300, 5500);
    let edge_options = |s: &str| {
        if s == "top" || s == "bottom" {
            json!([[s, inset, 0], [s, inset, 180]])
        } else {
            json!([[s, inset, 90], [s, inset, 270]])
        }
    };
    edge["JPWR"] = edge_options(side[2]);
    edge["JTEST"] = edge_options(side[3]);
    for (lane, bus) in ["C", "R"].into_iter().enumerate() {
        let control = format!("U{bus}");
        let logic = format!("JL{bus}");
        let port = format!("JB{bus}");
        let decoupling = format!("C{bus}");
        let resistor = format!("RT{bus}");
        let jumper = format!("JT{bus}");
        edge[&logic] = edge_options(side[0]);
        edge[&port] = edge_options(side[1]);
        let extent = if columns { w } else { h };
        let lo = extent * lane as i32 / 2;
        let hi = extent * (lane + 1) as i32 / 2;
        let region = if columns {
            json!([[lo, 0], [hi, h]])
        } else {
            json!([[0, lo], [w, hi]])
        };
        // Keep the interface and corresponding termination in the same lane.
        // Origin positions remain entirely under arrange() control.
        for id in [&logic, &port, &control, &jumper, &resistor] {
            window[id] = region.clone();
        }
        rotation[&control] = if columns { json!([90]) } else { json!([0]) };
        let vcc = if bus == "C" { 3 } else { 8 };
        near.push(json!([
            format!("{decoupling}.1"),
            format!("{control}.{vcc}"),
            5200
        ]));
        distance.push(json!([&control, &port, 0, (board_span / 2).max(14500)]));
        distance.push(json!([&resistor, &port, 0, 15000]));
        distance.push(json!([&jumper, &port, 0, 15500]));
        if spacing > 0 {
            for id in a
                .bom
                .keys()
                .filter(|id| id.starts_with('R') || id.starts_with('C'))
            {
                distance.push(json!([&control, id, spacing, w + h]));
            }
        }
    }
    let mut req = json!({"op":"arrange","placement":{"edge":edge,"near":near,"step":300,"beam":4,"budget":1200000},
        "board":{"size":r.size_um,"grid":100,"line":150,"gap":150,"process":"ML23",
        "through_um":[340,300,600],"min_finished_um":250,"copper":[35,35,35,35],
        "dielectric":[180,1100,180],"planes":{"2":"GND","3":"V33"},"ground":"GND",
        "parts":a.parts,"mounts":a.mounts,"budget":32000,"strategy":"center",
        "rules":{"window":window,"rotation":rotation,"distance":distance,
        "attract":[["UP","JPWR",8],["RTC","JTC",12],["RTR","JTR",12],["UR","RDIR",6]]}}});
    if r.buck_efficiency.is_some() {
        if let Some(h) = r.converter_outer_um {
            // Same 1.6 mm laminate thickness and four 35 um foils.
            req["board"]["dielectric"] = json!([h, 1460 - 2 * h, h]);
        }
        req["groups"] = json!([{"owner":"UP","kind":"switching","members":["LP","CIN","COUT"]}]);
    }
    req
}

fn verify(b: &Board, a: &Assembly) -> Res<()> {
    verify_ports(b, a)?;
    let can_txd = if a
        .parts
        .iter()
        .any(|x| x["id"] == "UC" && x["package"]["source"]["footprint_revision"].is_string())
    {
        "input"
    } else {
        "signal"
    };
    for (net, required) in [
        ("CAN_H", ["UC.7", "JBC.1", "RTC.1"]),
        ("CAN_L", ["UC.6", "JBC.2", "JTC.2"]),
        ("RS_A", ["UR.6", "JBR.1", "RTR.1"]),
        ("RS_B", ["UR.7", "JBR.2", "JTR.2"]),
    ] {
        require(
            a.nets[net].iter().map(String::as_str).collect::<Set<_>>() == Set::from(required),
            "field port",
        )?;
    }
    for (id, net, role) in [
        ("JPWR.1", "VIN", "source"),
        ("JPWR.2", "GND", "source"),
        (
            if a.bom.contains_key("LP") {
                "LP.2"
            } else {
                "UP.5"
            },
            "V33",
            "source",
        ),
        ("UC.1", "CAN_TX", can_txd),
        ("UC.4", "CAN_RX", "output"),
        ("UR.1", "RS_RX", "output"),
        ("UR.4", "RS_TX", "input"),
        ("UR.2", "RS_DIR", "input"),
        ("UR.3", "RS_DIR", "input"),
        ("JLR.4", "RS_DIR", "output"),
        ("RDIR.1", "RS_DIR", "passive"),
        ("RDIR.2", "GND", "passive"),
        ("JTEST.1", "V33", "passive"),
        ("JTEST.2", "GND", "passive"),
    ] {
        require(
            b.pins
                .iter()
                .any(|p| p.id == id && p.role == role && p.net == net),
            &format!("port {id}"),
        )?;
    }
    Ok(())
}

fn screening(b: &Board, routes: &[Run], r: &Request, s: &Screen, review: &Value) -> Res<Value> {
    let [vlo, vhi]: [f64; 2] = parse(&review["logic_supply_v"])?;
    let vin = review["vin_v"][1].as_f64().ok_or("E_MODEL vin")?;
    require(
        s.can_ma > 0.
            && s.rs485_ma > 0.
            && s.ldo_iq_ma >= 0.
            && s.ldo_iq_ma <= 10.0
            && (0.0..=45.0).contains(&s.ambient_c)
            && (0.1..=500.).contains(&s.h_w_m2k),
        "screening conditions",
    )?;
    let current = (s.can_ma + s.rs485_ma) / 1000.;
    let switching = r.buck_efficiency.is_some();
    let rated = if switching {
        number(&review["conversion"]["limits"], "rated_ma")?
    } else {
        number(review, "ldo_rated_ma")?
    };
    require(
        current <= rated / 1000.,
        "scenario current exceeds regulator",
    )?;
    let (supply, return_pin, feed, regloss, input_a) = if let Some(eta) = r.buck_efficiency {
        let power = current * vhi;
        (
            "LP.2",
            "UP.1",
            "UP.2",
            power * (1. / eta - 1.),
            power / (eta * vin),
        )
    } else {
        (
            "UP.5",
            "UP.2",
            "UP.1",
            (vin - vlo) * current + vin * s.ldo_iq_ma / 1000.,
            current + s.ldo_iq_ma / 1000.,
        )
    };
    let mut watts = json!({});
    for (name, pin, power) in [
        ("UC", "UC.3", s.can_ma * vhi / 1000.),
        ("UR", "UR.8", s.rs485_ma * vhi / 1000.),
        ("UP", if switching { "UP.9" } else { "UP.5" }, regloss),
    ] {
        let pins: Vec<_> = b
            .pins
            .iter()
            .filter(|p| p.id.split_once('.').is_some_and(|(owner, _)| owner == name))
            .collect();
        if s.spread_over_leads {
            for p in &pins {
                watts[&p.id] = json!(power / pins.len() as f64);
            }
        } else {
            watts[pin] = json!(power)
        }
    }
    let q = json!({"pitch":s.pitch_um.unwrap_or(1000),"ambient_c":s.ambient_c,"h_w_m2k":s.h_w_m2k,
        "watts":watts,
        "loads":[["UC.3","UC.2",s.can_ma/1000.],["UR.8","UR.5",s.rs485_ma/1000.]],
        "basis":"User-declared aggregate loads at transceiver ports. Upper input corner, static LDO loss, prescribed die power. No cable, termination heat, 5 V trace or junction validation."});
    let mut q = q;
    if switching {
        q["basis"] = json!(
            "Prescribed upper die power and aggregate converter loss assigned to regulator. No efficiency, cable, copper switching loop or junction guarantee."
        );
    }
    let a = physics::field(b, routes, &q)?;
    let mut recommended = json!({"basis":"Explicit screening case. Shared return, upper input voltage, lower LDO output voltage and prescribed die dissipation. No cable model.",
        "pitch_um":q["pitch"],"ambient_c":s.ambient_c,"h_w_m2k":s.h_w_m2k,
        "loads":[
            {"source":["JPWR.1","JPWR.2"],"sink":[feed,return_pin],"voltage_v":vin,"amps":input_a},
            {"source":[supply,return_pin],"sink":["UC.3","UC.2"],"voltage_v":vlo,"amps":s.can_ma/1000.},
            {"source":[supply,return_pin],"sink":["UR.8","UR.5"],"voltage_v":vlo,"amps":s.rs485_ma/1000.}],
        "watts":q["watts"],"max_rise_c":30,"max_drop_fraction":0.03});
    if switching {
        recommended["basis"] = json!(
            "Separate stress bounds. DC ports at regulator input and filter output. Worst die and total conversion heat once. PSM ripple, frequency, hot loop, termination and SOA unverified."
        );
    }
    let rise = a["hotspot"][2].as_f64().ok_or("E_FIELD hotspot")? - s.ambient_c;
    let mut drops = Map::<String, f64>::new();
    for row in a["rails"].as_array().ok_or("E_FIELD rails")? {
        let ports: Vec<(String, f64)> = parse(&row["drop_mv"])?;
        drops.extend(ports);
    }
    let via_drop = |k: &str| drops.get(k).copied().ok_or("E_FIELD port");
    let worst = (via_drop("UC.3")? + via_drop("UC.2")?).max(via_drop("UR.8")? + via_drop("UR.5")?);
    Ok(
        json!({"request":q,"result":a,"recommended_conditions":recommended,"rise_c":rise,"nominal_logic_v":r.logic_v,
        "spread_over_leads":s.spread_over_leads,"worst_plane_loop_mv":worst,"within_limits":rise<=30.0&&worst<=r.logic_v*30.,
        "temperature_screen":if rise<=30.0 {"within_scenario"} else {"over_30c"},"qualified":false}),
    )
}

pub(super) fn run(q: &Value, out: Option<&Path>) -> Res<Value> {
    let r: Request = parse(q)?;
    require(
        !r.local_pickup || r.buck_efficiency.is_some(),
        "local pickup requires converter",
    )?;
    let mut book = Book::read("can485", "Can485Parts/1")?;
    if r.buck_efficiency.is_some() {
        converter::book(&mut book)?;
    }
    let review = validate(&r, &book)?;
    let mut a = topology(&book)?;
    let lib = library()?;
    a.parts = revision::apply(&a, &lib, &r.package_revisions)?;
    require(
        r.stock_entry.is_none() || r.converter_outer_um.is_none(),
        "conflicting stack inputs",
    )?;
    require(
        !r.balance_ground || (r.stock_entry.is_some() && r.local_pickup),
        "surface balance requires stocked converter",
    )?;
    let material = r.stock_entry.map(project::stock).transpose()?;
    let mut logs = vec![];
    let mut best = None;
    let mut count = 0;
    for (columns, space) in [(true, 0), (false, 0), (true, 5000), (false, 5000)] {
        let start = Instant::now();
        let mut plan = placement(&a, &r, columns, space);
        if let Some(card) = &material {
            project::apply(&mut plan["board"], card)?;
        }
        if r.buck_efficiency.is_some() {
            let choke = book.get(text(&book.interfaces["buck"], "inductor")?)?;
            let keepout: Pt = parse(&choke.parameters["route_keepout_um"])?;
            plan["board"]["rules"]["routing_keepout"] = json!({"LP":keepout});
        }
        let mut row = json!({"columns":columns,"reserve_um":space});
        let trial = (|| -> Res<(Value, Value)> {
            let pos = arrange::arrange(&plan)?;
            let b = Board::compile(parse(&pos["board"])?, &lib)?;
            verify(&b, &a)?;
            let sol = route::execute(
                &json!({"op":"solve","solver":"guided","detail":true,"board_limit":350000}),
                b,
                &lib,
                None,
            )?;
            Ok((pos, sol))
        })();
        if material.is_none() {
            row["elapsed_ms"] = json!(start.elapsed().as_millis());
        }
        match trial {
            Ok((pos, sol)) => {
                for k in [
                    "connected",
                    "open",
                    "failure",
                    "expanded",
                    "length_um",
                    "via",
                    "ok",
                    "key",
                ] {
                    row[k] = sol[k].clone()
                }
                row["tried"] = pos["tried"].clone();
                let ok = sol["ok"] == true;
                let connected = sol["connected"].as_u64().ok_or("E_ROUTE report")?;
                if best.is_none() || connected > count || ok {
                    count = connected;
                    best = Some((plan, pos, sol));
                }
                logs.push(row);
                if ok {
                    break;
                }
            }
            Err(e) => {
                row["error"] = json!(e);
                logs.push(row)
            }
        }
    }
    let mut answer = json!({"ok":false,"qualified":false,"measured":false,"status":"no_candidate",
        "nets":a.nets.len(),"parts":a.bom.len(),"attempts":logs.len(),
        "assumptions":["Common 3.3 V rail and reference. Independent logic pin groups, no isolation.",
        "External controllers, driver logic levels, cable terminations, shunt contact resistance and system timing require review.",
        "TCAN SOIC legacy HDI nominal height 1750um below 1760um upper package bound. Mechanical review required."],
        "rate_bps":review["rate_bps"],"supply":review["logic_supply_v"],"default":review["default"],
        "local_termination_ohm":review["termination"]["resistor_ohm"]});
    if !r.package_revisions.is_empty() {
        answer["package_revisions"] = json!(r.package_revisions);
        let transceiver = text(&book.interfaces["can"], "mpn")?;
        if r.package_revisions.contains_key(transceiver) {
            answer["assumptions"][2] = json!(
                "Revised transceiver envelope. Lead corner, stencil, assembly and mechanical fit still require review."
            );
        }
    }
    if let Some(eta) = r.buck_efficiency {
        answer["conversion"] =
            json!({"efficiency_assumed":eta,"evidence":"sensitivity_only","loaded_accuracy":null});
    }
    if let Some((plan, pos, sol)) = best {
        let (sol, cleanup) = simplify(sol, &lib)?;
        let mut sol = if r.local_pickup && sol["ok"] == true {
            match pickup::local(&sol, &lib) {
                Ok(x) => {
                    answer["local_sense"] = x["local_sense"].clone();
                    x
                }
                Err(e) => {
                    answer["local_sense"] = json!({"rejected":e});
                    sol
                }
            }
        } else {
            sol
        };
        // Pickup issues its own repair. Profile the call separately and only
        // store deterministic solver evidence for the actual returned routes.
        if material.is_some() {
            project::remove_solver_times(&mut sol);
        }
        let sol =
            if r.balance_ground && sol["ok"] == true && sol["local_sense"]["branches"].is_array() {
                let regulator = text(&book.interfaces["buck"], "mpn")?;
                let sensitive = a
                    .nets
                    .iter()
                    .filter(|(_, terminals)| {
                        terminals.iter().any(|pin| {
                            pin.split_once('.').is_some_and(|(id, _)| {
                                a.bom.get(id).is_some_and(|mpn| mpn == regulator)
                            })
                        })
                    })
                    .map(|(name, _)| name.clone())
                    .collect();
                surface::extend(sol, &lib, &sensitive)?
            } else {
                sol
            };
        answer["cleanup"] = cleanup;
        let b = Board::compile(parse(&sol["board"])?, &lib)?;
        let runs: Vec<Run> = parse(&sol["routes"])?;
        let open = b.verify(&runs)?;
        require(sol["ok"] == open.is_empty(), "replay mismatch")?;
        answer["connected"] = json!(count);
        answer["open"] = json!(open);
        answer["key"] = json!(b.key);
        answer["status"] = json!("partial");
        if open.is_empty() {
            answer["status"] = json!("review_required");
            answer["ok"] = json!(true);
            if let Some(s) = &r.screening {
                let result = screening(&b, &runs, &r, s, &review)?;
                answer["rise_c"] = result["rise_c"].clone();
                answer["temperature_screen"] = result["temperature_screen"].clone();
                answer["worst_plane_loop_mv"] = result["worst_plane_loop_mv"].clone();
                if result["within_limits"] != true {
                    answer["status"] = json!("screen_failed");
                    answer["ok"] = json!(false);
                }
                if s.coupled {
                    let coupled = physics::rail::audit(
                        &b,
                        &runs,
                        &json!({"conditions":result["recommended_conditions"],"detail":r.detail}),
                    )?;
                    if coupled["ok"] != true {
                        answer["ok"] = json!(false);
                        answer["status"] = json!("screen_failed");
                    }
                    if r.detail {
                        answer["coupled"] = coupled;
                    } else {
                        answer["coupled"] = json!({"ok":coupled["ok"],"status":coupled["status"],"rise_k":coupled["max_rise_k"],"iterations":coupled["iterations"]});
                    }
                }
                if r.detail {
                    answer["recommended_conditions"] = result["recommended_conditions"].clone();
                    answer["field"] = result;
                }
            }
            if r.buck_efficiency.is_some() {
                answer["conditional_screen"] = json!(
                    answer["ok"] == true
                        && (!r.local_pickup || answer["local_sense"]["branches"].is_array())
                );
                answer["ok"] = json!(false);
                answer["status"] = json!("converter_review_required");
            }
            if answer["ok"] == true
                && let Some(path) = out
            {
                cam::emit(path, &b, &runs)?;
                answer["cam"] = json!("independent_check_required")
            }
        }
        if r.detail {
            answer["request"] = plan;
            answer["placement"] = pos;
            answer["solution"] = sol;
        }
    }
    if r.detail {
        if let Some(card) = material {
            for k in ["laminate", "drill_design", "stock_provenance"] {
                answer[k] = card[k].clone();
            }
        }
        answer["trials"] = json!(logs);
        answer["schematic"] = json!({"nets":a.nets,"bom":a.bom,"nc":a.nc,"ratings":review,
            "accessory":book.interfaces["termination"]["accessory"],"accessory_count":2});
    }
    Ok(answer)
}

#[cfg(test)]
mod tests {
    use super::*;
    use assembly::mapped_parts;
    fn sample() -> Value {
        json!({"op":"can485_design","size_um":[66000,40000],"layers":4,
            "supply_v":5.0,"input_tolerance":0.05,"logic_v":3.3,"can_bps":1000000,
            "rs485_bps":1000000,"termination_ohm":120.0,"termination_tolerance":0.01,
            "detail":true})
    }
    #[test]
    fn limits_and_pin_map_are_checked() {
        let mut book = Book::read("can485", "Can485Parts/1").unwrap();
        for (key, value) in [
            ("can_bps", json!(1000001)),
            ("rs485_bps", json!(20000001)),
            ("logic_v", json!(1.8)),
            ("supply_v", json!(5.2)),
            ("termination_tolerance", json!(0.0005)),
        ] {
            let mut q = sample();
            q[key] = value;
            let r: Request = parse(&q).unwrap();
            assert!(validate(&r, &book).is_err(), "{key}");
        }
        let q = sample();
        let analysis = validate(&parse(&q).unwrap(), &book).unwrap();
        assert_eq!(
            analysis["termination"]["states"].as_array().unwrap().len(),
            4
        );
        assert!(analysis["default"]["dir_leakage_bound_v"].as_f64().unwrap() < 0.8);
        book.interfaces["rs485"]["pin_map"]["de"] = json!(2);
        assert!(topology(&book).is_err());
    }

    #[test]
    fn switching_limits_are_independent_of_the_absent_ldo() {
        let mut b = Book::read("can485", "Can485Parts/1").unwrap();
        converter::book(&mut b).unwrap();
        let mut v = sample();
        v["buck_efficiency"] = json!(0.8);
        v["screening"] = json!({"can_ma":60,"rs485_ma":50,"ambient_c":45.,"h_w_m2k":10.,"ldo_iq_ma":0.025,"coupled":true});
        b.interfaces["power"]["dropout_max_v"] = json!(20);
        let result = validate(&parse(&v).unwrap(), &b).unwrap();
        assert!(
            result.get("ldo_rated_ma").is_none()
                && result["conversion"]["loaded_accuracy"].is_null()
        );
        v["screening"]["coupled"] = json!(false);
        assert!(validate(&parse(&v).unwrap(), &b).is_err());
        v.as_object_mut().unwrap().remove("buck_efficiency");
        assert!(validate(&parse(&v).unwrap(), &b).is_err());
    }
    #[test]
    fn terminal_switches_are_independent() {
        let b = Book::read("can485", "Can485Parts/1").unwrap();
        let mut a = topology(&b).unwrap();
        assert_eq!(a.nets["CTERM"], ["RTC.2", "JTC.1"]);
        assert_eq!(a.nets["RTERM"], ["RTR.2", "JTR.1"]);
        assert_eq!(a.nets["RS_DIR"], ["JLR.4", "UR.2", "UR.3", "RDIR.1"]);
        assert!(a.nc.contains(&"UC.5".to_string()) && a.nc.contains(&"UC.8".to_string()));
        let lib = library().unwrap();
        mapped_parts(&a, &lib).unwrap();
        let u = a.parts.iter_mut().find(|p| p["id"] == "UC").unwrap();
        u["package"]["sites"][0][3][0] = json!(0);
        assert!(mapped_parts(&a, &lib).is_err());
    }

    #[test]
    fn duplicate_segments_are_removed_per_layer_only() {
        let mut r = Run {
            net: "TEST".into(),
            lines: vec![
                (Pt(0, 0), Pt(500, 0), 1),
                (Pt(700, 0), Pt(200, 0), 1),
                (Pt(0, 0), Pt(500, 0), 4),
                (Pt(200, 0), Pt(200, 200), 1),
            ],
            ..Run::default()
        };
        assembly::compact_lines(&mut r);
        assert_eq!(r.length(), 1400);
        let first = r.lines.clone();
        assembly::compact_lines(&mut r);
        assert_eq!(r.lines, first);
    }

    #[test]
    fn no_anchor_layout_and_cold_route_check() {
        let a = run(&sample(), None).unwrap();
        assert_eq!(a["status"], "review_required", "{}", a["trials"]);
        assert_eq!(a["qualified"], false);
        assert!(
            a["request"]["board"]["parts"]
                .as_array()
                .unwrap()
                .iter()
                .all(|p| p.get("at").is_none())
        );
        let z = &a["solution"];
        let check = super::super::query(
            &json!({"op":"check","board":z["board"],"routes":z["routes"]}),
            None,
        )
        .unwrap();
        assert_eq!(check["ok"], true);
    }
}
