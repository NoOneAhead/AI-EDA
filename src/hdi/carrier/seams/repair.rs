//! Optional pre-probe surface cleanup. Replace 1..=3 adjacent strokes
//! on a single face. A slide may also prune a fully retraced dead end.
//! Hints are conservative search aids. CAM must check the resulting union.
use super::*;

const CAP: usize = 1024;
const FACE_CAP: usize = 384;

fn protected(b: &Board, r: &Run) -> bool {
    b.d.locked.contains(&r.net)
        || b.d.coupled.iter().any(|p| p.nets.contains(&r.net))
        || b.d.pairs.iter().any(|(x, y, _)| x == &r.net || y == &r.net)
        || b.d.rules.power.is_some()
        || b.d.rules.clearance.contains_key(&r.net)
        || b.d.rules.width_um.contains_key(&r.net)
        || b.d.rules.pair_width_um.contains_key(&r.net)
        || !r.width_um.is_empty()
        || r.probe.is_some()
        || r.vias.iter().any(|v| {
            v.drill != Drill::Through
                || v.vip
                || v.filled
                || v.capped
                || !v.nfp.is_empty()
                || v.backdrill.is_some()
                || v.first != 1
                || v.last != b.n()
        })
        || b.nets[&r.net].iter().any(|&i| {
            b.pins[i]
                .land
                .as_ref()
                .is_none_or(|p| p.chamfer_um.is_some() || !p.extra_copper_um.is_empty())
        })
}

fn face(b: &Board, r: &Run, l: usize) -> Vec<Feature> {
    let mut v = features(b, r, l);
    // The face opposite a fixed via-in-pad has copper as well. Through-
    // component lands are already included by features().
    for (i, h) in b.fixed_barrels() {
        let p = &b.pins[*i];
        if p.net == r.net
            && p.l != l
            && h.layers().contains(&l)
            && !h.nfp.contains(&l)
            && p.land.as_ref().is_some_and(|p| p.pth_um.is_none())
        {
            v.push(Feature(Shape::circle(h.at, h.pad(l)), Kind::Pin));
        }
    }
    v
}

fn anchors(b: &Board, r: &Run, l: usize) -> Set<Pt> {
    b.nets[&r.net]
        .iter()
        .map(|&i| &b.pins[i])
        .filter(|p| p.l == l || p.land.as_ref().is_some_and(|p| p.pth_um.is_some()))
        .map(|p| p.at)
        .chain(
            b.barrels(std::slice::from_ref(r))
                .filter(|(k, v)| *k == r.net && v.layers().contains(&l) && !v.nfp.contains(&l))
                .map(|(_, v)| v.at),
        )
        .collect()
}

// Pins and barrels must stay in the same physical components on this
// face, even when a plane would conceal a cut in full-board verification.
fn islands(v: &[Feature]) -> Option<Set<Vec<Shape>>> {
    let mut found = Set::new();
    let mut done = vec![false; v.len()];
    for i in 0..v.len() {
        if done[i] {
            continue;
        }
        done[i] = true;
        let mut todo = vec![i];
        let mut ports = vec![];
        while let Some(j) = todo.pop() {
            if !matches!(v[j].1, Kind::Trace(_)) {
                ports.push(v[j].0);
            }
            for (k, f) in v.iter().enumerate() {
                if !done[k] && v[j].0.touches(f.0) {
                    done[k] = true;
                    todo.push(k);
                }
            }
        }
        if ports.is_empty() {
            return None;
        }
        ports.sort_unstable();
        found.insert(ports);
    }
    Some(found)
}

// Also retain explicit centreline connectivity for electrical extraction.
// New unanchored leaves cannot be justified by a nearby pad or trace.
fn topology(lines: &[Edge], l: usize, ports: &Set<Pt>) -> (Set<Vec<Pt>>, Set<Pt>) {
    let mut graph: Map<Pt, Vec<Pt>> = Map::new();
    for &(a, z, k) in lines {
        if k == l {
            graph.entry(a).or_default().push(z);
            graph.entry(z).or_default().push(a);
        }
    }
    let loose = graph
        .iter()
        .filter_map(|(p, q)| (q.len() == 1 && !ports.contains(p)).then_some(*p))
        .collect();
    let mut groups = Set::new();
    let mut visited = Set::new();
    for &start in ports {
        if !visited.insert(start) {
            continue;
        }
        let mut group = vec![];
        let mut todo = vec![start];
        while let Some(p) = todo.pop() {
            if ports.contains(&p) {
                group.push(p);
            }
            for &q in graph.get(&p).into_iter().flatten() {
                if visited.insert(q) {
                    todo.push(q);
                }
            }
        }
        group.sort_unstable();
        groups.insert(group);
    }
    (groups, loose)
}

#[derive(Default)]
struct Survey {
    slits: Set<(Shape, Shape)>,
    cells: Vec<Set<Pt>>,
    traces: Set<usize>,
}

impl Survey {
    fn measure(v: &[Feature], gap: i32) -> Res<Self> {
        require(v.len() <= FACE_CAP, "surface footprint limit")?;
        let mut s = Self::default();
        let shapes: Vec<_> = v.iter().map(|f| f.0).collect();
        for (i, &Feature(a, x)) in v.iter().enumerate() {
            for &Feature(z, y) in &v[..i] {
                if !a.too_close(z, gap) || a.touches(z) {
                    continue;
                }
                if exposed(a, z, v, gap)
                    || fill::parallel_slot(a, z, &shapes, gap).is_some()
                    || matches!((x, y), (Kind::Trace(_), Kind::Trace(_)))
                        && parallel_slot(a, z, v, gap)
                {
                    s.slits.insert((a.min(z), a.max(z)));
                    for item in [x, y] {
                        if let Kind::Trace(k) = item {
                            s.traces.insert(k);
                        }
                    }
                }
            }
        }
        // A diagonal can leave a partial slit even if the closest sampled
        // chord is covered. Include the complete strip in both comparisons.
        for [i, j] in slot_guard::exposed_pairs(&shapes, gap)? {
            let (a, z) = (shapes[i], shapes[j]);
            s.slits.insert((a.min(z), a.max(z)));
            for k in [i, j] {
                if let Kind::Trace(edge) = v[k].1 {
                    s.traces.insert(edge);
                }
            }
        }
        if v.len() >= 3 {
            for cells in pocket::diagonal::sealed(&shapes)? {
                for &Feature(g, kind) in v {
                    if let Kind::Trace(k) = kind
                        && cells.iter().any(|&p| g.too_close(Shape::circle(p, 0), 8))
                    {
                        s.traces.insert(k);
                    }
                }
                s.cells.push(cells.into_iter().collect());
            }
        }
        Ok(s)
    }

