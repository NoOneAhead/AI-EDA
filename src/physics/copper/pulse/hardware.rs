//! Board and connector contracts checked against the routed Copper snapshots.
//! Scalar corner calculations are screening inequalities, not safety claims.
use super::*;

fn dominates(x: &Value, y: &Value, axes: &[Value]) -> bool {
    let mut strict = false;
    for a in axes {
        let Some(k) = a.as_str() else { return false };
        let (Some(u), Some(v)) = (x[k].as_f64(), y[k].as_f64()) else {
            return false;
        };
        if u > v {
            return false;
        }
        strict |= u < v;
    }
    strict
}
fn budget(q: &Value) -> V {
    let r = &q["requirements"];
    let bus = pos(r, "max_v")?;
    let nominal = pos(r, "nominal_v")?;
    let rms = pos(r, "rms_a")?;
    let peak = pos(r, "peak_a")?;
    let hz = pos(r, "hz")?;
    let duration = pos(r, "peak_s")?;
    let extent = pos(r, "regeneration_j")?;
    if peak < rms || nominal > bus || pos(r, "min_v")? > nominal {
        return Err(invalid("bus and current envelope"));
    }
    let mut results = vec![];
    let mut seen = BTreeSet::new();
    let axes = list(q, "minimize", 16)?;
    for v in list(q, "choices", 2048)? {
        let id = string(v, "id")?;
        if !seen.insert(id) {
            return Err(invalid("choice id"));
        }
        let c = pos(v, "bulk_f")?;
        let ceiling = pos(v, "trip_v")?;
        let available = 0.5 * c * (ceiling.powi(2) - bus.powi(2)).max(0.);
        let surge = (bus * bus + 2. * extent / c).sqrt();
        let gate = pos(v, "qg_c")? * pos(v, "drive_v")? * hz * 2.;
        let shunt = pos(v, "shunt_ohm")?;
        let sense = shunt * pos(v, "gain")?;
        let copper = pos(v, "copper_mm")?;
        let width = pos(v, "width_mm")?;
        let density = rms / (copper * width);
        let vias = (rms
            / (pos(v, "hole_mm")?
                * pos(v, "wall_mm")?
                * std::f64::consts::PI
                * pos(r, "density_a_mm2")?))
        .ceil();
        let fet = rms * rms * pos(v, "rds_ohm")?;
        let switching = pos(v, "pair_j")? * hz;
        let heat = fet + switching + gate + rms * rms * shunt;
        let power = heat * pos(v, "legs")? + pos(v, "aux_w")?;
        let rise = power * pos(v, "board_k_w")?;
        let dead = pos(v, "blank_s")?;
        let window = pos(v, "low_fraction")? / hz - dead;
        let boot = (pos(v, "qg_c")? + pos(v, "iq_a")? / hz) / pos(v, "boot_f")?;
        let mut bad = vec![];
        for (name, margin) in [
            ("switch", pos(v, "vds")? - bus),
            ("capacitor", pos(v, "cap_v")? - bus),
            ("supply", pos(v, "aux_v")? - bus),
            ("driver", pos(v, "driver_v")? - bus),
            ("board", pos(v, "board_v")? - bus),
            ("divider", pos(v, "adc_v")? - bus * pos(v, "divider")?),
            ("shunt", pos(v, "shunt_w")? - rms * rms * shunt),
            ("gain", pos(v, "swing_v")? - sense * peak),
            ("copper", pos(r, "density_a_mm2")? - density),
            ("barrels", pos(v, "vias")? - vias),
            ("connector", pos(v, "connector_a")? - rms),
            ("bootstrap", pos(v, "boot_budget_v")? - boot),
            ("window", window - pos(r, "acquire_s")?),
            ("thermal", pos(r, "rise_k")? - rise),
            (
                "braking",
                available + rf::nonnegative(v, "external_sink_j")? - extent,
            ),
            ("trip", pos(v, "trip_a")? - peak),
            ("width", pos(r, "max_width_mm")? - pos(v, "x_mm")?),
            ("height", pos(r, "max_height_mm")? - pos(v, "y_mm")?),
        ] {
            if !margin.is_finite() {
                return Err(invalid("budget domain"));
            }
            if margin < 0. {
                bad.push(name)
            }
        }
        let z = json!({"id":id,"pass":bad.is_empty(),"fail":bad,"net_w":power,"rise_k":rise,"area_mm2":pos(v,"x_mm")?*pos(v,"y_mm")?,"bom_lines":pos(v,"lines")?,"price":v["price"],"gate_pair_w":gate,"channel_w":fet,"switch_w":switching,"shunt_peak_j":peak*peak*shunt*duration,"gain_v_a":sense,"peak_sense_v":sense*peak,"density_a_mm2":density,"min_width_mm":rms/(pos(r,"density_a_mm2")?*copper),"min_vias":vias,"boot_loss_v":boot,"window_s":window,"regen_v_no_sink":surge,"absorb_j":available,"sink_j":(extent-available).max(0.),"dv_v_s":bus/pos(v,"edge_s")?,"stress":density/pos(r,"density_a_mm2")?,"adc_lsb_a":pos(v,"adc_v")?/pos(v,"codes")?/sense});
        if axes
            .iter()
            .any(|a| a.as_str().is_none_or(|s| !z[s].is_number()))
        {
            return Err(invalid("unknown or unpriced Pareto axis"));
        }
        results.push(z)
    }
    let front = results
        .iter()
        .filter(|x| {
            x["pass"] == true
                && !results
                    .iter()
                    .any(|y| y["pass"] == true && dominates(y, x, axes))
        })
        .map(|x| &x["id"])
        .collect::<Vec<_>>();
    let mut v = json!({"ok":!front.is_empty(),"count":results.len(),"pareto":front,"scope":"Declared budgets and external energy boundary. Thermal proxy and proxy switching energy require physical replay.","qualified":false});
    if q["detail"] == true {
        v["rows"] = json!(results)
    }
    Ok(v)
}

