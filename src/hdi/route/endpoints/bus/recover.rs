//! Descend from a DRC-clean partial design into the obstructed endpoints.
//! Failed fan reservations are not copper. Keep every committed net and
//! use the same ledger to try the original terminal faces directly.
use super::*;

fn emit(dst: &mut Run, source: Run) {
    dst.lines.extend(source.lines);
    dst.vias.extend(source.vias);
}

pub(super) fn supply(w: &mut World, k: &str, r: &mut Run, m: &mut Meter) -> Res<()> {
    let b = w.b;
    let anchored = |p: &Pin, r: &Run| {
        fixed(p)
            || r.lines
                .iter()
                .any(|&(x, y, l)| l == p.l && (x == p.at || y == p.at))
    };
    for &i in &b.nets[k] {
        let p = &b.pins[i];
        if anchored(p, r) {
            continue;
        }
        let mut cap = m.left(k).min(3600);
        let before = cap;
        let fan = share(w, p, &mut cap).or_else(|| breakout(w, p, None, &mut cap, true, true));
        m.spend(k, before - cap);
        let fan = fan.or_else(|| {
            let mut points = b.nets[k]
                .iter()
                .filter_map(|&j| {
                    let a = &b.pins[j];
                    (p.l == a.l && anchored(a, r)).then_some((a.at.d2(p.at), a.at))
                })
                .collect::<Vec<_>>();
            points.sort();
            points
                .iter()
                .take(5)
                .find_map(|&(_, q)| cluster::shortcut(w, k, p.at, q, &[p.l], m))
        });
        if let Some(fan) = fan {
            w.insert(&fan)?;
            emit(r, fan);
        }
    }
    Ok(())
}

fn pin_path(w: &World, p: &Pin, q: &Pin, m: &mut Meter) -> Option<Run> {
    let k = &p.net;
    let b = w.b;
    let layers = (1..=b.n())
        .filter(|l| !b.d.planes.contains_key(l) && m.layers.as_ref().is_none_or(|v| v.contains(l)))
        .collect::<Vec<_>>();
    if p.l == q.l
        && let Some(r) = cluster::shortcut(w, k, p.at, q.at, &[p.l], m)
    {
        return Some(r);
    }
    for (a, z) in [(p, q), (q, p)] {
        if let Some(r) = cluster::search_layer(w, k, a.at, z.at, &layers, m, Some((a.l, z.l))) {
            return Some(r);
        }
        if a.l == z.l {
            let mut cap = (m.left(k) / 4).min(1800);
            let before = cap;
            let route = linked(
                w,
                k,
                a.at,
                z.at,
                (a.l, true, b.d.line),
                &mut cap,
                &mut Map::new(),
            );
            m.spend(k, before - cap);
            if route.is_some() {
                return route;
            }
        }
    }
    None
}
fn tree(w: &mut World, k: &str, m: &mut Meter) -> Res<Option<Run>> {
    let b = w.b;
    let mut r = Run {
        net: k.into(),
        ..Run::default()
    };
    let ids = &b.nets[k];
    let mut live = vec![ids[0]];
    let mut rest = ids[1..].to_vec();
    while !rest.is_empty() {
        let mut pairs = vec![];
        for &i in &live {
            for (n, &j) in rest.iter().enumerate() {
                pairs.push((b.pins[i].at.d2(b.pins[j].at), i, n));
            }
        }
        pairs.sort_unstable();
        let Some((n, branch)) = pairs
            .into_iter()
            .take(4)
            .find_map(|(_, i, n)| pin_path(w, &b.pins[i], &b.pins[rest[n]], m).map(|r| (n, r)))
        else {
            return Ok(None);
        };
        w.insert(&branch)?;
        emit(&mut r, branch);
        live.push(rest.remove(n));
    }
    Ok(Some(r))
}

