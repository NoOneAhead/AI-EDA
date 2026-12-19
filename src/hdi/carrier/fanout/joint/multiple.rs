//! Bounded repair of several incomplete trees on two surface layers.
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

fn fixed(b: &Board, k: &str) -> bool {
    b.d.rules.priority.contains_key(k) || b.d.locked.contains(k) || b.d.probes.contains(k)
}

// Bypass bonds are laid before the rest of each tree. Find a sufficient
// immutable prefix by rechecking real top-layer paths, not by counting pins.
fn reserve(b: &Board, runs: &[Run], links: &Value, rails: bool) -> Res<Vec<Run>> {
    let mut keep = runs.to_vec();
    for (i, r) in runs.iter().enumerate() {
        let key = &r.net;
        if fixed(b, key) || (!rails && key != &b.d.ground && b.d.rules.width_um.contains_key(key)) {
            continue;
        }
        keep[i].vias.clear();
        keep[i].lines.clear();
        if check_links(b, &keep, links).is_ok() {
            continue;
        }
        let mut lo = 0usize;
        let mut hi = r.lines.len();
        while lo + 1 < hi {
            let m = (lo + hi) / 2;
            keep[i].lines = r.lines[..m].to_vec();
            if check_links(b, &keep, links).is_ok() {
                hi = m;
            } else {
                lo = m;
            }
        }
        keep[i].lines = r.lines[..hi].to_vec();
    }
    check_links(b, &keep, links)?;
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
    end: Instant,
) -> Res<Vec<String>> {
    let keep = reserve(b, runs, links, policy.rails)?;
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
        if work.steps.len() >= MAX_STEPS || work.expanded == BOARD_SEARCH || Instant::now() >= end {
            break;
        }
        let key = runs[i].net.clone();
        let prior = *work.counts.get(&key).unwrap_or(&0);
        let cap = (b.d.budget - prior).min(BOARD_SEARCH - work.expanded);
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
        } else {
            policy.step
        };
        let lattice = Lattice {
            step,
            occupied: Some((&full, policy.price)),
        };
        let result = reconnect(b, &mut w, &mut next, &mut left, lattice);
        let after = groups(b, &next).len();
        let used = cap - left;
        let mut marker = json!({"net":key,"start":start,"after":after,"used":used});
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
                    !fixed(b, &r.net) && !settled.contains(&j),
                    "reserved route changed",
                )?;
                displaced.push(r.net.clone());
                if !todo.contains(&j) && groups(b, r).len() > 1 {
                    todo.push_back(j);
                }
            }
        }
        check_links(b, runs, links)?;
        blocked.clear();
        settled.insert(i);
        marker["displaced"] = json!(displaced);
        work.steps.push(marker);
    }
    check_links(b, runs, links)?;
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
    if b.n() != 2
        || *left == 0
        || v["ok"] == true
        || !b.d.planes.is_empty()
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
    if !(2..=6).contains(&keys.len()) || keys.iter().any(|k| fixed(b, k)) {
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
    for policy in [
        Policy {
            step: 2 * b.d.grid,
            price: 32,
            rails: false,
        },
        Policy {
            step: b.d.line + 2 * b.d.gap,
            price: 160,
            rails: true,
        },
    ] {
        if *left == 0 || Instant::now() >= end {
            break;
        }
        *left -= 1;
        let mut work = Work::default();
        let mut trial = source.clone();
        let result = attempt(b, &mut trial, links, &keys, policy, &mut work, end);
        let mut note = json!({"step_um":policy.step,"conflict_price":policy.price,"mutable_rails":policy.rails,"expanded":work.expanded,"steps":work.steps,"counts":work.counts,"accepted":false});
        match result {
            Ok(open) if open.is_empty() && Instant::now() < end => {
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
            Ok(open) => note["open"] = json!(open),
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
