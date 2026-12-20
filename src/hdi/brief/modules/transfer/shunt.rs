//! Fixed-current rail envelopes inferred from physical pads. Each private
//! junction also drives its own copper graph. P70 applies to each
//! resistor separately, not to the equivalent resistance of a branch.
use super::*;
mod graph;

struct Element {
    id: String,
    pads: [String; 2],
    nets: [String; 2],
}

struct Groups {
    paths: Vec<Vec<Element>>,
    branched: Vec<Vec<Element>>,
}
fn chains(ir: &Value) -> Res<Groups> {
    let mut edges = BTreeMap::new();
    let mut links: BTreeMap<&str, Vec<&str>> = BTreeMap::new();
    let mut starts = vec![];
    let anchors = ir["bypass"].as_array();
    for (id, part) in ir["bom"].as_object().ok_or("E_MODULE assembly")? {
        let pads = part["pins"].as_object().ok_or("E_MODULE pads")?;
        let mut pins = vec![];
        for pin in pads.values() {
            let net = text(pin, "net")?;
            links.entry(net).or_default().push(id.as_str());
            pins.push((net, format!("{id}.{}", parse::<usize>(&pin["pad"])?)));
        }
        if pins.len() != 2
            || anchors.is_some_and(|a| a.iter().any(|row| row[0] == format!("{id}.1")))
        {
            continue;
        }
        if pins.iter().any(|p| p.0 == "VCC") {
            starts.push(id.as_str());
        }
        edges.insert(id.as_str(), pins);
    }
    let branched = graph::take(&mut starts, &edges, &links)?;
    let mut paths = vec![];
    for start in starts {
        let (mut id, mut from) = (start, "VCC");
        let mut seen = Set::new();
        let mut path = vec![];
        loop {
            let fail =
                |why: &str| format!("E_MODULE_MODEL terminal={id} net={from} rail path {why}");
            let pins = edges
                .get(id)
                .ok_or_else(|| fail("requires two passive pads per element"))?;
            let i = usize::from(pins[0].0 != from);
            let (to, pad) = &pins[1 - i];
            if !seen.insert(id)
                || pins[i].0 != from
                || *to == from
                || matches!(*to, "VCC" | "VIN" | "VREF" | "VEXT" | "-")
            {
                return Err(fail(&format!(
                    "cannot continue to {to}, expected private junction or GND"
                )));
            }
            path.push(Element {
                id: id.into(),
                pads: [pins[i].1.clone(), pad.clone()],
                nets: [from.into(), (*to).into()],
            });
            if *to == "GND" {
                break;
            }
            let peers = &links[to];
            if peers.len() != 2 {
                return Err(format!(
                    "E_MODULE_NET terminal={pad} net={to} series junction has {} pads {peers:?}, expected two. Branching, leakage and reactive elements here are not modeled",
                    peers.len()
                ));
            }
            from = to;
            id = peers[usize::from(peers[0] == id)];
        }
        paths.push(path);
    }
    Ok(Groups { paths, branched })
}

struct Rating {
    ohm: f64,
    tolerance: f64,
    volts: f64,
    watts: f64,
    proof: Value,
}

fn rating(book: &dissipation::Book, part: &Value, terminal: &str) -> Res<Rating> {
    let mpn = text(part, "mpn")?;
    let card = crate::catalog::load(mpn, false)?;
    let fail = |why: &str| format!("E_MODULE_MODEL terminal={terminal} {mpn} VCC to GND {why}");
    if part["sha256"] != card.digest
        || !card.package.starts_with('R')
        || card.pins.len() != 2
        || !card.pins.iter().all(|(_, role)| *role == Role::Passive)
    {
        return Err(fail(
            "requires a resistor DC model or a verified bypass anchor",
        ));
    }
    let evidence = model(mpn)?.ok_or_else(|| fail("missing resistor model"))?;
    let p = &evidence["parameters"];
    let mut limits = json!({"type":"R","rated_v":p["rated_v"],"rated_w":p["rated_w"]});
    let mut source = json!({});
    book.bind(&card, &evidence, &mut source, &mut limits)?;
    let tolerance = p["tolerance"]
        .as_f64()
        .filter(|&x| x > 0. && x < 1.)
        .ok_or_else(|| fail("missing initial tolerance"))?;
    if source.get("p70").is_none() || p["nominal"] != card.raw["parameters"]["value"] {
        return Err(fail("missing matched standard P70 evidence"));
    }
    let ohm = crate::electric::ir::num(&p["nominal"], "Ohm")?;

    require(ohm.is_finite() && ohm > 0., "invalid resistance")?;
    Ok(Rating {
        ohm,
        tolerance,
        volts: number(&limits, "rated_v")?,
        watts: number(&limits, "rated_w")?,
        proof: json!({"mpn":mpn,"model_sha256":evidence["sha256"],"ohm":ohm,"tolerance":tolerance,"p70":source["p70"]}),
    })
}

