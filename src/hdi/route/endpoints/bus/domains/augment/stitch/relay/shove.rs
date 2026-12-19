//! Local translation of a diagonal or orthogonal run with room on
//! both shoulders. Other layers, vias and branch points stay fixed.
use super::*;

fn adjacent(r: &Run, i: usize, p: Pt, l: usize) -> Option<(usize, Pt)> {
    if hole(r, p) {
        return None;
    }
    let mut side = touches(r, p).into_iter().filter(|t| t.0 != i && t.2 == l);
    let (j, q, _) = side.next()?;
    side.next().is_none().then_some((j, q))
}

// Line order is immaterial on ordinary signals. A slide must neither
// collapse a shoulder nor reverse it past the next corner.
pub(super) fn slide(r: &Run, i: usize, delta: Pt) -> Option<Run> {
    let (a, z, l) = r.lines[i];
    let mut next = r.clone();
    for p in [a, z] {
        let (j, q) = adjacent(r, i, p, l)?;
        let d = p.minus(q);
        let shifted = p.plus(delta);
        if direction(shifted.minus(q)) != direction(d) || !axial(d) {
            return None;
        }
        next.lines[j] = (q, shifted, l);
    }
    next.lines[i] = (a.plus(delta), z.plus(delta), l);
    Some(next)
}

pub(super) fn landing(
    plan: &Repair,
    m: &mut Meter,
    runs: &mut [Run],
    signal: &mut Run,
    trace: &mut Value,
) -> Res<Pt> {
    let Repair { b, g, h, .. } = *plan;
    let q = plan.pins[1];
    let first = signal.vias[0].at;
    let mut sites = [Pt(-h, -h), Pt(-h, h), Pt(h, -h), Pt(h, h)].map(|d| q.at.plus(d));
    sites.sort_by_key(|&p| p.taxicab(first));
    let w = replay(b, runs)?;
    let mut candidates = vec![];
    for at in sites {
        charge(m, &signal.net)?;
        let via = b.via(at, None);
        if !w.clear(&signal.net, Shape::stroke(q.at, at, b.d.line), q.l) {
            continue;
        }
        if w.drill(&signal.net, &via) {
            signal.vias.push(via);
            signal.lines.push((q.at, at, q.l));
            return Ok(at);
        }
        for (j, r) in runs.iter().enumerate() {
            if !ordinary(b, g, r) {
                continue;
            }
            for (i, &(a, z, l)) in r.lines.iter().enumerate() {
                if axial(z.minus(a))
                    || !Shape::stroke(a, z, b.d.line).too_close(
                        Shape::circle(at, via.pad(l)),
                        b.spacing(&r.net).max(b.spacing(&signal.net)),
                    )
                {
                    continue;
                }
                if let Some((_, q)) = adjacent(r, i, a, l) {
                    candidates.push((at, j, i, direction(a.minus(q))));
                }
            }
        }
    }
    for (at, j, i, axis) in candidates {
        let r = &runs[j];
        for k in [h / 2, -h / 2, h, -h] {
            let Some(next) = slide(r, i, scaled(axis, k)) else {
                continue;
            };
            charge(m, &r.net)?;
            let via = b.via(at, None);
            let mut temp = runs.to_vec();
            temp[j] = next;
            if let Ok(mut trial) = replay(b, &temp)
                && trial.insert(signal).is_ok()
                && trial.drill(&signal.net, &via)
                && trial.clear(&signal.net, Shape::stroke(q.at, at, b.d.line), q.l)
            {
                trace["slide"] = json!([r.net, i, k]);
                runs[j] = temp.swap_remove(j);
                signal.vias.push(via);
                signal.lines.push((q.at, at, q.l));
                return Ok(at);
            }
        }
    }
    Err("no free terminal after sliding adjacent spans".into())
}
#[derive(Clone, Copy)]
struct Elbow {
    index: usize,
    corner: Pt,
    legs: [usize; 2],
    ends: [Pt; 2],
}

fn elbows(plan: &Repair, runs: &[Run], a: Pt, z: Pt) -> Vec<Elbow> {
    let mut options = Vec::new();
    let pitch = 2 * plan.h;
    for (index, r) in runs.iter().enumerate() {
        if !plan.g.required.contains(&r.net) || plan.g.planes.contains(&r.net) || !simple(plan.b, r)
        {
            continue;
        }
        for (i, &(x, y, l)) in r.lines.iter().enumerate() {
            if !axial(y.minus(x)) || x.taxicab(y) != pitch {
                continue;
            }
            for (corner, p) in [(x, y), (y, x)] {
                if !hole(r, p) || corner.taxicab(a) + corner.taxicab(z) > a.taxicab(z) + 2 * pitch {
                    continue;
                }
                let Some((j, q)) = adjacent(r, i, corner, l) else {
                    continue;
                };
                if j <= i || !hole(r, q) || !straight(p, q, pitch) || q.taxicab(corner) != pitch {
                    continue;
                }
                options.push(Elbow {
                    index,
                    corner,
                    legs: [i, j],
                    ends: [p, q],
                });
            }
        }
    }
    options.sort_by_key(|e| a.taxicab(e.corner) + z.taxicab(e.corner));
    options
}

