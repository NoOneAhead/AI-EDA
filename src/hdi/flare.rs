//! Increase only the copper cross-section near dissipating contacts.
//! Keep nominal trunk and neck constraints, never shift the centre lines.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    board: Value,
    routes: Vec<Run>,
    conditions: Vec<Value>,
    max_width_um: i32,
    radius_um: i32,
    #[serde(default)]
    detail: bool,
}

fn samples(b: &Board, runs: &[Run], cases: &[Value]) -> Res<Vec<Value>> {
    cases
        .iter()
        .map(|c| {
            let row = physics::rail::audit(b, runs, &json!({"conditions":c}))?;
            require(
                row["converged"] == true && row["board"] == b.key,
                "unconverged spread trial",
            )?;
            Ok(row)
        })
        .collect()
}
fn peak(rows: &[Value]) -> f64 {
    rows.iter()
        .filter_map(|r| r["max_rise_k"].as_f64())
        .fold(0., f64::max)
}

fn near(a: Pt, z: Pt, t: Pt, rad: i32) -> bool {
    let r2 = i64::from(rad).pow(2);
    a.d2(t).min(z.d2(t)) <= r2
}
fn bridge(b: &Board, r: &Run, a: Pt, z: Pt, l: usize, radius: i32) -> bool {
    if a.d2(z) > i64::from(radius).pow(2) {
        return false;
    }
    [(a, z), (z, a)].iter().any(|&(v, p)| {
        r.vias.iter().any(|x| x.at == v && x.layers().contains(&l))
            && b.nets[&r.net]
                .iter()
                .any(|&i| b.pins[i].l == l && b.pins[i].at == p)
            && r.lines
                .iter()
                .any(|&(u, t, layer)| layer == l && (u == p || t == p) && u != v && t != v)
    })
}

fn expand(b: &Board, runs: &mut [Run], req: &Request) -> Res<Vec<Value>> {
    let mut watts = Map::<String, f64>::new();
    for c in &req.conditions {
        let powers: Map<String, f64> = parse(&c["watts"])?;
        for (name, w) in powers {
            if w > 0. {
                let heat = watts.entry(name).or_default();
                *heat = heat.max(w);
            }
        }
    }
    let mut ordered = Vec::new();
    for (ri, r) in runs.iter().enumerate() {
        if !b.d.rules.width_um.contains_key(&r.net) {
            continue;
        }
        let pins: Vec<_> = b.nets[&r.net]
            .iter()
            .filter_map(|&i| {
                let p = &b.pins[i];
                watts.get(&p.id).map(|&heat| (p.at, p.l, heat))
            })
            .collect();
        for (i, &(a, z, l)) in r.lines.iter().enumerate() {
            let w = b.trace_width(r, i);
            if w < b.width(&r.net) || w >= req.max_width_um {
                continue;
            }
            let heat = pins
                .iter()
                .filter(|&&(p, layer, _)| layer == l && near(a, z, p, req.radius_um))
                .map(|x| x.2)
                .fold(0., f64::max);
            if heat > 0. {
                ordered.push((heat, ri, i, w));
            } else if !pins.is_empty() && bridge(b, r, a, z, l, req.radius_um) {
                // Finish short pad-to-barrel ties next to a spreading
                // branch after the hot edges have claimed their clearance.
                ordered.push((0., ri, i, w));
            }
        }
    }
    require(ordered.len() <= 512, "spread edge budget")?;
    ordered.sort_by(|a, b| b.0.total_cmp(&a.0));
    let mut delta = vec![];
    // Clearance is monotone in width with fixed centres. Include prior
    // accepted expansions when establishing the next safe interval.
    for (heat, ri, i, w) in ordered {
        let world = route::replay(b, runs)?;
        let r = &runs[ri];
        let (a, z, l) = r.lines[i];
        let mut lo = w / 2;
        let mut hi = req.max_width_um / 2;
        while lo < hi {
            let m = (lo + hi + 1) / 2;
            let s = Shape::stroke(a, z, m * 2);
            let good = world.clear(&r.net, s, l)
                && world.near(s, l, 0).all(|(_, item)| {
                    item.via
                        .is_none_or(|id| !world.holes[id].1.nfp.contains(&l) || !s.touches(item.s))
                });
            if good {
                lo = m;
            } else {
                hi = m - 1;
            }
        }
        if lo * 2 > w {
            let r = &mut runs[ri];
            delta.push(
                json!({"net":r.net,"segment":i,"before_um":w,"after_um":lo*2,
                "adjacent_w":heat,"reason":if heat==0.{"pad_barrel_joint"}else{"contact"},"length_um":(a.d2(z) as f64).sqrt()}),
            );
            r.width_um.insert(i, lo * 2);
        }
    }
    Ok(delta)
}

