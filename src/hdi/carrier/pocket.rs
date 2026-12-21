//! Narrow, enclosed slits in surface copper. Sample parallel strokes for
//! *seeds* only. Prove local enclosure by a conservative connected-cell
//! search; an unresolved opening cannot be treated as a closed pocket.
//! Independent final artwork review remains necessary.
use super::*;
pub(super) mod diagonal;

const MAX_PAIRS: usize = 150_000;
const MAX_VISITS: usize = 200_000;
const MAX_CELLS: usize = 4096;
const MAX_MOVES: usize = 128;
const MAX_EDITS: usize = 8;
const STEP: i32 = 4;
// A square cell of side STEP fits in a disc of radius 3 um.
const GUARD: i32 = 3;
pub(super) const LIMIT: f64 = 127.;
const ETCH: i32 = 15;

#[derive(Default, Serialize)]
struct Cost {
    pairs: usize,
    visits: usize,
    trials: usize,
    open_or_large: usize,
    rejected: Map<String, usize>,
    last_error: Option<String>,
}

impl Cost {
    fn reject(&mut self, k: &str) {
        *self.rejected.entry(k.to_owned()).or_default() += 1;
    }
}

#[derive(Clone, Serialize)]
struct Pocket {
    net: String,
    layer: usize,
    edges: [usize; 2],
    seed_um: Pt,
    gap_um: f64,
    cells: usize,
    diameter_bound_um: f64,
}

pub(super) fn full(s: Shape, pt: Pt) -> bool {
    if s.radius == 0 {
        return pt.0 >= s.lo.0 + GUARD
            && pt.0 <= s.hi.0 - GUARD
            && pt.1 >= s.lo.1 + GUARD
            && pt.1 <= s.hi.1 - GUARD;
    }
    s.radius >= GUARD
        && Shape {
            radius: s.radius - GUARD,
            ..s
        }
        .touches(Shape::circle(pt, 0))
}

fn covered(items: &[Shape], p: Pt) -> bool {
    let point = Shape::circle(p, 0);
    items.iter().any(|s| s.touches(point))
}

// Distance to each filled convex primitive is convex. The nearest copper
// is no farther than the mean distance to the two seed strokes. The mean
// over the whole square is bounded by its maximum at the four corners.
// Clamp signed clearance where a corner lies *inside* the swept copper.
fn corner_bound(strokes: [Shape; 2], p: Pt) -> f64 {
    let half = STEP / 2;
    let mut diameter = 0_f64;
    for dx in [-half, half] {
        for dy in [-half, half] {
            let vertex = Shape::circle(p.plus(Pt(dx, dy)), 0);
            let a = strokes[0].clearance(vertex).max(0.);
            let b = strokes[1].clearance(vertex).max(0.);
            diameter = diameter.max(a + b);
        }
    }
    // The 1 nm guard keeps equality on the unresolved side of LIMIT.
    diameter * 0.5 + 0.001
}

// Cells traversable unless *entirely* covered by one primitive. Using eight
// neighbours and allowing uncertain cells only enlarges reachable empty space.
// If the empty-space component cannot contain a 127 um disk even in this
// superset, it is a sound narrow-pocket witness. Bounds are in artwork space.
fn enclosed(
    items: &[Shape],
    seed: Pt,
    strokes: [Shape; 2],
    cost: &mut Cost,
) -> Res<Option<(usize, f64)>> {
    if covered(items, seed) {
        return Ok(None);
    }
    let mut stack = vec![seed];
    let mut seen = Set::from([seed]);
    let mut max_radius = 0_f64;
    while let Some(p) = stack.pop() {
        cost.visits += 1;
        require(cost.visits <= MAX_VISITS, "pocket flood budget")?;
        if items.iter().any(|&s| full(s, p)) {
            continue;
        }
        let dot = Shape::circle(p, 0);
        let distance = items
            .iter()
            .map(|s| s.clearance(dot))
            .fold(f64::INFINITY, f64::min);
        let mut bound = distance.max(0.) + f64::from(GUARD);
        if 2. * bound >= LIMIT && 2. * distance < LIMIT {
            bound = bound.min(corner_bound(strokes, p));
        }
        max_radius = max_radius.max(bound);
        if 2. * max_radius >= LIMIT || seen.len() > MAX_CELLS {
            cost.open_or_large += 1;
            return Ok(None);
        }
        for x in [-STEP, 0, STEP] {
            for y in [-STEP, 0, STEP] {
                let q = p.plus(Pt(x, y));
                if seen.insert(q) {
                    stack.push(q);
                }
            }
        }
    }
    Ok(Some((seen.len(), 2. * max_radius)))
}