fn check(q: &Value) -> V {
    let mut failures = vec![];
    let mut physical = BTreeMap::new();
    let mut boards = vec![];
    let mut sockets = BTreeMap::new();
    for b in list(q, "boards", 16)? {
        let id = string(b, "id")?;
        let s = assemble(b)?;
        let board = &s.d.board;
        if let Some(r) = q.get("requirements")
            && (board.size.0 as f64 > 1000. * pos(r, "max_width_mm")?
                || board.size.1 as f64 > 1000. * pos(r, "max_height_mm")?
                || board.stack.count() as f64 > pos(r, "layers")?)
        {
            failures.push(format!("envelope/{id}"))
        }
        let cu = s.d.work.physical.as_ref().ok_or("E_COPPER")?;
        cu.verify(board)?;
        let mut pins = BTreeMap::new();
        let mut nets = BTreeSet::new();
        let expected = b["expected"]
            .as_object()
            .ok_or("E_SYSTEM endpoint contract")?;
        let mut nc = 0;
        let mut parts = BTreeSet::new();
        for m in list(b, "blocks", 1024)? {
            let _ = string(m, "id")?;
            for r in list(m, "components", 4096)? {
                let key = r.as_str().ok_or("E_SYSTEM reference")?;
                if !parts.insert(key) {
                    return Err(invalid("component ownership"));
                }
            }
        }
        for t in &board.parts {
            if !parts.remove(t.id.as_str()) || b["bom"][&t.id] != t.value {
                failures.push(format!("bom/{id}/{}", t.id))
            }
        }
        if !parts.is_empty() {
            failures.push(format!("missing/{id}"))
        }
        for p in &board.pads {
            if expected.get(&p.id).and_then(Value::as_str) != Some(&p.net) {
                failures.push(format!("pin/{id}/{}", p.id))
            }
            if p.net.starts_with('~') {
                if p.net != format!("~{}", p.id) {
                    failures.push(format!("nc/{id}/{}", p.id))
                }
                nc += 1
            } else {
                nets.insert(&p.net);
            }
            pins.insert(p.id.clone(), (p.net.clone(), [p.at.0, p.at.1]));
        }
        if expected.len() != pins.len() {
            failures.push(format!("count/{id}"))
        }
        let revision = hash(&cu.report(board, true).to_string());
        boards.push(json!({"id":id,"revision":revision,"parts":board.parts.len(),"pads":pins.len(),"required":pins.len()-nc,"nets":nets.len(),"nc":nc}));
        for port in b["ports"].as_object().ok_or("E_SYSTEM roles")? {
            if !pins.contains_key(port.0) {
                failures.push(format!("socket/{id}/{}", port.0))
            }
            sockets.insert((id, port.0.as_str()), port.1);
        }
        if physical.insert(id, pins).is_some() {
            return Err(invalid("duplicate board"));
        }
    }
    let mut links = vec![];
    let mut loads: BTreeMap<String, f64> = BTreeMap::new();
    let mut returns = 0.;
    let mut used = BTreeSet::new();
    for cable in q["links"].as_array().ok_or("E_SYSTEM links")? {
        let a = string(cable, "a")?;
        let b = string(cable, "b")?;
        let l = physical.get(a).ok_or("E_SYSTEM source")?;
        let r = physical.get(b).ok_or("E_SYSTEM sink")?;
        let flip = match string(cable, "orientation")? {
            "aligned" => false,
            "mirror" => true,
            _ => return Err(invalid("mate orientation")),
        };
        let count = list(cable, "map", 256)?.len();
        let origin: i64 = cable["axis_um"].as_i64().unwrap_or(0);
        let mut ret = 0.;
        let mut j = 0.;
        for p in list(cable, "map", 256)? {
            let x = string(p, "left")?;
            let y = string(p, "right")?;
            let (net, loc) = l.get(x).ok_or("E_SYSTEM left pin")?;
            let (other, at) = r.get(y).ok_or("E_SYSTEM right pin")?;
            let m = sockets.get(&(a, x)).ok_or("E_SYSTEM left role")?;
            let n = sockets.get(&(b, y)).ok_or("E_SYSTEM right role")?;
            let src = string(m, "role")?;
            let dst = string(n, "role")?;
            let valid = matches!(
                (src, dst),
                ("out", "in")
                    | ("in", "out")
                    | ("return", "return")
                    | ("supply", "load")
                    | ("load", "supply")
                    | ("io", "io")
            );
            if !used.insert((a, x)) || !used.insert((b, y)) {
                failures.push(format!("duplicate/{x}"))
            }
            let ax = if flip {
                origin.checked_sub(loc[0] as i64).ok_or("E_MIRROR")?
            } else {
                loc[0] as i64
            };
            if ax != at[0] as i64
                || loc[1] != at[1]
                || m["at"] != json!(loc)
                || n["at"] != json!(at)
            {
                failures.push(format!("alignment/{x}/{y}"))
            }
            if !valid
                || net != &p["net"]
                || other != &p["net"]
                || m["net"] != *net
                || n["net"] != *other
                || m["domain"] != n["domain"]
                || m["reference"] != n["reference"]
            {
                failures.push(format!("role/{x}/{y}"))
            }
            let max = pos(p, "max_a")?;
            let amps = rf::nonnegative(p, "amps")?;
            if amps > max {
                failures.push(format!("rating/{x}"))
            }
            if src == "return" {
                ret += max
            } else {
                j += amps;
                *loads.entry(net.clone()).or_default() += amps
            }
        }
        if ret < j || ret == 0. {
            failures.push(format!("return/{a}/{b}"))
        }
        returns += ret;
        links.push(json!({"name":cable["name"],"pins":count,"forward_a":j,"return_capacity_a":ret,"drop_bound_v":2.*j*pos(cable,"contact_ohm")?,"lead_h":pos(cable,"lead_h")?}))
    }
    if used.len() != sockets.len() {
        failures.push("unmapped board ports".into())
    }
    let n = failures.len();
    let mut out = json!({"ok":failures.is_empty(),"qualified":false,"boards":boards,"pairs":used.len()/2,"return_capacity_a":returns,"violations":n,"first":failures.first(),"scope":"Rebuilt geometry, terminal contracts, power and return allocation. No safety or mating qualification."});
    if q["detail"] == true {
        out["links"] = json!(links);
        out["loads_a"] = json!(loads);
        out["failures"] = json!(failures)
    }
    Ok(out)
}

