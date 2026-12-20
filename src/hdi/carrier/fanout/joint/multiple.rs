//! Bounded repair of incomplete trees on the two outside faces.
//! Only complete, verified boards leave the search. A failed trial is local.
use super::*;
use std::{collections::VecDeque, time::Instant};

const MAX_STEPS: usize = 32;
const BOARD_SEARCH: usize = 350_000;

#[derive(Clone, Copy)]
struct Policy {
    step: i32,
    price: i32,
    rails: bool,
}

#[derive(Clone, Copy)]
enum Scope<'a> {
    Capture(Instant),
    Modules(usize, &'a Set<String>),
}

impl Scope<'_> {
    fn expired(self) -> bool {
        matches!(self,Self::Capture(end) if Instant::now()>=end)
    }
    fn budget(self) -> usize {
        match self {
            Self::Capture(_) => BOARD_SEARCH,
            Self::Modules(cap, _) => cap,
        }
    }
    fn check(self, b: &Board, runs: &[Run], links: &Value) -> V {
        match self {
            Self::Capture(_) => check_links(b, runs, links),
            Self::Modules(..) => check_bypass(b, runs, links),
        }
    }
    fn frozen(self, b: &Board, k: &str, rails: bool) -> bool {
        // Plane returns are not two-face trees. Their exits must stay fixed.
        if b.plane(k).is_some()
            || matches!(self, Self::Modules(_, protected) if protected.contains(k))
        {
            return true;
        }
        if matches!(self, Self::Modules(..)) && rails {
            b.d.locked.contains(k) || b.d.probes.contains(k)
        } else {
            fixed(b, k)
        }
    }
}

fn fixed(b: &Board, k: &str) -> bool {
    b.d.rules.priority.contains_key(k) || b.d.locked.contains(k) || b.d.probes.contains(k)
}

// Bypass bonds are laid before the rest of each tree. Find a sufficient
// immutable prefix by rechecking real top-layer paths, not by counting pins.
fn reserve(b: &Board, runs: &[Run], links: &Value, rails: bool, scope: Scope<'_>) -> Res<Vec<Run>> {
    let mut keep = runs.to_vec();
    for (i, r) in runs.iter().enumerate() {
        let key = &r.net;
        if scope.frozen(b, key, rails)
            || (!rails && key != &b.d.ground && b.d.rules.width_um.contains_key(key))
        {
            continue;
        }
        keep[i].vias.clear();
        keep[i].lines.clear();
        if scope.check(b, &keep, links).is_ok() {
            continue;
        }
        let mut lo = 0usize;
        let mut hi = r.lines.len();
        while lo + 1 < hi {
            let m = (lo + hi) / 2;
            keep[i].lines = r.lines[..m].to_vec();
            if scope.check(b, &keep, links).is_ok() {
                hi = m;
            } else {
                lo = m;
            }
        }
        keep[i].lines = r.lines[..hi].to_vec();
    }
    scope.check(b, &keep, links)?;
    Ok(keep)
}

// A displaced trace can leave a via or chain without a terminal. Keep
// complete components rooted at real terminals, including fixed barrels.
fn trim(b: &Board, world: &World, r: &mut Run) -> bool {
    let len = r.lines.len() + r.vias.len();
    let key = &r.net;
    r.lines
        .retain(|&(a, z, l)| world.clear(key, Shape::stroke(a, z, b.width(key)), l));
    r.vias.retain(|v| world.drill(key, v));
    if len == r.lines.len() + r.vias.len() {
        return false;
    }
    let nodes: Set<_> = groups(b, r).into_iter().flatten().collect();
    r.lines.retain(|&(p, _, l)| nodes.contains(&(p, l)));
    r.vias.retain(|v| nodes.contains(&(v.at, 1)));
    true
}

#[derive(Default)]
struct Work {
    counts: Map<String, usize>,
    steps: Vec<Value>,
    expanded: usize,
}

