//! Local search for narrow openings in same-net surface copper.
//! A conservative witness directs the search. The independent CAM
//! checker still examines actual apertures and the full polygon union.
use super::*;
use crate::model::Shape;
pub(in crate::hdi) mod fill;
pub(in crate::hdi) mod joints;
pub(in crate::hdi) mod power_face;
pub(in crate::hdi) mod repair;

#[derive(Clone, Copy, Eq, PartialEq, Ord, PartialOrd, Debug)]
enum Kind {
    Pin,
    Trace(usize),
    Hole(usize),
}

#[derive(Clone, Copy)]
struct Feature(Shape, Kind);

fn ends(s: Shape) -> [Pt; 4] {
    let a = s.lo;
    let b = s.hi;
    let c = Pt(a.0, b.1);
    let d = Pt(b.0, a.1);
    match s.diagonal {
        0 => [a, b, c, d],
        1 => [a, b, a, b],
        _ => [c, d, c, d],
    }
}

fn closest(p: Pt, s: Shape) -> Pt {
    if s.diagonal == 0 {
        return Pt(p.0.clamp(s.lo.0, s.hi.0), p.1.clamp(s.lo.1, s.hi.1));
    }
    let [a, b, ..] = ends(s);
    let d = p.minus(a);
    let t = ((d.0 + s.diagonal * d.1) / 2).clamp(0, b.0 - a.0);
    a.plus(Pt(t, t * s.diagonal))
}

fn exposed(a: Shape, b: Shape, all: &[Feature], gap: i32) -> bool {
    witness(a, b, all, gap).is_some()
}

fn witness(a: Shape, b: Shape, all: &[Feature], gap: i32) -> Option<(Pt, Pt)> {
    if a.touches(b) || !a.too_close(b, gap) {
        return None;
    }
    let candidates = ends(a)
        .into_iter()
        .map(|u| (u, closest(u, b)))
        .chain(ends(b).into_iter().map(|z| (closest(z, a), z)));
    let (p, q) = candidates.min_by_key(|(u, z)| u.d2(*z))?;
    let d = (p.d2(q) as f64).sqrt();
    let open = d - f64::from(a.radius + b.radius);
    if open <= 0. || open >= f64::from(gap) {
        return None;
    }
    // At most 32 interior samples. This is a search heuristic, not a DFM grade.
    let steps = (open.ceil() as i32).clamp(2, 33);
    for k in 1..steps {
        let t = (f64::from(a.radius) + open * f64::from(k) / f64::from(steps)) / d;
        let r = q.minus(p);
        let v = p.plus(Pt(
            (t * f64::from(r.0)).round() as i32,
            (t * f64::from(r.1)).round() as i32,
        ));
        let dot = Shape::circle(v, 0);
        if !all.iter().any(|f| f.0.touches(dot)) {
            let edge = |radius: f64| {
                p.plus(Pt(
                    (f64::from(r.0) * radius / d).round() as i32,
                    (f64::from(r.1) * radius / d).round() as i32,
                ))
            };
            return Some((edge(f64::from(a.radius)), edge(d - f64::from(b.radius))));
        }
    }
    None
}

// A parallel slot can be hidden at *both* ends by a pad and a via. Sample
// equal-width traces over the projected overlap. CAM still checks the full strip.
fn parallel_slot(a: Shape, b: Shape, all: &[Feature], gap: i32) -> bool {
    if a.radius != b.radius
        || a.diagonal != b.diagonal
        || (a.lo.0 == a.hi.0) != (b.lo.0 == b.hi.0)
        || a.touches(b)
        || !a.too_close(b, gap)
    {
        return false;
    }
    let [p, q, ..] = ends(b);
    let start = closest(p, a);
    let step = closest(q, a).minus(start);
    step != Pt(0, 0)
        && (1..8).any(|i| {
            let u = start.plus(Pt(i * step.0 / 8, i * step.1 / 8));
            let z = closest(u, b);
            let dot = Shape::circle(Pt((u.0 + z.0) / 2, (u.1 + z.1) / 2), 0);
            !all.iter().any(|f| f.0.touches(dot))
        })
}

fn features(b: &Board, r: &Run, layer: usize) -> Vec<Feature> {
    let mut items = vec![];
    for &i in &b.nets[&r.net] {
        let p = &b.pins[i];
        if p.l == layer || p.land.as_ref().is_some_and(|land| land.pth_um.is_some()) {
            items.push(Feature(p.shape(), Kind::Pin));
            if layer == p.l
                && let Some(land) = &p.land
            {
                for &[x, y, w, h] in &land.extra_copper_um {
                    items.push(Feature(
                        Shape::rect(p.at.plus(Pt(x, y)), Pt(w, h)),
                        Kind::Pin,
                    ));
                }
            }
        }
    }
    for (i, v) in r.vias.iter().enumerate() {
        if v.layers().contains(&layer) && !v.nfp.contains(&layer) {
            items.push(Feature(Shape::circle(v.at, v.pad(layer)), Kind::Hole(i)));
        }
    }
    for (i, &(a, z, l)) in r.lines.iter().enumerate() {
        if l == layer {
            items.push(Feature(
                Shape::stroke(a, z, b.trace_width(r, i)),
                Kind::Trace(i),
            ));
        }
    }
    items
}

fn inspect(b: &Board, r: &Run) -> Vec<(Kind, Kind)> {
    inspect_mode(b, r, false)
}

fn inspect_mode(b: &Board, r: &Run, private: bool) -> Vec<(Kind, Kind)> {
    let mut issues = vec![];
    for layer in [1, b.n()] {
        let items = features(b, r, layer);
        if items.len() > 1024 {
            continue;
        }
        for (i, a) in items.iter().enumerate() {
            for v in &items[i + 1..] {
                if exposed(a.0, v.0, &items, b.d.gap)
                    || private
                        && matches!((a.1, v.1), (Kind::Trace(_), Kind::Trace(_)))
                        && parallel_slot(a.0, v.0, &items, b.d.gap)
                {
                    issues.push((a.1, v.1));
                }
            }
        }
    }
    issues
}