    fn count(&self) -> usize {
        self.slits.len() + self.cells.len()
    }

    fn improves(&self, old: &Self) -> bool {
        self.count() < old.count()
            && self.slits.is_subset(&old.slits)
            && self.cells.len() <= old.cells.len()
            && self.cells.iter().all(|c| old.cells.contains(c))
    }
}

fn chains(r: &Run, seeds: &Set<usize>, ports: &Set<Pt>) -> Vec<(Vec<usize>, Pt, Pt)> {
    let mut todo = vec![];
    let mut found = Map::new();
    for &k in seeds.iter().take(32) {
        let (p, z, _) = r.lines[k];
        todo.push((vec![k], p, z));
    }
    while let Some((keys, x, y)) = todo.pop() {
        if x == y || found.insert(keys.clone(), (x, y)).is_some() || keys.len() == 3 {
            continue;
        }
        let l = r.lines[keys[0]].2;
        for (joint, end) in [(x, y), (y, x)] {
            if ports.contains(&joint) {
                continue;
            }
            let next: Vec<_> = r
                .lines
                .iter()
                .copied()
                .enumerate()
                .filter(|(i, e)| !keys.contains(i) && e.2 == l)
                .filter_map(|(i, e)| opposite(e, joint).map(|pt| (i, pt)))
                .take(4 - keys.len())
                .collect();
            // Tree growth can visit the very same stroke from either end.
            // Replace all copies together, never cross a real branch or
            // exceed the existing three-stroke limit. Widths are uniform.
            if let Some(&(_, new)) = next.first()
                && keys.len() + next.len() <= 3
                && next.iter().all(|&(_, pt)| pt == new)
            {
                let mut more = keys.clone();
                more.extend(next.into_iter().map(|(k, _)| k));
                more.sort_unstable();
                todo.push((more, end, new));
            }
        }
    }
    found
        .into_iter()
        .map(|(keys, (x, y))| (keys, x, y))
        .collect()
}

fn legs(x: Pt, y: Pt, l: usize, gap: i32) -> Vec<Vec<Edge>> {
    let mut all = eco::local::paths(x, y, l);
    let d = y.minus(x);
    let short = d.0.abs().min(d.1.abs());
    if short >= 2 * gap && short < d.0.abs().max(d.1.abs()) {
        // A competing barrel can block one extreme, a pad the other.
        let step = |s| Pt(s * d.0.signum(), s * d.1.signum());
        let p = x.plus(step(short / 2));
        let q = y.minus(step(short - short / 2));
        all.push(vec![(x, p, l), (p, q, l), (q, y, l)]);
    }
    all
}

#[derive(Clone, Eq, PartialEq, Ord, PartialOrd)]
struct Plan {
    delta: i64,
    removed: Vec<usize>,
    added: Vec<Edge>,
    foot: bool,
}

fn ordinary_signal(b: &Board, r: &Run) -> bool {
    !(b.plane(&r.net).is_some()
        || r.net == b.d.ground
        || b.d.rules.width_um.contains_key(&r.net)
        || b.d.rules.priority.contains_key(&r.net)
        || b.d.rules.clearance.contains_key(&r.net)
        || b.d.rules.pair_width_um.contains_key(&r.net)
        || r.probe.is_some()
        || !r.width_um.is_empty())
}

// A tight opening between an SMT land and a barrel cannot always be
// relieved by moving the bend. Reuse both-face via moves, restricted to
// ordinary two-arm signal transitions. Never move toward the land.
pub(in crate::hdi::carrier) fn stand_off(
    b: &Board,
    r: &Run,
    issues: &slot_guard::Openings,
) -> Vec<(Run, Pt, Pt)> {
    if issues.slits.is_empty()
        || !ordinary_signal(b, r)
        || b.d.locked.contains(&r.net)
        || !fill::plain_route(r, b.n())
        || r.lines.len() > FACE_CAP
        || r.vias.len() > FACE_CAP
        || b.nets[&r.net].len() > FACE_CAP
    {
        return vec![];
    }
    let mut options = vec![];
    for (i, v) in r.vias.iter().enumerate() {
        let disc = Shape::circle(v.at, v.land);
        let close: Vec<_> = b.nets[&r.net]
            .iter()
            .map(|&k| &b.pins[k])
            .filter(|pin| {
                let pad = pin.shape();
                !disc.touches(pad)
                    && disc.too_close(pad, b.d.gap)
                    && issues.slits.iter().any(|&(l, p)| {
                        pin.l == l
                            && pad.too_close(Shape::circle(p, 0), b.d.gap)
                            && disc.too_close(Shape::circle(p, 0), b.d.gap)
                    })
            })
            .collect();
        if close.is_empty() {
            continue;
        }
        let arms: Vec<_> = r
            .lines
            .iter()
            .filter(|e| opposite(**e, v.at).is_some())
            .collect();
        if arms.len() != 2 || arms[0].2 == arms[1].2 {
            continue;
        }
        let mut candidates = candidates(b, r, Kind::Hole(i), true);
        candidates.sort_by_key(|q| (v.at.d2(q.vias[i].at), q.length()));
        for next in candidates {
            let at = next.vias[i].at;
            let new = Shape::circle(at, v.land);
            if close.iter().any(|pin| new.too_close(pin.shape(), b.d.gap))
                || ![1, b.n()].iter().all(|&layer| {
                    simple_tree(
                        &next
                            .lines
                            .iter()
                            .copied()
                            .filter(|p| p.2 == layer)
                            .collect::<Vec<_>>(),
                    )
                })
            {
                continue;
            }
            options.push((next, v.at, at));
            if options.len() >= 64 {
                return options;
            }
        }
    }
    options
}

