//! Give uncommitted inter-array nets another chance to reserve both taps.
//! Keep all timed traces, plane stitches and previously connected nets.
use super::*;

// Rebuild only the cut pieces of a former supply tree around a new fan.
pub(super) fn reconnect(w: &mut World, old: &Run, m: &mut Meter) -> Res<Run> {
    let b = w.b;
    let k = &old.net;
    let mut keep = Run {
        net: k.to_owned(),
        ..Default::default()
    };
    let mut graph = Map::<(Pt, usize), Vec<(Pt, usize)>>::new();
    let active = (1..=b.n())
        .filter(|l| !b.d.planes.contains_key(l) && m.layers.as_ref().is_none_or(|v| v.contains(l)))
        .collect::<Vec<_>>();
    for &(a, z, l) in &old.lines {
        if m.left(k) == 0 {
            return Err("budget".into());
        }
        m.spend(k, 1);
        if w.clear(k, Shape::stroke(a, z, b.d.line), l) {
            graph.entry((a, l)).or_default().push((z, l));
            graph.entry((z, l)).or_default().push((a, l));
            keep.lines.push((a, z, l));
        }
    }
    for v in &old.vias {
        if m.left(k) == 0 {
            return Err("budget".into());
        }
        m.spend(k, 1);
        if w.drill(k, v) {
            for &l in &active {
                graph.entry((v.at, l)).or_default().push((v.at, 1));
                graph.entry((v.at, 1)).or_default().push((v.at, l));
            }
            keep.vias.push(v.clone());
        }
    }
    // A vertex is the exact (point, layer). Keep only components
    // rooted at actual pin centers. A barrel joins all active layers.
    let mut owner = Map::new();
    let mut groups = 0;
    let mut contacts = Set::new();
    for &i in &b.nets[k] {
        let p = &b.pins[i];
        let n = (p.at, p.l);
        contacts.insert(n);
        if owner.contains_key(&n) {
            continue;
        }
        let mut stack = vec![n];
        while let Some(at) = stack.pop() {
            if let std::collections::btree_map::Entry::Vacant(node) = owner.entry(at) {
                node.insert(groups);
                if let Some(neighbors) = graph.get(&at) {
                    stack.extend(neighbors);
                }
            }
        }
        groups += 1;
    }
    keep.lines.retain(|e| owner.contains_key(&(e.0, e.2)));
    keep.vias.retain(|v| owner.contains_key(&(v.at, 1)));
    let holes = keep.vias.iter().map(|v| v.at).collect::<Set<_>>();
    let mut list = Vec::new();
    for (&(at, l), &row) in &owner {
        if holes.contains(&at) {
            if l == 1 {
                list.push(Root {
                    at,
                    levels: active.clone(),
                    row,
                })
            }
        } else if contacts.contains(&(at, l)) || graph.get(&(at, l)).is_none_or(|v| v.len() == 1) {
            list.push(Root {
                at,
                levels: vec![l],
                row,
            })
        }
    }
    w.insert(&keep)?;
    let mut roots = Links {
        run: keep,
        list,
        remain: groups,
    };
    {
        roots = extend(w, k, m, roots)?;
        if roots.remain > 1 {
            complete_gaps(w, m, k, &mut roots)
        }
    }
    if roots.remain == 1 {
        Ok(roots.run)
    } else {
        Err(format!("{} components", roots.remain))
    }
}
// A slot pair may intersect up to two ordinary supply trees. Try a
// replacement transaction on an isolated world. A successful transaction
// reserves the taps only. Mesh allocation still has to route the trunk.
fn mend(
    b: &Board,
    m: &mut Meter,
    runs: &[Run],
    fans: &mut Map<usize, Run>,
    k: &str,
    goals: &Goals,
    log: &mut Vec<Value>,
) -> Option<Vec<Run>> {
    let ids = &b.nets[k];
    let p = &b.pins[ids[0]];
    let q = &b.pins[ids[1]];
    let pitch =
        b.d.coupled
            .iter()
            .find_map(|q| q.via_pitch_um)
            .unwrap_or(4 * b.d.grid);
    let mut opts = Vec::new();
    for pin in [p, q] {
        let mut ways = vec![];
        for dx in [-pitch / 2, pitch / 2] {
            for dy in [-pitch / 2, pitch / 2] {
                if m.left(k) == 0 {
                    return None;
                }
                m.spend(k, 1);
                let at = pin.at.plus(Pt(dx, dy));
                let v = b.via(at, None);
                if b.validate(&v).is_err() {
                    continue;
                }
                let r = Run {
                    net: k.into(),
                    lines: vec![(pin.at, at, pin.l)],
                    vias: vec![v],
                    ..Default::default()
                };
                let victims = runs
                    .iter()
                    .filter(|n| clashes(b, &r, n))
                    .map(|n| n.net.clone())
                    .collect::<Set<_>>();
                if victims.len() > 2
                    || victims.iter().any(|n| {
                        goals.planes.contains(n)
                            || goals.protected.contains(n)
                            || m.left(n) < 100
                            || !goals.required.contains(n)
                    })
                {
                    continue;
                }
                ways.push((r, victims));
            }
        }
        opts.push(ways);
    }
    let mut pairs = Vec::new();
    for (i, (x, a)) in opts[0].iter().enumerate() {
        for (j, (y, z)) in opts[1].iter().enumerate() {
            let group = a.union(z).cloned().collect::<Set<_>>();
            if group.len() > 2 {
                continue;
            }
            pairs.push((group.len(), x.vias[0].at.taxicab(y.vias[0].at), i, j, group))
        }
    }
    pairs.sort();
    let mut tried = 0;
    for (_, _, i, j, group) in pairs.into_iter().take(8) {
        if m.left(k) == 0 {
            break;
        }
        let limit = 5200;
        m.spend(k, 1);
        let mut next = runs
            .iter()
            .filter(|n| !group.contains(&n.net))
            .cloned()
            .collect::<Vec<_>>();
        let mut w = build(b, &next, fans).ok()?;
        let x = &opts[0][i].0;
        let y = &opts[1][j].0;
        if w.insert(x).is_err() || w.insert(y).is_err() {
            continue;
        }
        let start = m.work - 1;
        tried += 1;
        let mut event = json!({"group":group,"at":[x.vias[0].at,y.vias[0].at]});
        let mut ready = true;
        for donor in runs.iter().filter(|n| group.contains(&n.net)) {
            let old = m.cap;
            m.cap = old.min(m.work.saturating_add(limit));
            let improved = reconnect(&mut w, donor, m);
            m.cap = old;
            match improved {
                Ok(r) => next.push(r),
                Err(e) => {
                    event["gap"] = json!([donor.net, e]);
                    ready = false;
                    break;
                }
            }
        }
        if ready {
            let missing = b.verify(runs).ok()?;
            let mut temp = fans.clone();
            temp.insert(ids[0], x.clone());
            temp.insert(ids[1], y.clone());
            if b.verify(&next)
                .is_ok_and(|left| left.iter().all(|n| missing.contains(n)))
                && build(b, &next, &temp).is_ok()
            {
                *fans = temp;
                log.push(json!({"trial":event,"accepted":true,"work":m.work-start}));
                return Some(next);
            }
            event["gap"] = json!("unverified_replacement");
        }
        log.push(json!({"trial":event,"accepted":false,"work":m.work-start}));
        if tried >= 4 {
            break;
        }
    }
    None
}

