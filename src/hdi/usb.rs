//! Bus-powered full-speed bridge synthesis. No assumed maximum load current.
use super::{assembly::*, *};
pub(super) mod cooling;
mod feed;
use feed::Feed;
pub(super) mod panel;
mod receptacle;
pub(super) use receptacle::check_assembly;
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
    dp_pins: Vec<usize>,
    dm_pins: Vec<usize>,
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
    reset_pin: usize,
    txd_pin: usize,
    rxd_pin: usize,
    mandatory_nc: Vec<usize>,
    unused_outputs: Vec<usize>,
    default_gpio: Vec<usize>,
    active_low_inputs: Vec<usize>,
    #[serde(flatten)]
    feed: Feed,
    data_protection: Option<String>,
    engineering: Value,
}
#[derive(Deserialize)]
struct Bypass {
    pins: Vec<usize>,
    c_f: Vec<Value>,
}

fn select(q: &Request, book: &Book, s: &Sink, review: bool) -> Res<(String, Bridge, Value)> {
    let proc: Process = parse(&library()?["entries"]["ML23"])?;
    let mut rejects = Map::new();
    let mut accepted = vec![];
    for name in std::iter::once(&s.mpn).chain(&s.alternatives) {
        let p = book.get(name)?;
        // Project-only posts need stock and a mechanical witness even if
        // somebody reorders the alternatives in a new book.
        if !review && p.parameters.get("locating_posts").is_some() {
            continue;
        }
        let web = if review {
            proc.mask_bridge.max(100)
        } else {
            proc.mask_bridge
        };
        match p.screen(150, web, 250).and_then(|_| {
            if review {
                receptacle::eligible(p, q)?;
            }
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
    let mut profiles = Set::new();
    for (_, value) in book
        .interfaces
        .as_object()
        .ok_or("E_BOOK interfaces")?
        .iter()
        .filter(|(k, _)| k.starts_with("usb_uart"))
    {
        let mpn = value["mpn"].as_str().ok_or("E_BOOK missing bridge")?;
        require(profiles.insert(mpn), "ambiguous bridge profile")?;
        if !review && value.get("topology").is_some() {
            continue;
        }
        let d: Bridge = parse(value)?;
        let p = book.get(&d.mpn)?;
        let valid = p
            .screen(
                150,
                if review {
                    proc.mask_bridge.max(100)
                } else {
                    proc.mask_bridge
                },
                250,
            )
            .and_then(|_| {
                require(
                    d.independent_io() == value.get("topology").is_some(),
                    "ambiguous power wiring",
                )?;
                require(
                    d.data_protection
                        .as_deref()
                        .is_none_or(|m| d.independent_io() && m == "data_esd_single"),
                    "unsupported data clamp model",
                )?;
                if d.independent_io() {
                    require(
                        value["sense_pin"].is_null()
                            && value.get("divider_upper_ohm").is_none()
                            && value.get("divider_lower_ohm").is_none()
                            && value.get("bypass_per_supply").is_none(),
                        "mixed USB power models",
                    )?;
                }
                d.suitable(q, p)
            });
        if let Err(e) = valid {
            rejects.insert(d.mpn, e);
        } else {
            bridges.push((p.body_um[0] * p.body_um[1], d));
        }
    }
    bridges.sort_by_key(|v| v.0);
    if review
        && let Some(port) = book.interfaces.get("attachment")
        && bridges.first().is_some_and(|(_, b)| b.independent_io())
    {
        let cable = text(port, "mpn")?;
        for name in &accepted {
            if !book.get(name)?.npth_um.is_empty() {
                rejects.insert(name.to_string(), "unverified locating post fit".into());
            }
        }
        accepted.retain(|n| !rejects.contains_key(*n));
        accepted.push(cable);
    }
    let Some((connector, (_, bridge))) = accepted.first().zip(bridges.into_iter().next()) else {
        return Err(format!("E_USB no supported combination {}", json!(rejects)));
    };
    Ok((connector.to_string(), bridge, json!(rejects)))
}

fn build(q: &Request, book: &Book, review: bool) -> Res<(Assembly, Value, Value)> {
    let api = &book.interfaces;
    let mut s: Sink = parse(&api["usbc_sink"])?;
    let (choice, u, rejected) = select(q, book, &s, review)?;
    let conn = choice.as_str();
    let attached = api.get("attachment").filter(|p| p["mpn"] == conn);
    if let Some(port) = attached {
        require(
            review && u.independent_io(),
            "cable needs a reviewed bus-powered interface",
        )?;
        s.ground_pins = parse(&port["ground_pins"])?;
        s.vbus_pins = parse(&port["vbus_pins"])?;
        s.open_pins = parse(&port["open_pins"])?;
        s.dp_pins = parse(&port["dp_pins"])?;
        s.dm_pins = parse(&port["dm_pins"])?;
    }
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
    for (i, pin) in s.cc_pins.iter().enumerate().filter(|_| attached.is_none()) {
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
        (u.txd_pin, "TXD"),
        (u.rxd_pin, "RXD"),
    ];
    if let Some(pin) = u.vio_pin {
        io.push((pin, "VDD"))
    }
    for &(i, n) in &io {
        bridge.pin(i, n)?;
    }
    let bypass = u.bind(&mut bridge, &mut resistors)?;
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
    let split = u.data_protection.is_some();
    let mut clamps = vec![
        ("D1", "data_esd", &["DP", "DM"][..]),
        ("D2", "vbus_esd", &["VBUS"][..]),
    ];
    if split {
        let model = book.get(
            api["data_esd_single"]["mpn"]
                .as_str()
                .ok_or("E_USB missing data clamp")?,
        )?;
        let [lo, hi]: [f64; 2] = parse(&model.limits["input_v"])?;
        let card = &api["data_esd_single"];
        let typ = number(&model.parameters, "line_typ_pf")?;
        require(
            lo <= 0.
                && hi >= q.logic_v
                && model.pads_um.len() == 2
                && number(card, "guide_mbps")? == 12.
                && number(&model.parameters, "capacitance_test_v")? == 2.5
                && number(&model.parameters, "capacitance_test_hz")? == 1_000_000.
                && typ > 0.
                && typ < number(card, "full_speed_guide_pf")?,
            "data shunt range or typical capacitance screen",
        )?;
        clamps[0] = ("D1", "data_esd_single", &["DP"]);
        clamps.push(("D3", "data_esd_single", &["DM"]));
    }
    for (id, device, names) in clamps {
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
    for (pin, capacitors) in bypass {
        let (_, n) = io.iter().find(|(i, _)| *i == pin).ok_or("E_BOOK supply")?;
        for c in capacitors {
            let m = book.passive("c_f", c, hi)?;
            let id = format!("C{}", near.len() + 1);
            a.add(book, &id, m, Assignment::ordered(&[n, "GND"]))?;
            near.push(json!([format!("{id}.1"), format!("U1.{pin}"), 8300]));
        }
    }
    // Select the two inner contacts among the orientation duplicates.
    let receptacle = book.get(conn)?;
    let inner = |indices: &[usize]| -> Res<usize> {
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
    if split {
        near.push(json!(["D3", dm, 5700]));
    }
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
    let mut job = json!({"op":"arrange","board":deck,"placement":{"step":250,"beam":8,"near":near,"corridor":7500,
        "npth":a.mounts,"edge":{"J1":[["top",0,0]],"J2":[["bottom",4000,180]]}}});
    let evidence = if let Feed::Sense {
        divider_upper_ohm,
        divider_lower_ohm,
        ..
    } = u.feed
    {
        let high: f64 = parse(&chip.limits["vdd_regulated_v"][1])?;
        let threshold = high - parse::<f64>(&chip.limits["vih_below_vio_v"])?;
        let headroom = (lo - threshold)
            / (divider_upper_ohm as f64 * (1. + tol[&divider_upper_ohm]))
            - threshold / (divider_lower_ohm as f64 * (1. - tol[&divider_lower_ohm]))
            - parse::<f64>(&chip.limits["leak_below_vio_max_a"])?;
        let typical = 1000.
            * (parse::<f64>(&chip.parameters["baud_typ_a"][q.baud.to_string()])?
                + parse::<f64>(&chip.parameters["usb_pullup_typ_a"])?);
        json!({"connector":conn,"bridge":u.mpn,"rejected":rejected,"max_ma":q.max_ma,
        "current_limit":if typical>q.max_ma{"typical_exceeds_budget"}else{"unknown"},
        "bridge_and_pullup_typ_ma":typical,"sense_margin_at_vih_ua":headroom*1e6,
        "nominal_screen":typical<=q.max_ma && headroom>=0.,"baud":q.baud,
        "unknown":["active maximum and suspend","UART peer","ESD clamp, CC and cable","EP chamfer and mask tolerance","PI, thermal and production"]})
    } else {
        let typical = 1000. * parse::<f64>(&chip.parameters["normal_typ_a"])?;
        json!({"connector":conn, "bridge":u.mpn, "rejected":rejected, "max_ma":q.max_ma, "baud":q.baud,
            "topology":"bus_ldo_io", "conditions":u.engineering, "normal_typ_ma":typical,
            "nominal_screen":typical<=q.max_ma,
            "current_limit":if typical>q.max_ma{"typical_exceeds_budget"}else{"unknown"},
            "unknown":["active maximum, pull-up contribution and suspend","UART peer and startup","ESD clamp, CC and cable","rail and thermal bounds","production lot and programming"]})
    };
    let mut evidence = evidence;
    if split {
        evidence["data_protection"] = json!("data_esd_single");
        evidence["unknown"]
            .as_array_mut()
            .ok_or("E_USB limits")?
            .push(json!("loaded data-line capacitance and edges"));
    }
    if let Some(port) = attached {
        evidence["attachment"] = port.clone();
        let hdr = job["board"]["parts"]
            .as_array_mut()
            .ok_or("E_USB parts")?
            .iter_mut()
            .find(|p| p["mpn"] == conn)
            .ok_or("E_USB cable header")?;
        hdr["package"]["source"]["accessory_catalog"] = port["catalog_sha256"].clone();
        job["board"].as_object_mut().unwrap().remove("overhang");
    }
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
    generate(input, out, false)
}

pub(super) fn generate(input: &Value, out: Option<&Path>, project: bool) -> V {
    synthesize(
        input,
        out,
        if project {
            PortPolicy::Project
        } else {
            PortPolicy::Legacy
        },
    )
}

#[derive(PartialEq)]
enum PortPolicy {
    Legacy,
    #[cfg(test)]
    BoardOnly,
    Project,
}

fn synthesize(input: &Value, out: Option<&Path>, policy: PortPolicy) -> V {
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
    let (mut book, raw) = Book::document("usb_parts", "UsbParts/1")?;
    let window = receptacle::enabled(&book, policy != PortPolicy::Legacy)?;
    let preferred = if window && policy == PortPolicy::Project {
        panel::select(&mut book, &q)?
    } else {
        None
    };
    let (a, mut job, mut electrical) = build(&q, &book, window)?;
    let material = if electrical["topology"] == "bus_ldo_io" {
        require(
            window
                && !q.vdd_plane
                && q.launch
                    .as_ref()
                    .is_none_or(|l| !l.ep_corners && l.thermal.is_none()),
            "ordinary USB stock only",
        )?;
        let choice =
            if let Some(material) = preferred.filter(|_| electrical.get("attachment").is_some()) {
                material
            } else {
                let (_, entry) = stock::stocks()?
                    .into_iter()
                    .next()
                    .ok_or("E_USB missing stock")?;
                stock::stock(entry)?
            };
        let b = &mut job["board"];
        stock::apply(b, &choice)?;
        b["rules"]["drill_reserve_um"] = json!(carrier::project::drill::pair_reserve(
            &choice["drill_design"]
        )?);
        b["planes"]["3"] = json!("GND");
        if electrical.get("attachment").is_some() {
            // Contacts are already combined off board. Stay on the launch
            // face and require both shunt pads on the trunk (no stub).
            b["coupled"][0]["transitions"] = json!(0);
            b["coupled"][0]["max_stub_um"] = json!(0);
            b["coupled"][0]["stub_skew_um"] = json!(0);
        } else if let Some(reserve) = q.launch.as_ref().and_then(|l| l.fold_reserve_um) {
            b["coupled"][0]["fold_reserve_um"] = json!(reserve);
            b["coupled"][0]["fold_exit_at_edge"] = json!(true);
        }
        let land: i32 = parse(&b["through_um"][2])?;
        let gap: i32 = parse(&b["gap"])?;
        // Reserve four via lands for the fold and the return stitching barrel.
        // Measure to the ESD signal pads, not its body origin. Each channel
        // is also subject to the original body-to-contact 5700 um limit.
        let split = electrical["data_protection"] == "data_esd_single";
        let clamp: [usize; 2] = if split {
            [parse(&book.interfaces["data_esd_single"]["io_pin"])?; 2]
        } else {
            parse(&book.interfaces["data_esd"]["io_pins"])?
        };
        let separation = if let Some(port) = electrical.get("attachment") {
            // No via launch here. Give the clamp the exposed pad half-length,
            // both pad shoulders and a gap, with clearance at the solder toe.
            let card = book.get(text(port, "mpn")?)?;
            let tabs = parse::<[usize; 1]>(&port["dp_pins"])?
                .into_iter()
                .chain(parse::<[usize; 1]>(&port["dm_pins"])?);
            let reach = tabs
                .filter_map(|i| card.pads_um.get(i - 1))
                .map(|r| (r[3] + 1) / 2)
                .max()
                .ok_or("E_USB pair contacts")?;
            let protector = book.get(text(&book.interfaces["data_esd_single"], "mpn")?)?;
            let pad = protector
                .pads_um
                .get(clamp[0] - 1)
                .ok_or("E_USB clamp pad")?;
            reach + (pad[2].max(pad[3]) + 1) / 2 + 2 * gap
        } else {
            4 * land + 2 * gap
        };
        let mut escapes = json!({});
        for (j, contact) in clamp.into_iter().enumerate() {
            let port = b["coupled"][0]["pins"][0][j].clone();
            let id = if j == 1 && split { "D3" } else { "D1" };
            if split && electrical.get("attachment").is_some() {
                // Keep the ground barrel radius and the process gap clear
                // around the inline TVS, without selecting a via position.
                escapes[id] = json!((land + 1) / 2 + gap);
            }
            // Reserve clearance for the pad shoulders and receiver toe.
            let receiver = b["coupled"][0]["pins"][1][j].clone();
            let sink_gap = separation + 2 * land;
            b["rules"]["distance"]
                .as_array_mut()
                .ok_or("E_USB distance rules")?
                .push(json!([
                    port,
                    receiver,
                    sink_gap + separation,
                    q.size_um[0] + q.size_um[1]
                ]));
            b["rules"]["distance"]
                .as_array_mut()
                .ok_or("E_USB distance rules")?
                .push(json!([
                    format!("{id}.{contact}"),
                    receiver,
                    sink_gap,
                    q.size_um[0] + q.size_um[1]
                ]));
            b["rules"]["distance"]
                .as_array_mut()
                .ok_or("E_USB distance rules")?
                .push(json!([
                    format!("{id}.{contact}"),
                    port,
                    separation,
                    q.size_um[0] + q.size_um[1]
                ]));
        }
        // A radial gap alone can push both clamp lands outside the
        // differential corridor. Guide the receiver placement upstream.
        // Orient the UART header along its existing edge and calculate
        // its minimum legal inset from the actual pad extents.
        let header = book.get(
            book.interfaces["uart_header"]["mpn"]
                .as_str()
                .ok_or("E_USB UART header")?,
        )?;
        let reach = header
            .pads_um
            .iter()
            .map(|p| p[1].abs() + (p[3] + 1) / 2)
            .max()
            .ok_or("E_USB UART pads")?;
        let edge: i32 = parse(&b["rules"]["edge_um"])?;
        let body = header.body_um[1] / 2 + edge;
        if electrical.get("attachment").is_some() {
            let p = b["parts"]
                .as_array()
                .ok_or("E_USB parts")?
                .iter()
                .find(|p| p["mpn"] == electrical["connector"])
                .ok_or("E_USB cable header")?;
            let package: Package = parse(&p["package"])?;
            let land = package
                .sites
                .iter()
                .map(|s| (package.lands[&s.4].size.1 + 1) / 2 - s.3.1)
                .max()
                .ok_or("E_USB contact geometry")?;
            let shell = (package.body.1 + 1) / 2 + package.court + package.tolerance;
            job["placement"]["edge"]["J1"][0][1] =
                json!((land + edge).max(shell + arrange::BODY_EDGE_UM));
        }
        job["placement"]["edge"]["J2"][0][1] = json!((edge + reach).max(body));
        let step: i32 = parse(&job["placement"]["step"])?;
        let prior: i32 = parse(&job["placement"]["corridor"])?;
        job["placement"]["corridor"] = json!(prior.max(2 * separation + 2 * land + 2 * step));
        if split && electrical.get("attachment").is_some() {
            job["placement"]["escape_um"] = escapes;
        }
        Some(choice)
    } else {
        None
    };
    if window {
        electrical["book_sha256"] = json!(hash(&raw));
        receptacle::record(&job, &mut electrical, &raw)?;
    }
    drop(raw);
    let lib = library()?;
    let proc: Process = parse(&lib["entries"]["ML23"])?;
    pair::link::validate(&q.link, proc.etch, 1)?;
    let mut summary = json!({"stage":q.stage,"ok":true,"acceptance":"unknown","qualified":false,"measured":false,
        "parts":a.bom.len(),"net_count":a.nets.len(),"electrical":electrical,"cam":false,"routed":false});
    if let Some(c) = q.launch.as_ref().and_then(|l| l.thermal) {
        summary["cooling"] = json!({"profile":c,"requirements":"Symmetric 800 um stack. Filled, capped and planarized VIP. No manufacturer approval, material certificate, tolerance, plating or stencil validation."});
    }
    if let Some(stock) = material {
        summary["mode"] = json!("usb_uart");
        for key in ["laminate", "drill_design", "stock_provenance"] {
            summary[key] = stock[key].clone();
        }
        summary["stock"] = stock;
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
                // Legacy folded pairs do not pass through the stock selection
                // above. Keep their launch margin on every routed variant.
                if electrical.get("attachment").is_none()
                    && let Some(reserve) = q.launch.as_ref().and_then(|l| l.fold_reserve_um)
                {
                    deck["coupled"][0]["fold_reserve_um"] = json!(reserve);
                }
                let replay =
                    json!({"op":"solve","solver":"link","board":deck,"link":q.link,"detail":true});
                let r = query(&replay, None)?;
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
        if window {
            receptacle::check_assembly(&best["board"], &electrical)?;
        }
        if q.stage == "route" {
            if best["ok"] == true
                && (summary["stock"].is_object()
                    || q.launch
                        .as_ref()
                        .and_then(|l| l.thermal)
                        .is_some_and(|c| c.antipad_reserve))
            {
                match cooling::reserve(&mut best, input, &lib) {
                    Ok(report) if summary["stock"].is_object() => summary["plane"] = report,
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
    fn folded_launch_retains_the_requested_clearance_after_placement() {
        let mut q: Value =
            serde_json::from_str(include_str!("../../examples/acceptance/usb-return.json"))
                .unwrap();
        q["launch"]["fold_reserve_um"] = json!(10);
        q["detail"] = json!(true);
        let d = run(&q, None).unwrap();
        assert_eq!(d["board"]["coupled"][0]["fold_reserve_um"], 10);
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
