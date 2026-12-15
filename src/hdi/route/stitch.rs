//! Recover unassigned plane connections after fixed signal routing. Search on
//! the actual pad-origin lattice, recording every expanded site. Reuse through
//! holes and pads already tied to this plane before drilling new holes.
use super::*;
use std::collections::VecDeque;

fn escape(w: &World, p: &Pin, run: &Run, landed: &[usize], work: &mut usize) -> Option<Run> {
    let b = w.b;
    let net = &p.net;
    let l = p.l;
    let width = b.width(net);
    let step = (b.d.grid / 2).max(50);
    let mut parent = Map::from([(p.at, p.at)]);
    let mut queue = VecDeque::from([p.at]);
    let mut result = Run {
        net: net.clone(),
        ..Run::default()
    };
    while let Some(here) = queue.pop_front() {
        *work = work.checked_sub(1)?;
        let contact = Shape::circle(here, width);
        let shared = run
            .vias
            .iter()
            .any(|v| v.layers().contains(&l) && contact.touches(Shape::circle(v.at, v.pad(l))))
            || landed
                .iter()
                .map(|&i| &b.pins[i])
                .any(|n| n.l == l && contact.touches(n.shape()))
            || run
                .lines
                .iter()
                .any(|&(a, z, k)| k == l && contact.touches(Shape::stroke(a, z, width)));
        let via = b.via(here, None);
        if shared || w.drill(net, &via) {
            if !shared {
                result.vias.push(via);
            }
            let mut cur = here;
            while cur != p.at {
                let mut prev = parent[&cur];
                let delta = cur.minus(prev);
                while prev != p.at && prev.minus(parent[&prev]) == delta {
                    prev = parent[&prev];
                }
                result.lines.push((prev, cur, l));
                cur = prev;
            }
            if !result.lines.is_empty() || !result.vias.is_empty() {
                return Some(result);
            }
        }
        if p.at.taxicab(here) >= 7000 {
            continue;
        }
        for d in [
            Pt(step, 0),
            Pt(-step, 0),
            Pt(0, step),
            Pt(0, -step),
            Pt(step, step),
            Pt(step, -step),
            Pt(-step, step),
            Pt(-step, -step),
        ] {
            let z = here.plus(d);
            if !parent.contains_key(&z) && w.clear(net, Shape::stroke(here, z, width), l) {
                parent.insert(z, here);
                queue.push_back(z);
            }
        }
    }
    None
}

fn repair(b: &Board, runs: &mut Vec<Run>, remaining: &mut usize) -> Res<Vec<String>> {
    let mut open = b.verify(runs)?;
    for net in open.clone() {
        if b.plane(&net).is_none()
            || b.d.locked.contains(&net)
            || b.d.probes.contains(&net)
            || b.d.rules.power.is_some()
            || runs.iter().any(|r| r.net == net)
        {
            continue;
        }
        let mut w = replay(b, runs)?;
        let mut joined = Run {
            net: net.clone(),
            ..Run::default()
        };
        let mut landed = vec![];
        let mut order = b.nets[&net].clone();
        order.sort_by_key(|&i| b.pins[i].shape().lo);
        for i in order {
            let Some(s) = escape(&w, &b.pins[i], &joined, &landed, remaining) else {
                break;
            };
            if w.insert(&s).is_err() {
                break;
            }
            joined.vias.extend(s.vias);
            joined.lines.extend(s.lines);
            landed.push(i);
        }
        if landed.len() != b.nets[&net].len() {
            continue;
        }
        runs.push(joined);
        if let Ok(after) = b.verify(runs)
            && after.len() + 1 == open.len()
            && !after.contains(&net)
        {
            open = after;
        } else {
            runs.pop();
        }
    }
    Ok(open)
}

// Reopen only the affected plane first. When that fails, use a separate
// candidate with reserved power before signal escape, sharing one work limit.
pub(in crate::hdi) fn recover(
    b: &Board,
    runs: &mut Vec<Run>,
    remaining: &mut usize,
    log: &mut Value,
) -> Res<Vec<String>> {
    let start = *remaining;
    endpoints::bus::reconnect(b, runs, remaining)?;
    let mut open = repair(b, runs, remaining)?;
    log["direct_work"] = json!(start - *remaining);
    if open.is_empty() {
        return Ok(open);
    }
    let mut probes = vec![];
    for keep in ["free", "planes", "fanout", "signals"] {
        if *remaining == 0 {
            break;
        }
        let before = *remaining;
        let mut seed = runs
            .iter()
            .filter(|r| {
                let plane = b.plane(&r.net).is_some();
                match keep {
                    "signals" => !plane,
                    "fanout" => !plane && b.nets[&r.net].len() > 2,
                    "planes" => plane,
                    _ => false,
                }
            })
            .cloned()
            .collect::<Vec<_>>();
        let absent = repair(b, &mut seed, remaining)?;
        if absent.iter().any(|k| b.plane(k).is_some()) {
            probes.push(json!({"priority":keep,"expanded":before-*remaining,"plane_failure":true}));
            continue;
        }
        // Retain the committed fanout where it still fits. A failed insert
        // may have partially populated the occupancy index, so replay it.
        if keep != "free" {
            let mut world = replay(b, &seed)?;
            for r in runs.iter().filter(|r| b.plane(&r.net).is_none()) {
                if seed.iter().any(|v| v.net == r.net) {
                    continue;
                }
                if world.insert(r).is_ok() {
                    seed.push(r.clone());
                } else {
                    world = replay(b, &seed)?;
                }
            }
        }
        let reserve = (*remaining / 4).min(60000);
        let mut s = guided::solve(b, &seed, &Set::new(), "guided", Some(*remaining - reserve))?;
        *remaining = remaining
            .checked_sub(s.stats.expanded)
            .ok_or("E_BUDGET stitch")?;
        let gaps = b.verify(&s.runs)?;
        require(gaps == s.open, "replay mismatch")?;
        endpoints::bus::reconnect(b, &mut s.runs, remaining)?;
        let verified = b.verify(&s.runs)?;
        probes.push(json!({"priority":keep,"expanded":before-*remaining,"before_stitch":gaps,"open":verified}));
        if verified.len() < open.len() {
            *runs = s.runs;
            open = verified;
        }
        if open.is_empty() {
            break;
        }
    }
    log["reservations"] = json!(probes);
    Ok(open)
}
