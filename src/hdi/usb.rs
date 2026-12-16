//! Bus-powered full-speed bridge synthesis. No assumed maximum load current.
use super::{assembly::*, *};
pub(super) mod cooling;
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    size_um: [i32; 2],
    vbus_v: [f64; 2],
    max_ma: f64,
    baud: u32,
    logic_v: f64,
    line_um: i32,
    pitch_um: i32,
    max_stub_um: i32,
    link: Value,
    stage: String,
    reserve_um: i32,
    budget: usize,
    #[serde(default)]
    detail: bool,
    #[serde(default)]
    vdd_plane: bool,
    launch: Option<Launch>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Launch {
    #[serde(default)]
    ep_corners: bool,
    via_pitch_um: i32,
    outer_um: i32,
    fold_reserve_um: Option<i32>,
    thermal: Option<cooling::Cooling>,
}
#[derive(Deserialize)]
struct Sink {
    mpn: String,
    alternatives: Vec<String>,
    cc_rd_ohm: i32,
    cc_pins: [usize; 2],
    ground_pins: Vec<usize>,
    vbus_pins: Vec<usize>,
    dp_pins: [usize; 2],
    dm_pins: [usize; 2],
    open_pins: Vec<usize>,
}
#[derive(Deserialize)]
struct Bridge {
    mpn: String,
    ground_pins: Vec<usize>,
    dp_pin: usize,
    dm_pin: usize,
    vbus_pin: usize,
    vdd_pin: usize,
    vio_pin: Option<usize>,
    sense_pin: usize,
    reset_pin: usize,
    txd_pin: usize,
    rxd_pin: usize,
    mandatory_nc: Vec<usize>,
    unused_outputs: Vec<usize>,
    default_gpio: Vec<usize>,
    active_low_inputs: Vec<usize>,
    divider_upper_ohm: i32,
    divider_lower_ohm: i32,
    reset_pullup_ohm: i32,
    bypass_per_supply: Bypass,
    engineering: Value,
}
#[derive(Deserialize)]
struct Bypass {
    pins: Vec<usize>,
    c_f: Vec<Value>,
}

fn select<'a>(q: &Request, book: &'a Book, s: &'a Sink) -> Res<(&'a str, Bridge, Value)> {
    let proc: Process = parse(&library()?["entries"]["ML23"])?;
    let mut rejects = Map::new();
    let mut accepted = vec![];
    for name in std::iter::once(&s.mpn).chain(&s.alternatives) {
        let p = book.get(name)?;
        match p.screen(150, proc.mask_bridge, 250).and_then(|_| {
            require(
                p.parameters["pcb_thickness_um"]
                    .as_i64()
                    .is_none_or(|d| d == 800),
                "board thickness",
            )
        }) {
            Ok(()) => accepted.push(name.as_str()),
            Err(e) => {
                rejects.insert(name.clone(), e);
            }
        }
    }
    let mut bridges = vec![];
    for (_, value) in book
        .interfaces
        .as_object()
        .ok_or("E_BOOK interfaces")?
        .iter()
        .filter(|(k, _)| k.starts_with("usb_uart"))
    {
        let d: Bridge = parse(value)?;
        let p = book.get(&d.mpn)?;
        let [lo, hi]: [f64; 2] = parse(&d.engineering["vbus_screen_v"])?;
        let valid = p.screen(150, proc.mask_bridge, 250).and_then(|_| {
            require(
                q.vbus_v[0] >= lo
                    && q.vbus_v[1] <= hi
                    && p.parameters["regulated_typ_v"] == q.logic_v
                    && p.parameters["baud_typ_a"][q.baud.to_string()].is_number(),
                "rated range or missing operating point",
            )
        });
        if let Err(e) = valid {
            rejects.insert(d.mpn, e);
        } else {
            bridges.push((p.body_um[0] * p.body_um[1], d));
        }
    }
    bridges.sort_by_key(|v| v.0);
    let Some((connector, (_, bridge))) = accepted.first().zip(bridges.into_iter().next()) else {
        return Err(format!("E_USB no supported combination {}", json!(rejects)));
    };
    Ok((*connector, bridge, json!(rejects)))
}