type Edge = (Pt, Pt, usize);

pub(super) fn replace(r: &Run, remove: &[usize], added: &[Edge]) -> Run {
    let mut alt = r.clone();
    alt.width_um.clear();
    alt.lines.clear();
    for (i, &e) in r.lines.iter().enumerate() {
        if !remove.contains(&i) {
            if let Some(&width) = r.width_um.get(&i) {
                alt.width_um.insert(alt.lines.len(), width);
            }
            alt.lines.push(e);
        }
    }
    alt.lines.extend_from_slice(added);
    alt
}

fn opposite(edge: Edge, at: Pt) -> Option<Pt> {
    if edge.0 == at {
        Some(edge.1)
    } else if edge.1 == at {
        Some(edge.0)
    } else {
        None
    }
}
// Slide a straight segment without detaching the neighbouring bend.
// The endpoint moves along its incident edge and cannot cross a vertex.
fn shift_end(b: &Board, r: &Run, i: usize, p: Pt, delta: Pt) -> Option<(usize, Pt)> {
    let l = r.lines[i].2;
    if b.nets[&r.net].iter().any(|&k| b.pins[k].at == p)
        || r.vias.iter().any(|v| v.at == p)
        || r.probe == Some((p, l))
    {
        return None;
    }
    let mut edges = r
        .lines
        .iter()
        .copied()
        .enumerate()
        .filter(|(k, e)| *k != i && e.2 == l)
        .filter_map(|(k, e)| opposite(e, p).map(|other| (k, other)));
    let (j, end) = edges.next()?;
    if edges.next().is_some() {
        return None;
    }
    let h = p.minus(end);
    let extra = if delta.0 != 0 && h.0 != 0 {
        Pt(delta.0, delta.0 * h.1.signum() * h.0.signum())
    } else if delta.1 != 0 && h.1 != 0 {
        Pt(delta.1 * h.0.signum() * h.1.signum(), delta.1)
    } else {
        return None;
    };
    let v = p.plus(extra);
    let q = v.minus(end);
    if q.0.signum() != h.0.signum() || q.1.signum() != h.1.signum() {
        return None;
    }
    Some((j, v))
}

fn set_end(edge: &mut Edge, p: Pt, v: Pt) {
    if edge.0 == p {
        edge.0 = v;
    } else {
        edge.1 = v;
    }
}
// Multi-branch escape. Move only a plain full-span barrel. Each original
// neighbour remains fixed. Reconnect every branch, using a small diagonal
// at the new centre. Keep added bends inside the original via land.
fn junction(b: &Board, r: &Run, i: usize, incident: &[(usize, Pt, usize)], out: &mut Vec<Run>) {
    let via = &r.vias[i];
    if !(3..=6).contains(&incident.len())
        || !r.width_um.is_empty()
        || b.d.rules.power.is_none()
        || b.d.rules.width_um.contains_key(&r.net)
        || b.d.rules.clearance.contains_key(&r.net)
        || !b.d.pairs.is_empty()
        || !b.d.coupled.is_empty()
        || r.probe.is_some()
        || b.plane(&r.net).is_some()
        || via.drill != Drill::Through
        || via.first != 1
        || via.last != b.n()
        || via.vip
        || via.filled
        || via.capped
        || via.backdrill.is_some()
        || !via.nfp.is_empty()
    {
        return;
    }
    let remove: Vec<_> = incident.iter().map(|e| e.0).collect();
    let radius = (via.land - b.width(&r.net)) / 2;
    for step in [10, 25, 50] {
        'dir: for (dx, dy) in [
            (1, 0),
            (-1, 0),
            (0, 1),
            (0, -1),
            (1, 1),
            (-1, 1),
            (1, -1),
            (-1, -1),
        ] {
            let pos = via.at.plus(Pt(dx * step, dy * step));
            let mut added = vec![];
            for &(_, end, l) in incident {
                let d = end.minus(pos);
                let old = end.minus(via.at);
                if i64::from(old.0) * i64::from(d.0) + i64::from(old.1) * i64::from(d.1) <= 0 {
                    continue 'dir;
                }
                let Some(path) = eco::local::paths(pos, end, l).into_iter().find(|path| {
                    path.len() == 1
                        || path
                            .iter()
                            .all(|&(x, _, _)| radius > 0 && x.d2(via.at) < i64::from(radius).pow(2))
                }) else {
                    continue 'dir;
                };
                added.extend(path);
            }
            for (j, e) in added.iter().enumerate() {
                if added[..j]
                    .iter()
                    .any(|k| k.2 == e.2 && !simple_tree(&[*e, *k]))
                {
                    continue 'dir;
                }
            }
            let mut alt = replace(r, &remove, &added);
            alt.vias[i].at = pos;
            out.push(alt);
        }
    }
}

