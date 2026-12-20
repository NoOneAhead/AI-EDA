//! Connected resistor groups touching VCC and ground. The supply current
//! reaches its maximum at the all-low corner (Rayleigh monotonicity).
//! Copper uses that simultaneous state, not unrelated per-resistor extrema.
use super::*;
use crate::electric::corners;

type Leads<'a> = BTreeMap<&'a str, Vec<(&'a str, String)>>;

pub(super) fn take<'a>(
    starts: &mut Vec<&'a str>,
    edges: &Leads<'a>,
    links: &BTreeMap<&'a str, Vec<&'a str>>,
) -> Res<Vec<Vec<Element>>> {
    let mut groups = vec![];
    let mut seen = Set::new();
    let mut merged = Set::new();
    for start in starts.iter().copied() {
        if seen.contains(start) {
            continue;
        }
        let mut pending = vec![start];
        let mut members = Set::new();
        let mut common = false;
        let mut grounded = false;
        while let Some(id) = pending.pop() {
            if !members.insert(id) {
                continue;
            }
            let pads=edges.get(id).ok_or_else(||format!(
                "E_MODULE_MODEL terminal={id} powered network requires two passive pads per element"
            ))?;
            for (net, pad) in pads {
                match *net {
                    "VCC" => continue,
                    "GND" => {
                        grounded = true;
                        continue;
                    }
                    "VIN" | "VREF" | "VEXT" | "-" => {
                        return Err(format!(
                            "E_MODULE_MODEL terminal={pad} net={net} expected private junction or GND"
                        ));
                    }
                    _ => {}
                }
                let peers = &links[net];
                if peers.len() < 2 {
                    return Err(format!(
                        "E_MODULE_NET terminal={pad} net={net} expected a resistor path to GND, dangling junction"
                    ));
                }
                common |= peers.len() > 2;
                pending.extend(peers.iter().copied().filter(|v| !members.contains(v)));
            }
        }
        seen.extend(members.iter().copied());
        if !common {
            continue;
        }
        if !grounded || members.len() > 12 {
            return Err(format!(
                "E_MODULE_MODEL terminal={start} branched rail requires a path to GND and at most 12 resistors per connected group, got {}",
                members.len()
            ));
        }
        let mut group = Vec::new();
        for id in members {
            merged.insert(id);
            let ends = &edges[id][..];
            let flip = ends[0].1 > ends[1].1;
            let [a, b] = if flip {
                [&ends[1], &ends[0]]
            } else {
                [&ends[0], &ends[1]]
            };
            if a.0 == b.0 {
                return Err(format!(
                    "E_MODULE_NET terminal={} net={} shorted resistor",
                    a.1, a.0
                ));
            }
            group.push(Element {
                id: id.to_string(),
                pads: [a.1.clone(), b.1.clone()],
                nets: [a.0.into(), b.0.into()],
            });
        }
        groups.push(group);
    }
    starts.retain(|id| !merged.contains(id));
    Ok(groups)
}

