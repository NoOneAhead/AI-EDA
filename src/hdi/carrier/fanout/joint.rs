//! Recover a multi-terminal signal on a two-face board. Keep the return
//! vias and reconnect the portions of ground displaced by the signal.
use super::*;
mod multiple;
pub(in crate::hdi) use multiple::{modules, repair as multiple};

fn groups(b: &Board, r: &Run) -> Vec<Vec<Key>> {
    let mut neighbors = Map::<Key, Vec<Key>>::new();
    let mut terminals = Set::new();
    let mut join = |a, z| {
        neighbors.entry(a).or_default().push(z);
        neighbors.entry(z).or_default().push(a);
    };
    for &i in &b.nets[&r.net] {
        let p = &b.pins[i];
        terminals.insert((p.at, p.l));
        if through(p) {
            for l in 2..=b.n() {
                join((p.at, 1), (p.at, l));
            }
        }
    }
    for &(x, y, l) in &r.lines {
        join((x, l), (y, l));
    }
    for v in &r.vias {
        for l in 2..=b.n() {
            join((v.at, 1), (v.at, l));
        }
    }
    let mut seen = Set::new();
    let mut out = vec![];
    for pad in terminals {
        if seen.contains(&pad) {
            continue;
        }
        let mut stack = vec![pad];
        let mut group = vec![];
        while let Some(k) = stack.pop() {
            if seen.insert(k) {
                group.push(k);
                if let Some(adj) = neighbors.get(&k) {
                    stack.extend(adj);
                }
            }
        }
        out.push(group);
    }
    out
}

fn reconnect(
    b: &Board,
    w: &mut World,
    rail: &mut Run,
    left: &mut usize,
    lattice: Lattice<'_>,
) -> Res<()> {
    let step = lattice.step;
    // Start with the smallest islands. Extend from several existing nodes
    // so that a blocked pad need not prevent its entire branch from joining.
    let mut islands = groups(b, rail);
    while islands.len() > 1 {
        let mut options = vec![];
        for (i, sites) in islands.iter().enumerate() {
            let other = islands
                .iter()
                .enumerate()
                .filter(|(j, _)| i != *j)
                .flat_map(|(_, g)| g);
            let mut pairs = Vec::new();
            for &dst in other {
                for &src in sites {
                    let d = metric(src.0, dst.0) + if src.1 == dst.1 { 0 } else { step * 7 };
                    pairs.push((d, src, dst));
                }
            }
            pairs.sort_unstable();
            let mut starts = vec![];
            let mut goals = vec![];
            for &(_, a, z) in &pairs {
                if starts.len() < 4 && !starts.contains(&a) {
                    starts.push(a);
                }
                if goals.len() < 12 && !goals.contains(&z) {
                    goals.push(z);
                }
                if starts.len() == 4 && goals.len() == 12 {
                    break;
                }
            }
            options.push(((sites.len(), pairs[0].0, i), starts, goals));
        }
        options.sort_unstable();
        let mut progress = false;
        for (_, roots, goals) in options {
            let before = (*left).min(b.d.budget / 4);
            let mut fuel = before;
            let next = traverse(w, &rail.net, &roots, &goals, false, &mut fuel, lattice);
            *left -= before - fuel;
            if let Some(segment) = next {
                w.insert(&segment)?;
                rail.lines.extend(segment.lines);
                rail.vias.extend(segment.vias);
                progress = true;
                break;
            }
            if *left == 0 {
                break;
            }
        }
        require(progress, "copper branch blocked")?;
        let next = groups(b, rail);
        require(next.len() < islands.len(), "copper island not joined")?;
        islands = next;
    }
    Ok(())
}

fn signal(
    b: &Board,
    routes: &[Run],
    w: &mut World,
    key: &str,
    left: &mut usize,
    step: i32,
) -> Res<Run> {
    let pins = &b.nets[key];
    let full = route::replay(b, routes)?;
    let mut legs = Vec::new();
    let cap = *left / (2 * pins.len());
    for &i in pins {
        let a = &b.pins[i];
        let j = *pins
            .iter()
            .filter(|&&j| j != i)
            .min_by_key(|&&j| a.at.d2(b.pins[j].at))
            .unwrap();
        let mut fuel = cap;
        let found = traverse(
            &full,
            key,
            &ends(a, b.n(), false),
            &ends(&b.pins[j], b.n(), false),
            false,
            &mut fuel,
            step.into(),
        )
        .is_some();
        *left -= cap - fuel;
        legs.push((found, cap - fuel, i, j));
    }
    // Constrained exits first. A reciprocal pair needs a single connection.
    legs.sort_unstable();
    let mut trial = Run {
        net: key.to_owned(),
        ..Run::default()
    };
    let mut used = Set::new();
    for (_, _, i, j) in legs {
        if !used.insert((i.min(j), i.max(j))) {
            continue;
        }
        let segment = traverse(
            w,
            key,
            &ends(&b.pins[i], b.n(), false),
            &ends(&b.pins[j], b.n(), false),
            false,
            left,
            step.into(),
        )
        .ok_or("E_CARRIER signal exit blocked")?;
        w.insert(&segment)?;
        trial.lines.extend(segment.lines);
        trial.vias.extend(segment.vias);
    }
    require(groups(b, &trial).len() == 1, "signal tree incomplete")?;
    Ok(trial)
}