fn build(q: &Request, book: &Book) -> Res<(Assembly, Value, Value)> {
    let api = &book.interfaces;
    let s: Sink = parse(&api["usbc_sink"])?;
    let (conn, u, rejected) = select(q, book, &s)?;
    let mut a = Assembly::default();
    let mut port = Assignment::default();
    for (list, n) in [
        (&s.ground_pins, "GND"),
        (&s.vbus_pins, "VBUS"),
        (&s.open_pins, ""),
    ] {
        port.group(list, n)?;
    }
    port.group(&s.dp_pins, "DP")?;
    port.group(&s.dm_pins, "DM")?;
    let mut resistors = vec![];
    for (i, pin) in s.cc_pins.iter().enumerate() {
        let n = format!("CC{}", i + 1);
        port.pin(*pin, &n)?;
        resistors.push((s.cc_rd_ohm, n, "GND".to_string()));
    }
    a.add(book, "J1", conn, port)?;
    let header = &api["uart_header"];
    let order: Vec<String> = parse(&header["engineering_order"])?;
    a.add(
        book,
        "J2",
        header["mpn"].as_str().ok_or("E_HEADER")?,
        Assignment::ordered(&order.iter().map(String::as_str).collect::<Vec<_>>()),
    )?;
    let mut bridge = Assignment::default();
    bridge.group(&u.ground_pins, "GND")?;
    for list in [&u.mandatory_nc, &u.unused_outputs, &u.default_gpio] {
        bridge.group(list, "")?
    }
    let mut io = vec![
        (u.dp_pin, "DP"),
        (u.dm_pin, "DM"),
        (u.vdd_pin, "VDD"),
        (u.vbus_pin, "VBUS"),
        (u.sense_pin, "SENSE"),
        (u.reset_pin, "RESET"),
        (u.txd_pin, "TXD"),
        (u.rxd_pin, "RXD"),
    ];
    if let Some(pin) = u.vio_pin {
        io.push((pin, "VDD"))
    }
    for &(i, n) in &io {
        bridge.pin(i, n)?;
    }
    resistors.extend([
        (u.divider_upper_ohm, "VBUS".into(), "SENSE".into()),
        (u.divider_lower_ohm, "SENSE".into(), "GND".into()),
        (u.reset_pullup_ohm, "VDD".into(), "RESET".into()),
    ]);
    let chip = book.get(&u.mpn)?;
    for &i in &u.active_low_inputs {
        let func = chip
            .functions
            .get(i.wrapping_sub(1))
            .ok_or("E_BOOK input")?;
        let n = func.split('_').next().ok_or("E_BOOK name")?;
        bridge.pin(i, n)?;
        resistors.push((
            parse(&u.engineering["optional_input_bias_ohm"])?,
            "VDD".into(),
            n.to_owned(),
        ));
    }
    a.add(book, "U1", &u.mpn, bridge)?;
    for (id, device, names) in [
        ("D1", "data_esd", &["DP", "DM"][..]),
        ("D2", "vbus_esd", &["VBUS"][..]),
    ] {
        let di = &api[device];
        let mut pins = Assignment::default();
        let io: Vec<usize> = if di["io_pins"].is_array() {
            parse(&di["io_pins"])?
        } else {
            vec![parse(&di["io_pin"])?]
        };
        require(io.len() == names.len(), "ESD channels")?;
        for (i, n) in io.into_iter().zip(names) {
            pins.pin(i, n)?;
        }
        pins.pin(parse(&di["ground_pin"])?, "GND")?;
        a.add(book, id, di["mpn"].as_str().ok_or("E_BOOK ESD")?, pins)?;
    }
    let [lo, hi] = q.vbus_v;
    let mut tol = Map::new();
    for (i, (r, x, y)) in resistors.iter().enumerate() {
        let m = book.passive("r_ohm", &json!(r), hi)?;
        let part = book.get(m)?;
        let pct: f64 = parse(&part.parameters["tolerance_pct"])?;
        tol.insert(*r, pct / 100.);
        require(
            pct <= 1.
                && *r > 0
                && hi * hi / (*r as f64 * (1. - pct / 100.))
                    <= parse::<f64>(&part.limits["rated_w_70c"])?,
            "bias resistor rating",
        )?;
        a.add(
            book,
            &format!("R{}", i + 1),
            m,
            Assignment::ordered(&[x, y]),
        )?;
    }
    let mut near = vec![];
    for &pin in &u.bypass_per_supply.pins {
        let (_, n) = io.iter().find(|(i, _)| *i == pin).ok_or("E_BOOK supply")?;
        for c in &u.bypass_per_supply.c_f {
            let m = book.passive("c_f", c, hi)?;
            let id = format!("C{}", near.len() + 1);
            a.add(book, &id, m, Assignment::ordered(&[n, "GND"]))?;
            near.push(json!([format!("{id}.1"), format!("U1.{pin}"), 8300]));
        }
    }
    // Select the two inner contacts among the orientation duplicates.
    let receptacle = book.get(conn)?;
    let inner = |indices: &[usize; 2]| -> Res<usize> {
        indices
            .iter()
            .filter_map(|i| {
                receptacle
                    .pads_um
                    .get(i.wrapping_sub(1))
                    .map(|v| (v[0].abs(), *i))
            })
            .min()
            .map(|v| v.1)
            .ok_or_else(|| "E_BOOK USB terminals".into())
    };
    let dp = format!("J1.{}", inner(&s.dp_pins)?);
    let dm = format!("J1.{}", inner(&s.dm_pins)?);
    near.push(json!(["D1", dp, 5700]));
    let mut limits = vec![];
    if q.reserve_um > 0 {
        for p in &a.parts {
            if p["package"]["sites"]
                .as_array()
                .is_some_and(|s| s.len() == 2)
            {
                limits.push(json!(["U1", p["id"], q.reserve_um, 50000]));
            }
        }
    }
    let pair = json!({"nets":["DP","DM"],"pins":[[dp,dm],[format!("U1.{}",u.dp_pin),format!("U1.{}",u.dm_pin)]],
        "pitch":q.pitch_um,"skew":500,"free":8000,"reference":2,"stitch":2000,"max_stub_um":q.max_stub_um});
    let mut deck = json!({"size":q.size_um,"grid":100,"line":q.line_um,"gap":150,"process":"ML23",
        "copper":[18,18,18,18],"dielectric":[80,568,80],"planes":{"2":"GND"},"ground":"GND",
        "strategy":"center","budget":q.budget,"overhang":{"J1":["top",250]},"rules":{"distance":limits},
        "through_um":[340,300,600],"min_finished_um":250,"coupled":[pair]});
    if let Some(launch) = &q.launch {
        // Keep the original foil profile unless a cooling trial is explicit.
        let h = launch.outer_um;
        let core = 800 - 4 * 18 - 2 * h;
        deck["dielectric"] = json!([h, core, h]);
        if let Some(c) = launch.thermal {
            c.apply(h, &mut deck, &mut a.parts, &u.mpn)?;
        }
        if launch.ep_corners {
            let bridge = a
                .parts
                .iter_mut()
                .find(|p| p["mpn"] == u.mpn)
                .ok_or("E_USB missing bridge")?;
            chip.trim_ep(bridge)?;
        }
        deck["coupled"][0]["transitions"] = json!(2);
        deck["coupled"][0]["via_pitch_um"] = json!(launch.via_pitch_um);
    }
    if q.vdd_plane {
        deck["planes"]["3"] = json!("VDD");
    }
    deck["parts"] = Value::Array(std::mem::take(&mut a.parts));
    let job = json!({"op":"arrange","board":deck,"placement":{"step":250,"beam":8,"near":near,"corridor":7500,
        "npth":a.mounts,"edge":{"J1":[["top",0,0]],"J2":[["bottom",4000,180]]}}});
    let high: f64 = parse(&chip.limits["vdd_regulated_v"][1])?;
    let threshold = high - parse::<f64>(&chip.limits["vih_below_vio_v"])?;
    let headroom = (lo - threshold)
        / (u.divider_upper_ohm as f64 * (1. + tol[&u.divider_upper_ohm]))
        - threshold / (u.divider_lower_ohm as f64 * (1. - tol[&u.divider_lower_ohm]))
        - parse::<f64>(&chip.limits["leak_below_vio_max_a"])?;
    let typical = 1000.
        * (parse::<f64>(&chip.parameters["baud_typ_a"][q.baud.to_string()])?
            + parse::<f64>(&chip.parameters["usb_pullup_typ_a"])?);
    let evidence = json!({"connector":conn,"bridge":u.mpn,"rejected":rejected,"max_ma":q.max_ma,
        "current_limit":if typical>q.max_ma{"typical_exceeds_budget"}else{"unknown"},
        "bridge_and_pullup_typ_ma":typical,"sense_margin_at_vih_ua":headroom*1e6,
        "nominal_screen":typical<=q.max_ma && headroom>=0.,"baud":q.baud,
        "unknown":["active maximum and suspend","UART peer","ESD clamp, CC and cable","EP chamfer and mask tolerance","PI, thermal and production"]});
    Ok((a, job, evidence))
}