// Preserve both ends of at most one adjacent stroke. A transition that
// would require more clearance changes stays outside this local pass.
pub(in crate::hdi::carrier) fn make_room(
    b: &Board,
    runs: &[Run],
    trial: &Run,
    at: Pt,
) -> Option<(usize, Run)> {
    let via = trial.vias.iter().find(|v| v.at == at)?;
    let mut hit = None;
    for (j, other) in runs.iter().enumerate() {
        if other.net == trial.net {
            continue;
        }
        for (i, &(a, z, layer)) in other.lines.iter().enumerate() {
            if ![1, b.n()].contains(&layer) {
                continue;
            }
            let disc = Shape::circle(at, via.pad(layer));
            let width = b.trace_width(other, i);
            let line = Shape::stroke(a, z, width);
            if !disc.too_close(line, b.d.gap) {
                continue;
            }
            if hit.is_some()
                || !ordinary_signal(b, other)
                || !fill::plain_route(other, b.n())
                || other.lines.len() > FACE_CAP
                || !pocket::movable(b, other, i)
                || matches!(other.net.as_str(), "OSCIN" | "OSCOUT")
            {
                return None;
            }
            let margin = (f64::from(b.d.gap) - disc.clearance(line)).ceil() as i32;
            if !(1..=b.d.gap).contains(&margin) {
                return None;
            }
            let diag = a.0 != z.0 && a.1 != z.1;
            let shift = if diag {
                (f64::from(margin) * std::f64::consts::SQRT_2).ceil() as i32
            } else {
                margin
            };
            let path = (0..2).find_map(|side| {
                let path = pocket::offset(a, z, shift, side)?;
                path.windows(2)
                    .all(|pair| !disc.too_close(Shape::stroke(pair[0], pair[1], width), b.d.gap))
                    .then_some(path)
            })?;
            let alt = pocket::edit(other, i, path);
            if !simple_tree(
                &alt.lines
                    .iter()
                    .copied()
                    .filter(|e| e.2 == layer)
                    .collect::<Vec<_>>(),
            ) {
                return None;
            }
            hit = Some((j, alt));
        }
    }
    hit
}

// Offset trials keep every stroke endpoint fixed. A notch at the elbow
// itself needs both strokes to move together. Preserve the two outer
// anchors, the face, the trace width and the total path length.
pub(in crate::hdi::carrier) fn signal_bends(b: &Board, r: &Run, i: usize) -> Vec<Run> {
    bends(b, r, i, false)
}

// On elongated pads a trace can run beside the land for longer than the
// short offsets cover. Enter the pad along the other leg, preserving both
// anchors and the octile length. Only after the short trials have failed.
pub(in crate::hdi::carrier) fn signal_entries(b: &Board, r: &Run, i: usize) -> Vec<Run> {
    bends(b, r, i, true)
}

fn bends(b: &Board, r: &Run, i: usize, entry: bool) -> Vec<Run> {
    let l = r.lines[i].2;
    if ![1, b.n()].contains(&l) || !ordinary_signal(b, r) {
        return vec![];
    }
    let ports = anchors(b, r, l);
    let mut out = vec![];
    for (keys, x, y) in chains(r, &Set::from([i]), &ports) {
        if keys.len() != 2 || !keys.iter().all(|&j| pocket::movable(b, r, j)) {
            continue;
        }
        let old = [r.lines[keys[0]], r.lines[keys[1]]];
        let Some(joint) = old.iter().find_map(|&e| opposite(e, x)) else {
            continue;
        };
        if r.lines.iter().enumerate().any(|(j, &(p, q, k))| {
            k == l && !keys.contains(&j) && Shape::stroke(p, q, 0).touches(Shape::circle(joint, 0))
        }) {
            continue;
        }
        let local = [2 * b.d.gap, 4 * b.d.gap];
        let spans = if entry {
            if !b.nets[&r.net].iter().any(|&k| {
                let pin = &b.pins[k];
                (pin.l == l || pin.land.as_ref().is_some_and(|p| p.pth_um.is_some()))
                    && [x, y].contains(&pin.at)
            }) || r.lines.len() > FACE_CAP
            {
                continue;
            }
            // A conflict at the far anchor may still allow a partial slide.
            &[8 * b.d.gap, i32::MAX]
        } else {
            &local
        };
        for &span in spans {
            let trim = |end: Pt| {
                let d = end.minus(joint);
                let t = span.min(d.0.abs().max(d.1.abs()));
                joint.plus(Pt(t * d.0.signum(), t * d.1.signum()))
            };
            let (p, q) = (trim(x), trim(y));
            for bends in legs(p, q, l, b.d.gap) {
                if bends.iter().any(|e| e.0 == joint || e.1 == joint) {
                    continue;
                }
                let mut added = vec![];
                if x != p {
                    added.push((x, p, l))
                }
                added.extend(bends);
                if y != q {
                    added.push((q, y, l))
                }
                if length(&added).abs_diff(length(&old)) > 1 || !simple_tree(&added) {
                    continue;
                }
                let trial = replace(r, &keys, &added);
                if entry
                    && (!simple_tree(
                        &trial
                            .lines
                            .iter()
                            .copied()
                            .filter(|e| e.2 == l)
                            .collect::<Vec<_>>(),
                    ) || added.iter().any(|&(p, q, _)| {
                        ports.iter().any(|&t| {
                            t != x && t != y && Shape::stroke(p, q, 0).touches(Shape::circle(t, 0))
                        })
                    }))
                {
                    continue;
                }
                if !out.contains(&trial) {
                    out.push(trial);
                }
            }
        }
    }
    out
}

