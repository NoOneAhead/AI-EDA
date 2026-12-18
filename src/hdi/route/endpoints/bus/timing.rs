//! Transactional recovery of connected buses with failed length constraints.
use super::*;

mod balance;
mod relief;
use balance::balance;
pub(super) use relief::relieve;

// Compare the complete, unrounded board checks. A disappearing path is not
// a length improvement. No previously passing edge may become a violation.
fn preserves(
    before: &crate::hdi::board::RouteChecks,
    after: &crate::hdi::board::RouteChecks,
) -> bool {
    if before.disconnected != after.disconnected || before.tested != after.tested {
        return false;
    }
    let old = before.failed.iter().copied().collect::<Map<_, _>>();
    if old.len() != before.failed.len()
        || after.failed.iter().map(|e| e.0).collect::<Set<_>>().len() != after.failed.len()
    {
        return false;
    }
    let mut better = after.failed.len() < old.len();
    for &(edge, value) in &after.failed {
        let Some(&prior) = old.get(&edge) else {
            return false;
        };
        if value > prior + 1e-8 {
            return false;
        }
        better |= value + 1e-8 < prior;
    }
    better
}

// Last pass only. All real power routes and captured pairs are already
// present. Do not rebuild stale fan reservations, release donors or transfer
// fuel. Work spent on proposals survives rollback.
pub(super) fn retune(
    b: &Board,
    m: &mut Meter,
    runs: &mut Vec<Run>,
    open: &mut Vec<String>,
    reserved: &Set<String>,
    history: &mut Vec<Value>,
) -> Res<()> {
    use crate::hdi::board::RouteChecks;
    let mut proof = RouteChecks::default();
    require(
        b.verify_observed(runs, Some(&mut proof))? == *open,
        "stale timing snapshot",
    )?;
    if proof.failed.is_empty() {
        return Ok(());
    }
    let indices = runs
        .iter()
        .enumerate()
        .map(|(i, r)| (r.net.clone(), i))
        .collect::<Map<_, _>>();
    let mut candidates = Vec::new();
    for (a, z, bound) in &b.d.pairs {
        let (k, reference) = match (reserved.contains(a), reserved.contains(z)) {
            (true, false) => (z, a),
            (false, true) => (a, z),
            _ => continue,
        };
        let (Some(&i), Some(&j)) = (indices.get(k), indices.get(reference)) else {
            continue;
        };
        if !open.contains(k)
            || [k, reference]
                .iter()
                .any(|name| proof.disconnected.contains(*name) || b.nets[*name].len() != 2)
            || !runs[i].width_um.is_empty()
            || b.width(k) != b.d.line
            || b.d.rules.width_um.contains_key(k)
        {
            continue;
        }
        let size = length(b, &runs[i])?;
        let anchor = length(b, &runs[j])?;
        let t = i64::from(*bound);
        if (size - anchor).abs() > t {
            candidates.push((Reverse((size - anchor).abs() - t), i, j, t));
        }
    }
    candidates.sort_unstable();
    // Batch the moving ends of previously met rules. In particular, two
    // short neighbours may both need delay, but moving either one alone
    // could lose their existing match.
    if candidates.is_empty() {
        return Ok(());
    }
    let baseline_runs = runs.clone();
    let baseline_open = open.clone();
    let initial_work = m.work;
    let mut parked = Map::new();
    let mut done = Set::new();
    for &(_, seed, _, _) in &candidates {
        if m.work >= m.cap || done.contains(&seed) {
            continue;
        }
        let mut group = Set::from([seed]);
        loop {
            let prior = group.len();
            for (id, (a, z, _)) in b.d.pairs.iter().enumerate() {
                let (Some(&i), Some(&j)) = (indices.get(a), indices.get(z)) else {
                    continue;
                };
                if (group.contains(&i) || group.contains(&j))
                    && !proof.failed.iter().any(|&(edge, _)| edge == id)
                {
                    for index in [i, j] {
                        if candidates.iter().any(|&(_, x, _, _)| x == index)
                            && !done.contains(&index)
                        {
                            group.insert(index);
                        }
                    }
                }
            }
            if group.len() == prior {
                break;
            }
        }
        done.extend(group.iter().copied());
        let initial = m.work;
        let mut trial = runs.clone();
        let mut moved = vec![];
        for &(_, i, j, tol) in &candidates {
            let k = &runs[i].net;
            if !group.contains(&i) || m.left(k) == 0 || trial[i] != runs[i] {
                continue;
            }
            let target = length(b, &runs[j])?;
            let old = length(b, &runs[i])?;
            let mut w = World::new(b)?;
            for (n, r) in trial.iter().enumerate() {
                if n != i {
                    w.insert(r)?;
                }
            }
            let Some(mut path) = (if old > target + tol {
                let ids = &b.nets[k];
                narrow(&w, &b.pins[ids[0]], &b.pins[ids[1]], m, target, tol)
            } else {
                Some(runs[i].clone())
            }) else {
                continue;
            };
            let Ok(mut now) = length(b, &path) else {
                continue;
            };
            if now + tol < target {
                // A newly shortened path may now fit a small legal delay cell.
                if let Some(grown) = tune::one(&w, &path, m, target - now, (tol - 2).max(0))
                    && let Ok(size) = length(b, &grown)
                {
                    path = grown;
                    now = size;
                }
            }
            if now.abs_diff(target) < old.abs_diff(target)
                && m.layers
                    .as_ref()
                    .is_none_or(|layers| path.lines.iter().all(|seg| layers.contains(&seg.2)))
                && w.insert(&path).is_ok()
            {
                moved.push(
                    json!({"net":k, "before_um":old, "after_um":now, "reference":runs[j].net}),
                );
                trial[i] = path;
            }
        }
        let mut check = RouteChecks::default();
        let result = if moved.is_empty() {
            Err("no_closer_path".to_string())
        } else {
            b.verify_observed(&trial, Some(&mut check))
        };
        let rejection = match &result {
            Err(reason) => Some(reason.as_str()),
            Ok(missing) if missing.iter().any(|k| !open.contains(k)) => Some("lost_strict_net"),
            Ok(_) if !preserves(&proof, &check) => Some("no_pareto_gain"),
            Ok(_) => None,
        };
        let adopt = rejection.is_none();
        history.push(json!({"local_timing":runs[seed].net, "changed":moved, "provisional":adopt,
            "failed_before":proof.failed.len(),"failed_after":result.as_ref().ok().map(|_| check.failed.len()),
            "cost":m.work-initial,"expanded":m.work,"rejection":rejection}));
        if adopt {
            *runs = trial;
            *open = result?;
            proof = check;
        } else if result.is_ok() {
            // A clean proposal may have been rejected for a lost timing edge.
            // Retain it only for the final joint, strictly checked transaction.
            for i in group {
                if trial[i] != runs[i] {
                    parked.insert(i, trial[i].clone());
                }
            }
        }
    }
    if !strict_gain(&baseline_open, open) && m.work < m.cap {
        let mut trial = runs.clone();
        for (&i, r) in &parked {
            trial[i] = r.clone();
        }
        let initial = m.work;
        let mut original = RouteChecks::default();
        b.verify_observed(&baseline_runs, Some(&mut original))?;
        let mut check = RouteChecks::default();
        let mut moves = Vec::new();
        let result = b.verify(&trial).and_then(|_| {
            moves = balance(b, m, &mut trial, &indices, &candidates, &original)?;
            b.verify_observed(&trial, Some(&mut check))
        });
        let reason = match &result {
            Err(why) => Some(why.as_str()),
            Ok(next) if !strict_gain(&baseline_open, next) => Some("no_strict_net_gain"),
            Ok(_) if !preserves(&original, &check) => Some("lost_constraint"),
            Ok(_) => None,
        };
        let commit = reason.is_none();
        history.push(
            json!({"balance":true,"adopted":commit,"cost":m.work-initial,
            "expanded":m.work,"rejection":reason,"adjusted":moves,
            "revisited":parked.values().map(|r|&r.net).collect::<Vec<_>>(),
            "failed_before":original.failed.len(),
            "failed_after":result.as_ref().ok().map(|_|check.failed.len()),
            "trial_open":result.as_ref().ok().map(Vec::len)}),
        );
        if commit {
            *runs = trial;
            *open = result?;
        }
    }
    let adopt = strict_gain(&baseline_open, open);
    history.push(
        json!({"retune":true,"start_open":baseline_open.len(),"trial_open":open.len(),
        "adopted":adopt, "spent_in_rounds":m.work-initial_work,"expanded":m.work}),
    );
    if !adopt {
        *runs = baseline_runs;
        *open = baseline_open;
    }
    Ok(())
}

