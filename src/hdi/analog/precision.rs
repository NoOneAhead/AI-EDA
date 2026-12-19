//! Multiplexed precision path for analog_capture. Work is split between
//! feasibility, geometry and explicit hypotheses for separate rail analysis.
use super::*;
mod electrical;
mod layout;
mod power;
mod recover;
pub(in crate::hdi) use recover::recover;
#[path = "sensor.rs"]
pub(super) mod sensor;
#[cfg(test)]
mod tests;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    size_um: Pt,
    layers: usize,
    supply_v: f64,
    input_tolerance: f64,
    channels: usize,
    input_v: [f64; 2],
    source_ohm: f64,
    min_bits: usize,
    rate_hz: f64,
    logic_v: f64,
    max_input_error_mv: f64,
    max_reference_pp_mv: f64,
    front_end: Option<recover::FrontEnd>,
    ambient_c: [f64; 2],
    sclk_hz: Option<f64>,
    solver: Option<String>,
    stage: Option<String>,
    #[serde(default)]
    detail: bool,
}

/// Imported MPNs cannot introduce arbitrary paths, rebind a local part or
/// skip the SHA validation performed by Book::read on each supplier file.
fn records() -> Res<Book> {
    let mut b = Book::read("precision", "PrecisionParts/1")?;
    for (key, items) in b.interfaces["imports"]
        .as_object()
        .ok_or("E_BOOK imports")?
    {
        let schema = match key.as_str() {
            "analog" => "AnalogParts/1",
            "can485" => "Can485Parts/1",
            _ => return Err("E_BOOK import namespace".into()),
        };
        let mut prior = Book::read(key, schema)?;
        for id in parse::<Vec<String>>(items)? {
            let part = prior
                .parts
                .remove(&id)
                .ok_or_else(|| format!("E_BOOK missing or repeated import {id}"))?;
            require(b.parts.insert(id, part).is_none(), "part shadow")?;
        }
    }
    Ok(b)
}

fn topology(b: &Book, r: &Request) -> Res<Assembly> {
    topology_with(b, r, None)
}
fn topology_with(b: &Book, r: &Request, sensor: Option<&sensor::Selection>) -> Res<Assembly> {
    let mut a = Assembly::default();
    let c = &b.interfaces;
    let adc = &c["adc"];
    let rf = &c["reference"];
    let parts = &c["passives"];
    let heads = &c["headers"];
    let two = text(heads, "two")?;
    port(
        &mut a,
        b,
        "JPWR",
        two,
        &[("VIN", "source"), ("GND", "source")],
    )?;
    port(
        &mut a,
        b,
        "JSPI",
        text(heads, "six")?,
        &[
            ("GND", "passive"),
            ("SCLK_H", "output"),
            ("CS_N_H", "output"),
            ("DIN_H", "output"),
            ("DOUT_H", "input"),
            ("DRDY_H", "input"),
        ],
    )?;
    for (index, net) in ["SCLK", "CS_N", "DIN", "DOUT", "DRDY"]
        .into_iter()
        .enumerate()
    {
        let pin = index + 2;
        a.add(
            b,
            &format!("RD{pin}"),
            text(parts, "series")?,
            Assignment::ordered(&[&format!("{net}_H"), net]),
        )?;
        if matches!(net, "SCLK" | "DIN") {
            a.add(
                b,
                &format!("RB{pin}"),
                text(parts, "pull")?,
                Assignment::ordered(&[net, "GND"]),
            )?;
        }
    }
    a.add(
        b,
        "UR",
        text(rf, "mpn")?,
        Assignment::ordered(&["VIN", "VIN", "GND", "GND", "GND", "VREF", "VREF", "GND"]),
    )?;
    a.add(
        b,
        "UP",
        text(parts, "ldo")?,
        Assignment::ordered(&["VIN", "GND", "VIN", "", "V33"]),
    )?;
    let mut bind = Assignment::default();
    for (net, pins) in [
        ("GND", &[1, 8, 14, 17, 24, 27, 28, 29][..]),
        ("V33", &[15, 16, 18]),
        ("VIN", &[26]),
        ("VREF", &[30]),
        ("CS_N", &[9]),
        ("DIN", &[10]),
        ("SCLK", &[11]),
        ("DOUT", &[12]),
        ("DRDY", &[13]),
        ("", &[2, 3, 19, 20, 21, 22, 23, 25, 31, 32]),
    ] {
        bind.group(pins, net)?;
    }
    let input_pins: Vec<usize> = parse(&adc["analog_pins"])?;
    require(
        input_pins.len() == 4 && r.channels <= input_pins.len(),
        "input count",
    )?;
    for (index, pin) in input_pins.into_iter().enumerate() {
        if index >= r.channels {
            bind.pin(pin, "")?;
            continue;
        }
        let i = index + 1;
        let raw = format!("IN{i}");
        let analog = format!("AIN{i}");
        if let Some(channels) = sensor {
            channels.attach(&mut a, b, i, two, &raw)?;
        } else {
            port(
                &mut a,
                b,
                &format!("J{i}"),
                two,
                &[(&raw, "output"), ("GND", "passive")],
            )?;
        }
        a.add(
            b,
            &format!("R{i}"),
            text(&c["mode"], "analog_series")?,
            Assignment::ordered(&[&raw, &analog]),
        )?;
        a.add(
            b,
            &format!("C{i}"),
            text(parts, "filter")?,
            Assignment::ordered(&[&analog, "GND"]),
        )?;
        bind.pin(pin, &analog)?;
    }
    a.add(b, "U1", text(adc, "mpn")?, bind)?;
    a.add(
        b,
        "RP",
        text(parts, "pull")?,
        Assignment::ordered(&["V33", "CS_N"]),
    )?;
    for (id, mpn, net) in [
        ("CA", text(parts, "bypass")?, "VIN"),
        ("CD", text(parts, "bypass")?, "V33"),
        ("CBI", text(parts, "bulk")?, "VIN"),
        ("CBO", text(parts, "bulk")?, "V33"),
        ("CRI", text(parts, "bypass")?, "VIN"),
        ("CRH", text(parts, "hf")?, "VIN"),
        ("CRO", text(parts, "bulk")?, "VREF"),
        ("CRD", text(parts, "hf")?, "VREF"),
    ] {
        a.add(b, id, mpn, Assignment::ordered(&[net, "GND"]))?;
    }
    for mpn in a.bom.values().collect::<Set<_>>() {
        let part = b.get(mpn)?;
        part.screen(150, 80, 250)
            .map_err(|e| format!("{e} {mpn}"))?;
        if let Some(v) = part.limits["rated_v"].as_f64() {
            require(v >= r.supply_v * (1. + r.input_tolerance), "voltage rating")?;
        }
    }
    Ok(a)
}