fn length(lines: &[Edge]) -> i64 {
    lines
        .iter()
        .map(|&(a, z, _)| (a.d2(z) as f64).sqrt().round() as i64)
        .sum()
}

// Only candidate geometry generation here. No trial can be checked before
// the enclosing per-net meter has accepted the charge.
fn propose(r: &Run, s: &Survey, ports: &Set<Pt>, gap: i32, width: i32) -> Set<Plan> {
    let mut out = Set::new();
    let span = gap + width;
    for (keys, p, q) in chains(r, &s.traces, ports) {
        let l = r.lines[keys[0]].2;
        let old: Vec<_> = keys.iter().map(|&i| r.lines[i]).collect();
        let mut ends = vec![(p, q)];
        for (a, z) in [(p, q), (q, p)] {
            for (i, &e) in r.lines.iter().enumerate() {
                if e.2 == l
                    && !keys.contains(&i)
                    && let Some(t) = opposite(e, a)
                    && t.d2(a) <= i64::from(8 * span).pow(2)
                {
                    ends.push((t, z));
                    if ends.len() >= 9 {
                        break;
                    }
                }
            }
        }
        for (n, (x, y)) in ends.into_iter().enumerate() {
            for added in legs(x, y, l, gap) {
                let delta = length(&added) - length(&old);
                if delta > i64::from(2 * span) || added == old {
                    continue;
                }
                out.insert(Plan {
                    delta,
                    removed: keys.clone(),
                    added,
                    foot: n != 0,
                });
                if out.len() == CAP {
                    return out;
                }
            }
        }
    }
    out
}

// A barrel facing the middle of a straight may need far less space
// than cutting the entire elbow. Shift towards the return leg by only
// the measured deficit. Keep both external endpoints and every barrel.
fn inset_elbows(r: &Run, s: &Survey, ports: &Set<Pt>, gap: i32, width: i32) -> Set<Plan> {
    let mut out = Set::new();
    if s.slits.is_empty() || r.vias.is_empty() {
        return out;
    }
    for (removed, p, q) in chains(r, &s.traces, ports) {
        let [i, j] = removed[..] else { continue };
        let l = r.lines[i].2;
        let old = [r.lines[i], r.lines[j]];
        for (a, z) in [(p, q), (q, p)] {
            let Some(c) = old.iter().find_map(|&e| opposite(e, a)) else {
                continue;
            };
            if !(a.0 == c.0 && c.1 == z.1 || a.1 == c.1 && c.0 == z.0) {
                continue;
            }
            let line = Shape::stroke(a, c, width);
            let d = c.minus(a);
            let t = z.minus(c);
            for via in &r.vias {
                let hole = Shape::circle(via.at, via.pad(l));
                if !via.layers().contains(&l)
                    || via.nfp.contains(&l)
                    || !s.slits.contains(&(line.min(hole), line.max(hole)))
                {
                    continue;
                }
                let foot = closest(via.at, line);
                let side = foot.minus(via.at);
                let away = side.0 * t.0.signum() + side.1 * t.1.signum();
                let shift = gap + hole.radius + line.radius - away;
                if away <= hole.radius + line.radius
                    || foot == c
                    || !(1..a.taxicab(foot).min(c.taxicab(z))).contains(&shift)
                {
                    continue;
                }
                let mv = Pt(t.0.signum() * shift, t.1.signum() * shift);
                let h = a
                    .plus(mv)
                    .plus(Pt(d.0.signum() * shift, d.1.signum() * shift));
                let v = c.plus(mv);
                let added = vec![(a, h, l), (h, v, l), (v, z, l)];
                out.insert(Plan {
                    delta: length(&added) - length(&old),
                    removed: removed.clone(),
                    added,
                    foot: false,
                });
                if out.len() == CAP {
                    return out;
                }
            }
        }
    }
    out
}