// A via can terminate a single surface escape at an internal plane. Move
// along the existing ray only, leaving its pad and angle intact. The caller
// checks all openings, drills, and connectivity before keeping a trial.
fn plane_escape(
    b: &Board,
    r: &Run,
    i: usize,
    arm: (usize, Pt, usize),
    checked_power: bool,
    out: &mut Vec<Run>,
) {
    let (edge, pin, layer) = arm;
    let via = &r.vias[i];
    if b.plane(&r.net).is_none()
        || ![1, b.n()].contains(&layer)
        || via.first != 1
        || via.last != b.n()
        || via.vip
        || via.filled
        || via.capped
        || via.backdrill.is_some()
        || !via.nfp.is_empty()
        || r.probe.is_some()
        || !r.width_um.is_empty()
        || (!checked_power && b.d.rules.power.is_some())
    {
        return;
    }
    let Pt(x, y) = via.at.minus(pin);
    if (x == 0 && y == 0) || (x != 0 && y != 0 && x.abs() != y.abs()) {
        return;
    }
    let offsets = Set::from([5, 10, 25, 50, b.d.grid, b.d.gap]);
    for step in offsets {
        if step > b.d.gap {
            continue;
        }
        for delta in [step, -step] {
            if delta < 0 && (!checked_power || x.abs().max(y.abs()) - step < b.d.grid) {
                continue;
            }
            let at = via.at.plus(Pt(x.signum() * delta, y.signum() * delta));
            let mut trial = r.clone();
            trial.vias[i].at = at;
            set_end(&mut trial.lines[edge], via.at, at);
            out.push(trial);
        }
    }
}

// A complete plane carries the rest of this connection. Move a lone
// through-via along its incident leg without moving the remote anchor.
// A nearby land may face either end, so consider both signs of the gap.
pub(super) fn plane_taps(b: &Board, r: &Run, issues: &slot_guard::Openings) -> Vec<(Run, Pt, Pt)> {
    if b.n() != 4
        || b.plane(&r.net).is_none()
        || b.d.locked.contains(&r.net)
        || r.probe.is_some()
        || r.lines.len() + r.vias.len() > 384
    {
        return Vec::new();
    }
    let mut taps = vec![];
    for (i, v) in r.vias.iter().enumerate() {
        if !issues.slits.iter().any(|&(l, p)| {
            Shape::circle(v.at, v.pad(l)).too_close(Shape::circle(p, 0), b.d.gap + 1)
        }) {
            continue;
        }
        let mut edges = r
            .lines
            .iter()
            .copied()
            .enumerate()
            .filter_map(|(j, e)| opposite(e, v.at).map(|p| (j, p, e.2)));
        if let (Some(arm), None) = (edges.next(), edges.next()) {
            let mut proposals = vec![];
            plane_escape(b, r, i, arm, true, &mut proposals);
            for candidate in proposals {
                let to = candidate.vias[i].at;
                taps.push((candidate, v.at, to));
                if taps.len() >= 64 {
                    return taps;
                }
            }
        }
    }
    taps
}

// Near a second trace, the admissible interval can lie entirely
// between the standard offsets. Include the measured clearance deficit
// as a trial; all affected layers still pass the full board check.
fn via_offsets(b: &Board, r: &Run, i: usize, private: bool) -> Vec<i32> {
    let mut steps = vec![5, 10, 25, b.d.grid];
    if !private {
        return steps;
    }
    let via = &r.vias[i];
    let mut offsets = Set::new();
    for l in [1, b.n()] {
        if !via.layers().contains(&l) || via.nfp.contains(&l) {
            continue;
        }
        let disc = Shape::circle(via.at, via.pad(l));
        for Feature(s, _) in features(b, r, l) {
            if !disc.touches(s) && disc.too_close(s, b.d.gap) {
                let short = (f64::from(b.d.gap) - disc.clearance(s)).ceil() as i32;
                if short > 0 && short <= b.d.gap && !steps.contains(&short) {
                    offsets.insert(short);
                }
            }
        }
    }
    steps.extend(offsets.into_iter().take(4));
    steps
}