pub(super) fn retry(
    b: &Board,
    m: &mut Meter,
    runs: &mut Vec<Run>,
    fans: &mut Map<usize, Run>,
    history: &mut Vec<Value>,
    goals: &Goals,
) -> Res<()> {
    let start = m.work;
    let mut jobs = Vec::new();
    for k in b.verify(runs)? {
        let ids = &b.nets[&k];
        if ids.len() != 2
            || goals.required.contains(&k)
            || goals.protected.contains(&k)
            || runs.iter().any(|n| n.net == k)
            || ids.iter().all(|i| fans.contains_key(i))
        {
            continue;
        }
        let (a, z) = (&b.pins[ids[0]], &b.pins[ids[1]]);
        if !a.array
            || !z.array
            || fixed(a)
            || fixed(z)
            || a.id.split('.').next() == z.id.split('.').next()
        {
            continue;
        }
        // Longer inter-array paths have fewer disjoint ways through a dense channel.
        let span = a.at.taxicab(z.at);
        let key = Reverse(span);
        jobs.push((key, k));
    }
    jobs.sort();
    let mut details = Vec::new();
    for (_, k) in jobs {
        if m.work == m.cap {
            break;
        }
        let before = m.work;
        let mut events = Vec::new();
        if let Some(next) = mend(b, m, runs, fans, &k, goals, &mut events) {
            *runs = next
        }
        details.push(json!({"net":k,"trials":events,"work":m.work-before}))
    }
    history.push(json!({"remap":details,"work":m.work-start}));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn opt_in_boolean() {
        assert!(!parse::<Input>(&json!({})).unwrap().remap);
        assert!(parse::<Input>(&json!({"remap":true})).unwrap().remap);
        assert!(parse::<Input>(&json!({"remap":null})).is_err());
        assert!(parse::<Input>(&json!({"remap":"yes"})).is_err());
        assert!(parse::<Input>(&json!({"remmap":true})).is_err());
    }
}
