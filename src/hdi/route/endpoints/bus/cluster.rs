//! Sparse array escape with shared physical taps for high-degree nets.
use super::*;

// A fan may end on a previously reserved through hole instead of needing a
// separate barrel. Keep its trace, and use that hole as the trunk endpoint.
fn leaf(w: &World, p: &Pin, free: &mut usize, shareable: bool) -> Option<(Run, Option<Pt>)> {
    let array = p.array;
    if shareable {
        let mut n = (*free).min(24);
        let first = n;
        let proposal = share(w, p, &mut n);
        *free -= first - n;
        if let Some(path) = proposal
            && path.length() <= 3400
            && let Some(&(_, at, _)) = path.lines.last()
        {
            return Some((path, Some(at)));
        }
    }
    if !array && let Some(path) = mixed::short_tap(w, p, free) {
        return Some((path, None));
    }
    breakout(w, p, None, free, false, true).map(|path| (path, None))
}

pub(super) fn reserve(
    b: &Board,
    m: &mut Meter,
    failed: &mut Map<String, String>,
    fixed: &mut Vec<Run>,
    reserved: &Set<String>,
) -> Res<Map<usize, Run>> {
    let mut excluded = reserved.clone();
    for (k, ids) in &b.nets {
        if ids.len() >= 5 || b.plane(k).is_some() {
            excluded.insert(k.clone());
        }
    }
    let mut fans = channel_taps(b, m, fixed, &excluded)?;
    let mut w = build(b, fixed, &fans)?;
    let mut all = (0..b.pins.len())
        .filter(|&i| {
            let p = &b.pins[i];
            !p.net.is_empty() && !reserved.contains(&p.net) && !fans.contains_key(&i)
        })
        .collect::<Vec<_>>();
    let mut count = Map::<String, usize>::new();
    for &i in &all {
        *count.entry(b.pins[i].net.clone()).or_default() += 1;
    }
    let priority =
        b.d.pairs
            .iter()
            .flat_map(|(a, c, _)| [a, c])
            .collect::<Set<_>>();
    let mut dense = Map::new();
    for pin in &b.pins {
        *dense
            .entry(pin.id.rsplit_once('.').map_or("", |v| v.0))
            .or_insert(0usize) += 1;
    }
    all.sort_by_key(|&i| {
        let p = &b.pins[i];
        let degree = b.nets[&p.net].len();
        let complex = dense[p.id.rsplit_once('.').map_or("", |v| v.0)] >= 8;
        (
            !priority.contains(&p.net),
            degree > 4,
            !p.array,
            !complex,
            Reverse(depth(b, p, p.at)),
            p.at,
        )
    });
    let mut retry = vec![];
    for round in 0..2 {
        for i in all.drain(..) {
            let p = &b.pins[i];
            let k = &p.net;
            let plane = b.plane(k).is_some();
            let share = plane || b.nets[k].len() > 2;
            let n = count.get_mut(k).unwrap();
            let left = m.left(k);
            let cap = left.min(if round == 0 {
                (left / (*n).max(1) / (if plane { 1 } else { 2 }))
                    .clamp(1, if share { 900 } else { 6200 })
            } else {
                (left / (*n).max(1)).min(9000)
            });
            *n = n.saturating_sub(1);
            let mut free = cap;
            let result = if super::fixed(p) {
                Some((
                    Run {
                        net: k.clone(),
                        ..Run::default()
                    },
                    None,
                ))
            } else {
                leaf(&w, p, &mut free, share)
            };
            m.spend(k, cap - free);
            let fallback = if result.is_none() && round == 1 && share {
                relay(&w, p, &fans, m)
            } else {
                None
            };
            if let Some((fan, alias)) = result.or(fallback) {
                w.insert(&fan)?;
                if let Some(at) = alias {
                    m.shared.insert(i, at);
                }
                fans.insert(i, fan);
            } else if round == 0 {
                retry.push(i);
            } else {
                let why = if free == 0 {
                    "access_budget"
                } else {
                    "access_exhausted"
                };
                failed
                    .entry(k.clone())
                    .or_insert_with(|| format!("{why} {}", p.id));
            }
        }
        for &i in &retry {
            *count.get_mut(&b.pins[i].net).unwrap() += 1;
        }
        all = std::mem::take(&mut retry);
    }
    // Ground returns remain real vias even when another terminal of that
    // plane is open. The full connectivity check still observes every pad.
    for (k, ids) in &b.nets {
        if b.plane(k).is_none() {
            continue;
        }
        let mut combined = Run {
            net: k.clone(),
            ..Run::default()
        };
        for &i in ids {
            if let Some(f) = fans.remove(&i) {
                combined.lines.extend(f.lines);
                combined.vias.extend(f.vias);
            }
        }
        if k == &b.d.ground {
            fixed[0].vias.extend(combined.vias);
            fixed[0].lines.extend(combined.lines);
        } else if !combined.vias.is_empty() || !combined.lines.is_empty() {
            fixed.push(combined);
        }
    }
    fans.retain(|_, r| !failed.contains_key(&r.net));
    Ok(fans)
}