// Open-collector window detectors and an asynchronously cleared latch.
// No software intervention. An unknown signal never implies a safe result.
fn faults(q: &Value) -> V {
    let cfg = &q["chain"];
    let channels = list(cfg, "detectors", 128)?;
    let mut names = BTreeSet::new();
    for s in channels {
        if !names.insert(string(s, "id")?) {
            return Err(invalid("unique detector"));
        }
        if num(s, "low")? >= num(s, "high")? {
            return Err(invalid("window"));
        }
    }
    let logic = pos(cfg, "logic_s")?;
    let off = pos(cfg, "off_s")?;
    let mut rows = vec![];
    let mut count = 0;
    for f in list(q, "cases", 8192)? {
        let mode = string(f, "mode")?;
        let sensor = string(f, "channel")?;
        let level = num(f, "value")?;
        let duration = pos(f, "duration_s")?;
        let current = rf::nonnegative(f, "current_a")?;
        let bus = rf::nonnegative(f, "bus_v")?;
        let bias = num(f, "corner")?;
        if bias.abs() > 1. {
            return Err(invalid("corner"));
        }
        let s = channels
            .iter()
            .find(|c| c["id"] == sensor)
            .ok_or("E_DETECTOR")?;
        let mut unknown = false;
        let v = match mode {
            "short" | "stuck_low" => 0.,
            "stuck_high" => pos(cfg, "rail_v")?,
            "stuck_mid" => num(s, "normal_v")?,
            "open" | "logic_loss" => {
                unknown = true;
                0.
            }
            "exposure" | "latch_stuck" | "oe_stuck" | "input_loss" | "clear_open" | "cold"
            | "deviation" => level * pos(s, "scale")? + num(s, "offset")? + num(f, "error_v")?,
            _ => return Err(invalid("fault mode")),
        };
        let delta = bias * rf::nonnegative(s, "uncertainty_v")?;
        let detects = !unknown && (v < num(s, "low")? - delta || v > num(s, "high")? + delta);
        let td = pos(s, "delay_s")?;
        let sensed = detects && duration >= td;
        let clear = sensed && mode != "clear_open";
        let cold = mode == "cold";
        let latched = (cold || clear) && mode != "latch_stuck";
        let disabled = (latched && mode != "oe_stuck") || mode == "input_loss";
        let delay = if cold {
            0.
        } else if mode == "input_loss" {
            off
        } else {
            td + logic + off
        };
        let trip = disabled && delay <= duration;
        let stress = duration.min(if trip { delay } else { duration }) * bus * current;
        let pass = trip && delay <= pos(f, "deadline_s")? && stress <= pos(f, "max_j")? && !unknown;
        count += usize::from(pass);
        rows.push(json!({"id":string(f,"id")?,"mode":mode,"channel":sensor,"pin_v":(!unknown).then_some(v),"detected":sensed,"latched":latched,"disabled":trip,"delay_s":trip.then_some(delay),"envelope_j":stress,"conditional":pass,"unknown":unknown,"soa":null,"qualified":false}));
    }
    let mut out = json!({"ok":count==rows.len(),"pass":count,"total":rows.len(),"qualified":false,"scope":"Offline exposure envelope. Delays and tolerances are conditional. No SOA, isolation or diagnostic coverage claim."});
    if q["detail"] == true {
        out["rows"] = json!(rows)
    }
    Ok(out)
}