// Between crowded pads, moving a whole leg can collide with a via.
// Slide just the diagonal between the two parallel approaches. The
// axial length is conserved and the contacts stay at both endpoints.
fn slide_diagonal(r: &Run, s: &Survey, ports: &Set<Pt>, gap: i32) -> Set<Plan> {
    let mut out = Set::new();
    if s.slits.is_empty() {
        return out;
    }
    for (removed, p, q) in chains(r, &s.traces, ports) {
        if removed.len() < 2 {
            continue;
        }
        let l = r.lines[removed[0]].2;
        let d = q.minus(p);
        let short = d.0.abs().min(d.1.abs());
        let extra = d.0.abs().max(d.1.abs()) - short;
        if short == 0 || extra < 2 * gap {
            continue;
        }
        let dir = |n| {
            if d.0.abs() > d.1.abs() {
                Pt(d.0.signum() * n, 0)
            } else {
                Pt(0, d.1.signum() * n)
            }
        };
        let old: Vec<_> = removed.iter().map(|&i| r.lines[i]).collect();
        // A via opposite a pad can leave only a narrow interval for
        // the elbow. Include the actual shortage beside its original
        // axial approach, in addition to the coarse interior samples.
        let mut stops = Set::from([gap, extra - gap, extra / 2]);
        for &edge in &old {
            let Some(end) = opposite(edge, p) else {
                continue;
            };
            let offset = p.taxicab(end);
            if p.plus(dir(offset)) != end {
                continue;
            }
            for &(x, y) in s.slits.iter().take(8) {
                let shift = (f64::from(gap) - x.clearance(y)).ceil() as i32;
                for stop in [offset - shift, offset + shift] {
                    if (gap..=extra - gap).contains(&stop) {
                        stops.insert(stop);
                    }
                }
            }
        }
        // A rooted tree can contain a shorter coincident stem from a
        // previous terminal. Keep every port and branch. Prune one
        // backtrack only if it would otherwise leave a dangling tip.
        let attach = |p: Pt, end: Pt, cut: &mut Vec<usize>| {
            let within = |to: Pt, joint: Pt| {
                let a = joint.taxicab(p);
                a > 0 && joint != to && a + joint.taxicab(to) == p.taxicab(to)
            };
            r.lines
                .iter()
                .enumerate()
                .filter(|(i, e)| e.2 == l && !removed.contains(i))
                .filter_map(|(i, &e)| opposite(e, p).map(|x| (i, x)))
                .find(|&(_, x)| {
                    within(end, x)
                        && old.iter().any(|&e| {
                            opposite(e, p)
                                .is_some_and(|y| (p.0 == y.0 || p.1 == y.1) && within(y, x))
                        })
                })
                .map_or(p, |(i, x)| {
                    if cut.len() == removed.len()
                        && !ports.contains(&p)
                        && r.lines
                            .iter()
                            .filter(|&&e| e.2 == l && opposite(e, p).is_some())
                            .count()
                            == 2
                    {
                        cut.push(i);
                    }
                    x
                })
        };
        for dist in stops {
            let a = p.plus(dir(dist));
            let z = q.minus(dir(extra - dist));
            let added = vec![(p, a, l), (a, z, l), (z, q, l)];
            if length(&added) != length(&old) || added == old {
                continue;
            }
            let mut added = added;
            let mut cut = removed.clone();
            added[0].0 = attach(p, a, &mut cut);
            added[2].1 = attach(q, z, &mut cut);
            cut.sort_unstable();
            let prev: Vec<_> = cut.iter().map(|&i| r.lines[i]).collect();
            out.insert(Plan {
                delta: length(&added) - length(&prev),
                removed: cut,
                added,
                foot: false,
            });
            if out.len() == CAP {
                return out;
            }
        }
    }
    out
}

fn compatible(old: &Run, p: &Plan, w: &World<'_>) -> bool {
    let l = p.added[0].2;
    let width = w.b.width(&old.net);
    let pressure = w.b.proc.registration + w.b.proc.etch;
    simple_tree(&p.added)
        && p.added.iter().all(|&edge| {
            let (a, z, _) = edge;
            let g = Shape::stroke(a, z, width);
            w.clear(&old.net, g, l)
                && w.marks.iter().filter(|m| m.l == l).all(|m| {
                    m.k == old.net || m.mask.is_none_or(|mask| !g.too_close(mask, pressure))
                })
                && old
                    .lines
                    .iter()
                    .enumerate()
                    .all(|(i, &e)| e.2 != l || p.removed.contains(&i) || simple_tree(&[edge, e]))
        })
}

fn digest(r: &Run) -> String {
    hash(&json!(r).to_string())
}

pub(in crate::hdi) fn outer(b: &Board, runs: &mut [Run], charge: impl FnMut(&str) -> bool) -> V {
    search(b, runs, charge, None, false)
}

pub(in crate::hdi) fn assembly_outer(b: &Board, runs: &mut [Run]) -> V {
    search(b, runs, |_| true, None, true)
}

// Opt-in sibling of the append-only fill. Do not touch the protected
// routes, holes, widths or branches. Keep the original bus search intact.
pub(in crate::hdi) fn trim_outer(b: &Board, runs: &mut [Run], extra: &Set<String>) -> V {
    let blocked = fill::outer_guard(b, runs, extra)?;
    let mut report = search(b, runs, |_| true, Some(&blocked), false)?;
    report["protected"] = json!(blocked);
    Ok(report)
}

// A narrow pad-to-barrel opening has no trace witness. Only nominate
// arms actually incident on that barrel, on the same face.
fn seed_arms(start: &mut Survey, v: &[Feature], r: &Run, l: usize) {
    for &Feature(h, k) in v {
        let Kind::Hole(i) = k else { continue };
        if v.iter()
            .any(|&Feature(p, k)| k == Kind::Pin && start.slits.contains(&(h.min(p), h.max(p))))
        {
            for (j, &(a, z, side)) in r.lines.iter().enumerate() {
                if side == l && (a == r.vias[i].at || z == r.vias[i].at) {
                    start.traces.insert(j);
                }
            }
        }
    }
}

fn minor(r: &Run, p: &Plan) -> bool {
    let [(x, y, _), (_, z, _)] = p.added[..] else {
        return false;
    };
    // Exactly one axis and one diagonal, with no backtracking.
    let a = y.minus(x);
    let b = z.minus(y);
    let diagonal = |p: Pt| p.0.abs() == p.1.abs() && p.0 != 0;
    if !(diagonal(a) && (b.0 == 0 || b.1 == 0) || diagonal(b) && (a.0 == 0 || a.1 == 0))
        || x.taxicab(y) + y.taxicab(z) != x.taxicab(z)
    {
        return false;
    }
    if p.foot {
        // propose() can only transfer onto the other end of a retained
        // local segment. Restrict that new attachment to a via centre.
        let added = |t| p.removed.iter().all(|&i| opposite(r.lines[i], t).is_none());
        return p.delta < 0
            && r.vias
                .iter()
                .any(|v| (v.at == x || v.at == z) && added(v.at));
    }
    let [i, j] = p.removed[..] else { return false };
    let corner = x.plus(b);
    p.delta == 0
        && [(i, j), (j, i)].iter().any(|&(m, n)| {
            opposite(r.lines[m], x) == Some(corner) && opposite(r.lines[n], z) == Some(corner)
        })
}