fn attempt(
    b: &Board,
    runs: &mut [Run],
    links: &Value,
    keys: &[String],
    policy: Policy,
    work: &mut Work,
    scope: Scope<'_>,
) -> Res<Vec<String>> {
    let keep = reserve(b, runs, links, policy.rails, scope)?;
    let mut todo = VecDeque::new();
    let mut settled = Set::new();
    for key in keys {
        todo.push_back(
            runs.iter()
                .position(|r| &r.net == key)
                .ok_or("E_CARRIER missing tree")?,
        );
    }
    let mut blocked = Set::new();
    while let Some(i) = todo.pop_front() {
        if work.steps.len() >= MAX_STEPS || work.expanded == scope.budget() || scope.expired() {
            break;
        }
        let key = runs[i].net.clone();
        let prior = *work.counts.get(&key).unwrap_or(&0);
        let cap = (b.d.budget - prior).min(scope.budget() - work.expanded);
        if cap == 0 {
            break;
        }
        let mut left = cap;
        let full = route::replay(b, runs)?;
        let mut w = World::new(b)?;
        for (j, r) in runs.iter().enumerate() {
            if i == j || settled.contains(&j) {
                w.insert(r)?;
            } else {
                w.insert(&keep[j])?;
            }
        }
        let mut next = runs[i].clone();
        let start = groups(b, &next).len();
        let step = if prior > 0 {
            policy.step * 3 / 4
        } else if matches!(scope, Scope::Modules(..)) && start > 2 && cap < b.d.budget / 4 {
            policy.step.max(b.d.line + b.d.gap)
        } else {
            policy.step
        };
        let lattice = Lattice {
            step,
            occupied: Some((&full, policy.price)),
            price_tail: matches!(scope, Scope::Capture(_)) && b.n() == 4,
        };
        let result = reconnect(b, &mut w, &mut next, &mut left, lattice);
        let after = groups(b, &next).len();
        let used = cap - left;
        let mut marker = json!({"net":key,"start":start,"after":after,"used":used});
        if matches!(scope, Scope::Modules(..)) {
            marker["step_um"] = json!(step);
        }
        work.expanded += used;
        work.counts.insert(key, prior + used);
        if start == after {
            marker["failed"] = json!(result.err());
            todo.push_back(i);
            work.steps.push(marker);
            blocked.insert(i);
            if blocked.len() >= todo.len() {
                break;
            }
            continue;
        }
        // Even a partial ground tree can release several island constraints.
        // Its remaining components stay in the queue and share the same cap.
        if result.is_err() {
            todo.push_back(i);
        }
        let mut post = World::new(b)?;
        post.insert(&next)?;
        runs[i] = next;
        let mut displaced = vec![];
        for (j, r) in runs.iter_mut().enumerate() {
            if j != i && trim(b, &post, r) {
                require(
                    !scope.frozen(b, &r.net, policy.rails) && !settled.contains(&j),
                    "reserved route changed",
                )?;
                displaced.push(r.net.clone());
                if !todo.contains(&j) && groups(b, r).len() > 1 {
                    todo.push_back(j);
                }
            }
        }
        scope.check(b, runs, links)?;
        blocked.clear();
        settled.insert(i);
        marker["displaced"] = json!(displaced);
        work.steps.push(marker);
    }
    scope.check(b, runs, links)?;
    b.verify(runs)
}