fn strict_gain(old: &[String], trial: &[String]) -> bool {
    trial.len() < old.len() && trial.iter().all(|k| old.contains(k))
}

#[test]
fn retune_requires_net_gain() {
    let old = vec![String::from("a"), String::from("b")];
    assert!(strict_gain(&old, &old[..1]));
    assert!(!strict_gain(&old, &old));
    assert!(!strict_gain(&old, &[String::from("c")]));
}

#[test]
fn partial_timing_preserves_all_previous_edges() {
    use crate::hdi::board::RouteChecks;
    let before = RouteChecks {
        tested: 4,
        failed: vec![(0, 910.), (2, 800.)],
        ..Default::default()
    };
    let mut after = RouteChecks {
        tested: 4,
        failed: vec![(0, 900.)],
        ..Default::default()
    };
    assert!(preserves(&before, &after));
    after.failed.push((0, 800.));
    assert!(!preserves(&before, &after));
    after.failed.pop();
    after.failed[0] = (1, 700.);
    assert!(!preserves(&before, &after));
    after.failed[0] = (0, 919.);
    assert!(!preserves(&before, &after));
    after.failed.clear();
    after.tested -= 1;
    assert!(!preserves(&before, &after));
    after.tested += 1;
    after.disconnected.insert("supply".into());
    assert!(!preserves(&before, &after));
    assert!(!preserves(&before, &before));
}