fn search(
    b: &Board,
    runs: &mut [Run],
    mut charge: impl FnMut(&str) -> bool,
    trim: Option<&Set<String>>,
    slide: bool,
) -> V {
    require(
        b.d.probes.is_empty()
            && runs.iter().all(|r| r.probe.is_none())
            && b.verify(runs)?.is_empty(),
        "surface cleanup before probes",
    )?;
    let before = hash(&json!(runs).to_string());
    let mut log = vec![];
    let mut held = vec![];
    let mut tried = 0;
    let mut by_net: Map<String, usize> = Map::new();
    let mut rejected: Map<&str, usize> = Map::new();
    let mut w = World::new(b)?;
    for r in runs.iter() {
        w.insert(r)?;
    }
    for idx in 0..runs.len() {
        let net = runs[idx].net.clone();
        if protected(b, &runs[idx]) || trim.is_some_and(|s| s.contains(&net)) {
            continue;
        }
        'faces: for l in [1, b.n()] {
            let ports = anchors(b, &runs[idx], l);
            if !runs[idx].lines.iter().any(|e| e.2 == l) {
                continue;
            }
            loop {
                let v = face(b, &runs[idx], l);
                let mut start = match Survey::measure(&v, b.d.gap) {
                    Ok(s) => s,
                    Err(e) => {
                        held.push(json!({"net":net,"layer":l,"reason":e}));
                        break;
                    }
                };
                if start.count() == 0 {
                    break;
                }
                if trim.is_some() {
                    seed_arms(&mut start, &v, &runs[idx], l);
                }
                let Some(groups) = islands(&v) else {
                    held.push(json!({"net":net,"layer":l,"reason":"unanchored face"}));
                    break;
                };
                let graph = topology(&runs[idx].lines, l, &ports);
                let mut win = false;
                let plans = propose(&runs[idx], &start, &ports, b.d.gap, b.width(&net));
                let extra = if trim.is_none() && tried + plans.len() < CAP {
                    inset_elbows(&runs[idx], &start, &ports, b.d.gap, b.width(&net))
                } else {
                    Set::new()
                };
                let slides = if slide && tried + plans.len() + extra.len() < CAP {
                    slide_diagonal(&runs[idx], &start, &ports, b.d.gap)
                } else {
                    Set::new()
                };
                for plan in plans.into_iter().chain(extra).chain(slides) {
                    if tried >= CAP || !charge(&net) {
                        held.push(json!({"net":net,"layer":l,"reason":"budget","remaining":start.count()}));
                        break 'faces;
                    }
                    tried += 1;
                    *by_net.entry(net.clone()).or_default() += 1;
                    if (trim.is_some() && !minor(&runs[idx], &plan))
                        || !compatible(&runs[idx], &plan, &w)
                    {
                        *rejected.entry("geometry").or_default() += 1;
                        continue;
                    }
                    let alt = replace(&runs[idx], &plan.removed, &plan.added);
                    let after = topology(&alt.lines, l, &ports);
                    if graph.0 != after.0 || !after.1.is_subset(&graph.1) {
                        *rejected.entry("terminal_graph").or_default() += 1;
                        continue;
                    }
                    let changed = face(b, &alt, l);
                    if islands(&changed).as_ref() != Some(&groups) {
                        *rejected.entry("physical_islands").or_default() += 1;
                        continue;
                    }
                    let Ok(next) = Survey::measure(&changed, b.d.gap) else {
                        *rejected.entry("unresolved").or_default() += 1;
                        continue;
                    };
                    if !next.improves(&start) {
                        *rejected.entry("surface").or_default() += 1;
                        continue;
                    }
                    let prev = std::mem::replace(&mut runs[idx], alt);
                    if !b.verify(runs).is_ok_and(|open| open.is_empty()) {
                        runs[idx] = prev;
                        *rejected.entry("verify").or_default() += 1;
                        continue;
                    }
                    let removed: Vec<_> = plan.removed.iter().map(|&i| prev.lines[i]).collect();
                    log.push(json!({"net":net,"layer":l,"before":start.count(),"after":next.count(),
                        "kind":(if plan.foot {"foot"} else {"elbow"}),"remove":plan.removed,"removed":removed,
                        "added":plan.added,"delta_um":plan.delta,"before_sha256":digest(&prev),"after_sha256":digest(&runs[idx])}));
                    w = World::new(b)?;
                    for r in runs.iter() {
                        w.insert(r)?;
                    }
                    win = true;
                    break;
                }
                if !win {
                    held.push(json!({"net":net,"layer":l,"remaining":start.count(),"reason":"no local improvement"}));
                    break;
                }
            }
        }
    }
    Ok(
        json!({"edits":log,"held":held,"tried":tried,"tried_by_net":by_net,"rejected":rejected,
        "before_sha256":before,"after_sha256":hash(&json!(runs).to_string()),
        "scope":"Local centreline and surface search only. Recheck actual CAM, probes and electrical limits."}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn diagonal_slide_preserves_endpoints_length_and_branch_points() {
        let [p, u, v, q] = [Pt(0, 0), Pt(0, 800), Pt(200, 1000), Pt(200, 1600)];
        let r = Run {
            lines: vec![(p, u, 1), (u, v, 1), (v, q, 1)],
            ..Run::default()
        };
        let line = Shape::stroke(p, u, 150);
        let pad = Shape::rect(q, Pt(300, 1200));
        let survey = Survey {
            traces: Set::from([0]),
            slits: Set::from([(line, pad)]),
            ..Survey::default()
        };
        let planes = slide_diagonal(&r, &survey, &Set::from([p, q]), 150);
        let mut found = false;
        for m in planes {
            assert_eq!(m.delta, 0);
            assert_eq!(r.length(), replace(&r, &m.removed, &m.added).length());
            if m.removed.len() == 3 {
                found = true;
                assert!(m.added.iter().any(|&edge| opposite(edge, p).is_some()));
                assert!(m.added.iter().any(|&edge| opposite(edge, q).is_some()));
            }
        }
        assert!(found);
        assert!(slide_diagonal(&r, &survey, &Set::from([p, u, q]), 150).is_empty());
    }

    #[test]
    fn approach_shift_includes_the_actual_slit_shortage() {
        // Neither the midpoint nor an end sample fits the open corridor.
        let [p, u, v, q] = [Pt(0, 0), Pt(720, 0), Pt(820, 100), Pt(1520, 100)];
        let r = Run {
            lines: vec![(p, u, 1), (u, v, 1), (v, q, 1)],
            ..Run::default()
        };
        let arm = Shape::stroke(p, u, 150);
        let pad = Shape::rect(q, Pt(1200, 300));
        let survey = Survey {
            traces: Set::from([0]),
            slits: Set::from([(arm, pad)]),
            ..Survey::default()
        };
        assert_eq!(arm.clearance(pad), 125.0);
        let plans = slide_diagonal(&r, &survey, &Set::from([p, q]), 150);
        let slide = plans
            .iter()
            .find(|m| {
                m.removed.len() == 3 && m.added.iter().any(|&e| opposite(e, p) == Some(Pt(695, 0)))
            })
            .unwrap();
        assert_eq!(
            r.length(),
            replace(&r, &slide.removed, &slide.added).length()
        );
        assert_eq!(Shape::stroke(p, Pt(695, 0), 150).clearance(pad), 150.0);

        let mut branch = r.clone();
        let join = Pt(100, 0);
        branch.lines.push((join, p, 1));
        let ports = Set::from([join, q]);
        let slides = slide_diagonal(&branch, &survey, &ports, 150);
        let short = slides.iter().find(|m| m.removed.len() == 4).unwrap();
        let reduced = replace(&branch, &short.removed, &short.added);
        assert_eq!(short.delta, -200);
        assert_eq!(
            topology(&branch.lines, 1, &ports),
            topology(&reduced.lines, 1, &ports)
        );
        assert!(simple_tree(&reduced.lines));
        let anchored = Set::from([p, join, q]);
        assert!(
            slide_diagonal(&branch, &survey, &anchored, 150)
                .iter()
                .all(|m| m.removed.len() <= 3)
        );
        branch.lines.push((p, Pt(0, -400), 1));
        assert!(
            slide_diagonal(&branch, &survey, &ports, 150)
                .iter()
                .all(|m| m.removed.len() <= 3)
        );
    }

    #[test]
    fn coincident_strokes_are_one_direction_but_split_routes_and_anchors_stop_search() {
        let (a, b, c, d) = (Pt(0, 0), Pt(500, 0), Pt(900, 400), Pt(900, -400));
        let mut r = Run {
            lines: vec![(a, b, 1), (b, c, 1), (c, b, 1), (b, d, 4)],
            ..Run::default()
        };
        let connected = |r: &Run, points: Set<Pt>| {
            chains(r, &Set::from([0]), &points)
                .iter()
                .any(|(v, _, _)| v == &[0, 1, 2])
        };
        assert!(connected(&r, Set::from([a, c])));
        assert!(!connected(&r, Set::from([a, b, c])));
        r.lines[2] = (b, d, 1);
        assert!(!connected(&r, Set::from([a, c, d])));
        r.lines[2] = (c, b, 1);
        r.lines.push((b, c, 1));
        assert!(!connected(&r, Set::from([a, c])));
    }

    #[test]
    fn arm_seed_exchanges_same_two_steps_and_preserves_the_barrel() {
        let (p, q, t) = (Pt(0, 0), Pt(600, 0), Pt(1000, 400));
        let mut r = Run {
            lines: vec![(p, q, 1), (q, t, 1), (t, Pt(1000, 800), 4)],
            ..Run::default()
        };
        r.vias.push(
            parse(&json!({"drill":"through","at":t,"first":1,"last":4,
            "tool":260,"finished":220,"plate":20,"land":500,"anti":800}))
            .unwrap(),
        );
        let pad = Shape::rect(p, Pt(1300, 1000));
        let barrel = Shape::circle(t, 500);
        let mut s = Survey::default();
        s.slits.insert((pad.min(barrel), pad.max(barrel)));
        seed_arms(
            &mut s,
            &[Feature(pad, Kind::Pin), Feature(barrel, Kind::Hole(0))],
            &r,
            1,
        );
        assert_eq!(s.traces, Set::from([1]));
        let plans = propose(&r, &s, &Set::from([p, t]), 150, 180);
        assert!(plans.iter().any(|m| !m.foot && minor(&r, m)));
        assert!(!plans.iter().any(|m| m.foot && minor(&r, m)));
    }

    #[test]
    fn shorter_foot_requires_a_retained_edge_to_a_real_via() {
        let (a, b, c, p, v) = (
            Pt(0, 800),
            Pt(1100, -300),
            Pt(1100, -1000),
            Pt(900, -1200),
            Pt(900, 0),
        );
        let mut r = Run {
            lines: vec![(a, b, 1), (b, c, 1), (c, p, 1), (p, v, 1)],
            ..Run::default()
        };
        let mut s = Survey::default();
        s.traces.insert(1);
        let plans = propose(&r, &s, &Set::from([a, p, v]), 150, 180);
        assert!(!plans.iter().any(|m| m.foot && minor(&r, m)));
        r.vias.push(
            parse(&json!({"drill":"through","at":v,"first":1,"last":4,
            "tool":260,"finished":220,"plate":20,"land":500,"anti":800}))
            .unwrap(),
        );
        assert!(
            plans
                .iter()
                .any(|m| m.foot && minor(&r, m) && m.removed.len() == 3)
        );
    }

    #[test]
    fn split_diagonal_conserves_manhattan_projection() {
        let a = Pt(40, 270);
        let z = Pt(2040, -130);
        let paths = legs(a, z, 3, 100);
        assert!(paths.contains(&vec![
            (a, Pt(240, 70), 3),
            (Pt(240, 70), Pt(1840, 70), 3),
            (Pt(1840, 70), z, 3)
        ]));
        assert_eq!(
            legs(a, Pt(40, 400), 3, 100),
            vec![vec![(a, Pt(40, 400), 3)]]
        );
    }

    #[test]
    fn moving_a_foot_requires_an_unchanged_path_back_to_the_original_anchor() {
        let (p, q, z) = (Pt(0, 0), Pt(200, 200), Pt(400, 200));
        let ports = Set::from([p, q, z]);
        let r = Run {
            lines: vec![(p, q, 1), (q, z, 1)],
            ..Run::default()
        };
        let start = topology(&r.lines, 1, &ports);
        let mut survey = Survey::default();
        survey.traces.insert(1);
        let plans = propose(&r, &survey, &ports, 100, 100);
        assert!(plans.iter().any(|m| {
            let alt = replace(&r, &m.removed, &m.added);
            m.foot && simple_tree(&alt.lines) && topology(&alt.lines, 1, &ports) == start
        }));
        assert_ne!(topology(&[(p, z, 1)], 1, &ports).0, start.0);
        assert_ne!(topology(&[(p, q, 1), (q, z, 2)], 1, &ports).0, start.0);
        let with_stub = [(p, q, 1), (q, z, 1), (z, Pt(800, 200), 1)];
        assert_eq!(topology(&with_stub, 1, &ports).1, Set::from([Pt(800, 200)]));
        assert!(
            chains(&r, &survey.traces, &ports)
                .iter()
                .all(|v| v.0.len() == 1)
        );
    }

    #[test]
    fn disconnected_stroke_and_moving_slots_are_not_improvements() {
        let p = Shape::circle(Pt(400, 400), 200);
        let q = Shape::circle(Pt(1000, 400), 200);
        let orphan = Feature(
            Shape::stroke(Pt(10, 1200), Pt(1200, 1200), 100),
            Kind::Trace(0),
        );
        let v = [Feature(p, Kind::Pin), Feature(q, Kind::Hole(0)), orphan];
        assert!(islands(&v).is_none());
        let mut s = Survey::default();
        s.slits.insert((p, q));
        s.slits.insert((p, orphan.0));
        let mut alt = Survey::default();
        alt.slits.insert((q, orphan.0));
        assert!(!alt.improves(&s));
        alt.slits.clear();
        alt.cells.push(Set::from([Pt(540, 400)]));
        assert!(!alt.improves(&s));
        assert!(Survey::default().improves(&s));
    }

    #[test]
    fn barrel_inset_uses_only_required_gap_and_preserves_endpoints() {
        for swap in [true, false] {
            for dx in [-1, 1] {
                for dy in [-1, 1] {
                    let at = |x: i32, y: i32| {
                        let p = if swap {
                            Pt(dy * y, dx * x)
                        } else {
                            Pt(dx * x, dy * y)
                        };
                        p.plus(Pt(6000, 6000))
                    };
                    let (a, c, z, hole) = (at(0, 0), at(0, 2500), at(900, 2500), at(-300, 1200));
                    let mut r = Run {
                        lines: vec![(z, c, 1), (a, c, 1)],
                        ..Default::default()
                    };
                    r.vias.push(
                        parse(&json!({"drill":"through","at":hole,"first":1,"last":4,
                        "tool":240,"finished":200,"plate":20,"land":400,"anti":660}))
                        .unwrap(),
                    );
                    let circle = Shape::circle(hole, 400);
                    let features = |lines: &[Edge]| {
                        let mut all = vec![
                            Feature(circle, Kind::Hole(0)),
                            Feature(Shape::circle(a, 400), Kind::Pin),
                            Feature(Shape::circle(z, 400), Kind::Pin),
                        ];
                        all.extend(lines.iter().enumerate().map(|(i, &(x, y, _))| {
                            Feature(Shape::stroke(x, y, 100), Kind::Trace(i))
                        }));
                        all
                    };
                    let original = features(&r.lines);
                    let s = Survey::measure(&original, 120).unwrap();
                    let ports = Set::from([a, z, hole]);
                    let plans = inset_elbows(&r, &s, &ports, 120, 100);
                    assert_eq!(plans.len(), 1);
                    let plan = plans.first().unwrap();
                    assert!(!plan.foot && plan.delta == -41);
                    assert_eq!(
                        plan.added,
                        [
                            (a, at(70, 70), 1),
                            (at(70, 70), at(70, 2500), 1),
                            (at(70, 2500), z, 1)
                        ]
                    );
                    let changed = features(&plan.added);
                    assert!(simple_tree(&plan.added));
                    assert_eq!(
                        topology(&r.lines, 1, &ports),
                        topology(&plan.added, 1, &ports)
                    );
                    assert_eq!(islands(&original), islands(&changed));
                    assert!(Survey::measure(&changed, 120).unwrap().improves(&s));
                    assert!(Shape::stroke(at(69, 69), at(69, 2500), 100).too_close(circle, 120));
                    assert!(!Shape::stroke(at(70, 70), at(70, 2500), 100).too_close(circle, 120));
                    assert!(inset_elbows(&r, &s, &Set::from([a, c, z, hole]), 120, 100).is_empty());
                    r.lines.push((c, at(-1000, 2500), 1));
                    assert!(inset_elbows(&r, &s, &ports, 120, 100).is_empty());
                }
            }
        }
    }
}
