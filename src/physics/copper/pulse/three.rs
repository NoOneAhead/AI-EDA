//! One DC operating point and one shared MNA system for a star-connected RL load.
//! No controller. All commutations are explicitly scheduled terminal commands.
use super::*;
use net::Circuit;
pub(super) type Row = [f64; 34];
fn branch(id: &str, k: &str, p: &str, n: &str, x: f64) -> Value {
    json!({"id":id,"type":k,"p":p,"n":n,"value":x})
}
pub(super) fn commands(leg: &Value, d: &Value, stop: f64) -> Res<[Vec<[f64; 2]>; 2]> {
    let (on, off, span) = (
        rf::nonnegative(d, "delay_on_s")?,
        rf::nonnegative(d, "delay_off_s")?,
        pos(d, "command_s")?,
    );
    let mut out = [vec![[0., 1.]], vec![[0., 0.]]];
    let mut state = 0;
    let mut time = 0.;
    for pair in leg["edges"]
        .as_array()
        .filter(|a| a.len() <= 80)
        .ok_or("E_EDGES")?
    {
        let [t, dead]: [f64; 2] =
            serde_json::from_value(pair.clone()).map_err(|_| invalid("edge and dead time"))?;
        let fall = t + off;
        let rise = t + dead + on;
        if t <= time || dead < 0. || rise < fall + span || rise + span >= stop {
            return Err(invalid("overlapping drive or dead time"));
        }
        out[state].extend([[fall, 1.], [fall + span, 0.]]);
        state = 1 - state;
        out[state].extend([[rise, 0.], [rise + span, 1.]]);
        time = rise + span;
    }
    for side in &mut out {
        if side.len() == 1 {
            side.push([stop, side[0][1]])
        }
    }
    Ok(out)
}
fn subset(v: &Value, index: &[usize], kinds: Vec<&str>) -> Value {
    let take = |k: &str| {
        index
            .iter()
            .map(|&i| index.iter().map(|&j| &v[k][i][j]).collect::<Vec<_>>())
            .collect::<Vec<_>>()
    };
    json!({"kinds":kinds,"l_h":take("l_h"),"r_ohm":take("r_ohm")})
}
fn in_line(leg: &Value) -> bool {
    matches!(leg["instrument"].as_str(), Some("inline" | "hall"))
}
fn check_path(s: &Snapshot, leg: &Value) -> Res<()> {
    let b = &leg["bind"];
    let net = |id: &str| {
        s.d.board
            .pads
            .iter()
            .find(|p| p.id == id)
            .map(|p| p.net.as_str())
            .filter(|n| !n.is_empty())
            .ok_or("E_TRANSDUCER pad")
    };
    let sensor = string(b, "sense_shunt")?;
    let terminal = net(string(b, "terminal")?)?;
    let sw = string(leg, "switch_net")?;
    let pin = |j| net(&format!("{sensor}.{j}"));
    let topology = string(leg, "instrument")?;
    let ok = match topology {
        "inline" => pin(1)? == terminal && pin(2)? == sw && sw != terminal,
        "hall" => {
            pin(1)? == terminal
                && pin(2)? == terminal
                && pin(3)? == sw
                && pin(4)? == sw
                && sw != terminal
        }
        "low" | "absent" => {
            pin(1)? == net(&format!("{}.1", string(b, "low")?))?
                && pin(2)? == string(b, "ground")?
                && terminal == sw
        }
        "bus" => pin(1)? == string(b, "feed")? && pin(2)? == string(b, "bus")? && terminal == sw,
        _ => false,
    };
    if !ok {
        return Err(invalid("transducer port mismatch"));
    }
    Ok(())
}
pub(super) fn run(q: &Value) -> V {
    let s = assemble(q)?;
    let phases = list(q, "phases", 3)?;
    if phases.len() != 3 || q["stage"] != "pcb" || q.get("snubber").is_some() {
        return Err(invalid("3 physical bridge legs"));
    }
    let stop = pos(q, "stop_s")?;
    let mut all = vec![];
    let mut index = vec![];
    let mut basis = vec![];
    let mut switches = BTreeSet::new();
    let mut schedule = vec![];
    for (i, leg) in phases.iter().enumerate() {
        let mut z = q.clone();
        z["bind"] = leg["bind"].clone();
        z["loops"] = leg["loops"].clone();
        feedback::binding(&z, &s)?;
        if leg.get("instrument").is_some() {
            check_path(&s, leg)?;
        }
        if let Some(m) = q.get("monitor") {
            for (key, spec) in [("sense_amp", "amp"), ("sense_shunt", "shunt")] {
                let site = string(&leg["bind"], key)?;
                let component = leg.get(spec).unwrap_or(&m[spec]);
                let mpn = string(component, "mpn")?;
                if !s
                    .d
                    .board
                    .parts
                    .iter()
                    .any(|p| p.id == site && p.value == mpn)
                {
                    return Err(invalid("sensing BOM mismatch"));
                }
                if !leg["loops"].as_array().is_some_and(|ls| {
                    ls.iter().any(|x| {
                        x["kind"] == "sense"
                            && x["paths"].as_array().is_some_and(|p| {
                                p.iter()
                                    .filter_map(|pair| pair.as_array())
                                    .flatten()
                                    .any(|pin| {
                                        pin.as_str()
                                            .and_then(|a| a.split_once('.'))
                                            .is_some_and(|(id, _)| id == site)
                                    })
                            })
                    })
                }) {
                    return Err(invalid("sensing binding outside loop"));
                }
            }
        }
        if !switches.insert(string(leg, "switch_net")?) {
            return Err(invalid("unique phase"));
        }
        let mut ix = vec![];
        let mut names = vec![];
        for kind in ["commutation", "low_gate", "high_gate", "sense"] {
            let mut path = list(leg, "loops", 12)?
                .iter()
                .find(|x| x["kind"] == kind)
                .ok_or("E_PORT missing phase basis")?
                .clone();
            path["kind"] = json!(format!("{i}/{kind}"));
            ix.push(all.len());
            all.push(path);
            names.push(kind)
        }
        index.push(ix);
        basis.push(names);
        schedule.push(commands(leg, &q["driver"], stop)?);
    }
    let mut job = q.clone();
    job["loops"] = json!(all);
    job["switch_net"] = phases[0]["switch_net"].clone();
    let field = volume::run(Some(&s), &job)?;
    let mut parts = vec![
        branch("supply", "V", "dc", "0", pos(q, "bus_v")?),
        branch("lead", "L", "dc", "line", pos(q, "feed_h")?),
        branch("feed", "R", "line", "bus", pos(q, "supply_ohm")?),
        branch("return", "L", "gnd", "gr", pos(q, "return_h")?),
        branch("return_r", "R", "gr", "0", pos(q, "return_ohm")?),
        branch("drive_supply", "V", "vraw", "gnd", pos(q, "gate_v")?),
    ];
    if let Some(r) = q.get("reservoir") {
        if !s
            .d
            .board
            .parts
            .iter()
            .any(|p| p.id == r["site"].as_str().unwrap_or("") && r["mpn"] == p.value)
        {
            return Err(invalid("reservoir site"));
        }
        parts.push(branch(
            "reservoir_r",
            "R",
            "bus",
            "storage",
            pos(r, "esr_ohm")?,
        ));
        parts.push(branch("reservoir_c", "C", "storage", "gnd", pos(r, "c_f")?));
    }
    let mut mutual = vec![];
    let mut straps = vec![];
    for (i, leg) in phases.iter().enumerate() {
        let mut z = subset(&field, &index[i], basis[i].clone());
        job["switch_net"] = leg["switch_net"].clone();
        em::overlaps(&s, &job, &mut z)?;
        for (j, prev) in phases[..i].iter().enumerate() {
            let c = z["capacitors"][string(prev, "switch_net")?]
                .as_f64()
                .unwrap_or(0.)
                + rf::nonnegative(q, "extra_between_f")?;
            if c > 0. {
                parts.push(branch(
                    &format!("cc{i}{j}"),
                    "C",
                    &format!("{i}sw"),
                    &format!("{j}sw"),
                    c,
                ))
            }
        }
        let mut cfg = q.clone();
        cfg["load_h"] = leg["load_h"].clone();
        let deck = bridge::with_drive(&cfg, &z, Some(&schedule[i]))?;
        let ids = ["comm", "lo_gate", "hi_gate"];
        for orig in list(&deck, "parts", 250)? {
            let id = string(orig, "id")?;
            if matches!(id, "input" | "supply_r" | "load" | "drive_supply") {
                continue;
            }
            if id == "shunt" && in_line(leg) {
                continue;
            }
            let mut p = orig.clone();
            let name = format!("{i}{id}");
            if let Some(j) = ids.iter().position(|&x| x == id) {
                straps.push((index[i][j], name.clone(), pos(orig, "value")?, i))
            }
            p["id"] = json!(name);
            for key in ["p", "n", "gate", "a", "b"] {
                if let Some(x) = orig[key].as_str() {
                    p[key] = json!(match x {
                        "bus" | "vraw" => x.to_owned(),
                        "kelvin" if in_line(leg) => "gnd".into(),
                        "0" => "gnd".into(),
                        _ => format!("{i}{x}"),
                    })
                }
            }
            if id == "shunt" {
                p["p"] = json!(format!("{i}sh"))
            }
            parts.push(p)
        }
        let mut add = |a: &str, k: &str, p: &str, n: &str, x: f64| {
            parts.push(branch(&format!("{i}{a}"), k, &format!("{i}{p}"), n, x))
        };
        // The winding and the inline sensor share one series flux state.
        if in_line(leg) {
            add(
                "phase",
                "L",
                "sw",
                &format!("{i}lr"),
                pos(leg, "load_h")? + pos(q, "shunt_h")?,
            );
            add(
                "shunt",
                "R",
                "lr",
                &format!("{i}after"),
                pos(q, "shunt_ohm")?,
            );
            add(
                "load_r",
                "R",
                "after",
                &format!("{i}emf"),
                pos(leg, "load_ohm")?,
            );
        } else {
            add(
                "shunt_l",
                "L",
                "kelvin",
                &format!("{i}sh"),
                pos(q, "shunt_h")?,
            );
            add("phase", "L", "sw", &format!("{i}lr"), pos(leg, "load_h")?);
            add(
                "load_r",
                "R",
                "lr",
                &format!("{i}emf"),
                pos(leg, "load_ohm")?,
            );
        }
        add("back", "V", "emf", "star", num(leg, "emf_v")?);
        mutual.push(index[i][3])
    }
    for (j, (u, id, l, i)) in straps.iter().enumerate() {
        for (v, name, m, a) in &straps[..j] {
            if a == i {
                continue;
            }
            let k = field["l_h"][*u][*v].as_f64().ok_or("E_MUTUAL")? / (l * m).sqrt();
            if k != 0. {
                parts.push(
                    json!({"type":"K","id":format!("x{id}_{name}"),"a":id,"b":name,"value":k}),
                )
            }
        }
    }
    let key = hash(
        &json!([
            env!("CARGO_PKG_VERSION"),
            q,
            field,
            parts,
            model::select(q)?["digest"]
        ])
        .to_string(),
    );
    let deck = json!({"parts":parts});
    let mut circuit = Circuit::read(&deck)?;
    if q["conditioned"] == true && circuit.names.len() <= 160 {
        let mut legs = vec![];
        for (i, z) in phases.iter().enumerate() {
            legs.push((
                circuit.ids[&format!("{i}sw")],
                circuit.ids[&format!("{i}lr")],
                0.001 / (pos(z, "load_h")? + if in_line(z) { pos(q, "shunt_h")? } else { 0. }),
            ));
        }
        circuit.star = Some((circuit.ids["star"], legs));
    }
    if let Some(m) = q.get("monitor") {
        let budget = pos(&m["boundary"], "acquisition_us")? * 1e-6;
        for event in super::monitor::events(q)? {
            circuit.knots.push(event + budget);
            if m.get("samples_s").is_some() {
                circuit.knots.push(event);
            }
        }
        if m.get("samples_s").is_some() {
            circuit.knots.extend(monitor::targets(m, stop)?);
        }
        circuit.knots.sort_by(f64::total_cmp);
        circuit.knots.dedup_by(|a, b| (*a - *b).abs() < 1e-19);
    }
    let mut columns = vec![
        "time_s".to_owned(),
        "bus_v".to_owned(),
        "return_v".to_owned(),
        "input_a".to_owned(),
    ];
    let mut terms = vec![];
    for (i, leg) in phases.iter().enumerate() {
        for k in [
            "sw_v",
            "shunt_a",
            "phase_a",
            "comm_a",
            "lo_gate_a",
            "hi_gate_a",
            "vgs_v",
            "high_vgs_v",
            "low_vds_v",
            "high_vds_v",
        ] {
            columns.push(format!("{i}_{k}"))
        }
        for k in [
            "sw", "@shunt_l", "@phase", "@comm", "@lo_gate", "@hi_gate", "g", "hg", "d", "hd", "s",
        ] {
            let k = if in_line(leg) && k == "@shunt_l" {
                "@phase"
            } else {
                k
            };
            let node = if let Some(b) = k.strip_prefix('@') {
                format!("@{i}{b}")
            } else {
                format!("{i}{k}")
            };
            terms.push(
                circuit
                    .names
                    .iter()
                    .position(|n| n == &node)
                    .ok_or("E_NODE")?,
            )
        }
    }
    let branch_i = circuit
        .names
        .iter()
        .position(|n| n == "@lead")
        .ok_or("E_FEED")?;
    let mut cycle = Value::Null;
    let (states, numeric) = if q["op"] == "periodic" {
        let (states, report) = super::period::shoot(&circuit, q)?;
        let n = report["numeric"].clone();
        cycle = report;
        (states, n)
    } else {
        circuit.integrate(q)?
    };
    let mut rows = Vec::<Row>::with_capacity(states.len());
    let mut peak = [0_f64; 6];
    let mut gates = [0_f64; 6];
    let mut kcl = 0_f64;
    for e in &states {
        let v = &e.x;
        let mut row = [0.; 34];
        row[0] = e.t;
        row[1] = v[circuit.ids["bus"]];
        row[2] = v[circuit.ids["gnd"]];
        row[3] = v[branch_i];
        for (i, leg) in phases.iter().enumerate() {
            let x = |j: usize| v[terms[11 * i + j]];
            let k = 4 + 10 * i;
            for j in 0..6 {
                row[k + j] = x(j)
            }
            if in_line(leg) {
                row[k + 1] = -row[k + 2];
            }
            if leg["instrument"] == "bus" {
                row[k + 1] = row[3];
            }
            row[k + 6] = x(6) - x(10);
            row[k + 7] = x(7) - x(0);
            row[k + 8] = x(8) - x(10);
            row[k + 9] = x(9) - x(0);
            for j in 0..2 {
                peak[2 * i + j] = peak[2 * i + j].max(row[k + 8 + j]);
                gates[2 * i + j] = gates[2 * i + j].max(row[k + 6 + j].abs())
            }
        }
        kcl = kcl.max((row[6] + row[16] + row[26]).abs());
        rows.push(row)
    }
    drop(states);
    let risk = peak.iter().any(|x| *x >= 60.) || gates.iter().any(|x| *x >= 20.);
    let mut answer = json!({"ok":!risk&&kcl<1e-5,"key":key,"numeric":numeric,"peaks_v":peak,"gates_v":gates,"outside_rating":risk,"star_kcl_a":kcl,"samples":rows.len(),"revision":field["revision"],"qualified":false,"scope":"One six-switch system. RL star and EMF terminals, external dead time, no motor controller or avalanche."});
    if cycle.is_object() {
        answer["ok"] = json!(answer["ok"] == true && cycle["ok"] == true);
        answer["cycle"] = cycle;
    }
    if q.get("monitor").is_some() {
        answer["sampling"] = super::monitor::run(q, &rows, &field, &mutual, &straps)?;
    }
    if q["detail"] == true {
        answer["extraction"] = field;
        answer["deck"] = deck;
        answer["columns"] = json!(columns);
        answer["wave"] = json!(rows.iter().map(|r| r.as_slice()).collect::<Vec<_>>())
    }
    Ok(answer)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn quiet_leg_has_two_samples_and_no_overlap() {
        let d = json!({"delay_on_s":1e-9,"delay_off_s":1e-9,"command_s":2e-9});
        let c = commands(&json!({"edges":[]}), &d, 1e-6).unwrap();
        assert_eq!(c[0], vec![[0., 1.], [1e-6, 1.]]);
        assert!(commands(&json!({"edges":[[1e-7,1e-9]]}), &d, 1e-6).is_err());
        assert!(commands(&json!({"edges":[[1e-7,1e-8],[1.03e-7,1e-8]]}), &d, 1e-6).is_err());
    }
}