fn candidates(b: &Board, r: &Run, kind: Kind, private: bool) -> Vec<Run> {
    use eco::local::paths;
    let mut out = vec![];
    match kind {
        Kind::Pin => {}
        Kind::Trace(i) => {
            let (a, z, l) = r.lines[i];
            let w = b.trace_width(r, i);
            let min = b.width(&r.net);
            if w > min {
                for width in [
                    w.saturating_sub(50),
                    w.saturating_sub(100),
                    w.saturating_sub(200),
                    min,
                ] {
                    if width < min {
                        continue;
                    }
                    let mut alt = r.clone();
                    if width == min {
                        alt.width_um.remove(&i);
                    } else {
                        alt.width_um.insert(i, width);
                    }
                    out.push(alt);
                }
            }
            if a.0 == z.0 || a.1 == z.1 {
                for dist in (25..=b.d.gap).step_by(25) {
                    for signed in [-dist, dist] {
                        let delta = if a.0 == z.0 {
                            Pt(signed, 0)
                        } else {
                            Pt(0, signed)
                        };
                        if let (Some((j, from)), Some((k, to))) =
                            (shift_end(b, r, i, a, delta), shift_end(b, r, i, z, delta))
                            && j != k
                            && to != from
                        {
                            let mut alt = r.clone();
                            set_end(&mut alt.lines[j], a, from);
                            set_end(&mut alt.lines[k], z, to);
                            alt.lines[i] = (from, to, l);
                            out.push(alt);
                        }
                    }
                }
            }
            for (end, joint) in [(a, z), (z, a)] {
                if b.nets[&r.net].iter().any(|&k| b.pins[k].at == joint)
                    || r.vias.iter().any(|v| v.at == joint)
                    || r.probe == Some((joint, l))
                {
                    continue;
                }
                let linked: Vec<_> = r
                    .lines
                    .iter()
                    .copied()
                    .enumerate()
                    .filter(|(k, e)| *k != i && e.2 == l)
                    .filter_map(|(k, e)| opposite(e, joint).map(|other| (k, other)))
                    .collect();
                if let [(j, other)] = linked[..] {
                    if w != min || b.trace_width(r, j) != min {
                        continue;
                    }
                    for bends in paths(end, other, l) {
                        if bends.iter().any(|e| e.0 == joint || e.1 == joint) {
                            continue;
                        }
                        out.push(replace(r, &[i, j], &bends));
                    }
                }
            }
        }
        Kind::Hole(i) => {
            let origin = r.vias[i].at;
            let incident: Vec<_> = r
                .lines
                .iter()
                .copied()
                .enumerate()
                .filter_map(|(j, e)| opposite(e, origin).map(|p| (j, p, e.2)))
                .collect();
            if private && let [arm] = incident[..] {
                plane_escape(b, r, i, arm, false, &mut out);
            }
            if incident.len() > 2 {
                junction(b, r, i, &incident, &mut out);
            }
            if let [(i1, p, l), (i2, q, m)] = incident[..] {
                if l == m
                    || r.probe.is_some_and(|(at, _)| at == origin)
                    || r.width_um.contains_key(&i1)
                    || r.width_um.contains_key(&i2)
                {
                    return out;
                }
                for step in via_offsets(b, r, i, private) {
                    for (dx, dy) in [
                        (1, 0),
                        (-1, 0),
                        (0, 1),
                        (0, -1),
                        (1, 1),
                        (1, -1),
                        (-1, 1),
                        (-1, -1),
                    ] {
                        let at = origin.plus(Pt(dx * step, dy * step));
                        for (main, start, other, anchor) in [(i1, p, i2, q), (i2, q, i1, p)] {
                            let d = at.minus(anchor);
                            if d.0 != 0 && d.1 != 0 && d.0.abs() != d.1.abs() {
                                continue;
                            }
                            let old = origin.minus(start);
                            if old.0 == 0 || old.1 == 0 {
                                continue;
                            }
                            let h = at.minus(origin);
                            let delta = Pt(h.0 - h.1 * old.0.signum() * old.1.signum(), 0);
                            let delta2 = Pt(0, h.1 - h.0 * old.0.signum() * old.1.signum());
                            for m in [delta, delta2] {
                                if let Some((j, next)) = shift_end(b, r, main, start, m) {
                                    let e = at.minus(next);
                                    if e.0.abs() != e.1.abs() || e.0 == 0 {
                                        continue;
                                    }
                                    let mut alt = r.clone();
                                    alt.vias[i].at = at;
                                    set_end(&mut alt.lines[main], origin, at);
                                    set_end(&mut alt.lines[other], origin, at);
                                    set_end(&mut alt.lines[main], start, next);
                                    set_end(&mut alt.lines[j], start, next);
                                    out.push(alt);
                                }
                            }
                        }
                        for mut first in paths(p, at, l) {
                            let original = first.len();
                            for second in paths(at, q, m) {
                                first.truncate(original);
                                first.extend(second);
                                if first
                                    .iter()
                                    .any(|(a, z, _)| a.d2(*z) < i64::from(b.d.grid).pow(2))
                                {
                                    continue;
                                }
                                let mut alt = replace(r, &[i1, i2], &first);
                                alt.vias[i].at = at;
                                out.push(alt);
                            }
                        }
                    }
                }
            }
        }
    }
    out
}

// Stop at the first pad, junction or barrel. Never cut through a branch.
// Bound this local walk independently of the whole-board replay budget.
fn stem(b: &Board, r: &Run, start: Pt, face: usize) -> Option<(Pt, Vec<usize>)> {
    let mut at = start;
    let mut used = vec![];
    for _ in 0..32 {
        let mut next = r.lines.iter().enumerate().filter_map(|(i, &e)| {
            (e.2 == face && Some(&i) != used.last())
                .then(|| opposite(e, at))
                .flatten()
                .map(|p| (i, p))
        });
        let (i, p) = next.next()?;
        if next.next().is_some() {
            return (!used.is_empty()).then_some((at, used));
        }
        if p == start || used.contains(&i) {
            return None;
        }
        used.push(i);
        at = p;
        if b.nets[&r.net]
            .iter()
            .any(|&k| b.pins[k].at == at && b.pins[k].l == face)
            || r.vias.iter().any(|v| v.at == at)
        {
            return Some((at, used));
        }
    }
    None
}

// Two branches leaving the same pad or junction sometimes drill separate
// holes on their way to the other face. Share one of those holes only if
// the far-side leads can be rejoined with a shorter, simple trace.
pub(super) fn share(b: &Board, r: &Run, issues: &slot_guard::Openings) -> Vec<(Run, Pt, Pt)> {
    if b.n() != 2
        || r.net == b.d.ground
        || b.d.locked.contains(&r.net)
        || b.plane(&r.net).is_some()
        || r.probe.is_some()
        || b.d.rules.width_um.contains_key(&r.net)
        || b.d.rules.clearance.contains_key(&r.net)
        || !fill::plain_route(r, b.n())
        || r.lines.len() > 384
    {
        return vec![];
    }
    let mut out = vec![];
    let mut seen = Set::new();
    // The traces on one face can already cover the narrow opening. The
    // two barrels still cross both faces, so look for a common stem on
    // either side, retaining the original order for same-face candidates.
    for (l, p) in issues
        .slits
        .iter()
        .copied()
        .chain(issues.slits.iter().map(|&(l, p)| (3 - l, p)))
    {
        let close: Vec<_> = r
            .vias
            .iter()
            .enumerate()
            .filter(|(_, v)| Shape::circle(v.at, v.land).too_close(Shape::circle(p, 0), b.d.gap))
            .collect();
        for &(i, old) in &close {
            let mut arm = r.lines.iter().enumerate().filter_map(|(j, &e)| {
                (e.2 == l)
                    .then(|| opposite(e, old.at))
                    .flatten()
                    .map(|other| (j, other))
            });
            let Some((edge, target)) = arm.next() else {
                continue;
            };
            if arm.next().is_some() {
                continue;
            }
            let Some((root, mut cut)) = stem(b, r, old.at, 3 - l) else {
                continue;
            };
            cut.push(edge);
            for &(j, keep) in &close {
                if i == j
                    || !seen.insert((l, i, j))
                    || !stem(b, r, keep.at, 3 - l).is_some_and(|(other, _)| root == other)
                {
                    continue;
                }
                // Rejoining at a very short first elbow can double back on
                // the same trace. Admit the next few elbows on that arm,
                // stopping before any junction, barrel or terminal.
                let mut anchors = vec![(target, cut.clone())];
                if let Some((_, arm)) = stem(b, r, old.at, l) {
                    let mut point = target;
                    let mut removed = cut.clone();
                    for &next in arm.iter().skip(1).take(3) {
                        let Some(p) = opposite(r.lines[next], point) else {
                            break;
                        };
                        removed.push(next);
                        anchors.push((p, removed.clone()));
                        point = p;
                    }
                }
                for (target, cut) in anchors {
                    for path in eco::local::paths(keep.at, target, l) {
                        let mut trial = replace(r, &cut, &path);
                        trial.vias.remove(i);
                        if trial.length() < r.length()
                            && simple_tree(
                                &trial
                                    .lines
                                    .iter()
                                    .copied()
                                    .filter(|e| e.2 == l)
                                    .collect::<Vec<_>>(),
                            )
                        {
                            out.push((trial, old.at, keep.at));
                        }
                    }
                }
            }
        }
    }
    out.sort_by_key(|(q, _, _)| q.length());
    out
}

