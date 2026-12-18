//! Adjust complete timing groups within the remaining routing budget.
use super::*;

// Last resort on a physically valid yet unproductive retune. The rounded
// interval is a search hint only. The acceptance gate uses observed f64 pairs.
fn interval(center: i64, limit: i64) -> (i64, i64) {
    let drift = (limit - 2).max(0);
    (center - drift, center + drift)
}

fn elbow(a: Pt, p: Pt, z: Pt, cap: i32) -> Option<(Pt, Pt)> {
    let u = direction(a.minus(p));
    let v = direction(z.minus(p));
    if cap <= 0
        || u.0.abs() + u.1.abs() != 1
        || v.0.abs() + v.1.abs() != 1
        || u.0 == 0 && v.0 == 0
        || u.1 == 0 && v.1 == 0
    {
        return None;
    }
    let arm = cap.min(p.taxicab(a)).min(p.taxicab(z));
    let point = |d: Pt| p.plus(Pt(arm * d.0, arm * d.1));
    Some((point(u), point(v)))
}

// One sweep, never move barrels or the endpoints. Charge before each physical
// proposal, including unsuccessful ones. The input is a uniform two-pin route.
fn compact(w: &World, r: &Run, m: &mut Meter, lo: i64, hi: i64) -> Option<Run> {
    let b = w.b;
    let mut path = r.clone();
    let mut n = length(b, r).ok()?;
    for i in (0..path.lines.len().saturating_sub(1)).rev() {
        if n <= hi || m.left(&r.net) == 0 {
            break;
        }
        let (a, p, l) = path.lines[i];
        let (q, z, h) = path.lines[i + 1];
        if p != q || l != h || r.vias.iter().any(|v| v.at == p) {
            continue;
        }
        let limit = (((n - lo) as f64) / (2.0 - std::f64::consts::SQRT_2)) as i32;
        let arm = limit.min(p.taxicab(a)).min(p.taxicab(z));
        for size in [arm, 3 * arm / 4, arm / 2, arm / 4] {
            if size < b.d.line || m.left(&r.net) == 0 {
                break;
            }
            let Some((x, y)) = elbow(a, p, z, size) else {
                break;
            };
            m.spend(&r.net, 1);
            let edge = Shape::stroke(x, y, b.d.line);
            let conflict = path.lines.iter().enumerate().any(|(j, &(u, v, k))| {
                if k != l || j == i || j == i + 1 {
                    return false;
                }
                let meets = (x == a && [u, v].contains(&a)) || (y == z && [u, v].contains(&z));
                if meets {
                    let (joint, next) = if [u, v].contains(&x) { (x, y) } else { (y, x) };
                    let back = if joint == u { v } else { u };
                    let d = direction(next.minus(joint));
                    let f = direction(back.minus(joint));
                    return d.0 * f.0 + d.1 * f.1 > 0;
                }
                edge.too_close(Shape::stroke(u, v, b.d.line), b.spacing(&r.net))
            });
            if conflict
                || !w.clear(&r.net, edge, l)
                || r.vias.iter().any(|v| {
                    v.at != x
                        && v.at != y
                        && edge.too_close(Shape::circle(v.at, v.land), b.spacing(&r.net))
                })
            {
                continue;
            }
            let mut changed = path.clone();
            changed.lines.splice(
                i..i + 2,
                [(a, x, l), (x, y, l), (y, z, l)]
                    .into_iter()
                    .filter(|(u, v, _)| u != v),
            );
            if let Ok(size) = length(b, &changed)
                && (lo..n).contains(&size)
            {
                n = size;
                path = changed;
                break;
            }
        }
    }
    if n > hi {
        return restop(w, &path, m, lo, hi);
    }
    (path != *r).then_some(path)
}