pub(super) fn bridge(
    plan: &Repair,
    m: &mut Meter,
    runs: &mut [Run],
    signal: &mut Run,
    trace: &mut Value,
) -> Res<Pt> {
    let b = plan.b;
    for e in elbows(plan, runs, signal.vias[0].at, signal.vias[1].at) {
        let r = &runs[e.index];
        let [a, z] = e.ends;
        let via = b.via(e.corner, None);
        for layer in 1..=b.n() {
            if !allowed(b, m, layer) {
                continue;
            }
            charge(m, &r.net)?;
            let mut temp = runs.to_vec();
            let lines = &mut temp[e.index].lines;
            lines.remove(e.legs[1]);
            lines[e.legs[0]] = (a, z, layer);
            if let Ok(mut w) = replay(b, &temp)
                && w.insert(signal).is_ok()
                && w.drill(&signal.net, &via)
            {
                trace["bridge"] = json!([r.net, e.corner, layer]);
                runs[e.index] = temp.swap_remove(e.index);
                signal.vias.push(via);
                return Ok(e.corner);
            }
        }
    }
    Err("no relay corner available".into())
}
// Displace a straight span across a launch. When a shoulder is at 45
// degrees the opposite elbow follows along the adjoining straight lane.
fn shove(r: &Run, i: usize, d: Pt) -> Option<Run> {
    let (a, z, l) = r.lines[i];
    let n = direction(d);
    let mut changed = r.clone();
    for p in [a, z] {
        let (j, q) = adjacent(r, i, p, l)?;
        let toward = direction(q.minus(p));
        let mut other = q;
        if !axial(toward) {
            let (k, s) = adjacent(r, j, q, l)?;
            if !axial(s.minus(q)) || dot(s.minus(q), n) != 0 {
                return None;
            }
            other = p
                .plus(d)
                .plus(scaled(toward, dot(q.minus(p.plus(d)), n) * dot(toward, n)));
            if direction(other.minus(s)) != direction(q.minus(s)) {
                return None;
            }
            changed.lines[k] = (other, s, l);
        }
        if direction(other.minus(p.plus(d))) != toward {
            return None;
        }
        changed.lines[j] = (p.plus(d), other, l);
    }
    changed.lines[i] = (a.plus(d), z.plus(d), l);
    Some(changed)
}

pub(super) fn space(plan: &Repair, runs: &[Run], layer: usize, at: Pt) -> Vec<(usize, Run)> {
    let h = plan.h;
    let mut variants = vec![];
    for (index, r) in runs.iter().enumerate() {
        if !ordinary(plan.b, plan.g, r) {
            continue;
        }
        for (i, &(a, z, l)) in r.lines.iter().enumerate() {
            if l != layer || !axial(z.minus(a)) {
                continue;
            }
            let u = direction(z.minus(a));
            let n = u.rotate(90);
            let across = dot(at.minus(a), n);
            if across.abs() != h || dot(at.minus(a), u) < 0 || dot(at.minus(z), u) > 0 {
                continue;
            }
            if let Some(variant) = shove(r, i, scaled(n, 2 * across)) {
                variants.push((index, variant));
            }
        }
    }
    variants
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn diagonal_moves_between_parallel_shoulders_only() {
        let mut r = Run {
            lines: vec![
                (Pt(100, 0), Pt(800, 0), 3),
                (Pt(800, 0), Pt(1600, 800), 3),
                (Pt(1600, 800), Pt(1800, 800), 3),
            ],
            ..Default::default()
        };
        let adjusted = slide(&r, 1, Pt(-200, 0)).unwrap();
        assert_eq!(adjusted.lines[1], (Pt(600, 0), Pt(1400, 800), 3));
        assert!(slide(&r, 1, Pt(200, 0)).is_none());
        assert!(slide(&r, 1, Pt(0, 100)).is_none());
        r.lines.push((Pt(800, 0), Pt(800, 700), 3));
        assert!(slide(&r, 1, Pt(-200, 0)).is_none());
    }

    #[test]
    fn orthogonal_move_extends_the_adjoining_diagonal() {
        let mut r = Run {
            lines: vec![
                (Pt(0, 0), Pt(2400, 0), 3),
                (Pt(2400, 0), Pt(2400, 1200), 3),
                (Pt(2400, 1200), Pt(2800, 1600), 3),
                (Pt(2800, 1600), Pt(2800, 2600), 3),
            ],
            ..Default::default()
        };
        let next = shove(&r, 1, Pt(-800, 0)).unwrap();
        assert_eq!(next.lines[2], (Pt(1600, 1200), Pt(2800, 2400), 3));
        assert!(shove(&r, 1, Pt(-1100, 0)).is_none());
        r.lines.pop();
        assert!(shove(&r, 1, Pt(-800, 0)).is_none());
    }
}