fn verify(b: &Board, a: &Assembly) -> Res<()> {
    verify_ports(b, a)?;
    require(b.n() == 4 && b.plane("GND") == Some(2), "reference plane")?;
    for (pin, net, role) in [
        ("JPWR.1", "VIN", "source"),
        ("JPWR.2", "GND", "source"),
        ("UP.5", "V33", "source"),
        ("UR.7", "VREF", "source"),
        ("UR.6", "VREF", "input"),
        ("U1.9", "CS_N", "input"),
        ("U1.10", "DIN", "input"),
        ("U1.11", "SCLK", "input"),
        ("U1.12", "DOUT", "output"),
        ("U1.13", "DRDY", "output"),
        ("U1.26", "VIN", "power"),
        ("U1.30", "VREF", "power"),
        ("U1.15", "V33", "power"),
        ("U1.16", "V33", "power"),
        ("JSPI.5", "DOUT_H", "input"),
        ("JSPI.6", "DRDY_H", "input"),
    ] {
        require(
            b.pins
                .iter()
                .any(|x| x.id == pin && x.net == net && x.role == role),
            &format!("ADC port {pin}"),
        )?;
    }
    Ok(())
}

// REFP0 at 4.096 V with asymmetric buffers has no published worst
// current limit in this record. Stress assumption only, in milliamps.
const REF_LOAD_MA: f64 = 0.1;

pub(super) fn run(q: &Value, out: Option<&Path>) -> V {
    if q.get("preview_conditions").is_some() {
        return recover::preview(q, out);
    }
    let r: Request = parse(q)?;
    validate(&r, out)?;
    let mut book = records()?;
    if let Some(f) = &r.front_end {
        f.apply(&mut book)?;
    }
    let e = electrical::screen(&r, &book)?;
    synthesize(r, book, e, None)
}
fn validate(r: &Request, out: Option<&Path>) -> Res<()> {
    let Pt(w, h) = r.size_um;
    let stage = r.stage.as_deref().unwrap_or("route");
    let solver = r.solver.as_deref().unwrap_or("quality");
    require(
        r.op == "analog_capture"
            && (24000..=180000).contains(&w)
            && (24000..=180000).contains(&h)
            && r.layers == 4
            && out.is_none()
            && matches!(stage, "netlist" | "place" | "route")
            && matches!(solver, "guided" | "quality" | "endpoints"),
        "precision stage, layers or direct export",
    )
}
fn synthesize(r: Request, book: Book, e: Value, sensor: Option<sensor::Selection>) -> V {
    build(r, book, e, sensor, None)
}

