//! Paired-face plane escape for crowded, mixed signal/strap terminals.
//! Entirely optional. Keep one global search budget including rejected trials.
use super::*;

// Preflight plane taps in a packed peripheral package. A long pad exposes
// a perpendicular corridor on either side, including under the component.
fn quick(w: &World, p: &Pin, inner: bool, fuel: &mut usize) -> Option<Run> {
    let b = w.b;
    let a = p.land.as_ref()?;
    let t = b.via(p.at, None);
    let mut tries = vec![];
    let unit = if a.size.0 > a.size.1 {
        Pt(1, 0)
    } else {
        Pt(0, 1)
    };
    let normal = unit.rotate(90);
    for axis in [unit, normal] {
        let distance = if axis.0 != 0 { a.mask.0 } else { a.mask.1 };
        let min = (distance + t.land) / 2 + b.proc.mask_bridge + 1;
        for side in [-1, 1] {
            for extra in [0, 200, 450, 750, 1100, 1450] {
                let pt = p.at.plus(Pt(
                    axis.0 * (min + extra) * side,
                    axis.1 * (min + extra) * side,
                ));
                let inward = b.bodies.iter().any(|(s, l)| {
                    *l == p.l && s.touches(p.shape()) && s.touches(Shape::circle(pt, 2))
                });
                tries.push((axis != unit, inward != inner, extra, pt));
            }
        }
    }
    tries.sort();
    for (_, _, _, at) in tries {
        *fuel = fuel.checked_sub(1)?;
        let via = b.via(at, None);
        if b.validate(&via).is_ok()
            && w.clear(&p.net, Shape::stroke(p.at, at, b.width(&p.net)), p.l)
            && w.drill(&p.net, &via)
        {
            return Some(Run {
                net: p.net.clone(),
                lines: vec![(p.at, at, p.l)],
                vias: vec![via],
                ..Run::default()
            });
        }
    }
    None
}

fn pin_power(b: &Board, remaining: &mut usize, seed: &[Run]) -> Res<Vec<Run>> {
    let mut w = replay(b, seed)?;
    let mut known = Map::<String, Vec<usize>>::new();
    let mut landed = Map::<String, Run>::new();
    for r in seed.iter().filter(|r| b.plane(&r.net).is_some()) {
        landed.insert(r.net.clone(), r.clone());
        let ids = b.nets[&r.net]
            .iter()
            .copied()
            .filter(|&i| {
                let p = &b.pins[i];
                r.lines
                    .iter()
                    .any(|&(a, z, l)| p.l == l && (a == p.at || z == p.at))
            })
            .collect();
        known.insert(r.net.clone(), ids);
    }
    let dense =
        b.d.parts
            .iter()
            .map(|p| (p.id.as_str(), p.bind.len()))
            .collect::<Map<_, _>>();
    let mut ids = b
        .pins
        .iter()
        .enumerate()
        .filter_map(|(i, p)| {
            if b.plane(&p.net).is_none() || known.get(&p.net).is_some_and(|v| v.contains(&i)) {
                return None;
            }
            let count = dense.get(p.id.rsplit_once('.')?.0).copied().unwrap_or(0);
            Some((Reverse(count), p.at, i))
        })
        .collect::<Vec<_>>();
    ids.sort();
    for (_, _, i) in ids {
        let p = &b.pins[i];
        let k = &p.net;
        let r = landed.entry(k.clone()).or_insert_with(|| Run {
            net: k.clone(),
            ..Run::default()
        });
        let prior = known.entry(k.clone()).or_default();
        let inside = k == &b.d.ground;
        let path = quick(&w, p, inside, remaining)
            .or_else(|| escape(&w, p, r, prior, remaining, Join::Centre));
        if let Some(path) = path {
            w.insert(&path)?;
            r.lines.extend(path.lines);
            r.vias.extend(path.vias);
            prior.push(i)
        }
    }
    let mut result = seed
        .iter()
        .filter(|r| b.plane(&r.net).is_none())
        .cloned()
        .collect::<Vec<_>>();
    result.extend(
        landed
            .into_values()
            .filter(|r| known[&r.net].len() == b.nets[&r.net].len()),
    );
    Ok(result)
}