fn attempt(
    b: &Board,
    runs: &[Run],
    key: &str,
    charge: &mut [usize; 2],
    note: &mut Value,
) -> Res<Vec<Run>> {
    let ground = &b.d.ground;
    let mut keep: Vec<_> = runs
        .iter()
        .filter(|r| r.net != *ground && r.net != key)
        .cloned()
        .collect();
    let mut rail = runs
        .iter()
        .find(|r| &r.net == ground)
        .ok_or("E_CARRIER missing return")?
        .clone();
    require(
        rail.width_um.is_empty() && rail.lines.len() + rail.vias.len() <= 384,
        "complex return tree",
    )?;
    let step = b.d.line + 2 * b.d.gap;
    note["step_um"] = json!(step);
    let mut world = route::replay(b, &keep)?;
    world.insert(&Run {
        net: ground.clone(),
        vias: rail.vias.clone(),
        ..Run::default()
    })?;
    let trial = signal(b, runs, &mut world, key, &mut charge[0], step)?;
    let length = rail.lines.len();
    rail.lines
        .retain(|&(a, z, l)| world.clear(ground, Shape::stroke(a, z, b.width(ground)), l));
    let islands = groups(b, &rail);
    let nodes: Set<_> = islands.iter().flatten().copied().collect();
    // Copper fragments without any terminal are never reconnection targets.
    rail.lines.retain(|&(a, _, l)| nodes.contains(&(a, l)));
    require(
        rail.vias.iter().all(|v| nodes.contains(&(v.at, 1))),
        "isolated ground via",
    )?;
    note["islands"] = json!(islands.len());
    note["removed_lines"] = json!(length - rail.lines.len());
    keep.push(trial);
    let mut world = route::replay(b, &keep)?;
    world.insert(&rail)?;
    reconnect(b, &mut world, &mut rail, &mut charge[1], step.into())?;
    keep.push(rail);
    keep.sort_by(|a, z| a.net.cmp(&z.net));
    require(b.verify(&keep)?.is_empty(), "joint copper incomplete")?;
    Ok(keep)
}

pub(in crate::hdi) fn repair(
    b: &Board,
    v: &mut Value,
    links: &Value,
    history: &mut Vec<Value>,
    left: &mut usize,
) -> Res<()> {
    let ground = &b.d.ground;
    if b.n() != 2
        || *left == 0
        || v["ok"] == true
        || !b.d.planes.is_empty()
        || !b.d.coupled.is_empty()
        || !b.d.pairs.is_empty()
        || !b.d.rules.width_um.contains_key(ground)
        || !b.nets.contains_key(ground)
        || !["clock", "bypass"].iter().all(|&k| {
            v[k].as_array()
                .is_some_and(|a| a.iter().all(|r| r["ok"] == true))
        })
    {
        return Ok(());
    }
    let open: Vec<String> = parse(&v["open"])?;
    let [key] = open.as_slice() else {
        return Ok(());
    };
    if b.d.rules.width_um.contains_key(key)
        || !b.nets.get(key).is_some_and(|p| (3..=12).contains(&p.len()))
        || [key, ground].iter().any(|k| {
            b.d.locked.contains(*k)
                || b.d.probes.contains(*k)
                || b.d.rules.priority.contains_key(*k)
        })
    {
        return Ok(());
    }
    let routes: Vec<Run> = parse(&v["routes"])?;
    *left -= 1;
    let mut charge = [b.d.budget.min(175000); 2];
    let budget = charge[0];
    let mut note =
        json!({"board":b.key,"order":[key,ground],"method":"joint","accepted":false,"open":open});
    let trial = attempt(b, &routes, key, &mut charge, &mut note).and_then(|runs| {
        check_links(b, &runs, links)?;
        Ok(runs)
    });
    let counts = Map::from([(key, budget - charge[0]), (ground, budget - charge[1])]);
    note["counts"] = json!(counts);
    note["expanded"] = json!(counts.values().sum::<usize>());
    match trial {
        Ok(runs) => {
            v["ok"] = json!(true);
            v["missed"] = json!([]);
            v["open"] = json!([]);
            v["connected"] = json!(b.nets.len());
            v["routes"] = json!(runs);
            note["open"] = json!([]);
            note["accepted"] = json!(true);
        }
        Err(e) => note["reason"] = json!(e),
    }
    history.push(note);
    Ok(())
}