fn unit(a: Pt, z: Pt) -> Pt {
    let d = z.minus(a);
    Pt(d.0.signum(), d.1.signum())
}

fn dot(p: Pt, t: Pt) -> i32 {
    p.0 * t.0 + p.1 * t.1
}

fn seeds(a: Shape, b: Shape) -> Vec<Pt> {
    let (p, q) = a.ends();
    let (u, v) = b.ends();
    let t = unit(p, q);
    if t != unit(u, v) || t == Pt(0, 0) {
        return vec![];
    }
    let lo = dot(p, t).max(dot(u, t));
    let hi = dot(q, t).min(dot(v, t));
    if lo >= hi {
        return vec![];
    }
    let normal = Pt(-t.1, t.0);
    let norm = f64::from(dot(t, t));
    let left = dot(p, normal);
    let right = dot(u, normal);
    let sign = f64::from((right - left).signum());
    let mid = (f64::from(left + right) + sign * f64::from(a.radius - b.radius) * norm.sqrt()) / 2.;
    let mut pts = vec![];
    // Include interior projections; sampling endpoints alone can miss a slit
    // closed at both ends. A missed seed is never evidence of manufacturability.
    for j in [4, 2, 6, 1, 3, 5, 7, 0, 8] {
        let s = f64::from(lo) + f64::from(hi - lo) * f64::from(j) / 8.;
        let coord =
            |x: i32, y: i32| ((s * f64::from(x) + mid * f64::from(y)) / norm).round() as i32;
        pts.push(Pt(coord(t.0, normal.0), coord(t.1, normal.1)));
    }
    pts
}

fn inspect(b: &Board, r: &Run, w: &World<'_>, cost: &mut Cost) -> Res<Vec<Pocket>> {
    let mut found = vec![];
    for layer in [1, b.n()] {
        let items: Vec<_> = w
            .marks
            .iter()
            .filter(|m| m.k == r.net && m.l == layer)
            .map(|m| m.s)
            .collect();
        let lines: Vec<_> = r
            .lines
            .iter()
            .enumerate()
            .filter(|(_, e)| e.2 == layer)
            .map(|(i, &(u, v, _))| (i, Shape::stroke(u, v, b.trace_width(r, i))))
            .collect();
        for (n, &(i, a)) in lines.iter().enumerate() {
            for &(j, z) in &lines[n + 1..] {
                cost.pairs += 1;
                require(cost.pairs <= MAX_PAIRS, "pocket pair budget")?;
                if !a.too_close(z, LIMIT as i32) || a.touches(z) {
                    continue;
                }
                let gap = a.clearance(z);
                for seed in seeds(a, z) {
                    if covered(&items, seed) {
                        continue;
                    }
                    if let Some((cells, bound)) = enclosed(&items, seed, [a, z], cost)? {
                        found.push(Pocket {
                            net: r.net.clone(),
                            layer,
                            edges: [i, j],
                            seed_um: seed,
                            gap_um: gap,
                            cells,
                            diameter_bound_um: bound,
                        });
                    }
                    break;
                }
            }
        }
    }
    Ok(found)
}

fn scan(b: &Board, runs: &[Run], cost: &mut Cost) -> Res<Vec<Pocket>> {
    let world = route::replay(b, runs)?;
    let mut found = vec![];
    for r in runs {
        found.extend(inspect(b, r, &world, cost)?);
    }
    Ok(found)
}

pub(super) fn movable(b: &Board, r: &Run, i: usize) -> bool {
    let (a, z, layer) = r.lines[i];
    let axis = Shape::stroke(a, z, 0);
    let interior = |p: Pt| p != a && p != z && axis.touches(Shape::circle(p, 0));
    !b.d.locked.contains(&r.net)
        && !b.d.pairs.iter().any(|(x, y, _)| *x == r.net || *y == r.net)
        && !b.d.coupled.iter().any(|pair| pair.nets.contains(&r.net))
        && !b.pins.iter().any(|p| p.net == r.net && interior(p.at))
        && !r.vias.iter().any(|v| interior(v.at))
        && !r.probe.is_some_and(|(p, _)| interior(p))
        && !r.lines.iter().enumerate().any(|(j, &(u, v, l))| {
            i != j
                && l == layer
                && (interior(u) || interior(v) || (a == u && z == v) || (a == v && z == u))
        })
}