pub(super) fn balance(
    b: &Board,
    m: &mut Meter,
    runs: &mut [Run],
    ids: &Map<String, usize>,
    candidates: &[(Reverse<i64>, usize, usize, i64)],
    baseline: &crate::hdi::board::RouteChecks,
) -> Res<Vec<Value>> {
    let mut moves = vec![];
    let was_failed = baseline.failed.iter().map(|p| p.0).collect::<Set<_>>();
    let mut limits = Map::new();
    for (edge, (a, z, t)) in b.d.pairs.iter().enumerate() {
        let (Some(&i), Some(&j)) = (ids.get(a), ids.get(z)) else {
            continue;
        };
        if baseline.disconnected.contains(a) || baseline.disconnected.contains(z) {
            continue;
        }
        for key in [(i, j), (j, i)] {
            limits.insert(key, (i64::from(*t), !was_failed.contains(&edge)));
        }
    }
    for anchor in candidates.iter().map(|p| p.2).collect::<Set<_>>() {
        let group = candidates
            .iter()
            .filter(|p| p.2 == anchor)
            .map(|p| p.1)
            .chain([anchor])
            .collect::<Set<_>>();
        let mut lengths = Map::new();
        for &i in &group {
            lengths.insert(i, length(b, &runs[i])?);
        }
        // Select an existing physical centre that can itself become strict.
        // Missing edges do not manufacture a matching requirement.
        let mut pivots = vec![];
        for &pivot in &group {
            let mut worst = 0;
            let mut sum = 0;
            for &i in &group {
                if let Some(&(limit, _)) = limits.get(&(pivot, i)) {
                    let amount =
                        ((lengths[&i] - lengths[&pivot]).abs() - (limit - 2).max(0)).max(0);
                    worst = worst.max(amount);
                    sum += amount;
                }
            }
            pivots.push((worst, sum, pivot));
        }
        let Some((_, _, pivot)) = pivots.into_iter().min() else {
            continue;
        };
        for &i in &group {
            if i == anchor || i == pivot || m.left(&runs[i].net) == 0 {
                continue;
            }
            let Some(&(limit, _)) = limits.get(&(pivot, i)) else {
                continue;
            };
            let (mut lo, mut hi) = interval(lengths[&pivot], limit);
            for &peer in &group {
                if let Some(&(t, true)) = limits.get(&(i, peer)) {
                    let (a, z) = interval(lengths[&peer], t);
                    lo = lo.max(a);
                    hi = hi.min(z);
                }
            }
            let n = lengths[&i];
            if lo > hi || (lo..=hi).contains(&n) {
                continue;
            }
            let mut world = World::new(b)?;
            for (j, r) in runs.iter().enumerate() {
                if j != i {
                    world.insert(r)?;
                }
            }
            let aim = lo + (hi - lo) / 2;
            let candidate = if n < lo {
                tune::one(&world, &runs[i], m, aim - n, aim - lo)
            } else {
                compact(&world, &runs[i], m, lo, hi)
            };
            if let Some(r) = candidate
                && let Ok(size) = length(b, &r)
                && (lo..=hi).contains(&size)
                && world.insert(&r).is_ok()
            {
                moves.push(
                    json!({"pivot":runs[pivot].net,"net":runs[i].net,"bounds_um":[lo,hi],
                      "before_um":n,"after_um":size,
                      "unused_barrel_um":[b.flight(&runs[i])?.stub_um,b.flight(&r)?.stub_um]}),
                );
                lengths.insert(i, size);
                runs[i] = r;
            }
        }
    }
    Ok(moves)
}

#[test]
fn joint_timing_only_clips_orthogonal_turns() {
    let (a, p, z) = (Pt(0, 0), Pt(500, 0), Pt(500, 300));
    assert_eq!(elbow(a, p, z, 200), Some((Pt(300, 0), Pt(500, 200))));
    assert_eq!(elbow(a, p, z, 500), Some((Pt(200, 0), z)));
    assert!(elbow(a, p, Pt(750, 0), 200).is_none());
    assert!(elbow(a, p, Pt(750, 250), 200).is_none());
    assert!(elbow(a, p, z, 0).is_none());
    assert_eq!(interval(700, 50), (652, 748));
    assert_eq!(interval(700, 1), (700, 700));
}