fn relay(w: &World, p: &Pin, fans: &Map<usize, Run>, m: &mut Meter) -> Option<(Run, Option<Pt>)> {
    let b = w.b;
    let mut prior = b.nets[&p.net]
        .iter()
        .filter_map(|i| {
            let f = fans.get(i)?;
            let pin = &b.pins[*i];
            let at = f
                .vias
                .last()
                .map(|v| v.at)
                .or_else(|| m.shared.get(i).copied())?;
            let d = p.at.taxicab(pin.at);
            (pin.l == p.l && d <= 4500).then_some((d, pin.at, at))
        })
        .collect::<Vec<_>>();
    prior.sort();
    for &(_, end, at) in prior.iter().take(10) {
        if let Some(run) = shortcut(w, &p.net, p.at, end, &[p.l], m) {
            return Some((run, Some(at)));
        }
    }
    for (_, end, at) in prior.into_iter().take(3) {
        let cap = m.left(&p.net).min(900);
        if cap == 0 {
            break;
        }
        let mut left = cap;
        let result = linked(
            w,
            &p.net,
            p.at,
            end,
            (p.l, true, b.d.line),
            &mut left,
            &mut Map::new(),
        );
        m.spend(&p.net, cap - left);
        if let Some(run) = result {
            return Some((run, Some(at)));
        }
    }
    None
}

// Access points occur on a square lattice. Try the clear orthogonal lanes
// halfway between rows before populating the obstacle-edge search.
pub(in crate::hdi::route::endpoints) fn shortcut(
    w: &World,
    k: &str,
    a: Pt,
    z: Pt,
    layers: &[usize],
    m: &mut Meter,
) -> Option<Run> {
    let b = w.b;
    let mut options = vec![];
    let mut add = |u: Pt, v: Pt| {
        if !options.contains(&(u, v)) {
            options.push((u, v))
        }
    };
    let x = Pt(a.0, z.1);
    let y = Pt(z.0, a.1);
    add(x, x);
    add(y, y);
    let d = z.minus(a);
    let h = d.0.abs().min(d.1.abs());
    let diag = Pt(h * d.0.signum(), h * d.1.signum());
    if h > 0 && h < 3600 {
        add(a.plus(diag), a.plus(diag));
        add(z.minus(diag), z.minus(diag));
    }
    let pitch =
        b.d.coupled
            .iter()
            .find_map(|c| c.via_pitch_um)
            .unwrap_or(4 * b.d.grid);
    for center in [a, z, Pt((a.0 + z.0) / 2, (a.1 + z.1) / 2)] {
        for offset in [-pitch / 2, pitch / 2] {
            let Pt(x, y) = center.plus(Pt(offset, offset));
            add(Pt(x, a.1), Pt(x, z.1));
            add(Pt(a.0, y), Pt(z.0, y));
        }
    }
    for &l in layers {
        for &(u, v) in &options {
            if m.left(k) == 0 {
                return None;
            }
            m.spend(k, 1);
            let points = [(a, u), (u, v), (v, z)];
            if points
                .iter()
                .all(|&(p, q)| p == q || w.clear(k, Shape::stroke(p, q, b.d.line), l))
            {
                let mut r = Run {
                    net: k.into(),
                    ..Run::default()
                };
                for (p, q) in points {
                    append(&mut r, p, q, l)
                }
                if !r.lines.is_empty() {
                    return Some(r);
                }
            }
        }
    }
    None
}