pub(super) fn repair(b: &Board, runs: &mut [Run], limits: &Value) -> V {
    repair_with(b, runs, |paths| check_links(b, paths, limits).is_ok())
}

/// Change geometry only on a private, unlocked, unprobed trial. The caller
/// subsequently rebuilds test access and analyses from the accepted copper.
pub(in crate::hdi) fn uncommitted(b: &Board, runs: &mut [Run]) -> V {
    require(
        b.d.locked.is_empty()
            && b.d.probes.is_empty()
            && b.d.coupled.is_empty()
            && b.d.pairs.is_empty()
            && b.d.rules.power.is_none()
            && b.d.rules.width_um.is_empty()
            && runs
                .iter()
                .all(|r| r.probe.is_none() && r.width_um.is_empty())
            && b.verify(runs)?.is_empty(),
        "unconstrained seam trial",
    )?;
    let before = hash(&json!(runs).to_string());
    let old: Vec<_> = runs.iter().map(|r| (r.net.clone(), r.vias.len())).collect();
    let mut report = repair_selected(
        b,
        runs,
        true,
        |_| true,
        |paths| {
            old.iter()
                .zip(paths)
                .all(|((k, n), r)| &r.net == k && r.vias.len() == *n)
        },
    )?;
    require(b.verify(runs)?.is_empty(), "surface recheck")?;
    report["before_sha256"] = json!(before);
    report["after_sha256"] = json!(hash(&json!(runs).to_string()));
    Ok(report)
}

fn repair_with(b: &Board, runs: &mut [Run], guard: impl Fn(&[Run]) -> bool) -> V {
    repair_selected(b, runs, false, |_| true, guard)
}

/// Reject overlap or a crossing away from a shared node on one layer.
fn simple_tree(lines: &[Edge]) -> bool {
    lines.iter().enumerate().all(|(i, &(a, z, _))| {
        a != z
            && lines[..i].iter().all(|&(p, q, _)| {
                for (joint, end) in [(a, z), (z, a)] {
                    if joint == p || joint == q {
                        let direction = |x: Pt| {
                            let d = x.minus(joint);
                            (d.0.signum(), d.1.signum())
                        };
                        return direction(end) != direction(if joint == p { q } else { p });
                    }
                }
                !Shape::stroke(a, z, 0).touches(Shape::stroke(p, q, 0))
            })
    })
}

/// Try short, via-free trees on two or three cofacial terminals. Only
/// retain a shorter legal route with no same-net opening. The original
/// route remains available if any obstacle or domain constraint blocks it.
fn planar(b: &Board, r: &Run) -> Vec<Run> {
    let indices = &b.nets[&r.net];
    if !(2..=3).contains(&indices.len()) || r.vias.is_empty() {
        return vec![];
    }
    let layer = b.pins[indices[0]].l;
    if indices.iter().any(|&i| b.pins[i].l != layer) {
        return vec![];
    }
    let mut out = vec![];
    for &root in indices {
        let mut partial = vec![vec![]];
        for &i in indices.iter().filter(|&&i| i != root) {
            let legs = eco::local::paths(b.pins[root].at, b.pins[i].at, layer);
            let mut paths = vec![];
            for path in partial {
                for leg in &legs {
                    let mut v = path.clone();
                    v.extend(leg);
                    paths.push(v);
                }
            }
            partial = paths;
        }
        for lines in partial {
            let path = Run {
                net: r.net.clone(),
                lines,
                ..Run::default()
            };
            if simple_tree(&path.lines) && path.length() < r.length() && clear(b, &path) {
                out.push(path);
            }
        }
        if indices.len() == 2 {
            break;
        }
    }
    out.sort_by_key(Run::length);
    out
}

