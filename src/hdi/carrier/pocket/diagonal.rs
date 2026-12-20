//! Optional width-only repair of small cavities between an oblique stroke and
//! an axial side. The search is bounded and incomplete. An independent copper
//! union, process, probe and electrical review is still required on every result.
use super::*;
use std::f64::consts::{FRAC_1_SQRT_2, FRAC_PI_4, SQRT_2};

// A boundary line is clipped to the straight part of each capsule. Never
// interpret a round endpoint or a via as a rectangular copper corner.
fn seeds_at(diag: Shape, ax: Shape) -> Vec<Pt> {
    if diag.diagonal == 0 || ax.diagonal != 0 || ax.lo == ax.hi || !diag.touches(ax) {
        return Vec::new();
    }
    let (start, end) = diag.ends();
    let (x, y) = (f64::from(start.0), f64::from(start.1));
    let d = f64::from(diag.diagonal);
    let mut seeds = vec![];
    let grid = |v: f64| (v / f64::from(STEP)).round() as i32 * STEP;
    for side in [-1., 1.] {
        let h = y - d * x + side * f64::from(diag.radius) * SQRT_2;
        for (axis, lo, hi, a, z) in [
            (true, ax.lo.0, ax.hi.0, ax.lo.1, ax.hi.1),
            (false, ax.lo.1, ax.hi.1, ax.lo.0, ax.hi.0),
        ] {
            if a >= z {
                continue;
            }
            for normal in [-1., 1.] {
                let fixed =
                    f64::from(if normal < 0. { lo } else { hi }) + normal * f64::from(ax.radius);
                let (u, v, nx, ny, along) = if axis {
                    let t = d * fixed + h;
                    (fixed, t, normal, 0., t)
                } else {
                    let t = (fixed - h) * d;
                    (t, fixed, 0., normal, t)
                };
                let proj = u - x + d * (v - y);
                if !(f64::from(a)..=f64::from(z)).contains(&along)
                    || !(0.0..=2. * f64::from(end.0 - start.0)).contains(&proj)
                {
                    continue;
                }
                // Try both an acute corner and a less acute corner. A missed
                // seed cannot certify a region free of defects.
                for delta in [8., 16.] {
                    seeds.push(Pt(
                        grid(u + delta * (nx - side * d * FRAC_1_SQRT_2)),
                        grid(v + delta * (ny + side * FRAC_1_SQRT_2)),
                    ));
                }
            }
        }
    }
    seeds
}

struct Region {
    seed: Pt,
    cells: Vec<Pt>,
}

// Eight-way flood on a 4 um lattice. The regular search excludes a cell
// if one primitive covers it. All other cells are retained, including
// boundary cells with their centres in copper. A 3 um radius bounds a cell.
fn region(s: &[Shape], seed: Pt, cost: &mut Cost, excluded: &mut Set<Pt>) -> Res<Option<Region>> {
    gridded(s, seed, cost, excluded, Grid::Regular, LIMIT)
}

// A 4 um cell can straddle two nearest copper features near a local
// maximum of clearance. Bound the whole cell, not just four samples:
// on each 2 um quadrant distance to a fixed conductor grows by at
// most sqrt(2) um from the quadrant centre. The four conductors can
// differ. A failed bound leaves the cell unresolved.
fn small_cell(s: &[Shape], p: Pt, limit: f64) -> bool {
    debug_assert_eq!(STEP, 4);
    [-1, 1].into_iter().all(|dx| {
        [-1, 1].into_iter().all(|dy| {
            let centre = Shape::circle(p.plus(Pt(dx, dy)), 0);
            s.iter()
                .any(|g| 2. * (g.clearance(centre).max(0.) + SQRT_2) + 1e-8 < limit)
        })
    })
}

// A tangency may be thinner than a coarse cell. Partition the 4 um
// square into 1 um squares. A convex primitive containing all four
// corners covers a tile, even when adjacent tiles use different copper.
fn tiled(items: &[Shape], p: Pt) -> bool {
    let near: Vec<_> = items
        .iter()
        .filter(|s| s.too_close(Shape::circle(p, 0), GUARD + 1))
        .collect();
    if near.len() < 2 {
        return false;
    }
    let half = STEP / 2;
    (-half..half).all(|x| {
        (-half..half).all(|y| {
            near.iter().any(|s| {
                [Pt(x, y), Pt(x + 1, y), Pt(x, y + 1), Pt(x + 1, y + 1)]
                    .into_iter()
                    .all(|d| s.touches(Shape::circle(p.plus(d), 0)))
            })
        })
    })
}

enum Grid {
    Regular,
    Fine,
    Joined,
}