pub(super) fn offset(a: Pt, z: Pt, d: i32, side: usize) -> Option<[Pt; 4]> {
    let t = unit(a, z);
    if d <= 0 || side > 1 {
        return None;
    }
    if t.0 * t.1 != 0 {
        if (a.0 - z.0).abs() <= d {
            return None;
        }
        let mut p = Pt(d * t.0, 0);
        let mut q = Pt(0, d * t.1);
        if side == 1 {
            std::mem::swap(&mut p, &mut q);
        }
        return Some([a, a.plus(p), z.minus(q), z]);
    }
    if a.taxicab(z) <= 2 * d {
        return None;
    }
    // Equal 45 degree transitions on a horizontal or vertical trace.
    let along = Pt(t.0 * d, t.1 * d);
    let sign = if side == 0 { 1 } else { -1 };
    let normal = Pt(-t.1 * d * sign, t.0 * d * sign);
    Some([
        a,
        a.plus(along).plus(normal),
        z.minus(along).plus(normal),
        z,
    ])
}

pub(super) fn edit(r: &Run, i: usize, path: [Pt; 4]) -> Run {
    let mut trial = r.clone();
    let layer = r.lines[i].2;
    trial.lines[i] = (path[0], path[1], layer);
    for pair in path[1..].windows(2) {
        if let Some(&width) = r.width_um.get(&i) {
            trial.width_um.insert(trial.lines.len(), width);
        }
        trial.lines.push((pair[0], pair[1], layer));
    }
    trial
}

pub(super) fn safe(b: &Board, runs: &[Run], bypass: &Value) -> Res<()> {
    require(b.verify(runs)?.is_empty(), "pocket open net")?;
    check_links(b, runs, bypass)?;
    require(
        route::power_audit(b, runs)?["ok"] == true,
        "pocket power audit",
    )?;
    Ok(())
}