pub(in crate::hdi) fn repair(
    b: &Board,
    v: &mut Value,
    links: &Value,
    history: &mut Vec<Value>,
    left: &mut usize,
    end: Instant,
) -> Res<()> {
    let planes = b.n() == 4 && b.d.planes.len() == 2 && b.plane(&b.d.ground).is_some();
    if !(planes || (b.n() == 2 && b.d.planes.is_empty()))
        || *left == 0
        || v["ok"] == true
        || !b.d.coupled.is_empty()
        || !b.d.pairs.is_empty()
        || !b.d.probes.is_empty()
        || !b.d.locked.is_empty()
        || !b.d.rules.width_um.contains_key(&b.d.ground)
        || !["clock", "bypass"].iter().all(|&key| {
            v[key]
                .as_array()
                .is_some_and(|rows| rows.iter().all(|row| row["ok"] == true))
        })
    {
        return Ok(());
    }
    let keys: Vec<String> = parse(&v["open"])?;
    if !((if planes { 1 } else { 2 })..=6).contains(&keys.len())
        || keys.iter().any(|k| fixed(b, k) || b.plane(k).is_some())
    {
        return Ok(());
    }
    let source: Vec<Run> = parse(&v["routes"])?;
    if source.len() != b.nets.len()
        || source
            .iter()
            .any(|r| !r.width_um.is_empty() || r.lines.len() + r.vias.len() > 384)
        || b.verify(&source)? != keys
        || check_links(b, &source, links).is_err()
    {
        return Ok(());
    }
    // Start with the supply trees reserved. If that fails, permit conflicts
    // farther along those trees at a higher price. Protect all local bonds.
    // On a board with fixed return planes, a negotiation can connect all
    // requested nets while stranding a smaller tree. Start the next pass
    // at the stalled tree, allowing the previous pass's joins to move again.
    let mut partial: Option<(Vec<Run>, Vec<String>, Option<usize>)> = None;
    let grid = b.d.grid;
    let pitch = b.d.line + b.d.gap;
    let wide = pitch + b.d.gap;
    let initial = [(2 * grid, 32), (wide, 160)];
    // Vary the cost of disturbing earlier joins in both directions.
    // Alternate process and grid pitches so a previous via does not
    // constrain all continuations to the same set of lattice points.
    let rejoin = [
        (pitch, 48),
        (2 * grid, 24),
        (3 * b.d.line, 80),
        (grid, 12),
        (2 * b.d.line, 120),
    ];
    let sweep = [(grid, 24), (pitch, 32), (2 * grid, 80), (wide, 16)];
    let mut stalled = 0;
    for (index, (step, price)) in initial.into_iter().chain(rejoin).chain(sweep).enumerate() {
        if *left == 0
            || Instant::now() >= end
            || (index >= initial.len() && (partial.is_none() || stalled >= 3))
        {
            break;
        }
        let policy = Policy {
            step,
            price,
            rails: index != 0,
        };
        stalled += 1;
        *left -= 1;
        let mut work = Work::default();
        let (mut trial, remaining, from) = if index < initial.len() {
            (source.clone(), keys.clone(), None)
        } else {
            partial.clone().ok_or("E_CARRIER missing partial")?
        };
        let result = attempt(
            b,
            &mut trial,
            links,
            &remaining,
            policy,
            &mut work,
            Scope::Capture(end),
        );
        let mut note = json!({"step_um":policy.step,"conflict_price":policy.price,"mutable_rails":policy.rails,"expanded":work.expanded,"steps":work.steps,"counts":work.counts,"accepted":false});
        if let Some(n) = from {
            note["continued_from"] = json!(n);
        }
        match result {
            Ok(open)
                if open.is_empty()
                    && Instant::now() < end
                    && (!planes || route::power_audit(b, &trial)?["ok"] == true) =>
            {
                note["accepted"] = json!(true);
                note["open"] = json!([]);
                v["ok"] = json!(true);
                v["missed"] = json!([]);
                v["open"] = json!([]);
                v["connected"] = json!(b.nets.len());
                v["routes"] = json!(trial);
                history.push(note);
                break;
            }
            Ok(open) => {
                if open.is_empty() {
                    note["reason"] = json!("deadline or power audit");
                } else if planes
                    && open.len() < keys.len()
                    && open.len() <= 2
                    && open.iter().all(|k| !fixed(b, k) && b.plane(k).is_none())
                    && trial != source
                    && partial.as_ref().is_none_or(|(last, stored, _)| {
                        open.len() <= stored.len() && trial != *last
                    })
                {
                    partial = Some((trial, open.clone(), Some(history.len())));
                    stalled = 0;
                }
                note["open"] = json!(open);
            }
            Err(e) => note["reason"] = json!(e),
        }
        history.push(note);
    }
    Ok(())
}

