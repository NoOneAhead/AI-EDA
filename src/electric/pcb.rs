//! Centerline resistor graph. The return path is external to this port test.
use super::*;
use crate::model::{Design, Pt, Shape};
use std::collections::BTreeSet;
type Key = (Pt, usize);
fn label((p, l): Key) -> String {
    format!("{}_{}_{}", p.0, p.1, l)
}
fn contains(a: Pt, b: Pt, p: Pt) -> bool {
    Shape::stroke(a, b, 0).touches(Shape::circle(p, 0))
}
fn split(lines: &[(Pt, Pt, usize)], points: &mut BTreeSet<Key>) -> Res<()> {
    if lines.len() > 2000 {
        return Err("E_LIMIT centerlines per net".into());
    }
    for (i, &(a, b, l)) in lines.iter().enumerate() {
        points.insert((a, l));
        points.insert((b, l));
        for &(c, d, m) in &lines[..i] {
            if m != l {
                continue;
            }
            let det =
                |a: Pt, b: Pt| i64::from(a.0) * i64::from(b.1) - i64::from(a.1) * i64::from(b.0);
            let ab = b.minus(a);
            let cd = d.minus(c);
            let denom = det(ab, cd);
            if denom == 0 {
                continue;
            }
            let t = det(c.minus(a), cd);
            let u = det(c.minus(a), ab);
            if [t, u].iter().any(|&n| n < denom.min(0) || n > denom.max(0)) {
                continue;
            }
            let dx = i64::from(ab.0) * t;
            let dy = i64::from(ab.1) * t;
            if dx % denom != 0 || dy % denom != 0 {
                return Err("E_UNSUPPORTED submicron crossing".into());
            }
            points.insert((a.plus(Pt((dx / denom) as i32, (dy / denom) as i32)), l));
        }
    }
    Ok(())
}
pub fn extract(d: &Design, q: &Value) -> Res<Value> {
    let b = &d.board;
    let net = name(&q["net"])?;
    let route = d.routes.get(net).ok_or("E_NODE routed net")?;
    if b.pour.as_ref().is_some_and(|(n, _)| n == net)
        || b.stack.zones.iter().any(|z| z.net == net)
        || b.stack
            .copper
            .iter()
            .any(|c| c.plane.as_deref() == Some(net))
    {
        return Err("E_UNSUPPORTED plane or pour requires sheet solver".into());
    }
    let temp = num(&q["temp_c"], "C")?;
    let rho = positive(num(&q["rho20"], "")?)?;
    let alpha = num(&q["alpha"], "")?;
    let resistivity = positive(rho * (1. + alpha * (temp - 20.)))? * 1e6;
    let material = name(&q["material"])?;
    let mut nodes = BTreeSet::new();
    let mut holes = BTreeMap::new();
    let mut pads = BTreeMap::new();
    for &idx in &b.nets[net] {
        let p = &b.pads[idx];
        let a = p.entry(b.rules.grid);
        nodes.insert((a, 1));
        pads.insert(p.id.as_str(), (a, 1));
        if p.drill > 0 {
            holes.insert(a, p.drill);
        }
    }
    for &v in &route.vias {
        holes.insert(v, b.rules.drill);
    }
    split(&route.lines, &mut nodes)?;
    for &p in holes.keys() {
        for &(a, z, l) in &route.lines {
            if contains(a, z, p) {
                nodes.insert((p, l));
            }
        }
    }
    let mut wires = BTreeSet::<(Key, Key)>::new();
    for &(a, z, l) in &route.lines {
        let mut on = nodes
            .iter()
            .filter(|&&(v, k)| l == k && contains(a, z, v))
            .copied()
            .collect::<Vec<_>>();
        on.sort_unstable();
        for edge in on.windows(2) {
            wires.insert((edge[0], edge[1]));
        }
    }
    let mut parts = vec![];
    let mut table = vec![];
    let mut via_count = 0;
    for ((p, l), (n, _)) in wires {
        let len = (p.d2(n) as f64).sqrt();
        let w = b.width_on(net, l);
        let h = b.stack.copper[l - 1].thickness;
        let ohms = resistivity * len / (w as f64 * h as f64);
        parts.push(json!([
            format!("R{}", parts.len()),
            "R",
            label((p, l)),
            label((n, l)),
            ohms
        ]));
        table.push(json!({"layer":l,"a_um":[p.0,p.1],"b_um":[n.0,n.1],"length_um":len,"width_um":w,"copper_um":h,"ohm":ohms}))
    }
    for (p, drill) in holes {
        let layers = nodes
            .iter()
            .filter_map(|&(v, l)| (p == v).then_some(l))
            .collect::<Vec<_>>();
        for l in layers.windows(2) {
            let wall = positive(num(
                q.get("plating_um")
                    .ok_or("E_MISSING plating_um for barrels")?,
                "",
            )?)?;
            let length = b.stack.distance(l[0], l[1]);
            let ohms =
                resistivity * length as f64 / (std::f64::consts::PI * wall * (drill as f64 + wall));
            parts.push(json!([
                format!("B{}", parts.len()),
                "R",
                label((p, l[0])),
                label((p, l[1])),
                ohms
            ]));
            table.push(json!({"at_um":[p.0,p.1],"layers":l,"length_um":length,"finished_hole_um":drill,"plating_um":wall,"ohm":ohms}));
            via_count += 1;
        }
    }
    let pad = |s: &str| {
        pads.get(b.electrical.resolve(s).as_str())
            .copied()
            .ok_or_else(|| format!("E_NODE {s} outside {net}"))
    };
    let src = pad(name(&q["from"])?)?;
    let mut ports = vec![];
    let mut total = 0.;
    for (id, i) in q["loads"]
        .as_object()
        .ok_or("E_QUERY loads by pad in amperes")?
    {
        let dst = pad(id)?;
        if dst == src {
            return Err("E_QUERY same port".into());
        }
        let amps = positive(num(i, "A")?)?;
        total += amps;
        parts.push(json!([format!("I{id}"), "I", label(dst), label(src), amps]));
        ports.push((id, dst, amps))
    }
    positive(total)?;
    let c = Circuit::build(&json!({"parts":parts,"ground":label(src),"temp_c":temp}))?;
    let mut solver = Solver::default();
    let state = solver.run(&c, Mode::Dc, None, 1)?;
    let mut dissipation = 0.;
    let mut delivered = 0.;
    let mut drops = json!({});
    for (x, i) in table.iter_mut().zip(&state.currents) {
        let loss = i.0 * i.0 * x["ohm"].as_f64().ok_or("E_NUMERIC resistance")?;
        x["i_a"] = json!(i.0);
        x["loss_w"] = json!(loss);
        dissipation += loss
    }
    let mut worst = 0_f64;
    for (id, key, i) in &ports {
        let drop = -at(&state.x, c.node(&label(*key))?).0;
        delivered += drop * i;
        worst = worst.max(drop);
        let series = val(&q["series_ohm"], id, "Ohm", 0.)?;
        if series < 0. {
            return Err("E_RANGE series resistance".into());
        }
        drops[*id] = json!({"load_a":i,"ideal_v":0,"pcb_v":drop,"with_series_v":drop+series*i,"path_ohm":(ports.len()==1).then_some(drop/i)})
    }
    if (dissipation - delivered).abs() > 1e-12 + 1e-8 * delivered.abs() {
        return Err("E_RESIDUAL branch power mismatch".into());
    }
    let mut result = json!({"status":"warning","net":net,"drops":drops,"max_drop_v":worst,"loss_w":dissipation,"barrel_sections":via_count,"sections":table.len(),"numeric":solver.stats.report(&c),"material":material,"rho20_ohm_m":rho,"alpha_per_k":alpha,"temp_c":temp,"geometry":hash(&json!(table).to_string()),"scope":"centerline approximation, snapped top pad ports, finished drill, no current crowding, spreading, same-net edge contact, planes, fixture or return"});
    if q["detail"] == true {
        result["branches"] = json!(table)
    }
    Ok(result)
}