pub(super) fn project(q: &Value, limits: [f64; 2]) -> V {
    let r: Request = parse(q)?;
    validate(&r, None)?;
    require(
        r.detail && r.front_end.is_none() && r.stage.as_deref().unwrap_or("route") == "route",
        "automatic precision assembly scope",
    )?;
    let book = records()?;
    let e = electrical::screen(&r, &book)?;
    build(r, book, e, None, Some(limits))
}

/// Recreate the declared electrical model and all manufacturing dependencies
/// without running either placement or routing. A local edit may move a part,
/// but cannot migrate to a new part definition, load model or reference.
pub(in crate::hdi) fn edit_basis(spec: &Value, common: &Value) -> V {
    let mut r: Request = parse(spec)?;
    validate(&r, None)?;
    require(
        r.front_end.is_none() && r.stage.as_deref().is_none_or(|s| s == "route"),
        "precision edit requires project conditions",
    )?;
    r.stage = Some("netlist".into());
    r.detail = true;
    let limits = [
        number(common, "max_temperature_rise_c")?,
        number(common, "dc_path_drop_fraction_max")?,
    ];
    let book = records()?;
    let e = electrical::screen(&r, &book)?;
    let mut source = build(r, book, e, None, Some(limits))?;
    require(
        source["ok"] == true && source["status"] == "netlist",
        "precision budget changed",
    )?;
    // Keep the generating constraints and complete packages for independent replay.
    let dependency = hash(&source.to_string());
    source["model_sha256"] = json!(dependency);
    source["stage"] = json!("edit");
    source["status"] = json!("review_only");
    Ok(source)
}