/// Local signal adjustment before test access on power-routed boards. The
/// declared trunks and per-net widths remain fixed. All copper
/// is rechecked after each accepted edit, including power and bypass rules.
pub(in crate::hdi) fn signals(b: &Board, runs: &mut [Run], bypass: &Value) -> V {
    require(
        b.d.probes.is_empty()
            && b.d.coupled.is_empty()
            && b.d.pairs.is_empty()
            && b.d.rules.power.is_some()
            && runs.iter().all(|r| r.probe.is_none())
            && b.verify(runs)?.is_empty(),
        "power board seam trial",
    )?;
    let eligible = |r: &Run| {
        !b.d.locked.contains(&r.net)
            && b.plane(&r.net).is_none()
            && r.vias.iter().all(|v| {
                !v.vip
                    && !v.capped
                    && !v.filled
                    && v.backdrill.is_none()
                    && v.nfp.is_empty()
                    && v.first == 1
                    && v.last == b.n()
            })
            && !b.d.rules.width_um.contains_key(&r.net)
            && r.width_um.is_empty()
            && b.nets[&r.net]
                .iter()
                .all(|&i| b.pins[i].land.as_ref().is_none_or(|l| l.pth_um.is_none()))
    };
    let before = hash(&json!(runs).to_string());
    let counts: Vec<_> = runs.iter().map(|r| (r.net.clone(), r.vias.len())).collect();
    let guard = |paths: &[Run]| {
        counts.iter().zip(paths).all(|((name, n), r)| {
            &r.net == name && (r.vias.len() == *n || eligible(r) && r.vias.is_empty())
        }) && route::power_audit(b, paths).is_ok_and(|v| v["ok"] == true)
            && fanout::check_bypass(b, paths, bypass).is_ok()
    };
    require(guard(runs), "pre-repair power audit")?;
    let mut shorter = vec![];
    for i in 0..runs.len() {
        if !eligible(&runs[i]) || clear(b, &runs[i]) {
            continue;
        }
        for candidate in planar(b, &runs[i]) {
            let old = std::mem::replace(&mut runs[i], candidate);
            if b.verify(runs).is_ok_and(|o| o.is_empty()) && guard(runs) {
                shorter.push(json!({"net":old.net,"kind":"planar","before":inspect(b,&old).len(),
                   "after":0,"removed_vias":old.vias.len(),"delta_um":runs[i].length()-old.length()}));
                break;
            }
            runs[i] = old;
        }
    }
    let mut result = repair_selected(b, runs, false, eligible, guard)?;
    shorter.extend(parse::<Vec<Value>>(&result["edits"])?);
    result["edits"] = json!(shorter);
    require(
        guard(runs) && b.verify(runs)?.is_empty(),
        "post-repair power audit",
    )?;
    result["before_sha256"] = json!(before);
    result["after_sha256"] = json!(hash(&json!(runs).to_string()));
    Ok(result)
}

// Both retained branches must actually reach another barrel on their own
// layer, one of them the replacement anchor. Neither a stub nor two traces
// on one layer prove that the old via is still needed.
fn retained_links(r: &Run, old: Pt, new: Pt, face: usize) -> bool {
    let barrels: Set<_> = r.vias.iter().map(|v| v.at).collect();
    if old == new || !barrels.contains(&old) || !barrels.contains(&new) {
        return false;
    }
    let mut adj: Map<(usize, Pt), Vec<Pt>> = Map::new();
    for &(a, z, l) in &r.lines {
        if l != face {
            adj.entry((l, a)).or_default().push(z);
            adj.entry((l, z)).or_default().push(a);
        }
    }
    let mut reached = Set::new();
    let mut linked = false;
    let mut other = false;
    for &(layer, root) in adj.keys().filter(|(_, p)| *p == old) {
        let mut todo = vec![root];
        let mut seen = Set::new();
        while let Some(p) = todo.pop() {
            if !seen.insert(p) {
                continue;
            }
            if p != old && barrels.contains(&p) {
                reached.insert(layer);
                linked |= p == new;
                other |= p != new;
            }
            if let Some(next) = adj.get(&(layer, p)) {
                todo.extend(next.iter().copied());
            }
        }
    }
    linked && other && reached.len() >= 2
}

fn reanchor(b: &Board, r: &Run, i: usize, j: usize, out: &mut Vec<Run>) {
    let (a, z, face) = r.lines[i];
    let (u, v, layer) = r.lines[j];
    if face != layer
        || b.plane(&r.net).is_some()
        || b.d.rules.clearance.contains_key(&r.net)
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
    {
        return;
    }
    for (end, joint) in [(a, z), (z, a)] {
        if r.vias.iter().any(|v| v.at == joint)
            || b.nets[&r.net].iter().any(|&k| b.pins[k].at == joint)
        {
            continue;
        }
        let mut links = r
            .lines
            .iter()
            .copied()
            .enumerate()
            .filter(|(k, e)| *k != i && e.2 == face)
            .filter_map(|(k, e)| opposite(e, joint).map(|pt| (k, pt)));
        let (Some((h, old)), None) = (links.next(), links.next()) else {
            continue;
        };
        if h == j {
            continue;
        }
        for new in [u, v] {
            if !retained_links(r, old, new, face) {
                continue;
            }
            for path in eco::local::paths(new, end, face) {
                if path
                    .iter()
                    .any(|(x, y, _)| x.d2(*y) < i64::from(b.d.grid).pow(2))
                {
                    continue;
                }
                let alt = replace(r, &[h, i], &path);
                if alt.length() < r.length()
                    && simple_tree(
                        &alt.lines
                            .iter()
                            .copied()
                            .filter(|e| e.2 == face)
                            .collect::<Vec<_>>(),
                    )
                {
                    out.push(alt);
                }
            }
        }
    }
}