// Sparse lane centres through a field of regular dogbones. Neighbours
// outside this approximation remain available in the precise edge graph.
pub(in crate::hdi::route::endpoints) fn lattice(b: &Board, a: Pt, z: Pt) -> (Vec<i32>, Vec<i32>) {
    lattice_cover(b, a, z, 0)
}

fn lattice_cover(b: &Board, a: Pt, z: Pt, detour: i32) -> (Vec<i32>, Vec<i32>) {
    let span =
        b.d.coupled
            .iter()
            .find_map(|c| c.via_pitch_um)
            .unwrap_or(4 * b.d.grid);
    let step = (span / 2).max(b.d.line + b.d.gap);
    // Cover the existing bypass plus a lane. Bound extra support axes
    // independently of the board dimensions and the search meter.
    let pad = ((detour + step - 1) / step + 1).clamp(12, 48);
    let axis = |x: i32, y: i32| {
        let mut list = vec![x, y];
        for base in [x, y] {
            let n = (x.max(y) - base) / step;
            let lo = (x.min(y) - base) / step;
            list.extend((lo - pad..=n + pad).map(|i| base + i * step));
        }
        list.sort_unstable();
        list.dedup();
        list
    };
    (axis(a.0, z.0), axis(a.1, z.1))
}

// A layer is part of the state. Try a second or third conductor layer
// only through a real, mask-clear barrel. Final geometry remains subject
// to the regular exact topology, spacing, and length checks.
pub(in crate::hdi::route::endpoints) fn weave(
    w: &World,
    k: &str,
    a: Pt,
    z: Pt,
    layers: &[usize],
    m: &mut Meter,
) -> Option<Run> {
    search_layer(w, k, a, z, layers, m, None)
}
pub(super) fn search_layer(
    w: &World,
    k: &str,
    a: Pt,
    z: Pt,
    layers: &[usize],
    m: &mut Meter,
    faces: Option<(usize, usize)>,
) -> Option<Run> {
    search_grid(w, k, [a, z], layers, m, faces, None)
}