fn gridded(
    s: &[Shape],
    seed: Pt,
    cost: &mut Cost,
    excluded: &mut Set<Pt>,
    grid: Grid,
    limit: f64,
) -> Res<Option<Region>> {
    // A 1 um square lies within radius 1. Keep separate exclusion sets at
    // the two resolutions. The same MAX_CELLS and MAX_VISITS apply to both.
    let fine = matches!(grid, Grid::Fine);
    let (step, guard) = if fine { (1, 1) } else { (STEP, GUARD) };
    if excluded.contains(&seed) || covered(s, seed) {
        return Ok(None);
    }
    let mut seen = Set::from([seed]);
    let mut todo = vec![seed];
    let mut cells = Vec::new();
    while let Some(p) = todo.pop() {
        cost.visits += 1;
        require(cost.visits <= MAX_VISITS, "diagonal flood budget")?;
        if s.iter().any(|&g| {
            if fine && g.radius > 0 {
                Shape {
                    radius: g.radius - guard,
                    ..g
                }
                .touches(Shape::circle(p, 0))
            } else {
                full(g, p)
            }
        }) || (matches!(grid, Grid::Joined) && covered(s, p) && tiled(s, p))
        {
            continue;
        }
        let pt = Shape::circle(p, 0);
        if excluded.contains(&p)
            || seen.len() > MAX_CELLS
            || (s
                .iter()
                .all(|g| 2. * (g.clearance(pt) + f64::from(guard)) >= limit)
                && (fine || !small_cell(s, p, limit)))
        {
            // All previously popped, passable cells share a path to this
            // rejected component in the conservative eight-neighbour graph.
            // Do not cache unvisited frontier cells or cells behind copper.
            // The cache is local to this exact net, layer and copper revision.
            excluded.insert(p);
            excluded.extend(cells);
            cost.open_or_large += 1;
            return Ok(None);
        }
        cells.push(p);
        for i in [-step, 0, step] {
            for j in [-step, 0, step] {
                let q = p.plus(Pt(i, j));
                if seen.insert(q) {
                    todo.push(q);
                }
            }
        }
    }
    Ok(Some(Region { seed, cells }))
}

// A parallel diagonal pair may have infinitely many shortest joins. A single
// endpoint can be covered while the opposite endpoint remains open. Probe
// the whole shared projection on a bounded grid in (x+d*y, y-d*x). One
// unit here is 1/sqrt(2) um. This supplies candidates, never release proof.
fn stripe(a: Shape, b: Shape, items: &[Shape], gap: i32, cost: &mut Cost) -> Res<Option<Region>> {
    if a.diagonal == 0 || a.diagonal != b.diagonal || a.touches(b) || !a.too_close(b, gap) {
        return Ok(None);
    }
    let d = a.diagonal;
    let u = |p: Pt| p.0 + d * p.1;
    let h = |p: Pt| p.1 - d * p.0;
    let (x, y) = a.ends();
    let (v, w) = b.ends();
    let lo = u(x).max(u(v));
    let hi = u(y).min(u(w));
    if lo >= hi {
        return Ok(None);
    }
    let sign = (h(v) - h(x)).signum();
    let left = h(x) + sign * (f64::from(a.radius) * SQRT_2).ceil() as i32;
    let right = h(v) - sign * (f64::from(b.radius) * SQRT_2).ceil() as i32;
    let span = sign * (right - left);
    if span <= 0 {
        return Ok(None);
    }
    let mut cells = Set::new();
    let mut count = 0;
    for s in (lo..hi).step_by(STEP as usize).chain([hi]) {
        for t in (0..span).step_by(STEP as usize).chain([span]) {
            count += 1;
            if count > MAX_CELLS {
                cost.open_or_large += 1;
                return Ok(None);
            }
            cost.visits += 1;
            require(cost.visits <= MAX_VISITS, "diagonal sampling budget")?;
            let k = left + sign * t;
            let p = Pt((s - d * k) / 2, (d * s + k) / 2);
            if !covered(items, p) {
                cells.insert(p);
            }
        }
    }
    Ok(cells.first().copied().map(|seed| Region {
        seed,
        cells: cells.into_iter().collect(),
    }))
}

fn locate(items: &[Shape], cost: &mut Cost, gap: i32) -> Res<Vec<Region>> {
    let mut found = vec![];
    let mut scanned = Set::new();
    let mut excluded = Set::new();
    for &diag in items.iter().filter(|s| s.diagonal != 0) {
        for &ax in items.iter().filter(|s| s.diagonal == 0) {
            cost.pairs += 1;
            require(cost.pairs <= MAX_PAIRS, "diagonal pair budget")?;
            for seed in seeds_at(diag, ax) {
                if scanned.insert(seed)
                    && let Some(r) = region(items, seed, cost, &mut excluded)?
                {
                    scanned.extend(r.cells.iter().copied());
                    found.push(r);
                }
            }
        }
    }
    let closed = found
        .iter()
        .flat_map(|r| r.cells.iter().copied())
        .collect::<Set<_>>();
    for (i, &a) in items.iter().enumerate().filter(|(_, s)| s.diagonal != 0) {
        for &b in items[..i].iter().filter(|s| s.diagonal != 0) {
            cost.pairs += 1;
            require(cost.pairs <= MAX_PAIRS, "diagonal pair budget")?;
            if let Some(spot) = stripe(a, b, items, gap, cost)?
                && !spot.cells.iter().any(|p| closed.contains(p))
            {
                found.push(spot);
            }
        }
    }
    found.sort_by_key(|r| (std::cmp::Reverse(r.cells.len()), r.seed));
    Ok(found)
}