fn repair_selected(
    b: &Board,
    runs: &mut [Run],
    private: bool,
    eligible: impl Fn(&Run) -> bool,
    guard: impl Fn(&[Run]) -> bool,
) -> V {
    let mut edits = vec![];
    let mut held = vec![];
    let mut tries = 0;
    for idx in 0..runs.len() {
        let net = runs[idx].net.clone();
        if b.d.locked.contains(&net) || !eligible(&runs[idx]) {
            continue;
        }
        let mut pending = inspect_mode(b, &runs[idx], private);
        while !pending.is_empty() && tries < 1024 {
            let mut seen = Set::new();
            let mut improved = false;
            'search: for &(x, y) in &pending {
                for (item, peer) in [(x, y), (y, x)] {
                    if !seen.insert(item) {
                        continue;
                    }
                    let mut options = candidates(b, &runs[idx], item, private);
                    let regular = options.len();
                    if private && let (Kind::Trace(i), Kind::Trace(j)) = (item, peer) {
                        reanchor(b, &runs[idx], i, j, &mut options);
                    }
                    for (choice, candidate) in options.into_iter().enumerate() {
                        if tries >= 1024 {
                            break 'search;
                        }
                        tries += 1;
                        let issues = inspect_mode(b, &candidate, private);
                        if issues.len() >= pending.len()
                            || (choice >= regular && !issues.is_empty())
                        {
                            continue;
                        }
                        let previous = std::mem::replace(&mut runs[idx], candidate);
                        if b.verify(runs).is_ok_and(|open| open.is_empty()) && guard(runs) {
                            let kind = if choice < regular {
                                format!("{item:?}")
                            } else {
                                format!("Reanchor({item:?},{peer:?})")
                            };
                            edits.push(json!({"net":net,"kind":kind,"before":pending.len(),"after":issues.len(),"delta_um":runs[idx].length()-previous.length()}));
                            pending = issues;
                            improved = true;
                            break 'search;
                        }
                        runs[idx] = previous;
                    }
                }
            }
            if !improved {
                break;
            }
        }
        if !pending.is_empty() {
            held.push(json!({"net":net,"pairs":format!("{pending:?}")}));
        }
    }
    Ok(
        json!({"edits":edits,"held":held,"tried":tries,"scope":"Search hints only, recheck actual mask and CAM union."}),
    )
}
// Moving or widening one trace can close a pocket while opening a gap
// to a third feature. Recheck only the edited net, with the same limit
// as count(). An over-budget net is not evidence of a clean surface.
pub(super) fn clear(b: &Board, r: &Run) -> bool {
    r.lines.len() + r.vias.len() + b.nets[&r.net].len() <= 1024 && inspect(b, r).is_empty()
}

pub(super) fn count(b: &Board, runs: &[Run]) -> Res<usize> {
    let mut total = 0;
    for r in runs {
        require(
            r.lines.len() + r.vias.len() + b.nets[&r.net].len() <= 1024,
            "surface feature budget",
        )?;
        total += inspect(b, r).len();
    }
    Ok(total)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn two_branches_can_share_a_barrel_only_from_a_common_root() {
        for bottom in [false, true] {
            let (board, mut runs, _) = bypass::tests::coupon();
            let mut d = board.d;
            d.copper = vec![35, 35];
            d.dielectric = vec![1530];
            d.through_um = Some([390, 350, 740]);
            d.min_finished_um = Some(250);
            d.rules.through_opening_um = Some(650);
            d.rules.mask_dam_um = Some(100);
            let root = Pt(13000, 6500);
            let pad = d.parts.iter().find(|p| p.id == "A").unwrap().clone();
            let taps = [Pt(10400, 9500), Pt(16400, 9500)];
            let mut branch = Run {
                net: "mixed".into(),
                ..Run::default()
            };
            let face = if bottom { 2 } else { 1 };
            for (index, at) in [root, taps[0], taps[1]].into_iter().enumerate() {
                let mut p = pad.clone();
                p.id = format!("contact{index}");
                p.at = at;
                p.bottom = bottom ^ (index > 0);
                p.bind.insert("1".into(), branch.net.clone());
                d.parts.push(p);
            }
            let mut b = Board::compile(d, &library().unwrap()).unwrap();
            for (delta, to) in [(-400, taps[0]), (400, taps[1])] {
                let corner = root.plus(Pt(delta, 400));
                let via = Pt(corner.0, to.1);
                branch.lines.extend([
                    (root, corner, face),
                    (corner, via, face),
                    (via, to, 3 - face),
                ]);
                branch.vias.push(b.via(via, None));
            }
            runs.push(branch.clone());
            assert!(b.verify(&runs).unwrap().is_empty());
            let survey = |b: &Board, rs: &[Run]| {
                slot_guard::survey(&route::replay(b, rs).unwrap(), "mixed").unwrap()
            };
            let before = survey(&b, &runs);
            assert!(!before.slits.is_empty());
            let choices = share(&b, &branch, &before);
            assert_eq!(choices.len(), 2);
            for (q, _, _) in choices {
                assert_eq!(q.vias.len(), 1);
                assert!(q.length() < branch.length());
                *runs.last_mut().unwrap() = q;
                assert!(b.verify(&runs).unwrap().is_empty());
                assert!(survey(&b, &runs).clear());
            }
            let mut broken = branch.clone();
            broken.lines[0].0 = Pt(12800, 6700);
            assert!(share(&b, &broken, &before).is_empty());
            let mut protected = branch.clone();
            protected.probe = Some((root, face));
            assert!(share(&b, &protected, &before).is_empty());
            protected.probe = None;
            protected.vias[0].filled = true;
            assert!(share(&b, &protected, &before).is_empty());
            b.d.locked.insert(branch.net.clone());
            assert!(share(&b, &branch, &before).is_empty());
        }
    }

    #[test]
    fn narrow_slot_and_covered_junction_are_distinct() {
        let pad = Shape::rect(Pt(1000, 1000), Pt(600, 800));
        let segment = Shape::stroke(Pt(1500, 200), Pt(1500, 1700), 200);
        let edge = Shape::stroke(Pt(1550, 200), Pt(1550, 1700), 200);
        assert!(exposed(pad, segment, &[], 150));
        assert!(!exposed(pad, edge, &[], 150));
        let fill = Feature(Shape::rect(Pt(1320, 1000), Pt(400, 1200)), Kind::Pin);
        assert!(!exposed(pad, segment, &[fill], 150));
        assert!(!exposed(segment, edge, &[], 150));
    }

    #[test]
    fn widening_can_expose_a_gap_beyond_a_covered_corner() {
        let side = Shape::stroke(Pt(0, 500), Pt(0, 0), 250);
        let cover = Feature(Shape::stroke(Pt(0, 0), Pt(575, 0), 250), Kind::Trace(0));
        let edge = |width| Shape::stroke(Pt(350, -225), Pt(975, -850), width);
        assert!(!exposed(edge(250), side, &[cover], 150));
        assert!(exposed(edge(350), side, &[cover], 150));
        assert!(!exposed(
            edge(350),
            side,
            &[cover, Feature(Shape::circle(Pt(150, -100), 320), Kind::Pin)],
            150
        ));
    }

    #[test]
    fn projecting_onto_negative_and_positive_diagonals() {
        let site = Pt(375, 625);
        assert_eq!(
            closest(site, Shape::stroke(Pt(0, 0), Pt(1000, 1000), 150)),
            Pt(500, 500)
        );
        assert_eq!(
            closest(site, Shape::stroke(Pt(0, 1000), Pt(1000, 0), 150)),
            site
        );
        let h = Shape::circle(Pt(1400, 1000), 650);
        let pad = Shape::rect(Pt(600, 900), Pt(800, 1700));
        assert!(exposed(pad, h, &[], 150));
    }
}