pub(super) fn run(q: &Value) -> V {
    let start = Instant::now();
    let r: Request = parse(q)?;
    require(
        r.op == "copper_spread"
            && between(r.max_width_um)
            && (150..=1600).contains(&r.max_width_um)
            && (100..=5000).contains(&r.radius_um)
            && (1..=6).contains(&r.conditions.len()),
        "spread limits",
    )?;
    let lib = library()?;
    let b = Board::compile(parse(&r.board)?, &lib)?;
    require(
        b.d.rules.power.is_some()
            && b.d.pairs.is_empty()
            && b.d.coupled.is_empty()
            && b.verify(&r.routes)?.is_empty()
            && r.board["rules"]["power"].get("spread_max_um").is_none(),
        "verified power tree required",
    )?;
    let mut board = r.board.clone();
    board["rules"]["power"]["spread_max_um"] = json!(r.max_width_um);
    let c = Board::compile(parse(&board)?, &lib)?;
    let mut routes = r.routes.clone();
    let changes = expand(&c, &mut routes, &r)?;
    require(c.verify(&routes)?.is_empty(), "widening invalidates board")?;
    let before = samples(&b, &r.routes, &r.conditions)?;
    let after = samples(&c, &routes, &r.conditions)?;
    let gain = peak(&before) - peak(&after);
    let ok = !changes.is_empty() && gain > 0.01 && after.iter().all(|v| v["ok"] == true);
    let status = if ok {
        "conditional_repair"
    } else if changes.is_empty() {
        "no_space"
    } else if gain <= 0.01 {
        "no_thermal_gain"
    } else {
        "constraint_failure"
    };
    let mut ans = json!({"ok":ok,"status":status,"baseline":b.key,"candidate":c.key,
        "changed":changes.len(),"peak_before_k":peak(&before),"peak_after_k":peak(&after),
        "measured":false,"production":false,"qualified":false,"elapsed_us":start.elapsed().as_micros(),
        "scope":"Rail and thermal screen only. Centre-line model. Recheck same-net overlaps, mask, factory limits, impedance, return and device conditions."});
    if r.detail {
        ans["changes"] = json!(changes);
        ans["board"] = board;
        ans["routes"] = json!(routes);
        ans["before"] = json!(before);
        ans["after"] = json!(after);
    }
    Ok(ans)
}

// Deterministic star additions to referenced power nets. Keep existing
// traces; a spoke terminates at an actual through barrel on that plane.
fn spokes(b: &Board, runs: &mut [Run], cond: &Value, n: usize) -> V {
    let powers: Map<String, f64> = parse(&cond["watts"])?;
    let mut contacts: Vec<_> = b
        .pins
        .iter()
        .filter_map(|p| {
            let heat = *powers.get(&p.id)?;
            (heat > 0. && b.plane(&p.net).is_some() && p.land.as_ref()?.pth_um.is_none())
                .then_some((p, heat))
        })
        .collect();
    contacts.sort_by(|a, b| b.1.total_cmp(&a.1));
    let mut edits = vec![];
    for (p, heat) in contacts.into_iter().take(32) {
        for _ in 0..n {
            let world = route::replay(b, runs)?;
            let r = runs
                .iter_mut()
                .find(|r| r.net == p.net)
                .ok_or("E_SPREAD net")?;
            let pitch = b.d.grid;
            let mut best = None;
            for k in 1..=2200 / pitch {
                for (x, y) in [
                    (1, 0),
                    (0, 1),
                    (-1, 0),
                    (0, -1),
                    (1, 1),
                    (-1, 1),
                    (-1, -1),
                    (1, -1),
                ] {
                    let end = p.at.plus(Pt(x * k * pitch, y * k * pitch));
                    let length = p.at.d2(end);
                    if length > 2200_i64.pow(2) || best.is_some_and(|(cost, _)| length >= cost) {
                        continue;
                    }
                    let ray = Shape::stroke(p.at, end, b.width(&p.net));
                    if !world.clear(&p.net, ray, p.l) {
                        continue;
                    }
                    let via = b.via(end, None);
                    if !world.drill(&p.net, &via) {
                        continue;
                    }
                    // No hidden taps or duplication of an existing lead.
                    let g = p.at;
                    if r.lines.iter().any(|&(a, z, l)| {
                        l == p.l
                            && ((a == g
                                && z.minus(g).0.signum() == x
                                && z.minus(g).1.signum() == y)
                                || (z == g
                                    && a.minus(g).0.signum() == x
                                    && a.minus(g).1.signum() == y)
                                || (a != g
                                    && z != g
                                    && Shape::stroke(a, z, b.width(&p.net)).touches(ray)))
                    }) {
                        continue;
                    }
                    best = Some((length, end));
                }
            }
            let Some((_, end)) = best else { break };
            r.lines.push((p.at, end, p.l));
            r.vias.push(b.via(end, None));
            edits.push(json!({"pin":p.id,"net":p.net,"via":end,"watts":heat}));
        }
    }
    require(b.verify(runs)?.is_empty(), "incomplete thermal spoke")?;
    Ok(json!(edits))
}

pub(super) fn reshape(b: &Board, runs: &mut [Run], cond: &Value, limit: usize) -> V {
    let holes = spokes(b, runs, cond, limit)?;
    let control = Request {
        op: "copper_spread".into(),
        board: Value::Null,
        routes: vec![],
        conditions: vec![cond.clone()],
        max_width_um: 1200,
        radius_um: 2200,
        detail: true,
    };
    let delta = expand(b, runs, &control)?;
    require(b.verify(runs)?.is_empty(), "invalid expanded copper")?;
    Ok(json!({"spokes":holes,"widths":delta}))
}

pub(super) mod parallel;