// Whole planar components, independent of segment order and direction.
// Both ends must be through barrels and no barrel can leave along the middle.
pub(super) fn sections(lines: &[(Pt, Pt, usize)], holes: &Set<Pt>) -> Vec<Vec<usize>> {
    let mut links = Map::<_, Vec<_>>::new();
    for (i, &(a, z, l)) in lines.iter().enumerate() {
        for p in [a, z] {
            links.entry((p, l)).or_default().push(i);
        }
    }
    let mut seen = Set::new();
    let mut result = vec![];
    for i in 0..lines.len() {
        if !seen.insert(i) {
            continue;
        }
        let mut todo = vec![i];
        let mut chain = vec![];
        let mut ends = 0;
        let mut valid = true;
        while let Some(j) = todo.pop() {
            chain.push(j);
            let (a, z, l) = lines[j];
            for p in [a, z] {
                let adj = &links[&(p, l)];
                match adj.len() {
                    1 if holes.contains(&p) => ends += 1,
                    2 if !holes.contains(&p) => {}
                    _ => valid = false,
                }
                todo.extend(adj.iter().copied().filter(|x| seen.insert(*x)));
            }
        }
        if valid && ends == 2 {
            result.push(chain);
        }
    }
    result
}

// If the in-plane edits alone are insufficient, try a different stop on
// existing, fully plated through holes. Keep the two barrels and XY intact.
// A shorter used wall increases unused barrel. Do not infer SI from length.
fn restop(w: &World, r: &Run, m: &mut Meter, lo: i64, hi: i64) -> Option<Run> {
    let b = w.b;
    if r.vias.len() < 2
        || r.vias.iter().any(|v| {
            v.drill != crate::hdi::stack::Drill::Through
                || v.first != 1
                || v.last != b.n()
                || v.vip
                || v.filled
                || v.capped
                || v.backdrill.is_some()
                || !v.nfp.is_empty()
        })
    {
        return None;
    }
    let holes = r.vias.iter().map(|v| v.at).collect::<Set<_>>();
    let guard = b.spacing(&r.net);
    let mut best = None;
    let mut best_stub = f64::INFINITY;
    for section in sections(&r.lines, &holes) {
        for layer in 1..=b.n() {
            if layer == r.lines[section[0]].2
                || b.d.planes.contains_key(&layer)
                || m.layers
                    .as_ref()
                    .is_some_and(|allowed| !allowed.contains(&layer))
                || section.len() > m.left(&r.net)
            {
                continue;
            }
            m.spend(&r.net, section.len());
            if !section.iter().all(|&j| {
                let (a, z, _) = r.lines[j];
                let s = Shape::stroke(a, z, b.d.line);
                w.clear(&r.net, s, layer)
                    && !r.lines.iter().any(|&(p, q, l)| {
                        l == layer && s.too_close(Shape::stroke(p, q, b.d.line), guard)
                    })
                    && !r.vias.iter().any(|v| {
                        v.at != a && v.at != z && s.too_close(Shape::circle(v.at, v.land), guard)
                    })
            }) {
                continue;
            }
            let mut candidate = r.clone();
            for &j in &section {
                candidate.lines[j].2 = layer;
            }
            if let Ok(flight) = b.flight(&candidate)
                && (lo..=hi).contains(&(flight.total().round() as i64))
                && flight.stub_um < best_stub
            {
                best_stub = flight.stub_um;
                best = Some(candidate);
            }
        }
    }
    best
}

#[test]
fn restop_preserves_ends_and_skips_branches() {
    let [a, p, z, t] = [Pt(100, 100), Pt(200, 100), Pt(300, 200), Pt(200, 200)];
    let holes = Set::from([a, z]);
    let mut edges = vec![(z, p, 2), (a, t, 1), (a, p, 2)];
    assert_eq!(sections(&edges, &holes), [vec![0, 2]]);
    assert!(sections(&edges, &Set::from([a, p, z])).is_empty());
    edges.push((t, p, 2));
    assert!(sections(&edges, &holes).is_empty());
    assert_eq!(sections(&[(z, a, 3)], &holes), [vec![0]]);
    assert!(sections(&[(a, t, 2), (t, p, 2)], &holes).is_empty());
}