// Reuse the same displacement search on ordinary module assemblies.
// This path has no elapsed-time exit. Debit the remaining board nodes,
// including attempts discarded on a failed electrical or geometry check.
pub(in crate::hdi) fn modules(
    b: &Board,
    v: &mut Value,
    links: &Value,
    left: &mut usize,
    history: &mut Vec<Value>,
    deep: bool,
) -> Res<()> {
    if *left == 0
        || !matches!(b.n(), 2 | 4)
        || v["ok"] == true
        || !b.d.coupled.is_empty()
        || !b.d.pairs.is_empty()
        || !b.d.locked.is_empty()
        || !b.d.probes.is_empty()
        || !b.d.rules.width_um.is_empty()
        || !v["clock"].as_array().is_some_and(Vec::is_empty)
        || !v["bypass"]
            .as_array()
            .is_some_and(|rows| !rows.is_empty() && rows.iter().all(|x| x["ok"] == true))
    {
        return Ok(());
    }
    let keys: Vec<String> = parse(&v["open"])?;
    if keys.iter().any(|k| b.plane(k).is_some()) || !(1..=6).contains(&keys.len()) {
        return Ok(());
    }
    let source: Vec<Run> = parse(&v["routes"])?;
    if source.len() != b.nets.len()
        || source.iter().any(|r| {
            !r.width_um.is_empty() || r.lines.len() + r.vias.len() > 384 || r.probe.is_some()
        })
        || b.verify(&source)? != keys
        || check_bypass(b, &source, links).is_err()
    {
        return Ok(());
    }
    let quick = Policy {
        step: b.d.line + b.d.gap,
        price: 16,
        rails: false,
    };
    let balanced = Policy {
        step: 2 * b.d.grid,
        price: 32,
        rails: false,
    };
    let mut protected = Set::new();
    // Short early attempts may continue only when they found exactly
    // one new blocking net to preserve. Later, tree growth and boards
    // with reference planes can use the full three policies.
    let initial = *left;
    for policy in [
        balanced,
        quick,
        Policy {
            step: b.d.grid,
            price: 120,
            rails: true,
        },
    ] {
        let spent = initial - *left;
        if *left == 0 || (!deep && (spent >= 50000 || protected.len() < history.len())) {
            break;
        }
        let mut trial = source.clone();
        let mut work = Work::default();
        let limit = (*left).min(if deep {
            60000
        } else {
            25000.min(50000 - spent)
        });
        let mode = Scope::Modules(limit, &protected);
        let result = attempt(b, &mut trial, links, &keys, policy, &mut work, mode);
        *left = left
            .checked_sub(work.expanded)
            .ok_or("E_MODULE contour budget")?;
        let mut note = json!({"protected":protected,"start":keys,"step_um":policy.step,"conflict_price":policy.price,
            "mutable_rails":policy.rails,"limit":limit,"expanded":work.expanded,"counts":work.counts,"steps":work.steps,"accepted":false});
        match result {
            Ok(open) if open.is_empty() => {
                check_bypass(b, &trial, links)?;
                note["accepted"] = json!(true);
                note["open"] = json!([]);
                v["ok"] = json!(true);
                v["missed"] = json!([]);
                v["open"] = json!([]);
                v["connected"] = json!(b.nets.len());
                v["routes"] = json!(trial);
                history.push(note);
                break;
            }
            Ok(open) => {
                if open.len() == 1 && !keys.contains(&open[0]) {
                    protected.insert(open[0].clone());
                } else if !deep {
                    protected.clear();
                }
                note["open"] = json!(open);
            }
            Err(e) => note["reason"] = json!(e),
        }
        history.push(note);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    fn archived(name: &str) -> (Board, Value, Value) {
        let path = format!("output/composition-modules/joint/{name}/blocked.json");
        let mut report: Value = serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap();
        let d = &mut report["design"];
        let mut s = d["solution"].take();
        s.as_object_mut().unwrap().remove("history");
        let b = Board::compile(parse(&s["board"]).unwrap(), &library().unwrap()).unwrap();
        let mut links = d["bypass"].take();
        links
            .as_array_mut()
            .unwrap()
            .extend_from_slice(s["analog_limits"].as_array().unwrap());
        (b, s, links)
    }

    #[test]
    fn reconnects_disjoint_trees_without_borrowing_protected_copper() {
        for name in ["split80", "quad_two"] {
            let (b, mut s, links) = archived(name);
            let before: Vec<Run> = parse(&s["routes"]).unwrap();
            assert_eq!(b.verify(&before).unwrap().len(), 4);
            let mut log = vec![];
            let mut left = 2;
            repair(
                &b,
                &mut s,
                &links,
                &mut log,
                &mut left,
                Instant::now() + Duration::from_secs(120),
            )
            .unwrap();
            assert_eq!(log.len() + left, 2);
            assert_eq!(log.last().unwrap()["accepted"], true);
            for record in &log {
                let counts: Map<String, usize> = parse(&record["counts"]).unwrap();
                assert!(counts.values().all(|&n| n <= b.d.budget));
                let work: usize = counts.values().sum();
                assert_eq!(record["expanded"], work);
                assert!(work > 0 && work <= BOARD_SEARCH);
            }
            let runs: Vec<Run> = parse(&s["routes"]).unwrap();
            assert!(b.verify(&runs).unwrap().is_empty());
            assert_eq!(s["connected"], b.nets.len());
            check_links(&b, &runs, &links).unwrap();
            let paths = reserve(
                &b,
                &before,
                &links,
                log.last().unwrap()["mutable_rails"] == true,
                Scope::Capture(Instant::now()),
            )
            .unwrap();
            let mut unchanged = 0;
            for ((r, new), required) in before.iter().zip(&runs).zip(&paths) {
                assert_eq!(new.net, r.net);
                assert!(required.lines.iter().all(|l| new.lines.contains(l)));
                assert!(required.vias.iter().all(|v| new.vias.contains(v)));
                if fixed(&b, &r.net) {
                    assert!(r == new);
                }
                unchanged += usize::from(r == new);
            }
            assert!(unchanged > before.len() / 2);
        }
    }

    #[test]
    fn failed_negotiation_cannot_publish_an_incomplete_tree() {
        let (mut b, original, links) = archived("quad_two");
        let mut s = original.clone();
        let mut log = vec![];
        let mut left = 1;
        let end = Instant::now() + Duration::from_secs(120);
        repair(&b, &mut s, &links, &mut log, &mut left, Instant::now()).unwrap();
        b.d.locked.insert(b.d.ground.clone());
        repair(&b, &mut s, &links, &mut log, &mut left, end).unwrap();
        b.d.locked.clear();
        let mut broken = links.clone();
        broken[0][3] = json!(1);
        repair(&b, &mut s, &broken, &mut log, &mut left, end).unwrap();
        assert_eq!(s, original);
        assert!(log.is_empty());
        assert_eq!(left, 1);
        b.d.budget = 8;
        repair(&b, &mut s, &links, &mut log, &mut left, end).unwrap();
        assert_eq!(left, 0);
        assert_eq!(log.len(), 1);
        assert_eq!(log[0]["accepted"], false);
        assert!(log[0]["expanded"].as_u64().unwrap() > 0);
        assert_eq!(s, original);
    }
}