// Keep all electrical constraints. Only tighten the edge window for a
// two-terminal UART net in the half-plane of its failed source/sink pad.
fn feedback(job: &mut Value, result: &Value) -> Res<bool> {
    let d: Deck = parse(&result["board"])?;
    let hub = d
        .parts
        .iter()
        .find(|p| p.id == "U1")
        .ok_or("E_USB bridge")?;
    let edge = d
        .parts
        .iter()
        .find(|p| p.id == "J2")
        .ok_or("E_USB header")?;
    let pkg = edge.package.as_ref().ok_or("E_USB header land")?;
    let half = pkg.body.0 / 2 + pkg.court + pkg.tolerance;
    let open: Vec<String> = parse(&result["open"])?;
    for n in open {
        if !edge.bind.values().any(|v| v == &n)
            || d.parts
                .iter()
                .flat_map(|p| p.bind.values())
                .filter(|&v| v == &n)
                .count()
                != 2
        {
            continue;
        }
        let Some(pin) = result["pins"].as_array().and_then(|pins| {
            pins.iter()
                .find(|p| p["net"] == n && p["id"].as_str().is_some_and(|s| s.starts_with("U1.")))
        }) else {
            continue;
        };
        let x = parse::<Pt>(&pin["at"])?.0;
        let mut window = [Pt(0, 0), d.size];
        match x.cmp(&hub.at.0) {
            std::cmp::Ordering::Less => window[1].0 = (x + half).min(d.size.0),
            std::cmp::Ordering::Greater => window[0].0 = (x - half).max(0),
            _ => continue,
        }
        job["board"]["rules"]["window"][&edge.id] = json!(window);
        return Ok(true);
    }
    Ok(false)
}