fn needed(axis: Shape, cells: &[Pt]) -> i32 {
    let range = cells
        .iter()
        .map(|&p| axis.clearance(Shape::circle(p, 0)))
        .fold(0., f64::max);
    ((range + f64::from(GUARD + ETCH)) / 5.).ceil() as i32 * 10
}

fn shapes(w: &World<'_>, net: &str, layer: usize) -> Vec<Shape> {
    w.marks
        .iter()
        .filter(|m| m.k == net && m.l == layer)
        .map(|m| m.s)
        .collect()
}

fn options(
    w: &World<'_>,
    run: &Run,
    layer: usize,
    target: &Region,
    ceiling: i32,
) -> Vec<(i64, usize, i32)> {
    let mut out = vec![];
    for (i, &(x, y, l)) in run.lines.iter().enumerate() {
        if l != layer {
            continue;
        }
        let old = w.b.trace_width(run, i);
        let stroke = Shape::stroke(x, y, old);
        if !stroke.too_close(Shape::circle(target.seed, 0), LIMIT as i32)
            || !target
                .cells
                .iter()
                .any(|&p| stroke.too_close(Shape::circle(p, 0), STEP + GUARD))
        {
            continue;
        }
        let width = needed(Shape::stroke(x, y, 0), &target.cells);
        if width <= old || width > (2 * old).min(ceiling) {
            continue;
        }
        let next = Shape::stroke(x, y, width);
        if !w.clear(&run.net, next, layer)
            || w.marks.iter().any(|m| {
                m.l == layer && m.k != run.net && m.mask.is_some_and(|g| next.too_close(g, 75))
            })
            || w.near(next, layer, 0).any(|(_, m)| {
                m.via
                    .is_some_and(|v| w.holes[v].1.nfp.contains(&layer) && next.touches(m.s))
            })
        {
            continue;
        }
        // Upper bound on added copper, ignoring overlap with existing lands.
        let added =
            f64::from(width - old) * ((x.d2(y) as f64).sqrt() + FRAC_PI_4 * f64::from(width + old));
        out.push((added.ceil() as i64, i, width));
    }
    out.sort_unstable();
    out
}

fn eligible(b: &Board, r: &Run) -> bool {
    b.d.rules.width_um.contains_key(&r.net)
        && !b.d.locked.contains(&r.net)
        && !b.d.pairs.iter().any(|(x, y, _)| *x == r.net || *y == r.net)
        && !b.d.coupled.iter().any(|pair| pair.nets.contains(&r.net))
        && b.d
            .rules
            .power
            .as_ref()
            .and_then(|p| p["paths"].as_array())
            .is_some_and(|paths| paths.iter().any(|path| path["net"] == r.net))
}

fn edit_group(
    b: &Board,
    work: &mut [Run],
    index: usize,
    layer: usize,
    bypass: &Value,
    cost: &mut Cost,
    actions: &mut Vec<Value>,
) -> Res<()> {
    let ceiling =
        b.d.rules
            .power
            .as_ref()
            .and_then(|p| p["spread_max_um"].as_i64())
            .filter(|v| (2..=1600).contains(v))
            .unwrap_or(0) as i32;
    let world = route::replay(b, work)?;
    let items = shapes(&world, &work[index].net, layer);
    require(items.len() <= 512, "diagonal feature budget")?;
    let targets = locate(&items, cost, b.d.gap)?;
    if targets.is_empty() {
        return Ok(());
    }
    for defect in &targets {
        let world = route::replay(b, work)?;
        let surface = shapes(&world, &work[index].net, layer);
        if surface
            .iter()
            .any(|s| defect.cells.iter().all(|p| full(*s, *p)))
        {
            continue;
        }
        let mut applied = false;
        for (area, i, width) in options(&world, &work[index], layer, defect, ceiling) {
            require(
                actions.len() < MAX_EDITS && cost.trials < MAX_MOVES,
                "diagonal edit budget",
            )?;
            cost.trials += 1;
            let old = b.trace_width(&work[index], i);
            let before = work[index].width_um.insert(i, width);
            if let Err(e) = safe(b, work, bypass) {
                if let Some(v) = before {
                    work[index].width_um.insert(i, v);
                } else {
                    work[index].width_um.remove(&i);
                }
                cost.reject("native_check");
                cost.last_error = Some(e);
                continue;
            }
            actions.push(json!({"net":work[index].net,"layer":layer,"edge":i,
                "seed_um":defect.seed,"witness_cells":defect.cells.len(),
                "before_um":old,"after_um":width,"added_area_upper_um2":area}));
            applied = true;
            break;
        }
        require(applied, "no legal guarded widening")?;
    }
    let after = route::replay(b, work)?;
    require(
        locate(&shapes(&after, &work[index].net, layer), cost, b.d.gap)?.is_empty(),
        "remaining or new diagonal pocket",
    )
}

