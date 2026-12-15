//! Local transactional recovery with a common per-net and board ledger.
//! Fixed taps are never removed. A proposal must restore all displaced nets.
use super::*;

fn relay(
    w: &World,
    k: &str,
    fans: &Map<usize, Run>,
    m: &mut Meter,
    prefer: &[usize],
) -> Option<Run> {
    let b = w.b;
    let ix = &b.nets[k];
    let a = &fans[&ix[0]];
    let z = &fans[&ix[1]];
    let mut layers = (1..=b.n())
        .filter(|l| !b.d.planes.contains_key(l))
        .collect::<Vec<_>>();
    layers.sort_by_key(|l| (!prefer.contains(l), *l == 1 || *l == b.n(), *l));
    let mut quota = m.left(k);
    let mut ignored = Map::new();
    for l in layers {
        let amount = (quota / 2).clamp(1, 1024).min(quota);
        if amount == 0 {
            break;
        }
        let mut rem = amount;
        let path = connect(
            w,
            k,
            a.vias.last()?.at,
            z.vias.last()?.at,
            l,
            &mut rem,
            &mut ignored,
        );
        m.spend(k, amount - rem);
        quota -= amount - rem;
        if path.is_some() {
            return path;
        }
    }
    None
}

pub(super) fn repair(
    b: &Board,
    m: &mut Meter,
    fans: &Map<usize, Run>,
    runs: &mut Vec<Run>,
    open: &mut Vec<String>,
    denied: &Obstacles,
    rounds: &mut Vec<Value>,
) -> Res<usize> {
    let mut wins = 0;
    for k in open.clone() {
        let Some(obstacles) = denied.get(&k) else {
            continue;
        };
        if b.nets[&k].len() != 2
            || m.left(&k) == 0
            || !b.nets[&k].iter().all(|i| fans.contains_key(i))
        {
            continue;
        }
        let mut conflicts = obstacles
            .iter()
            .filter(|&(q, _)| {
                b.nets[q].len() == 2
                    && m.left(q) > 0
                    && b.plane(q).is_none()
                    && runs.iter().any(|r| r.net == *q)
            })
            .collect::<Vec<_>>();
        conflicts.sort_by_key(|&(q, n)| (Reverse(n), q));
        for (q, _) in conflicts.into_iter().take(12) {
            if m.left(&k) == 0 {
                break;
            }
            let old = runs.iter().find(|r| r.net == *q).unwrap();
            let preferred = old
                .lines
                .iter()
                .map(|&(a, z, l)| (a.taxicab(z), l))
                .max()
                .map(|v| v.1)
                .into_iter()
                .collect::<Vec<_>>();
            let mut cand = runs
                .iter()
                .filter(|r| r.net != *q)
                .cloned()
                .collect::<Vec<_>>();
            let mut w = build(b, &cand, fans)?;
            let Some(first) = relay(&w, &k, fans, m, &preferred) else {
                continue;
            };
            w.insert(&first)?;
            let Some(other) = relay(&w, q, fans, m, &[]) else {
                continue;
            };
            for mut r in [first, other] {
                attach(b, &mut r, fans);
                cand.push(r);
            }
            let missing = b.verify(&cand)?;
            if missing.len() < open.len() && missing.iter().all(|x| open.contains(x)) {
                *runs = cand;
                *open = missing;
                wins += 1;
                rounds.push(json!({"exchange":[k,q],"expanded":m.work,"open":open}));
                break;
            }
        }
    }
    Ok(wins)
}
fn attach(b: &Board, r: &mut Run, fans: &Map<usize, Run>) {
    for i in &b.nets[&r.net] {
        r.vias.extend(fans[i].vias.clone());
        r.lines.extend(&fans[i].lines);
    }
}

// Temporarily remove only movable, direct two-terminal trunks. Find a
// candidate path among the immutable accesses, then restore every trunk
// that doesn't actually obstruct the path. Charge all trial paths.
pub(super) fn recover(
    b: &Board,
    m: &mut Meter,
    fans: &Map<usize, Run>,
    runs: &mut Vec<Run>,
    open: &mut Vec<String>,
    rounds: &mut Vec<Value>,
) -> Res<usize> {
    let mut wins = 0;
    let mut order = open.clone();
    let direct = |k: &str| {
        b.nets[k].len() == 2
            && b.plane(k).is_none()
            && b.nets[k].iter().all(|i| fans.contains_key(i))
    };
    order.retain(|k| direct(k) && m.left(k) > 0);
    order.sort_by_key(|k| Reverse(m.left(k)));
    for k in order {
        if m.left(&k) == 0 {
            continue;
        }
        let movable = |r: &Run| {
            direct(&r.net)
                && m.left(&r.net) > 0
                && r.vias.len()
                    == b.nets[&r.net]
                        .iter()
                        .map(|i| fans[i].vias.len())
                        .sum::<usize>()
        };
        let fixed = runs
            .iter()
            .filter(|r| !movable(r))
            .cloned()
            .collect::<Vec<_>>();
        let shadow = build(b, &fixed, fans)?;
        let occupied = build(b, runs, fans)?;
        let ix = &b.nets[&k];
        let a = fans[&ix[0]].vias.last().unwrap().at;
        let z = fans[&ix[1]].vias.last().unwrap().at;
        let mut choices = vec![];
        let mut layers = (1..=b.n())
            .filter(|l| !b.d.planes.contains_key(l))
            .collect::<Vec<_>>();
        layers.sort_by_key(|l| (*l == 1 || *l == b.n(), *l));
        let mut ignored = Map::new();
        for (j, &l) in layers.iter().enumerate() {
            let cap = (m.left(&k) / (layers.len() - j + 1)).min(2000);
            if cap == 0 {
                continue;
            }
            let mut rem = cap;
            let probe = connect(&shadow, &k, a, z, l, &mut rem, &mut ignored);
            m.spend(&k, cap - rem);
            let Some(path) = probe else {
                continue;
            };
            let mut blockers = Set::new();
            for &(p, t, layer) in &path.lines {
                let s = Shape::stroke(p, t, b.d.line);
                let clearance = if b.d.rules.clearance.is_empty() {
                    b.d.gap
                } else {
                    2000
                };
                for (_, mark) in occupied.near(s, layer, clearance) {
                    if mark.k != k && s.too_close(mark.s, b.spacing(&k).max(b.spacing(&mark.k))) {
                        blockers.insert(mark.k.clone());
                    }
                }
            }
            if blockers.len() <= 8 {
                choices.push((blockers, path));
            }
        }
        choices.sort_by_key(|(v, r)| (v.len(), r.length()));
        'option: for (blocked, mut probe) in choices {
            if blocked.iter().any(|q| m.left(q) == 0 || !direct(q)) {
                continue;
            }
            let mut cand = runs
                .iter()
                .filter(|r| !blocked.contains(&r.net))
                .cloned()
                .collect::<Vec<_>>();
            let mut world = build(b, &cand, fans)?;
            if world.insert(&probe).is_err() {
                continue;
            }
            attach(b, &mut probe, fans);
            cand.push(probe);
            for q in &blocked {
                let Some(mut path) = relay(&world, q, fans, m, &[]) else {
                    continue 'option;
                };
                world.insert(&path)?;
                attach(b, &mut path, fans);
                cand.push(path);
            }
            let missing = b.verify(&cand)?;
            if missing.len() < open.len() && missing.iter().all(|x| open.contains(x)) {
                *open = missing;
                *runs = cand;
                wins += 1;
                rounds
                    .push(json!({"restored":k,"displaced":blocked,"expanded":m.work,"open":open}));
                break;
            }
        }
    }
    Ok(wins)
}