pub(super) fn run(input: &Value, out: Option<&Path>) -> V {
    let q: Request = parse(input)?;
    require(
        q.op == "usb_uart"
            && matches!(q.stage.as_str(), "netlist" | "place" | "route")
            && (out.is_none() || q.stage == "route"),
        "USB stage",
    )?;
    require(
        q.vbus_v[0] <= q.vbus_v[1]
            && q.max_ma > 0.
            && (0..=50000).contains(&q.reserve_um)
            && (1..=2_000_000).contains(&q.budget)
            && (150..=1000).contains(&q.line_um)
            && between(q.line_um)
            && (q.line_um + 150..=3000).contains(&q.pitch_um)
            && (0..=50000).contains(&q.max_stub_um)
            && q.size_um.iter().all(|x| (2000..=250000).contains(x)),
        "USB inputs",
    )?;
    if let Some(launch) = &q.launch {
        require(
            input["link"]["full_trunk"] == true
                && (q.pitch_um..=5000).contains(&launch.via_pitch_um)
                && between(launch.via_pitch_um)
                && launch
                    .fold_reserve_um
                    .is_none_or(|v| (0..=40).contains(&v) && launch.via_pitch_um > q.pitch_um)
                && (40..=344).contains(&launch.outer_um),
            "USB launch requires full trunk screening and valid geometry",
        )?;
    }
    let book = Book::read("usb_parts", "UsbParts/1")?;
    let (a, mut job, electrical) = build(&q, &book)?;
    let lib = library()?;
    let proc: Process = parse(&lib["entries"]["ML23"])?;
    pair::link::validate(&q.link, proc.etch, 1)?;
    let mut summary = json!({"stage":q.stage,"ok":true,"acceptance":"unknown","qualified":false,"measured":false,
        "parts":a.bom.len(),"net_count":a.nets.len(),"electrical":electrical,"cam":false,"routed":false});
    if let Some(c) = q.launch.as_ref().and_then(|l| l.thermal) {
        summary["cooling"] = json!({"profile":c,"requirements":"Symmetric 800 um stack. Filled, capped and planarized VIP. No manufacturer approval, material certificate, tolerance, plating or stencil validation."});
    }
    let mut best = Value::Null;
    let mut trials = vec![];
    if q.stage != "netlist" {
        let original_planes = job["board"]["planes"].clone();
        let mut failure = None;
        // Re-evaluate the same netlist both with and without high-fanout VDD
        // contributing to placement cost. The actual stack is immutable.
        'variants: for relief in [q.vdd_plane, !q.vdd_plane] {
            if q.stage == "place" && relief != q.vdd_plane {
                break;
            }
            let mut candidate = job.clone();
            candidate["board"]["planes"] = if relief {
                json!({"2":"GND","3":"VDD"})
            } else {
                json!({"2":"GND"})
            };
            for attempt in 0..2 {
                let mut place = match arrange::arrange(&candidate) {
                    Ok(v) => v,
                    Err(e) => {
                        trials.push(json!({"place_vdd":relief,"placement_error":e}));
                        failure = Some(e);
                        break;
                    }
                };
                if q.stage == "place" {
                    best = place;
                    break 'variants;
                }
                let mut deck = place["board"].take();
                deck["planes"] = original_planes.clone();
                if let Some(reserve) = q.launch.as_ref().and_then(|v| v.fold_reserve_um) {
                    deck["coupled"][0]["fold_reserve_um"] = json!(reserve);
                }
                let r = query(
                    &json!({"op":"solve","solver":"link","board":deck,"link":q.link,"detail":true}),
                    None,
                )?;
                let done = r["ok"] == true;
                let improved =
                    best.is_null() || done || r["connected"].as_u64() > best["connected"].as_u64();
                trials.push(json!({"place_vdd":relief,"placement_trials":place["tried"],"window":candidate["board"]["rules"]["window"],
                    "open":r["open"],"connected":r["connected"],"via":r["via"],"length_um":r["length_um"],"link":r["link"]["status"],"expanded":r["expanded"]}));
                let retry = !done && attempt == 0 && feedback(&mut candidate, &r)?;
                if improved {
                    summary["selected"] = json!(trials.len() - 1);
                    best = r;
                }
                if done {
                    break 'variants;
                }
                if !retry {
                    break;
                }
            }
        }
        if best.is_null() {
            return Err(failure.unwrap_or_else(|| "E_USB no valid placement".into()));
        }
        if q.stage == "route" {
            if best["ok"] == true
                && q.launch
                    .as_ref()
                    .and_then(|l| l.thermal)
                    .is_some_and(|c| c.antipad_reserve)
            {
                match cooling::reserve(&mut best, input, &lib) {
                    Ok(report) => summary["cooling"]["plane"] = report,
                    Err(e) => {
                        // Keep all attempted layouts and the unrevised copper as evidence.
                        // No CAM export for a failed clearance revision.
                        best["ok"] = json!(false);
                        best["errors"]["antipad"] = json!(e);
                    }
                }
            }
            summary["trials"] = json!(trials);
            summary["failures"] = best["errors"].clone();
            summary["ok"] = json!(best["ok"] == true && electrical["nominal_screen"] == true);
            summary["routed"] = json!(best["open"] == json!([]));
            summary["link_metrics"] = best["link"]["metrics"].clone();
            if let Some(dir) = out
                && summary["ok"] == true
            {
                let b = Board::compile(parse(&best["board"])?, &lib)?;
                let runs: Vec<Run> = parse(&best["routes"])?;
                require(b.verify(&runs)?.is_empty(), "open after reload")?;
                require(
                    pair::link::audit(&b, &runs, input, &[])?["ok"] == true,
                    "link after reload",
                )?;
                cam::emit(dir, &b, &runs)?;
                summary["cam"] = json!("independent_check_required");
            }
        }
    }
    if q.detail {
        summary["bom"] = json!(a.bom);
        summary["nets"] = json!(a.nets);
        summary["nc"] = json!(a.nc);
        summary["link"] = q.link;
        if q.stage == "netlist" {
            summary["board"] = job["board"].take();
            summary["placement"] = job["placement"].take();
        } else {
            summary["board"] = best["board"].take();
            if let Some(obj) = best.as_object_mut() {
                obj.remove("board");
            }
            summary["result"] = best;
        }
    }
    Ok(summary)
}
#[cfg(test)]
mod tests {
    use super::*;
    fn sample() -> Value {
        let mut q: Value =
            serde_json::from_str(include_str!("../../examples/acceptance/usb.json")).unwrap();
        q["stage"] = json!("netlist");
        q["detail"] = json!(true);
        q
    }
    #[test]
    fn optional_launch_keeps_contacts_and_board_thickness() {
        let mut q = sample();
        let baseline = run(&q, None).unwrap();
        q["launch"] = json!({"outer_um":75,"via_pitch_um":1000});
        assert!(run(&q, None).is_err());
        q["link"]["full_trunk"] = json!(true);
        let v = run(&q, None).unwrap();
        assert_eq!(baseline["nets"], v["nets"]);
        assert_eq!(baseline["board"]["parts"], v["board"]["parts"]);
        assert_eq!(
            baseline["board"]["coupled"][0]["pins"],
            v["board"]["coupled"][0]["pins"]
        );
        assert_eq!(v["board"]["dielectric"], json!([75, 578, 75]));
        for (k, n) in [
            ("outer_um", 345),
            ("outer_um", 39),
            ("via_pitch_um", 1001),
            ("via_pitch_um", 150),
        ] {
            let mut bad = q.clone();
            bad["launch"][k] = json!(n);
            assert!(run(&bad, None).is_err());
        }
    }
    #[test]
    fn pin_completeness_and_limits() {
        let mut q = sample();
        let d = run(&q, None).unwrap();
        assert_eq!(d["parts"], 18);
        assert_eq!(d["net_count"], 15);
        assert_eq!(d["electrical"]["current_limit"], "unknown");
        assert_eq!(d["electrical"]["rejected"].as_object().unwrap().len(), 2);
        for key in ["DP", "DM"] {
            assert_eq!(d["nets"][key].as_array().unwrap().len(), 4);
        }
        assert_ne!(d["nets"]["CC1"], d["nets"]["CC2"]);
        q["max_ma"] = json!(8);
        assert_eq!(
            run(&q, None).unwrap()["electrical"]["nominal_screen"],
            false
        );
        q["link"]["max_ohm"] = json!(70);
        assert!(run(&q, None).is_err());
        q = sample();
        q["vbus_v"] = json!([4.75, 5.26]);
        assert!(run(&q, None).is_err());
        q = sample();
        q["board"] = json!({});
        assert!(run(&q, None).is_err());
    }
}