pub(super) fn load(book: &dissipation::Book, ir: &Value, group: &[Element], high: f64) -> V {
    let mut parts = vec![json!(["@rail", "V", "VCC", "GND", high])];
    let mut tolerances = BTreeMap::new();
    let mut ratings = vec![];
    let mut nodes = Set::new();
    for e in group {
        let r = rating(book, &ir["bom"][&e.id], &e.pads[0])?;
        parts.push(
            json!([e.id,"R",e.nets[0],e.nets[1],r.ohm,{"rated_w":r.watts,"rated_v":r.volts}]),
        );
        tolerances.insert(e.id.clone(), r.tolerance);
        nodes.extend(e.nets.iter().map(String::as_str));
        ratings.push(r);
    }
    let mut plan = corners::Observations::default();
    for net in nodes.iter().copied().filter(|&n| n != "GND" && n != "VCC") {
        plan.add(net, std::iter::empty());
    }
    let root = json!({"ground":"GND","parts":parts});
    let sweep = corners::sweep(&root, &tolerances, "VCC", &plan, true, |rating| {
        format!(
            "E_MODULE_POWER terminal={} net=VCC {}={} outside {} rail_max_v={high}",
            rating["impact"].as_str().unwrap_or("unknown"),
            rating["metric"].as_str().unwrap_or("rating"),
            rating["actual"],
            rating["range"]
        )
    })?;
    let voltage = |row: &Vec<f64>, net: &str| -> f64 {
        match net {
            "GND" => 0.,
            "VCC" => high,
            _ => row[plan.ports.binary_search(&net).unwrap()],
        }
    };
    let peaks = sweep
        .coverage
        .as_ref()
        .ok_or("E_MODULE_MODEL missing DC coverage")?
        .peaks(&sweep.axes)?;
    require(peaks.len() == group.len(), "incomplete resistor peaks")?;
    let mut elements = vec![];
    let mut feed = BTreeMap::new();
    let mut ret = BTreeMap::new();
    let mut internal: BTreeMap<&str, BTreeMap<&str, f64>> = BTreeMap::new();
    let mut dissipated = 0.;
    for ((e, r), peak) in group.iter().zip(ratings).zip(peaks) {
        require(peak.axis.id == e.id, "resistor tolerance identity")?;
        let mut lo = f64::INFINITY;
        let mut hi = f64::NEG_INFINITY;
        let delta = |row: &Vec<f64>| voltage(row, &e.nets[0]) - voltage(row, &e.nets[1]);
        for row in &sweep.rows {
            let v = delta(row);
            lo = lo.min(v);
            hi = hi.max(v);
        }
        let power = peak.voltage * peak.current;
        let maximum = lo.abs().max(hi.abs());
        if !power.is_finite() || power <= 0. || power > r.watts || maximum > r.volts {
            return Err(format!(
                "E_MODULE_POWER terminal={} net={} demand_w={power} standard_p70_w={} element_max_v={maximum} rated_v={} peak_ohm={} {}",
                e.pads[0],
                e.nets[0],
                r.watts,
                r.volts,
                peak.ohm,
                corners::witness(&sweep.axes, peak.mask)
            ));
        }
        let v = delta(&sweep.rows[0]);
        let current = v / (r.ohm * (1. - r.tolerance));
        dissipated += v * current;
        let mut record = r.proof;
        record["nets"] = json!(e.nets);
        record["pads"] = json!(e.pads);
        record["max_drop_v"] = json!(maximum);
        record["max_power_w"] = json!(power);
        record["current_a"] = json!(current);
        elements.push(record);
        for ((net, pad), flow) in e.nets.iter().zip(&e.pads).zip([current, -current]) {
            match net.as_str() {
                "VCC" => {
                    feed.insert(pad, flow);
                }
                "GND" => {
                    ret.insert(pad, -flow);
                }
                _ => {
                    internal.entry(net).or_default().insert(pad, -flow);
                }
            }
        }
    }
    let amps = feed.values().sum::<f64>();
    let watts = high * amps;
    require(
        amps.is_finite()
            && amps > 0.
            && (ret.values().sum::<f64>() - amps).abs() < 1e-11
            && feed.values().chain(ret.values()).all(|i| *i > 0.)
            && internal
                .values()
                .all(|c| c.values().sum::<f64>().abs() < 1e-11)
            && (watts - dissipated).abs() < 1e-10,
        "rail current or energy balance",
    )?;
    // A single equivalent return would move current between physical pads.
    // The outer product preserves both marginals and checks every possible
    // feed/return drop combination in the copper solver.
    let mut loads = vec![];
    for (a, i) in &feed {
        for (z, j) in &ret {
            loads.push(json!({"sink":[a,z],"amps":i*j/amps}));
        }
    }
    Ok(
        json!({"network":elements,"loads":loads,"junctions":internal,"vertices":sweep.dc_solves,
        "amps":amps,"power_w":watts,"rail_max_v":high,"qualified":false,
        "scope":"DC resistor graph at high rail. Total demand and separate P70 and heat bounds cover initial tolerance. Copper uses the all-low operating point only. Film temperature, drift, AC and pulses unverified."}),
    )
}