pub(super) fn run(q: &Value) -> V {
    match string(q, "op")? {
        "hardware_synthesize" => choose(q),
        "hardware_system" => check(q),
        "hardware_budget" => budget(q),
        "fault_injection" => faults(q),
        _ => Err(invalid("hardware study")),
    }
}

// Enumerate declared implementations of the same requirement set. Apply
// budgets before launching any geometry solve. No supplied score can override
// an open or a pin conflict. Electrical/thermal promotion remains separate.
fn choose(q: &Value) -> V {
    let mut constraints = q["budget"].clone();
    if !constraints.is_object() {
        return Err(invalid("budget"));
    }
    constraints["requirements"] = q["requirements"].clone();
    constraints["detail"] = json!(true);
    let screen = budget(&constraints)?;
    let axes = list(&constraints, "minimize", 16)?;
    let variants = list(q, "variants", 24)?;
    let mut accepted = vec![];
    let mut trials = vec![];
    let mut memo = BTreeMap::new();
    let mut unique = BTreeSet::new();
    for v in variants {
        let id = string(v, "id")?;
        if !unique.insert(id) {
            return Err(invalid("duplicate variant"));
        }
        let row = list(&screen, "rows", 2048)?
            .iter()
            .find(|a| a["id"] == id)
            .ok_or("E_CHOICE missing plan")?;
        if row["pass"] != true {
            trials.push(json!({"id":id,"fail":row["fail"]}));
            continue;
        }
        let mut design = v["system"].clone();
        if !design.is_object() {
            return Err(invalid("variant boards"));
        }
        design["requirements"] = q["requirements"].clone();
        design["detail"] = json!(true);
        let key = hash(&design.to_string());
        let result = memo
            .entry(key.clone())
            .or_insert_with(|| check(&design).unwrap_or_else(|e| json!({"ok":false,"error":e})));
        if result["ok"] == true {
            accepted.push(row)
        }
        trials.push(json!({"id":id,"system_key":key,"erc":result,"budget":row}))
    }
    let front = accepted
        .iter()
        .filter(|x| !accepted.iter().any(|y| dominates(y, x, axes)))
        .map(|x| &x["id"])
        .collect::<Vec<_>>();
    let mut out = json!({"ok":!front.is_empty(),"pareto":front,"checked":memo.len(),"survivors":accepted.len(),"qualified":false,"scope":"Declared topology choices. Budget Pareto after live board and link checks, subject to transient and thermal replay."});
    if q["detail"] == true {
        out["trials"] = json!(trials)
    }
    Ok(out)
}