// Select direct two-face power returns beside open mixed terminal signals.
fn local(b: &Board, runs: &mut Vec<Run>, open: &[String], remaining: &mut usize) -> Res<()> {
    let mut w = replay(b, runs)?;
    let land = b.via(Pt(0, 0), None).land;
    let offset = 3 * land;
    let dense =
        b.d.parts
            .iter()
            .map(|p| (p.id.as_str(), p.bind.len()))
            .collect::<Map<_, _>>();
    let packed = |p: &Pin| {
        dense
            .get(p.id.rsplit_once('.').map_or("", |z| z.0))
            .copied()
            .unwrap_or(0)
            >= 8
    };
    let mut centers = vec![];
    for k in open {
        let ids = &b.nets[k];
        if b.plane(k).is_none()
            && ids.len() > 2
            && ids.iter().any(|&j| b.pins[j].l != b.pins[ids[0]].l)
        {
            centers.extend(
                ids.iter()
                    .map(|&i| &b.pins[i])
                    .filter(|p| packed(p))
                    .map(|p| p.at),
            )
        }
    }
    let mut chosen = vec![];
    for (i, p) in b.pins.iter().enumerate() {
        if b.plane(&p.net).is_none() || !packed(p) {
            continue;
        }
        let Some(d) = centers.iter().map(|pt| pt.d2(p.at)).min() else {
            continue;
        };
        if d > i64::from(3 * land).pow(2) {
            continue;
        }
        let partner = b.nets[&p.net]
            .iter()
            .copied()
            .filter(|&j| {
                b.pins[j].l != p.l && b.pins[j].at.d2(p.at) < i64::from(5 * land / 2).pow(2)
            })
            .min_by_key(|&j| b.pins[j].at.d2(p.at));
        if let Some(j) = partner {
            chosen.push((d, i, j));
        }
    }
    chosen.sort();
    for (_, i, j) in chosen {
        let p = &b.pins[i];
        let label = p.id.rsplit_once('.').ok_or("E_BRIDGE terminal")?.0;
        let part =
            b.d.parts
                .iter()
                .find(|v| label == v.id)
                .ok_or("E_BRIDGE owner")?;
        let a = p.land.as_ref().ok_or("E_BRIDGE pad")?;
        let axis = if a.size.0 > a.size.1 {
            Pt((part.at.0 - p.at.0).signum(), 0)
        } else {
            Pt(0, (part.at.1 - p.at.1).signum())
        };
        if axis == Pt(0, 0) {
            continue;
        }
        let normal = axis.rotate(90);
        let depth = (a.mask.0.max(a.mask.1) + b.via(p.at, None).land) / 2 + b.proc.mask_bridge + 1;
        let extra = offset;
        let mut found = None;
        'trial: for shift in [0, 300, 600, 900, 1200] {
            for lateral in [0i32, 200, -200, 400, -400, 700, -700] {
                let x = depth + extra + shift - lateral.abs();
                let point = |o: Pt, u: Pt, x: i32| o.plus(Pt(x * u.0, x * u.1));
                let bend = point(p.at, axis, x.max(depth - 300));
                let q = point(point(bend, axis, lateral.abs()), normal, lateral);
                let via = b.via(q, None);
                if *remaining == 0 {
                    break 'trial;
                }
                *remaining -= 1;
                if b.validate(&via).is_err() || !w.drill(&p.net, &via) {
                    continue;
                }
                let mut path = Run {
                    net: p.net.clone(),
                    lines: vec![(p.at, bend, p.l)],
                    vias: vec![via],
                    ..Run::default()
                };
                if bend != q {
                    path.lines.push((bend, q, p.l))
                }
                if path
                    .lines
                    .iter()
                    .any(|&(a, z, l)| !w.clear(&p.net, Shape::stroke(a, z, b.width(&p.net)), l))
                {
                    continue;
                }
                {
                    let other = &b.pins[j];
                    let dx = q.minus(other.at);
                    let h = dx.0.abs().min(dx.1.abs());
                    let delta = Pt(dx.0.signum() * h, dx.1.signum() * h);
                    let mut linked = false;
                    for corner in [
                        Pt(other.at.0, q.1),
                        q.minus(delta),
                        Pt(q.0, other.at.1),
                        other.at.plus(delta),
                    ] {
                        if *remaining == 0 {
                            break 'trial;
                        }
                        *remaining -= 1;
                        let parts = [(other.at, corner, other.l), (corner, q, other.l)];
                        if parts.iter().all(|&(a, z, l)| {
                            a == z || w.clear(&p.net, Shape::stroke(a, z, b.width(&p.net)), l)
                        }) {
                            path.lines.extend(parts.into_iter().filter(|v| v.0 != v.1));
                            linked = true;
                            break;
                        }
                    }
                    if !linked {
                        continue;
                    }
                }
                found = Some(path);
                break 'trial;
            }
        }
        if let Some(path) = found {
            w.insert(&path)?;
            if let Some(r) = runs.iter_mut().find(|r| r.net == p.net) {
                r.lines.extend(path.lines);
                r.vias.extend(path.vias)
            } else {
                runs.push(path)
            }
        }
    }

    {
        let mut sites = vec![];
        for (i, p) in b.pins.iter().enumerate() {
            if b.plane(&p.net).is_none() || packed(p) {
                continue;
            }
            if runs.iter().any(|r| {
                r.net == p.net
                    && r.lines
                        .iter()
                        .any(|&(a, z, l)| p.l == l && (a == p.at || z == p.at))
            }) {
                continue;
            }
            let d = centers
                .iter()
                .map(|pt| pt.d2(p.at))
                .min()
                .unwrap_or(i64::MAX);
            if d > i64::from(4 * land + 4 * b.d.grid).pow(2) {
                continue;
            }
            sites.push((d, i));
        }
        sites.sort();
        for (_, i) in sites {
            let p = &b.pins[i];
            let v = quick(&w, p, true, remaining)
                .or_else(|| escape(&w, p, &Run::default(), &[], remaining, Join::Centre));
            if let Some(path) = v {
                w.insert(&path)?;
                if let Some(r) = runs.iter_mut().find(|r| r.net == p.net) {
                    r.lines.extend(path.lines);
                    r.vias.extend(path.vias)
                } else {
                    runs.push(path)
                }
            }
        }
    }
    Ok(())
}