pub(in crate::hdi::carrier) fn repair(b: &Board, runs: &mut [Run], bypass: &Value) -> V {
    safe(b, runs, bypass)?;
    let mut work = runs.to_vec();
    let mut actions = vec![];
    let mut cost = Cost::default();
    let outcome = (|| -> Res<()> {
        for i in 0..work.len() {
            if !eligible(b, &work[i]) {
                continue;
            }
            for layer in [1, b.n()] {
                if work[i]
                    .lines
                    .iter()
                    .any(|(p, q, l)| *l == layer && p.0 != q.0 && p.1 != q.1)
                {
                    edit_group(b, &mut work, i, layer, bypass, &mut cost, &mut actions)?;
                }
            }
        }
        safe(b, &work, bypass)
    })();
    let changed = outcome.is_ok() && !actions.is_empty();
    if changed {
        runs.clone_from_slice(&work);
    }
    Ok(
        json!({"changed":changed,"reason":outcome.err(),"attempts":actions,"cost":cost,
        "status":if changed {"candidate_requires_cold_review"} else {"baseline_retained"},
        "guard_um":ETCH,"scope":"Width-only repair of detected surface witnesses. Incomplete search. Recheck copper union, mask, DFT, PI and thermal against final routing."}),
    )
}

// A round land cutting through the side of a trace has no straight
// corner for seeds_at(). A nearby third stroke can close a tiny crescent
// against that intersection. Only the bounded flood can confirm closure.
fn rim_seeds(a: Shape, b: Shape, shapes: &[Shape]) -> Vec<Pt> {
    let (disc, line) = if a.lo == a.hi { (a, b) } else { (b, a) };
    if disc.lo != disc.hi
        || line.lo == line.hi
        || line.diagonal != 0
        || line.radius == 0
        || disc.radius <= line.radius
    {
        return vec![];
    }
    let vertical = line.lo.0 == line.hi.0;
    let axes = |p: Pt| if vertical { Pt(p.1, p.0) } else { p };
    let Pt(x, y) = axes(disc.lo);
    let Pt(start, level) = axes(line.lo);
    let d = y - level;
    let normal = d.signum();
    let h = d.abs() - line.radius;
    if !(1..disc.radius).contains(&h) {
        return vec![];
    }
    let reach = (f64::from(disc.radius).powi(2) - f64::from(h).powi(2))
        .sqrt()
        .round() as i32;
    let mut seeds = vec![];
    for sign in [-1, 1] {
        let hit = x + sign * reach;
        if !(start..=axes(line.hi).0).contains(&hit) {
            continue;
        }
        for step in [2, 4, 8] {
            let p = axes(Pt(
                hit + sign * step * STEP,
                level + normal * (line.radius + STEP),
            ));
            let q = Shape::circle(p, 0);
            if !covered(shapes, p)
                && shapes
                    .iter()
                    .any(|&s| s != disc && s != line && s.too_close(q, 2 * STEP))
            {
                seeds.push(p);
                break;
            }
        }
    }
    seeds
}

// The tips of a diagonal short-cut are often covered by its pad
// and via. Look inside the opposite square corner of the closed
// triangle as well. This supplies only a seed to the same flood.
fn elbow(a: Shape, b: Shape, items: &[Shape]) -> Option<Pt> {
    if a.radius == 0
        || b.radius == 0
        || a.diagonal != 0
        || b.diagonal != 0
        || a.lo == a.hi
        || b.lo == b.hi
    {
        return None;
    }
    let (h, v) = if a.lo.1 == a.hi.1 { (a, b) } else { (b, a) };
    if h.lo.1 != h.hi.1 || v.lo.0 != v.hi.0 {
        return None;
    }
    let joint = Pt(v.lo.0, h.lo.1);
    let sign = |line: Shape| {
        if line.lo == joint {
            Some(1)
        } else if line.hi == joint {
            Some(-1)
        } else {
            None
        }
    };
    let (dx, dy) = (sign(h)?, sign(v)?);
    if !items
        .iter()
        .any(|g| g.diagonal != 0 && g.touches(h) && g.touches(v))
    {
        return None;
    }
    let grid = |q: i32| (q + STEP / 2).div_euclid(STEP) * STEP;
    Some(Pt(
        grid(joint.0 + dx * (v.radius + STEP)),
        grid(joint.1 + dy * (h.radius + STEP)),
    ))
}