pub(super) enum Grid<'a> {
    Terminals([&'a Pin; 2]),
    Exterior(usize),
    // Resolve narrow planar exits between displaced launches. Only use
    // on the local leg, never on the full board or for drilling.
    Aperture(usize),
    Detour(i32),
    Tree(i32, &'a Set<Pt>),
}

pub(super) fn search_grid(
    w: &World,
    k: &str,
    [a, z]: [Pt; 2],
    layers: &[usize],
    m: &mut Meter,
    faces: Option<(usize, usize)>,
    grid: Option<Grid<'_>>,
) -> Option<Run> {
    let b = w.b;
    let mut heap = BinaryHeap::new();
    let mut best = HashMap::new();
    let mut pred = HashMap::new();
    let mut holes = HashMap::new();
    let direct = m.flight && faces.is_some();
    let pitch =
        b.d.coupled
            .iter()
            .find_map(|c| c.via_pitch_um)
            .unwrap_or(4 * b.d.grid);
    let h = (pitch / 2).max(b.d.line + b.d.gap);
    let fine = matches!(grid, Some(Grid::Aperture(_)));
    let half = if fine {
        (h / 16).max(1)
    } else if matches!(grid, Some(Grid::Exterior(_))) {
        h / 4
    } else if matches!(grid, Some(Grid::Terminals(_))) {
        h / 2
    } else {
        0
    };
    let targets = match grid {
        Some(Grid::Tree(_, ends)) => Some(ends),
        _ => None,
    };
    let estimate = |p: Pt| {
        let near = targets
            .and_then(|ends| ends.iter().map(|end| p.taxicab(*end)).min())
            .unwrap_or_else(|| p.taxicab(z));
        i64::from(near) * 3 / 2
    };
    let (x, y) = match grid {
        Some(Grid::Terminals([p, q])) => timing::refine(w, p, q, lattice(b, a, z), h),
        Some(Grid::Exterior(_) | Grid::Aperture(_)) => {
            // The two exits may open into different regions of the same
            // surface. Refine the exterior as well as the array, keeping
            // the declared per-net and board limits for the entire walk.
            let axis = |x: i32, y: i32| {
                let margin = if fine { 4 * h } else { 32 * h };
                let mut vs = Vec::new();
                let step = half.max(1);
                let mut c = x.min(y) - margin;
                while c <= x.max(y) + margin {
                    vs.push(c);
                    c += step;
                }
                vs.extend([x, y]);
                vs.sort_unstable();
                vs.dedup();
                vs
            };
            (axis(a.0, z.0), axis(a.1, z.1))
        }
        Some(Grid::Detour(offset)) => lattice_cover(b, a, z, offset),
        Some(Grid::Tree(offset, _)) => {
            // A supply branch can terminate on any retained through barrel.
            // Split each half pitch into four, including nonuniform axes.
            let (mut x, mut y) = lattice_cover(b, a, z, offset);
            for axis in [&mut x, &mut y] {
                let inside = axis
                    .windows(2)
                    .flat_map(|pair| (1..4).map(move |i| pair[0] + (pair[1] - pair[0]) * i / 4))
                    .collect::<Vec<_>>();
                axis.extend(inside);
                axis.sort_unstable();
                axis.dedup();
            }
            (x, y)
        }
        None => lattice(b, a, z),
    };
    let width = b.d.line;
    for &l in layers {
        if faces.is_some_and(|v| v.0 != l) {
            continue;
        }
        heap.push(Reverse((0_i64, 0_i64, (a, l), (a, l), None::<Pt>, 0)));
    }
    let quota = (if targets.is_some() {
        m.left(k)
    } else {
        m.left(k) / 3
    })
    .min(7500);
    let mut left = match grid {
        Some(Grid::Exterior(limit) | Grid::Aperture(limit)) => m.left(k).min(limit),
        _ => quota,
    };
    while let Some(Reverse((_, cost, node, prev, first, count))) = heap.pop() {
        if pred.contains_key(&node) {
            continue;
        }
        if left == 0 {
            break;
        }
        m.spend(k, 1);
        left -= 1;
        pred.insert(node, prev);
        let (p, l) = node;
        if targets.map_or_else(
            || p == z && faces.is_none_or(|v| v.1 == l),
            |ends| ends.contains(&p),
        ) {
            let mut path = Run {
                net: k.to_owned(),
                ..Default::default()
            };
            let mut at = node;
            while pred[&at] != at {
                let next = pred[&at];
                if next.1 != at.1 {
                    path.vias.push(b.via(at.0, None));
                } else {
                    append(&mut path, at.0, next.0, at.1);
                }
                at = next;
            }
            return Some(path);
        }
        let i = x.binary_search(&p.0).ok()?;
        let j = y.binary_search(&p.1).ok()?;
        let diagonal = |dx, dy, step| {
            if !direct || step == 0 {
                return None;
            }
            let q = p.plus(Pt(dx * step, dy * step));
            (x.binary_search(&q.0).is_ok() && y.binary_search(&q.1).is_ok()).then_some(q)
        };
        for q in [
            diagonal(-1, -1, h),
            diagonal(-1, 1, h),
            diagonal(1, -1, h),
            diagonal(1, 1, h),
            diagonal(-1, -1, half),
            diagonal(-1, 1, half),
            diagonal(1, -1, half),
            diagonal(1, 1, half),
            x.get(i + 1).map(|&v| Pt(v, p.1)),
            x.get(i.wrapping_sub(1)).map(|&v| Pt(v, p.1)),
            y.get(j + 1).map(|&v| Pt(p.0, v)),
            y.get(j.wrapping_sub(1)).map(|&v| Pt(p.0, v)),
        ]
        .into_iter()
        .flatten()
        {
            let bend = if prev.0 != p && direction(q.minus(p)) != direction(p.minus(prev.0)) {
                width
            } else {
                0
            };
            let length = if direct {
                distance(p, q) / 10
            } else {
                p.taxicab(q)
            };
            let g = cost + i64::from(length + bend);
            if pred.contains_key(&(q, l))
                || best.get(&(q, l)).is_some_and(|&v| v <= g)
                || !w.clear(k, Shape::stroke(p, q, width), l)
            {
                continue;
            }
            best.insert((q, l), g);
            heap.push(Reverse((g + estimate(q), g, (q, l), node, first, count)));
        }
        let layers_allowed = if direct { 4 } else { 2 };
        if count >= layers_allowed
            || p == prev.0
            || layers.iter().all(|&n| pred.contains_key(&(p, n)))
        {
            continue;
        }
        let v = b.via(p, None);
        if first.is_some_and(|q| {
            q.d2(p) < i64::from(v.anti + b.proc.min_line + width).pow(2)
                || !b.compatible(&v, &b.via(q, None))
        }) {
            continue;
        }
        if count > 1 {
            let mut cursor = node;
            let mut clear = true;
            while pred[&cursor] != cursor {
                let previous = pred[&cursor];
                if cursor.1 != previous.1
                    && (cursor.0.d2(p) < i64::from(v.anti + b.proc.min_line + width).pow(2)
                        || !b.compatible(&v, &b.via(cursor.0, None)))
                {
                    clear = false;
                    break;
                }
                cursor = previous;
            }
            if !clear {
                continue;
            }
        }
        let g = cost + i64::from(if direct { v.anti } else { v.anti * 3 });
        if layers
            .iter()
            .all(|&n| pred.contains_key(&(p, n)) || best.get(&(p, n)).is_some_and(|&v| v <= g))
        {
            continue;
        }
        if !*holes
            .entry(p)
            .or_insert_with(|| b.validate(&v).is_ok() && w.drill(k, &v))
        {
            continue;
        }
        for &n in layers {
            if pred.contains_key(&(p, n)) || best.get(&(p, n)).is_some_and(|&v| v <= g) {
                continue;
            }
            best.insert((p, n), g);
            heap.push(Reverse((
                g + estimate(p),
                g,
                (p, n),
                node,
                Some(p),
                count + 1,
            )));
        }
    }
    None
}

// Keep every reachable data member in the cost. A missing member never
// improves a length objective by making the corresponding bound disappear.
fn cost(b: &Board, board: &[Run]) -> (usize, usize, usize) {
    let lengths = board
        .iter()
        .filter_map(|r| b.flight_length(r).ok().map(|t| (&r.net, t)))
        .collect::<Map<_, _>>();
    let mut failed = 0;
    let mut missing = 0;
    for (a, z, t) in &b.d.pairs {
        match (lengths.get(a), lengths.get(z)) {
            (Some(x), Some(y)) => failed += usize::from((*x - *y).abs() > f64::from(*t) + 1e-8),
            _ => missing += 1,
        }
    }
    (failed + missing, missing, usize::MAX - board.len())
}

pub(super) fn retime(
    b: &Board,
    timed: &mut Vec<Run>,
    fans: &Map<usize, Run>,
    m: &mut Meter,
    history: &mut Vec<Value>,
    reserved: &Set<String>,
    critical: &[String],
) -> Res<()> {
    let mut high = Map::new();
    let lengths = timed
        .iter()
        .filter_map(|r| length(b, r).ok().map(|t| (&r.net, t)))
        .collect::<Map<_, _>>();
    for name in critical {
        if reserved.contains(name) || !b.nets[name].iter().all(|i| fans.contains_key(i)) {
            continue;
        }
        let distance = lengths.get(name).copied().unwrap_or(i64::MAX);
        high.insert(name, distance);
    }
    let mut priority = high
        .into_iter()
        .map(|(name, d)| (Reverse(d), name.clone()))
        .collect::<Vec<_>>();
    priority.sort();
    let priority = priority.into_iter().map(|(_, k)| k).collect::<Vec<_>>();
    let previous = cost(b, timed);
    if previous.0 == 0 || !priority.iter().any(|k| m.left(k) > 0) {
        return Ok(());
    }
    let fixed = timed
        .iter()
        .filter(|r| reserved.contains(&r.net) || b.plane(&r.net).is_some())
        .cloned()
        .collect();
    let (mut proposal, _) = trunks(b, m, fans, fixed, &priority, 1, true)?;
    tune::adjust(b, &mut proposal, fans, m, history)?;
    let candidate = cost(b, &proposal);
    let adopted = candidate < previous
        && candidate.1 <= previous.1
        && b.verify(&proposal)?.len() <= b.verify(timed)?.len();
    history.push(json!({"restart":"timed_trunks","expanded":m.work,"previous_unmet":previous.0,"candidate_unmet":candidate.0,"adopted":adopted}));
    if adopted {
        *timed = proposal
    }
    Ok(())
}