pub(in crate::hdi) fn loads(ir: &Value, digital: &Value) -> V {
    let mut extra = json!({});
    let high = number(digital, "rail_v")? * (1. + number(digital, "output_tolerance")?);
    let Groups { paths, branched } = chains(ir)?;
    if paths.is_empty() && branched.is_empty() {
        return Ok(extra);
    }
    let book = dissipation::Book::read()?;
    for group in branched {
        extra[&group[0].id] = graph::load(&book, ir, &group, high)?;
    }
    for path in paths {
        let ratings = path
            .iter()
            .map(|part| rating(&book, &ir["bom"][&part.id], &part.pads[0]))
            .collect::<Res<Vec<_>>>()?;
        let minimum: Vec<_> = ratings.iter().map(|r| r.ohm * (1. - r.tolerance)).collect();
        let amps = high / minimum.iter().sum::<f64>();
        let watts = high * amps;
        let mut series = vec![];
        for (i, (e, r)) in path.iter().zip(&ratings).enumerate() {
            // At fixed rail voltage each maximum has all peers at minimum.
            // dP/dR changes sign at R = sum(peer R), including interior peaks.
            let rest: f64 = minimum
                .iter()
                .enumerate()
                .filter(|(j, _)| *j != i)
                .map(|(_, v)| v)
                .sum();
            let max = r.ohm * (1. + r.tolerance);
            let peak = rest.clamp(minimum[i], max);
            let drop = high * max / (rest + max);
            let power = if path.len() == 1 {
                watts
            } else {
                peak * (high / (rest + peak)).powi(2)
            };
            if !amps.is_finite()
                || amps <= 0.
                || !power.is_finite()
                || power > r.watts
                || drop > r.volts
            {
                return Err(format!(
                    "E_MODULE_POWER terminal={} net={} {} demand_w={power} standard_p70_w={} rail_max_v={high} element_max_v={drop} rated_v={}",
                    e.pads[0],
                    e.nets[0],
                    text(&r.proof, "mpn")?,
                    r.watts,
                    r.volts
                ));
            }
            if path.len() > 1 {
                let mut record = r.proof.clone();
                record["pads"] = json!(e.pads);
                record["nets"] = json!(e.nets);
                record["max_drop_v"] = json!(drop);
                record["max_power_w"] = json!(power);
                series.push(record);
            }
        }
        let mut record = if path.len() == 1 {
            let mut row = ratings[0].proof.clone();
            row["scope"] = json!(
                "DC at initial tolerance and highest rail. P70 only. Film temperature, drift, AC and pulses unverified."
            );
            row
        } else {
            json!({"series":series,"scope":"Fixed high VCC at initial tolerances. Full branch current on each private link. Separate per-part power maxima for P70 and heat. No film temperature, drift, leakage, AC or pulse qualification."})
        };
        record["sink"] = json!([path[0].pads[0], path[path.len() - 1].pads[1]]);
        record["rail_max_v"] = json!(high);
        record["power_w"] = json!(watts);
        record["amps"] = json!(amps);
        record["qualified"] = json!(false);
        extra[&path[0].id] = record;
    }
    Ok(extra)
}

pub(in crate::hdi) fn members(loads: &Value) -> Res<Set<&str>> {
    let mut ids = Set::new();
    for (id, load) in loads.as_object().ok_or("E_MODULE shunt members")? {
        if let Some(parts) = load["series"]
            .as_array()
            .or_else(|| load["network"].as_array())
        {
            for part in parts {
                let (name, _) = part["pads"][0]
                    .as_str()
                    .and_then(|k| k.split_once('.'))
                    .ok_or("E_MODULE rail pad")?;
                require(ids.insert(name), "multiple rail paths on one part")?;
            }
        } else {
            require(ids.insert(id), "repeated rail member")?;
        }
    }
    Ok(ids)
}

pub(in crate::hdi) fn summarize(port: &Value, report: &mut Value) {
    if let Some(m) = port["rail_shunts"].as_object() {
        let sum = |key: &str| m.values().map(|r| r[key].as_f64()).sum::<Option<f64>>();
        report["rail_shunts"] = json!({"count":m.len(),"amps":sum("amps"),"power_w":sum("power_w"),
            "basis":"initial_tolerance_max_vcc","film_temperature":"UNKNOWN"});
        let branched = m.values().any(|v| v["network"].is_array());
        if branched || m.values().any(|v| v["series"].is_array()) {
            report["rail_shunts"]["parts"] = json!(
                m.values()
                    .map(|v| v["series"]
                        .as_array()
                        .or_else(|| v["network"].as_array())
                        .map_or(1, Vec::len))
                    .sum::<usize>()
            );
            report["rail_shunts"]["power_basis"] =
                json!("branch maximum. Board heat uses independent component maxima");
            if branched {
                report["rail_shunts"]["copper_basis"] =
                    json!("all branches at minimum resistance, no interval copper guarantee");
                report["rail_shunts"]["network_vertices"] = json!(
                    m.values()
                        .filter_map(|r| r["vertices"].as_u64())
                        .sum::<u64>()
                );
            }
        }
    }
}