// Sub-grid apertures are suggestions only. Every arc and barrel still goes
// through the same occupancy, clearances, and global clocked-pair review.
fn mids(
    at: i32,
    step: i32,
    wire: i32,
    coarse: &[i32],
    limits: impl Iterator<Item = (i32, i32)>,
) -> Vec<i32> {
    let (lower, upper): (Set<_>, Set<_>) = limits.unzip();
    let mut mids = Set::new();
    for x in lower {
        let Some(&y) = upper.range(x..x + wire).next() else {
            continue;
        };
        let mid = x + (y - x) / 2;
        if (mid - at).abs() <= 4 * step && !coarse.iter().any(|p| (x..=y).contains(p)) {
            mids.insert(((mid - at).abs(), mid));
        }
    }
    mids.into_iter().take(4).map(|(_, v)| v).collect()
}

pub(super) fn refine(
    w: &World,
    a: &Pin,
    z: &Pin,
    mut axes: (Vec<i32>, Vec<i32>),
    step: i32,
) -> (Vec<i32>, Vec<i32>) {
    let half = step / 2;
    let line = w.b.d.line;
    for (axis, project) in [
        (&mut axes.0, (|p: Pt| p.0) as fn(Pt) -> i32),
        (&mut axes.1, (|p: Pt| p.1) as fn(Pt) -> i32),
    ] {
        let mut extra = vec![];
        for p in [a, z] {
            let origin = project(p.at);
            let limits = w
                .near(p.shape(), p.l, 4 * step)
                .filter(|(_, mark)| mark.k != p.net)
                .map(|(_, mark)| {
                    let g =
                        mark.s.radius + line / 2 + w.b.spacing(&p.net).max(w.b.spacing(&mark.k));
                    (project(mark.s.hi) + g, project(mark.s.lo) - g)
                });
            for mid in mids(origin, step, line, axis, limits) {
                for i in -3..=3 {
                    extra.push(mid + i * half);
                }
            }
            for i in -4..4 {
                extra.push(origin + i * step + half);
            }
        }
        axis.extend(extra);
        axis.sort_unstable();
        axis.dedup();
    }
    axes
}

fn narrow(w: &World, p: &Pin, q: &Pin, m: &mut Meter, target: i64, tol: i64) -> Option<Run> {
    let layers = (1..=w.b.n())
        .filter(|l| {
            !w.b.d.planes.contains_key(l) && m.layers.as_ref().is_none_or(|v| v.contains(l))
        })
        .collect::<Vec<_>>();
    let mut best = None;
    let mut error = i64::MAX;
    for (a, z) in [(p, q), (q, p)] {
        if m.left(&p.net) == 0 {
            break;
        }
        if let Some(r) = cluster::search_grid(
            w,
            &p.net,
            [a.at, z.at],
            &layers,
            m,
            Some((a.l, z.l)),
            Some(cluster::Grid::Terminals([p, q])),
        ) && let Ok(size) = length(w.b, &r)
        {
            let delta = (size - target).abs();
            if delta <= tol {
                return Some(r);
            }
            if delta < error {
                error = delta;
                best = Some(r);
            }
        }
    }
    best
}

#[test]
fn off_grid_slot_must_be_real_and_local() {
    let coarse = [-500, 0, 500];
    let lanes = |x, y| mids(0, 500, 100, &coarse, [(x, -1000), (1000, y)].into_iter());
    assert_eq!(lanes(200, 227), vec![213]);
    assert!(lanes(228, 227).is_empty());
    assert!(lanes(488, 511).is_empty());
    assert!(lanes(3000, 3030).is_empty());
}