fn build(
    r: Request,
    book: Book,
    e: Value,
    sensor: Option<sensor::Selection>,
    limits: Option<[f64; 2]>,
) -> V {
    let Pt(w, h) = r.size_um;
    let stage = r.stage.as_deref().unwrap_or("route");
    let solver = r.solver.as_deref().unwrap_or("quality");
    let lib = library()?;
    let mut rail = power::declare(&book, &r, &e)?;
    let mut a = if let Some(ref selected) = sensor {
        selected.conditions(&mut rail)?;
        topology_with(&book, &r, Some(selected))?
    } else {
        topology(&book, &r)?
    };
    let mut profile = None;
    let mut data = json!({});
    if let Some([rise, drop]) = limits {
        rail["max_rise_c"] = json!(rise);
        rail["max_drop_fraction"] = json!(drop);
        data["book_lands"] = assembly::lands::apply("precision", &book, &mut a, &lib)?;
        let revisions = automatic_revisions(&a, &lib)?;
        a.parts = revision::apply(&a, &lib, &revisions)?;
        data["package_revisions"] = json!(revisions);
        let (_, entry) = assembly::stock::stocks()?
            .into_iter()
            .next()
            .ok_or("E_PROJECT empty material list")?;
        let stock = assembly::stock::stock(entry)?;
        for k in ["laminate", "stock_provenance", "drill_design"] {
            data[k] = stock[k].clone();
        }
        profile = Some(stock);
    } else {
        a.parts = mapped_parts(&a, &lib)?;
    }
    let mut ans = json!({"stage":stage,"status":"netlist","ok":stage=="netlist","parts":a.parts.len(),
      "nets":a.nets.len(),"rate_hz":r.rate_hz,"bits":e["converter"]["bits"],"channels":r.channels,
      "error_status":e["status"],"budget":e["budget"],"reference":e["reference"],"guaranteed":false,
      "qualified":false,"measured":false,"acceptance":"unknown","power_status":"external_audit_required",
      "limits":"Representative converter and reference conditions. Unknown ground-endpoint bias, noise, ripple, DC return offsets and host loading."});
    if r.detail {
        ans["schematic"] = json!({"nets":a.nets,"bom":a.bom,"nc":a.nc});
        ans["electrical"] = e.clone();
        ans["conditions"] = book.interfaces["conditions"].clone();
        ans["mode"] = book.interfaces["mode"].clone();
        ans["recommended_conditions"] = rail.clone();
        for (name, value) in data.as_object().unwrap() {
            ans[name] = value.clone();
        }
    }
    if let Some(ref selected) = sensor {
        selected.report(&mut ans, r.detail)?;
    }
    if let Some(f) = &r.front_end {
        ans["front_end"] = json!(f);
        if e["filter"]["within_nominal_odr_to_10x"] != true {
            ans["status"] = json!("filter_band");
            ans["ok"] = json!(false);
            return Ok(ans);
        }
    }
    let plan_for = |vertical, reverse| {
        let mut plan = layout::plan(&a, &r, &book, vertical, reverse)?;
        if let Some(card) = &profile {
            assembly::stock::apply(&mut plan["board"], card)?;
            // This converter exposes analog and serial I/O on adjacent
            // sides. Let both banks escape straight towards their ports.
            let (serial, supply) = if vertical {
                ("right", "left")
            } else {
                ("top", "bottom")
            };
            plan["placement"]["edge"]["JSPI"] = edge_options(r.size_um, serial);
            plan["placement"]["edge"]["JPWR"] = edge_options(r.size_um, supply);
            // Free the largest number of power terminal escapes on the two
            // remaining routing layers. Require a physical source in the loads.
            let loads = rail["loads"].as_array().ok_or("E_RAIL no loads")?;
            let supply = a
                .nets
                .iter()
                .filter(|(_, pins)| {
                    pins.len() > 2
                        && loads.iter().any(|row| {
                            row["voltage_v"].as_f64() == Some(r.logic_v)
                                && row["source"][0]
                                    .as_str()
                                    .is_some_and(|id| pins.iter().any(|p| p == id))
                        })
                })
                .max_by_key(|(_, pins)| pins.len());
            let reference =
                supply.map_or_else(|| plan["board"]["ground"].clone(), |(k, _)| json!(k));
            plan["board"]["planes"]["3"] = reference;
        }
        if sensor.is_some() {
            sensor::orient(&mut plan, &r, &book, vertical)?;
        }
        Ok::<_, String>(plan)
    };
    let along = w >= h;
    let poses = if sensor.is_some() {
        [
            (along, true),
            (!along, true),
            (along, false),
            (!along, false),
        ]
    } else {
        [
            (along, false),
            (along, true),
            (!along, false),
            (!along, true),
        ]
    };
    if stage == "netlist" {
        if r.detail {
            ans["request"] = plan_for(poses[0].0, poses[0].1)?;
        }
        if e["status"] == "conditional_budget_exceeded" {
            ans["ok"] = json!(false);
            ans["status"] = e["status"].clone();
        }
        return Ok(ans);
    }
    let mut best = None;
    let mut count = 0;
    let mut logs = vec![];
    'orientations: for (vertical, reverse) in poses {
        let base = plan_for(vertical, reverse)?;
        let mut priority = base["board"]["rules"]
            .get("priority")
            .cloned()
            .unwrap_or_else(|| json!({}));
        // Permit one cold retry when a nearly complete candidate leaves a
        // small set of blocked nets. The failed candidate determines the set.
        for attempt in 0..2 {
            let mut plan = base.clone();
            plan["board"]["rules"]["priority"] = priority.clone();
            let mut row = json!({"vertical":vertical,"reverse":reverse,"priority":priority});
            if sensor.is_some() {
                if attempt != 0 {
                    // Refine the package-derived grid while keeping manufacturing rules.
                    plan["board"]["grid"] = json!(parse::<i32>(&plan["board"]["grid"])? * 4 / 5);
                }
                row["grid_um"] = plan["board"]["grid"].clone();
            }
            if profile.is_some() {
                // Leave a plated-via escape between component bodies.
                let outer: i32 = parse(&plan["board"]["through_um"][2])?;
                let room: i32 = parse(&plan["board"]["gap"])?;
                plan["placement"]["step"] = json!(if attempt == 0 {
                    outer + 2 * room
                } else {
                    room + parse::<i32>(&plan["board"]["line"])?
                });
                for part in &a.parts {
                    // Reserve a via lane if neighbouring lead centres
                    // have less than two full routing pitches.
                    let mut points = Vec::<Pt>::new();
                    if let Some(sites) = part["package"]["sites"].as_array() {
                        for site in sites {
                            points.push(parse(&site[3])?);
                        }
                    }
                    let pitch = 2 * i64::from(room + parse::<i32>(&plan["board"]["line"])?);
                    if points
                        .iter()
                        .enumerate()
                        .any(|(i, p)| points[..i].iter().any(|q| p.d2(*q) < pitch * pitch))
                    {
                        let name = part["id"].as_str().ok_or("E_PROJECT id")?;
                        plan["placement"]["escape_um"][name] = json!(outer + 2 * room);
                    }
                }
                // Route between two reference planes on a full routing pitch.
                // Keep the same grid to prioritize blocked nets on the retry.
                let trace: i32 = parse(&plan["board"]["line"])?;
                let gap: i32 = parse(&plan["board"]["gap"])?;
                let step = if reverse {
                    (trace + gap) * 4 / 5
                } else {
                    trace + gap
                };
                plan["board"]["grid"] = json!(step);
                row["grid_um"] = json!(step);
            }
            let mut retry = false;
            let mode = Surface {
                retry_plane: sensor.is_some() || profile.is_some(),
                drill: profile.as_ref().map(|x| &x["drill_design"]),
            };
            let method = if profile.is_some() && r.solver.is_none() {
                "guided"
            } else {
                solver
            };
            if profile.is_some() {
                row["solver"] = json!(method);
            }
            match solve(&plan, stage, method, &lib, &a, mode, verify) {
                Err(error) => row["error"] = json!(error),
                Ok(s) => {
                    for k in ["ok", "open", "connected", "failure", "expanded"] {
                        row[k] = s[k].clone();
                    }
                    row["missing"] = s["dft"]["missing"].clone();
                    if let Some(t) = s.get("plane_retry") {
                        row["plane_retry"] = t.clone();
                    }
                    let complete = s["ok"] == true;
                    let connected = s["connected"].as_u64().unwrap_or(0);
                    if attempt == 0
                        && stage == "route"
                        && !complete
                        && let Some(open) = s["open"].as_array()
                        && ((sensor.is_some() || profile.is_some()) && !open.is_empty()
                            || (1..=2).contains(&open.len()))
                    {
                        for name in open {
                            priority[name.as_str().ok_or("E_NET open")?] = json!(1);
                        }
                        retry = true;
                    }
                    if complete || best.is_none() || connected > count {
                        best = Some((plan, s));
                        count = connected;
                    }
                    if complete {
                        logs.push(row);
                        break 'orientations;
                    }
                }
            }
            logs.push(row);
            if !retry {
                break;
            }
        }
    }
    ans["status"] = json!("no_candidate");
    ans["attempts"] = json!(logs.len());
    if r.detail {
        ans["trials"] = json!(logs);
    }
    if let Some((plan, mut s)) = best {
        if profile.is_some() {
            assembly::stock::remove_solver_times(&mut s);
            if s["ok"] == true {
                ans["fixture"] = s["dft"]["fixture"].clone();
                require(
                    ans["fixture"]["drill_pressure"].is_object(),
                    "new fixture missing",
                )?;
            }
        }
        let board = Board::compile(parse(&s["board"])?, &lib)?;
        verify(&board, &a)?;
        ans["key"] = json!(board.key);
        ans["status"] = json!(if s["ok"] == true {
            "geometry_review_only"
        } else {
            "partial"
        });
        ans["ok"] = s["ok"].clone();
        if stage == "route" {
            let runs: Vec<Run> = parse(&s["routes"])?;
            let open = board.verify(&runs)?;
            require(s["ok"] != true || open.is_empty(), "precision cold opens")?;
            ans["open"] = json!(open);
            ans["dft_missing"] = s["dft"]["missing"].clone();
            ans["connected"] = s["connected"].clone();
            ans["geometry_ok"] = s["ok"].clone();
            ans["length_um"] = json!(runs.iter().map(Run::length).sum::<i64>());
            ans["vias"] = json!(runs.iter().map(|r| r.vias.len()).sum::<usize>());
            if let Some(ref selected) = sensor
                && s["ok"] == true
            {
                selected.audit(&mut ans, &board, &runs, &rail, &e, r.detail);
            }
        }
        if r.detail {
            ans["request"] = plan;
            ans["solution"] = s;
        }
    }
    if ans["ok"] == true && e["status"] == "conditional_budget_exceeded" {
        ans["ok"] = json!(false);
        ans["status"] = e["status"].clone();
    }
    Ok(ans)
}