#[cfg(test)]
mod signal_tests {
    use super::*;
    #[test]
    fn endpoints_can_hide_a_parallel_slot() {
        let a = Shape::stroke(Pt(0, 0), Pt(2400, 0), 120);
        let b = Shape::stroke(Pt(1800, 200), Pt(600, 200), 120);
        let ends = [
            Feature(Shape::circle(Pt(600, 200), 360), Kind::Hole(0)),
            Feature(Shape::circle(Pt(1800, 200), 360), Kind::Hole(1)),
        ];
        assert!(!exposed(a, b, &ends, 120));
        assert!(parallel_slot(a, b, &ends, 120));
        assert!(!parallel_slot(a, b, &ends, 80));
        let copper = Feature(Shape::rect(Pt(1200, 100), Pt(1400, 200)), Kind::Pin);
        assert!(!parallel_slot(a, b, &[copper], 120));
    }

    #[test]
    fn retained_links_need_two_other_complete_layers() {
        let a = Pt(0, 0);
        let b = Pt(1800, 0);
        let c = Pt(0, 1800);
        let join = Pt(900, 0);
        let mut r = Run::default();
        for at in [a, b, c] {
            r.vias.push(
                parse(&json!({"drill":"through","at":at,"first":1,"last":4,
                       "tool":260,"finished":220,"plate":20,"land":500,"anti":800}))
                .unwrap(),
            );
        }
        r.lines = vec![(a, join, 2), (b, join, 2), (c, a, 4)];
        assert!(retained_links(&r, a, b, 1));
        assert!(!retained_links(&r, a, b, 4));
        r.lines[2].2 = 2;
        assert!(!retained_links(&r, a, b, 1));
        r.lines[2] = (a, Pt(0, 900), 4);
        assert!(!retained_links(&r, a, b, 1));
        r.lines[2] = (c, a, 4);
        r.lines[1].2 = 3;
        assert!(!retained_links(&r, a, b, 1));
    }

    #[test]
    fn reject_repeated_stems_and_interior_crossings() {
        let stem = (Pt(0, 0), Pt(6000, 0), 1);
        assert!(!simple_tree(&[stem, stem]));
        assert!(!simple_tree(&[stem, (Pt(4000, 0), Pt(0, 0), 1)]));
        assert!(!simple_tree(&[stem, (Pt(1000, 0), Pt(8000, 0), 1)]));
        assert!(!simple_tree(&[stem, (Pt(2000, -1000), Pt(4000, 1000), 1)]));
        assert!(!simple_tree(&[stem, (Pt(3000, 0), Pt(3000, 2000), 1)]));
        assert!(simple_tree(&[
            stem,
            (Pt(6000, 0), Pt(8000, 2000), 1),
            (Pt(6000, 0), Pt(8000, 0), 1)
        ]));
    }

    #[test]
    fn two_faces_share_a_barrel_without_crossing_the_common_branch() {
        let data = std::fs::read(
            "output/composition-modules/rail-copper/before/loaded/package/source.json",
        )
        .unwrap();
        let d: Value = serde_json::from_slice(&data).unwrap();
        let s = &d["solution"];
        let b = Board::compile(parse(&s["board"]).unwrap(), &library().unwrap()).unwrap();
        let routes: Vec<Run> = parse(&s["routes"]).unwrap();
        let w = route::replay(&b, &routes).unwrap();
        let (idx, leg) = routes
            .iter()
            .enumerate()
            .find(|(_, r)| s["process_search"]["after"].get(&r.net).is_some())
            .unwrap();
        let pending = slot_guard::survey(&w, &leg.net).unwrap();
        let [(face, _)] = pending.slits.as_slice() else {
            panic!("one face pending")
        };
        let mut repaired = None;
        for (new, removed, kept) in share(&b, leg, &pending) {
            assert_eq!(new.vias.len() + 1, leg.vias.len());
            assert!(!new.vias.iter().any(|v| v.at == removed));
            assert!(new.vias.iter().any(|v| v.at == kept));
            let mut trial = routes.clone();
            trial[idx] = new;
            if let Ok(world) = route::replay(&b, &trial)
                && slot_guard::survey(&world, &leg.net).unwrap().clear()
                && pocket::safe(&b, &trial, &d["bypass"]).is_ok()
            {
                repaired = Some((removed, kept));
                break;
            }
        }
        let (removed, kept) = repaired.unwrap();
        let junction = |p| stem(&b, leg, p, *face).unwrap().0;
        assert_eq!(junction(removed), junction(kept));
        let mut guarded = leg.clone();
        guarded.vias[0].vip = true;
        assert!(share(&b, &guarded, &pending).is_empty());
        let mut wider = leg.clone();
        wider.width_um.insert(0, b.width(&leg.net) + 50);
        assert!(share(&b, &wider, &pending).is_empty());
    }
}