// Adjacent diagonal strokes can leave the only accessible corner of a
// pocket beside a barrel. Offset the common endpoint along the inward
// bisector, accounting for the two stroke radii independently.
// A branch can land inside a diagonal. The two halves of that
// continuous segment form different corners with the new leg. Test both.
fn diagonal_elbows(a: Shape, b: Shape, items: &[Shape], limit: f64) -> Vec<Pt> {
    if a.diagonal == 0 || a.diagonal != -b.diagonal || a.radius <= 0 || b.radius <= 0 {
        return vec![];
    }
    let mut seeds = vec![];
    for (line, branch) in [(a, b), (b, a)] {
        let (x, y) = line.ends();
        let (u, v) = branch.ends();
        for joint in [u, v] {
            if !Shape::stroke(x, y, 0).touches(Shape::circle(joint, 0)) {
                continue;
            }
            for end in [x, y] {
                if end != joint
                    && let Some(seed) = diagonal_elbow(
                        Shape::stroke(end, joint, 2 * line.radius),
                        branch,
                        items,
                        limit,
                    )
                {
                    seeds.push(seed);
                }
            }
            return seeds;
        }
    }
    seeds
}

fn diagonal_elbow(a: Shape, b: Shape, items: &[Shape], limit: f64) -> Option<Pt> {
    if a.diagonal == 0 || a.diagonal != -b.diagonal || a.radius <= 0 || b.radius <= 0 {
        return None;
    }
    let (p, q) = a.ends();
    let (x, y) = b.ends();
    let joint = [p, q].into_iter().find(|&v| v == x || v == y)?;
    let dir = |u: Pt, v: Pt| {
        let t = if u == joint { v } else { u };
        let d = t.minus(joint);
        Pt(d.0.signum(), d.1.signum())
    };
    let r = dir(p, q);
    let s = dir(x, y);
    if !items.iter().any(|g| {
        g.lo == g.hi
            && g.radius > 0
            && g.too_close(a, limit as i32)
            && g.too_close(b, limit as i32)
            && (g.touches(a) || g.touches(b))
    }) {
        return None;
    }
    let f = |i: i32, j: i32| {
        (f64::from(i * (b.radius + 2 * STEP) + j * (a.radius + 2 * STEP)) * FRAC_1_SQRT_2).round()
            as i32
    };
    Some(joint.plus(Pt(f(r.0, s.0), f(r.1, s.1))))
}

// The rounded end of an offset stroke can leave a sliver where two
// parallel edges just touch. Start in the first uncovered cell beside
// that rim. A seed alone never proves the surrounding copper is closed.
fn tangent_seeds(a: Shape, b: Shape, items: &[Shape]) -> Vec<Pt> {
    if a.radius <= STEP || b.radius <= STEP || a.diagonal != 0 || b.diagonal != 0 {
        return vec![];
    }
    let vertical = a.lo.0 == a.hi.0;
    let axes = |p: Pt| if vertical { Pt(p.1, p.0) } else { p };
    let ends = |s: Shape| (axes(s.lo), axes(s.hi));
    let (p, q) = ends(a);
    let (u, v) = ends(b);
    if p.1 != q.1
        || u.1 != v.1
        || p.0 == q.0
        || u.0 == v.0
        || (p.1 - u.1).abs() != a.radius + b.radius
        || p.0.max(u.0) >= q.0.min(v.0)
    {
        return vec![];
    }
    let mut out = vec![];
    for (x, y, lo, hi, r) in [(p, q, u, v, a.radius), (u, v, p, q, b.radius)] {
        for (end, sign) in [(x.0, -1), (y.0, 1)] {
            // A diagonal closing the rim can leave a crescent thinner
            // than one flood cell. The integer probe is only a seed.
            for offset in [STEP, 1] {
                let level = x.1 + (lo.1 - x.1).signum() * (r - offset);
                let edge = (f64::from(offset) * f64::from(2 * r - offset))
                    .sqrt()
                    .ceil() as i32;
                let along = end + sign * (edge + offset);
                if !(lo.0..=hi.0).contains(&along) {
                    continue;
                }
                let pt = axes(Pt(along, level));
                if !covered(items, pt)
                    && items
                        .iter()
                        .any(|&m| m != a && m != b && m.too_close(Shape::circle(pt, 0), 2 * STEP))
                {
                    out.push(pt);
                    break;
                }
            }
        }
    }
    out
}

/// Candidate-only centres for two-face copper additions. The bounded flood
/// already used by the diagonal checker resolves the same-net void outline.
/// A missed seed is not a pass; CAM independently checks the final union.
pub(in crate::hdi::carrier) fn sealed(items: &[Shape]) -> Res<Vec<Vec<Pt>>> {
    sealed_below(items, LIMIT)
}