pub(in crate::hdi::route) fn solve(b: &Board, q: &Value) -> Res<Solution> {
    require(
        q["op"] == "solve"
            && b.d.planes.len() >= 2
            && b.d.probes.is_empty()
            && b.d.locked.is_empty()
            && b.d.pairs.is_empty()
            && b.d.coupled.is_empty()
            && b.proc.buildup == 0
            && b.fixed_barrels().is_empty()
            && b.d.rules.power.is_none()
            && q.get("routes").is_none()
            && q.get("previous").is_none(),
        "E_BRIDGE expected unseeded ordinary through-board plane routing",
    )?;
    let per = if b.d.budget == 0 { 20000 } else { b.d.budget };
    let cap = q
        .get("board_limit")
        .map(parse::<usize>)
        .transpose()?
        .unwrap_or_else(|| per.saturating_mul(b.nets.len()));
    let start = Instant::now();
    let mut trial = guided::solve(b, &[], &Set::new(), "lead", Some(cap))?;
    let mut fuel = cap
        .checked_sub(trial.stats.expanded)
        .ok_or("E_BUDGET guided")?;
    let mut row = json!({"method":"bridge","initial":trial.open,"guided_work":trial.stats.expanded,"budget":cap});
    if !trial.open.is_empty() && fuel > 0 {
        let mut runs = trial
            .runs
            .iter()
            .filter(|r| b.plane(&r.net).is_none())
            .cloned()
            .collect::<Vec<_>>();
        let before = fuel;
        local(b, &mut runs, &trial.open, &mut fuel)?;
        row["anchors"] = json!(
            runs.iter()
                .filter(|r| b.plane(&r.net).is_some())
                .map(|r| (&r.net, r.vias.len()))
                .collect::<Map<_, _>>()
        );
        row["anchor_work"] = json!(before - fuel);
        let before = fuel;
        endpoints::bus::reconnect_signals(b, &mut runs, &mut fuel)?;
        row["signal_work"] = json!(before - fuel);
        row["signal_stage_open"] = json!(b.verify(&runs)?);
        let before = fuel;
        runs = pin_power(b, &mut fuel, &runs)?;
        row["plane_work"] = json!(before - fuel);
        let before = fuel;
        endpoints::bus::reconnect(b, &mut runs, &mut fuel)?;
        row["final_work"] = json!(before - fuel);
        let open = b.verify(&runs)?;
        let rails = |v: &[String]| v.iter().filter(|k| b.plane(k).is_some()).count();
        let win = (open.len(), rails(&open)) < (trial.open.len(), rails(&trial.open));
        row["candidate_open"] = json!(open);
        row["adopted"] = json!(win);
        if win {
            trial.runs = runs;
            trial.open = open;
            trial.stats.ripped += 1;
            trial.errors = trial
                .open
                .iter()
                .map(|k| (k.clone(), "no validated bridge path".to_string()))
                .collect();
        }
    }
    trial.stats.expanded = cap - fuel;
    trial.us = start.elapsed().as_micros();
    trial.diagnostic = row;
    Ok(trial)
}