pub(super) fn after(
    b: &Board,
    m: &mut Meter,
    runs: &[Run],
    open: &[String],
    reserved: &Set<String>,
    critical: &[String],
    history: &mut Vec<Value>,
) -> Res<Vec<Run>> {
    let mut proposal = runs.to_vec();
    let mut order = open
        .iter()
        .filter(|k| !reserved.contains(*k) && !critical.contains(*k))
        .collect::<Vec<_>>();
    order.sort_by_key(|k| (b.plane(k).is_none(), Reverse(b.nets[*k].len()), m.left(k)));
    let mut attempts = vec![];
    let before = m.work;
    for k in order {
        if m.left(k) == 0 {
            continue;
        }
        let mut w = replay(b, &proposal)?;
        let mut r = proposal
            .iter()
            .find(|r| &r.net == k)
            .cloned()
            .unwrap_or_else(|| Run {
                net: k.clone(),
                ..Run::default()
            });
        let initial = m.work;
        if b.plane(k).is_some() {
            supply(&mut w, k, &mut r, m)?
        } else if let Some(path) = tree(&mut w, k, m)? {
            r = path
        } else {
            attempts.push(json!({"net":k,"expanded":m.work-initial,"connected":false}));
            continue;
        }
        let mut next = proposal.clone();
        next.retain(|r| &r.net != k);
        next.push(r);
        let connected = b
            .verify(&next)
            .is_ok_and(|v| !v.contains(k) && v.iter().all(|n| open.contains(n)));
        attempts.push(json!({"net":k,"expanded":m.work-initial,"connected":connected}));
        if connected {
            proposal = next
        }
    }
    history.push(json!({"direct_access":attempts,"expanded":m.work,"cost":m.work-before}));
    Ok(proposal)
}

// Before adding meanders, free the most excessive strobe-relative routes.
// A new path may use the previously held lane. Other timing routes stay
// fixed during this local repair.
pub(super) fn shorten(
    b: &Board,
    m: &mut Meter,
    fans: &Map<usize, Run>,
    timed: &mut [Run],
    rounds: &mut Vec<Value>,
    held: &Option<Set<usize>>,
) -> Res<()> {
    let limited = m.layers.clone();
    let mut order = Vec::new();
    for c in &b.d.coupled {
        let mut overflow = Vec::new();
        for (i, r) in timed.iter().enumerate() {
            if b.nets[&r.net].len() != 2 || b.d.coupled.iter().any(|c| c.nets.contains(&r.net)) {
                continue;
            }
            for (x, z, t) in &b.d.pairs {
                let reference = if r.net == *x && c.nets.contains(z) {
                    Some(z)
                } else if r.net == *z && c.nets.contains(x) {
                    Some(x)
                } else {
                    None
                };
                let Some(strobe) = reference.and_then(|v| timed.iter().find(|t| &t.net == v))
                else {
                    continue;
                };
                let delay = length(b, r)? - length(b, strobe)? - i64::from(*t);
                if delay > 0 {
                    overflow.push((Reverse(delay), i))
                }
            }
        }
        overflow.sort();
        order.extend(overflow.into_iter().take(1));
    }
    m.layers.clone_from(held);
    order.sort();
    for (_, i) in order {
        let old = &timed[i];
        let previous = length(b, old)?;
        let fixed = timed
            .iter()
            .enumerate()
            .filter(|&(j, _)| i != j)
            .map(|(_, r)| r.clone())
            .collect();
        let (trial, _) = trunks(b, m, fans, fixed, std::slice::from_ref(&old.net), 0, true)?;
        if let Some(path) = trial.iter().find(|t| t.net == old.net) {
            let after = length(b, path)?;
            let accept = after < previous && b.verify(&trial).is_ok();
            rounds.push(json!({"shorten":old.net,"before":previous,"after":after,"accept":accept,"expanded":m.work}));
            if accept {
                timed[i] = path.clone();
            }
        }
    }
    m.layers = limited;
    Ok(())
}