// Thick outer foils can require a larger etched gap. The same flood
// budget and conservative cell bounds apply at either diameter.
pub(in crate::hdi::carrier) fn sealed_below(items: &[Shape], limit: f64) -> Res<Vec<Vec<Pt>>> {
    let mut cost = Cost::default();
    let mut regions = Vec::new();
    let mut excluded = Set::new();
    let mut fine_excluded = Set::new();
    // A coarse path may leak across a narrow metal overlap. Its prior
    // exclusions cannot rule out a region using the tiled coverage test.
    let mut joined_excluded = Set::new();
    for (i, &a) in items.iter().enumerate() {
        for &b in &items[..i] {
            if !a.too_close(b, limit as i32) {
                continue;
            }
            let mut seeds = if a.radius > 0 && b.radius > 0 && !a.touches(b) {
                super::seeds(a, b)
            } else if a.diagonal != 0 {
                seeds_at(a, b)
            } else {
                seeds_at(b, a)
            };
            if let Some(seed) = elbow(a, b, items) {
                seeds.push(seed);
            }
            let mut enclosed = false;
            for seed in diagonal_elbows(a, b, items, limit) {
                if let Some(r) = gridded(
                    items,
                    seed,
                    &mut cost,
                    &mut joined_excluded,
                    Grid::Joined,
                    limit,
                )? {
                    joined_excluded.extend(r.cells.iter().copied());
                    regions.push(r.cells);
                    enclosed = true;
                }
            }
            if enclosed {
                continue;
            }
            for seed in tangent_seeds(a, b, items) {
                if let Some(r) = gridded(
                    items,
                    seed,
                    &mut cost,
                    &mut joined_excluded,
                    Grid::Joined,
                    limit,
                )? {
                    joined_excluded.extend(r.cells.iter().copied());
                    regions.push(r.cells);
                }
            }
            let rim = rim_seeds(a, b, items);
            let mut fine = !rim.is_empty();
            seeds.extend(rim);
            // A narrow lens between touching via rings can be closed by
            // another trace. Test both normals to the line of centres.
            if a.lo == a.hi
                && b.lo == b.hi
                && a.touches(b)
                && a.lo != b.lo
                && a.radius == b.radius
                && a.radius > 0
            {
                let d = b.lo.minus(a.lo);
                let len = (a.lo.d2(b.lo) as f64).sqrt();
                fine = len + 2. * f64::from(GUARD) >= 2. * f64::from(a.radius);
                for sign in [-1., 1.] {
                    for step in (STEP..=a.radius).step_by(STEP as usize) {
                        let f = sign * f64::from(step) / len;
                        let q = Pt(
                            ((a.lo.0 + b.lo.0) / 2) - (f * f64::from(d.1)).round() as i32,
                            ((a.lo.1 + b.lo.1) / 2) + (f * f64::from(d.0)).round() as i32,
                        );
                        if !covered(items, q) {
                            seeds.push(q);
                            break;
                        }
                    }
                }
            }
            let cache = if fine {
                &mut fine_excluded
            } else {
                &mut excluded
            };
            for seed in seeds {
                if let Some(r) = gridded(
                    items,
                    seed,
                    &mut cost,
                    cache,
                    if fine { Grid::Fine } else { Grid::Regular },
                    limit,
                )? {
                    cache.extend(r.cells.iter().copied());
                    regions.push(r.cells);
                    break;
                }
            }
        }
    }
    Ok(regions)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn interior_diagonal_junction_checks_both_sides_of_the_through_segment() {
        for rotation in [0, 90, 180, 270] {
            for reflect in [-1, 1] {
                let p = |x, y| Pt(x * reflect, y).rotate(rotation);
                let diagonal = Shape::stroke(p(600, -600), p(-600, 600), 150);
                let arm = Shape::stroke(p(0, 0), p(-262, -262), 150);
                let ring = Shape::circle(p(0, -600), 740);
                let items = [diagonal, arm, ring];
                assert!(!sealed(&items).unwrap().is_empty());
                assert!(sealed(&items[..2]).unwrap().is_empty());
                assert!(
                    sealed(&[diagonal, arm, Shape::circle(p(0, -720), 740)])
                        .unwrap()
                        .is_empty()
                );
            }
        }
    }

    #[test]
    fn tangent_ends_cut_by_a_diagonal_below_one_cell() {
        for turn in [0, 90, 180, 270] {
            for sign in [-1, 1] {
                let p = |x, y| Pt(x * sign, y).rotate(turn);
                let axis = Shape::stroke(p(-750, 0), p(0, 0), 150);
                let lip = Shape::stroke(p(-300, -150), p(350, -150), 150);
                let slope = Shape::stroke(p(400, 200), p(-200, -400), 150);
                let parts = [axis, lip, slope];
                let points = tangent_seeds(axis, lip, &parts);
                assert!(points.contains(&p(14, -74)));
                assert!(!sealed(&parts).unwrap().is_empty());
                assert!(sealed(&parts[..2]).unwrap().is_empty());
            }
        }
    }

    #[test]
    fn tangent_capsule_sliver_requires_a_closed_rim_in_both_orientations() {
        for turn in [0, 90, 180, 270] {
            let end = Pt(0, 0);
            let axis = Shape::stroke(Pt(-395, 150).rotate(turn), Pt(605, 150).rotate(turn), 150);
            let lip = Shape::stroke(end, Pt(455, 0).rotate(turn), 150);
            let incline = Shape::stroke(end, Pt(-1025, -1025).rotate(turn), 150);
            let via = Shape::circle(Pt(-395, 150).rotate(turn), 740);
            let s = [axis, lip, incline, via];
            assert!(!tangent_seeds(axis, lip, &s).is_empty());
            assert!(!sealed(&s).unwrap().is_empty());
            assert!(sealed(&s[..3]).unwrap().is_empty());
            let gap = Shape::stroke(Pt(-395, 160).rotate(turn), Pt(605, 160).rotate(turn), 150);
            assert!(tangent_seeds(gap, lip, &s).is_empty());
        }
    }

    #[test]
    fn oblique_corner_with_a_nearly_tangent_land() {
        for turn in [0, 90, 180, 270] {
            for sign in [1, -1] {
                let point = |x, y| Pt(sign * x, y).rotate(turn).plus(Pt(917, 193));
                let wire = |a, z| Shape::stroke(a, z, 150);
                let joint = point(0, 0);
                let mut shapes = [
                    wire(point(-1100, 1100), joint),
                    wire(joint, point(150, 150)),
                    wire(point(150, 150), point(150, 475)),
                    wire(point(150, 475), point(25, 600)),
                    Shape::circle(point(25, 600), 740),
                ];
                // The solder land overlaps one diagonal by about 3 um.
                assert!(!sealed(&shapes).unwrap().is_empty());
                shapes.reverse();
                assert!(!sealed(&shapes).unwrap().is_empty());
                shapes[0] = Shape::circle(point(25, 616), 740);
                assert!(sealed(&shapes).unwrap().is_empty());
            }
        }
    }

    #[test]
    fn a_gap_between_covered_tiles_is_not_solid_copper() {
        let p = Pt(0, 0);
        let left = Shape::rect(Pt(-2, 0), Pt(4, 8));
        let right = Shape::rect(Pt(2, 0), Pt(4, 8));
        assert!(tiled(&[left, right], p));
        assert!(!tiled(&[left, right.shifted(Pt(1, 0))], p));
    }

    #[test]
    fn round_land_and_staggered_parallel_run_close_a_crescent() {
        for (dx, dy, flip) in [(1, 1, false), (-1, 1, false), (1, -1, true), (-1, -1, true)] {
            let p = |x, y| {
                if flip {
                    Pt(dy * y, dx * x)
                } else {
                    Pt(dx * x, dy * y)
                }
            };
            let disc = Shape::circle(p(0, 0), 750);
            let side = Shape::stroke(p(-1500, -400), p(1300, -400), 154);
            let cap = Shape::stroke(p(250, -250), p(1150, -250), 154);
            let diag = Shape::stroke(p(250, -250), p(0, 0), 154);
            assert!(!sealed(&[disc, side, cap, diag]).unwrap().is_empty());
            // The round end of the diagonal is sufficient to close it.
            assert!(!sealed(&[disc, side, diag]).unwrap().is_empty());
            assert!(sealed(&[disc, side]).unwrap().is_empty());
            assert!(sealed(&[disc, diag]).unwrap().is_empty());
            assert!(sealed(&[side, cap, diag]).unwrap().is_empty());
        }
    }

    #[test]
    fn diagonal_contacts_hidden_by_lands_leave_a_triangle() {
        // A right triangle has inradius L*(1-1/sqrt(2)); remove a 46 um stroke radius.
        // L=368 gives 61.79 um clearance, L=396 gives 69.99 um.
        for (dx, dy) in [(-1, 1), (1, 1), (1, -1), (-1, -1)] {
            for span in [368, 396] {
                let joint = Pt(903, 901);
                let a = joint.plus(Pt(dx * span, 0));
                let b = joint.plus(Pt(0, dy * span));
                let shapes = [
                    Shape::stroke(a, joint, 92),
                    Shape::stroke(joint, b, 92),
                    Shape::circle(a, 380),
                    Shape::circle(b, 380),
                    Shape::stroke(a, b, 92),
                ];
                assert!(sealed(&shapes[..4]).unwrap().is_empty());
                assert_eq!(sealed(&shapes).unwrap().is_empty(), span == 396);
            }
        }
    }

    #[test]
    fn process_diameter_changes_only_the_size_filter() {
        let edge = |p, q| Shape::stroke(p, q, 180);
        let square = [Pt(0, 0), Pt(330, 0), Pt(330, 330), Pt(0, 330)];
        let s = [0, 1, 2, 3].map(|i| edge(square[i], square[(i + 1) % 4]));
        assert!(sealed(&s).unwrap().is_empty());
        assert!(!sealed_below(&s, 175.).unwrap().is_empty());
        assert!(sealed_below(&s[..3], 175.).unwrap().is_empty());
    }

    #[test]
    fn small_overlap_is_not_an_open_channel() {
        let a = Pt(0, 0);
        let z = Pt(598, 0);
        let pads = [Shape::circle(a, 600), Shape::circle(z, 600)];
        assert!(sealed(&pads).unwrap().is_empty());
        let joined = [
            pads[0],
            pads[1],
            Shape::stroke(Pt(0, 150), Pt(598, 150), 150),
        ];
        assert_eq!(sealed(&joined).unwrap().len(), 1);
    }

    // Diagonal + vertical stroke and an offset rectangular pad. All three
    // primitives touch, so a search for parallel, separated runs cannot see it.
    fn junction(sign: i32) -> [Shape; 3] {
        [
            Shape::stroke(Pt(0, 0), Pt(sign * 600, 600), 200),
            Shape::stroke(Pt(0, 0), Pt(0, 600), 200),
            Shape::rect(Pt(0, 480), Pt(750, 300)),
        ]
    }

    #[test]
    fn mirrored_pockets_and_open_ends() {
        for sign in [-1, 1] {
            let mut shapes = junction(sign);
            let mut cost = Cost::default();
            let regions = locate(&shapes, &mut cost, 150).unwrap();
            assert_eq!(regions.len(), 1);
            let width = needed(Shape::stroke(Pt(0, 0), Pt(0, 600), 0), &regions[0].cells);
            assert!(width > 200 && width % 10 == 0);
            shapes[1] = Shape::stroke(Pt(0, 0), Pt(0, 600), width - 2 * ETCH);
            assert!(regions[0].cells.iter().all(|&p| full(shapes[1], p)));
            assert!(locate(&shapes, &mut cost, 150).unwrap().is_empty());
            assert!(
                locate(&junction(sign)[..2], &mut cost, 150)
                    .unwrap()
                    .is_empty()
            );
        }
    }

    #[test]
    fn rejected_seed_cache_does_not_hide_isolated_hole() {
        let shapes = junction(1);
        let mut cost = Cost::default();
        let mut excluded = Set::new();
        let start = Pt(400, -120);
        assert!(
            region(&shapes, start, &mut cost, &mut excluded)
                .unwrap()
                .is_none()
        );
        let visits = cost.visits;
        assert!(visits > 0 && excluded.contains(&start));
        assert!(
            region(&shapes, start, &mut cost, &mut excluded)
                .unwrap()
                .is_none()
        );
        assert_eq!(cost.visits, visits);
        assert!(
            region(&shapes, Pt(120, 300), &mut cost, &mut excluded)
                .unwrap()
                .is_some()
        );
    }

    #[test]
    fn parallel_distance_ties_need_both_ends() {
        let a = Shape::stroke(Pt(0, 0), Pt(480, 480), 200);
        let b = Shape::stroke(Pt(0, 350), Pt(480, 830), 200);
        let pad = Shape::rect(Pt(100, 250), Pt(500, 350));
        let mut cost = Cost::default();
        let items = [a, b, pad];
        let spot = stripe(a, b, &items, 150, &mut cost).unwrap().unwrap();
        assert!(!spot.cells.is_empty() && spot.cells.iter().all(|&p| !covered(&items, p)));
        let full_pad = Shape::rect(Pt(250, 400), Pt(1100, 1150));
        assert!(
            stripe(a, b, &[a, b, full_pad], 150, &mut cost)
                .unwrap()
                .is_none()
        );
        assert!(stripe(a, b, &items, 40, &mut cost).unwrap().is_none());
        let end = Shape::stroke(Pt(580, 930), Pt(720, 1070), 200);
        assert!(stripe(a, end, &[a, end], 150, &mut cost).unwrap().is_none());
    }

    #[test]
    fn exhausted_flood_and_wide_hole_are_not_evidence() {
        let mut shapes = junction(1);
        let mut cost = Cost {
            visits: MAX_VISITS,
            ..Cost::default()
        };
        assert!(locate(&shapes, &mut cost, 150).is_err());
        shapes[2] = Shape::rect(Pt(0, 630), Pt(1200, 300));
        assert!(
            locate(&shapes, &mut Cost::default(), 150)
                .unwrap()
                .is_empty()
        );
    }
}