fn attempt(
    b: &Board,
    runs: &mut [Run],
    bypass: &Value,
    pending: &[Pocket],
    cost: &mut Cost,
) -> Res<Option<Value>> {
    let step = (b.d.grid / 5).max(1);
    for defect in pending {
        let idx = runs
            .iter()
            .position(|r| r.net == defect.net)
            .ok_or("E_POCKET run")?;
        if runs[idx].lines.len() > 878 {
            cost.reject("trace_limit");
            continue;
        }
        // Try constant-width offsets before increasing copper at nearby
        // apertures. If endpoints constrain the path, try widening next.
        for d in (step..=500).step_by(step as usize) {
            for &i in &defect.edges {
                if !movable(b, &runs[idx], i) {
                    continue;
                }
                let (a, z, layer) = runs[idx].lines[i];
                let w = b.trace_width(&runs[idx], i);
                let gain = if a.0 != z.0 && a.1 != z.1 {
                    f64::from(d) / std::f64::consts::SQRT_2
                } else {
                    f64::from(d)
                };
                if gain < defect.gap_um + 2. * f64::from(ETCH) {
                    continue;
                }
                for side in 0..2 {
                    let Some(path) = offset(a, z, d, side) else {
                        continue;
                    };
                    if w <= 2 * ETCH
                        || !Shape::stroke(path[1], path[2], w - 2 * ETCH)
                            .touches(Shape::circle(defect.seed_um, 0))
                    {
                        continue;
                    }
                    require(cost.trials < MAX_MOVES, "pocket move budget")?;
                    cost.trials += 1;
                    let original = edit(&runs[idx], i, path);
                    let old = std::mem::replace(&mut runs[idx], original);
                    if let Err(e) = safe(b, runs, bypass) {
                        cost.reject("native_check");
                        cost.last_error = Some(e);
                        runs[idx] = old;
                        continue;
                    }
                    let next = scan(b, runs, cost)?;
                    if next.len() < pending.len()
                        && seams::clear(b, &runs[idx])
                        && next.iter().all(|p| {
                            pending.iter().any(|q| {
                                p.net == q.net
                                    && p.edges == q.edges
                                    && p.layer == q.layer
                                    && p.seed_um == q.seed_um
                            })
                        })
                    {
                        return Ok(Some(json!({"net":defect.net,"layer":layer,
                            "edge":i,"axis":side,"offset_um":d,"width_um":w,"path":path,
                            "added_length_um":runs[idx].length()-old.length()})));
                    }
                    cost.reject("unresolved_or_new_slot");
                    runs[idx] = old;
                }
            }
        }
        let max =
            b.d.rules
                .power
                .as_ref()
                .and_then(|p| p["spread_max_um"].as_i64())
                .and_then(|v| i32::try_from(v).ok())
                .unwrap_or(0);
        if max > 0
            && !b.d.locked.contains(&defect.net)
            && !b
                .d
                .pairs
                .iter()
                .any(|(a, z, _)| a == &defect.net || z == &defect.net)
            && !b
                .d
                .coupled
                .iter()
                .any(|pair| pair.nets.contains(&defect.net))
        {
            let [i, j] = defect.edges;
            let widths = [b.trace_width(&runs[idx], i), b.trace_width(&runs[idx], j)];
            let extra = defect.gap_um.ceil() as i32 + 2 * ETCH;
            for share in [extra / 2, extra - extra / 2, 0, extra] {
                let sizes = [widths[0] + 2 * share, widths[1] + 2 * (extra - share)];
                if sizes.iter().any(|&v| v > max) {
                    continue;
                }
                require(cost.trials < MAX_MOVES, "pocket move budget")?;
                cost.trials += 1;
                let old = runs[idx].width_um.clone();
                for (k, w) in [(i, sizes[0]), (j, sizes[1])] {
                    if w != b.trace_width(&runs[idx], k) {
                        runs[idx].width_um.insert(k, w);
                    }
                }
                match safe(b, runs, bypass) {
                    Ok(()) => {
                        let next = scan(b, runs, cost)?;
                        if next.len() < pending.len()
                            && seams::clear(b, &runs[idx])
                            && next.iter().all(|f| {
                                pending.iter().any(|g| {
                                    g.net == f.net
                                        && g.edges == f.edges
                                        && g.layer == f.layer
                                        && g.seed_um == f.seed_um
                                })
                            })
                        {
                            return Ok(Some(
                                json!({"method":"widen","net":defect.net,"edges":defect.edges,
                                "from":widths,"to":sizes,"layer":defect.layer,"added_length_um":0}),
                            ));
                        }
                        cost.reject("remaining_gap");
                    }
                    Err(e) => {
                        cost.reject("spread");
                        cost.last_error = Some(e);
                    }
                }
                runs[idx].width_um = old;
            }
        }
    }
    Ok(None)
}

pub(super) fn repair(b: &Board, runs: &mut [Run], bypass: &Value) -> V {
    safe(b, runs, bypass)?;
    let mut work = runs.to_vec();
    let mut cost = Cost::default();
    let mut actions = vec![];
    let mut reason = None;
    let mut initial = vec![];
    let result = (|| -> Res<()> {
        initial = scan(b, &work, &mut cost)?;
        let mut pending = initial.clone();
        while !pending.is_empty() {
            require(actions.len() < MAX_EDITS, "pocket edit budget")?;
            let change = attempt(b, &mut work, bypass, &pending, &mut cost)?
                .ok_or("E_POCKET no legal local shift")?;
            actions.push(change);
            pending = scan(b, &work, &mut cost)?;
        }
        safe(b, &work, bypass)
    })();
    if let Err(e) = result {
        reason = Some(e);
    }
    let changed = reason.is_none() && !actions.is_empty();
    if changed {
        runs.clone_from_slice(&work);
    }
    Ok(
        json!({"changed":changed,"resolved":reason.is_none(),"initial":initial,
        "actions":actions,"reason":reason,"cost":cost,
        "status":if changed{"candidate_requires_cold_review"}else{"baseline_retained"},
        "scope":"Bounded parallel slit detector on routed surface copper. Local 15 um erosion allowance for ranking only. Verify CAM independently; rerun electrical, thermal and test cases."}),
    )
}

#[cfg(test)]
mod tests;
