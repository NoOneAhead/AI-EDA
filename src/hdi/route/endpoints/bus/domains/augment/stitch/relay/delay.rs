//! Exchange length between an orthogonal bypass and an existing delay
//! cell on the same conductor. Never change the drilled stack or a
//! differential pair. Retain the terminal-to-terminal flight, including
//! active barrels, not just the sum of the printed segments.
use super::*;

pub(super) fn tunable(b: &Board, g: &Goals, r: &Run) -> bool {
    simple(b, r)
        && g.protected.contains(&r.net)
        && !b.d.coupled.iter().any(|pair| pair.nets.contains(&r.net))
        && eligible(b, &r.net)
}

#[derive(Clone, Copy, Debug, PartialEq)]
struct Cell {
    center: usize,
    axis: Pt,
    normal: Pt,
    depth: i32,
}

fn cells(lines: &[Line]) -> Vec<Cell> {
    let mut out = vec![];
    for (i, s) in lines.windows(5).enumerate() {
        if s.windows(2)
            .any(|pair| pair[0].1 != pair[1].0 || pair[0].2 != pair[1].2)
        {
            continue;
        }
        let d = |i: usize| s[i].1.minus(s[i].0);
        let axis = direction(d(2));
        let normal = direction(d(1));
        if !axial(axis)
            || !axial(normal)
            || dot(axis, normal) != 0
            || d(1).plus(d(3)) != Pt(0, 0)
            || direction(d(0)) != axis
            || direction(d(4)) != axis
        {
            continue;
        }
        out.push(Cell {
            center: i + 2,
            axis,
            normal,
            depth: s[1].0.taxicab(s[1].1),
        });
    }
    out
}

impl Cell {
    fn adjust(self, r: &Run, add: i32, slide: i32, guard: i32) -> Option<Run> {
        let i = self.center;
        let (u, a, l) = r.lines[i - 2];
        let (b, z, _) = r.lines[i + 2];
        let depth = self.depth + add;
        if depth < guard || u.taxicab(a) + slide < guard || b.taxicab(z) - slide < guard {
            return None;
        }
        let delta = scaled(self.axis, slide);
        let height = scaled(self.normal, depth);
        let left = a.plus(delta);
        let right = b.plus(delta);
        let points = [u, left, left.plus(height), right.plus(height), right, z];
        let mut next = r.clone();
        for (line, pts) in next.lines[i - 2..=i + 2].iter_mut().zip(points.windows(2)) {
            *line = (pts[0], pts[1], l);
        }
        Some(next)
    }
}

pub(super) fn same(b: &Board, prior: &Run, new: &Run) -> bool {
    new.vias == prior.vias
        && matches!((b.flight_length(prior),b.flight_length(new)),(Ok(a),Ok(z)) if (a-z).abs()<1e-6)
}

pub(super) fn compensate(b: &Board, r: &Run, prior: &Run, slide: i32) -> Vec<Run> {
    let Ok((a, z)) = b
        .flight_length(prior)
        .and_then(|a| b.flight_length(r).map(|z| (a, z)))
    else {
        return vec![];
    };
    if (z - a).abs() < 1e-6 {
        return vec![r.clone()];
    }
    let diff = ((a - z) * 0.5).round() as i32;
    if (a - z - f64::from(diff) * 2.0).abs() > 1e-6 {
        return vec![];
    }
    let mut options = vec![];
    for cell in cells(&r.lines) {
        if let Some(new) = cell.adjust(r, diff, slide, b.d.line + b.spacing(&r.net))
            && same(b, prior, &new)
        {
            options.push(new);
        }
    }
    options
}

// Follow the simple orthogonal channel into the adjacent shoulders, but
// keep the delay cells and drilled conductors intact.
fn window(r: &Run, i: usize) -> std::ops::Range<usize> {
    let mut lo = i;
    let mut hi = i + 1;
    let turns = cells(&r.lines);
    let adjacent = |i: usize, j: usize| {
        let (_, p, l) = r.lines[i];
        let (a, _, z) = r.lines[j];
        l == z && a == p && !hole(r, p)
    };
    for _ in 0..2 {
        if lo > 0
            && adjacent(lo - 1, lo)
            && !turns.iter().any(|cell| cell.center.abs_diff(lo - 1) <= 1)
        {
            lo -= 1;
        }
        if hi < r.lines.len()
            && adjacent(hi - 1, hi)
            && !turns.iter().any(|cell| cell.center.abs_diff(hi) <= 1)
        {
            hi += 1;
        }
    }
    lo..hi
}
pub(super) fn divert(
    plan: &Repair,
    runs: &mut [Run],
    m: &mut Meter,
    gap: Gap,
    at: Pt,
    signal: &Run,
    trace: &mut Value,
) -> Res<()> {
    let b = plan.b;
    let Gap { index, layer, .. } = gap;
    let power = &runs[index].net;
    let bridge = Shape::stroke(gap.a, at, b.d.line);
    for (j, r) in runs.iter().enumerate() {
        if !tunable(b, plan.g, r) {
            continue;
        }
        let Some(i) = r.lines.iter().position(|&(p, q, l)| {
            l == layer
                && bridge.too_close(
                    Shape::stroke(p, q, b.d.line),
                    b.spacing(power).max(b.spacing(&r.net)),
                )
        }) else {
            continue;
        };
        charge(m, &r.net)?;
        let span = window(r, i);
        let (a, c, _) = r.lines[span.start];
        let (d, z, _) = r.lines[span.end - 1];
        let guard = b.d.line + b.spacing(&r.net);
        let keep = |p: Pt, q: Pt| {
            if !hole(r, p) && p.taxicab(q) > guard {
                p.plus(scaled(direction(q.minus(p)), guard))
            } else {
                p
            }
        };
        let ends = [keep(z, d), keep(a, c)];
        let mut temp = runs.to_vec();
        temp[j].lines.drain(span.clone());
        let mut w = replay(b, &temp)?;
        w.insert(signal)?;
        let bypass = path(&w, m, power, [gap.a, gap.z], layer)?;
        w.insert(&bypass)?;
        temp[index].lines.extend(bypass.lines);
        let mut replacement = path(&w, m, &r.net, ends, layer)?;
        if ends[1] != a {
            replacement.lines.insert(0, (a, ends[1], layer));
        }
        if ends[0] != z {
            replacement.lines.push((ends[0], z, layer));
        }
        trace["detour"] =
            json!({"net":r.net,"clip":[span.start,span.end],"layer":layer,"ends":[a,z]});
        temp[j]
            .lines
            .splice(span.start..span.start, replacement.lines);
        for restored in compensate(b, &temp[j], r, 0) {
            charge(m, &r.net)?;
            temp[j] = restored;
            if replay(b, &temp).is_ok() {
                runs.clone_from_slice(&temp);
                return Ok(());
            }
        }
        return Err("no exact length restoration".into());
    }
    Err("no movable crossing".into())
}
// Pass on the other side of a barrel using an existing downstream
// right angle. Move the turn to the nearest upstream lane and pay for
// any extra length from a delay cell. No via or layer changes.
fn flip(r: &Run, i: usize, site: Pt, h: i32, reverse: bool) -> Option<Run> {
    let (mut a, mut z, l) = r.lines[i];
    if reverse {
        std::mem::swap(&mut a, &mut z);
    }
    if !axial(z.minus(a)) || hole(r, z) {
        return None;
    }
    let u = direction(z.minus(a));
    let n = u.rotate(90);
    let t = dot(site.minus(a), u);
    let d = dot(site.minus(a), n);
    if t <= h || dot(z.minus(site), u) <= 0 || d == 0 || d.abs() > h {
        return None;
    }
    let j = if reverse { i.checked_sub(1)? } else { i + 1 };
    let &(mut p, mut q, level) = r.lines.get(j)?;
    if reverse {
        std::mem::swap(&mut p, &mut q);
    }
    let depth = d + d.signum() * h;
    if level != l
        || p != z
        || dot(q.minus(p), u) != 0
        || dot(q.minus(p), n) * d.signum() <= 0
        || p.taxicab(q) >= depth.abs()
    {
        return None;
    }
    let corner = a.plus(scaled(u, t - h));
    let shift = scaled(n, depth);
    let mut pts = [a, corner, corner.plus(shift), z.plus(shift), q];
    if reverse {
        pts.reverse();
    }
    let mut new = r.clone();
    new.lines
        .splice(i.min(j)..=i.max(j), pts.windows(2).map(|v| (v[0], v[1], l)));
    Some(new)
}

pub(super) fn turns(plan: &Repair, runs: &[Run], site: Pt) -> Vec<(usize, usize, Run)> {
    let mut options = vec![];
    let h = plan.h;
    for (index, r) in runs.iter().enumerate() {
        if !tunable(plan.b, plan.g, r) {
            continue;
        }
        for (i, &(_, _, l)) in r.lines.iter().enumerate() {
            for reverse in [false, true] {
                if let Some(new) = flip(r, i, site, h, reverse) {
                    options.push((index, l, new));
                }
            }
        }
    }
    options
}

#[cfg(test)]
mod tests {
    use super::*;

    fn run(points: &[Pt]) -> Run {
        Run {
            lines: points.windows(2).map(|p| (p[0], p[1], 2)).collect(),
            ..Default::default()
        }
    }

    #[test]
    fn compensation_requires_an_unbroken_cell_and_two_shoulders() {
        let r = run(&[
            Pt(0, 0),
            Pt(500, 0),
            Pt(500, 600),
            Pt(900, 600),
            Pt(900, 0),
            Pt(1500, 0),
        ]);
        let c = cells(&r.lines)[0];
        let next = c.adjust(&r, -300, 200, 200).unwrap();
        assert_eq!(next.lines[2], (Pt(700, 300), Pt(1100, 300), 2));
        assert!(c.adjust(&r, -401, 0, 200).is_none());
        assert!(c.adjust(&r, 0, 401, 200).is_none());
        assert!(c.adjust(&r, 0, -301, 200).is_none());
        let mut split = r.clone();
        split.lines[2].2 += 1;
        assert!(cells(&split.lines).is_empty());
        split = r;
        split.lines[4].0.0 += 1;
        assert!(cells(&split.lines).is_empty());
    }

    #[test]
    fn span_turn_works_in_both_directions() {
        let points = [Pt(0, 0), Pt(3600, 0), Pt(3600, 300), Pt(5600, 300)];
        let at = Pt(2700, 350);
        let forward = flip(&run(&points), 0, at, 400, false).unwrap();
        let reverse = flip(
            &run(&[points[3], points[2], points[1], points[0]]),
            2,
            at,
            400,
            true,
        )
        .unwrap();
        assert_eq!(
            forward.lines,
            reverse
                .lines
                .into_iter()
                .rev()
                .map(|(a, b, l)| (b, a, l))
                .collect::<Vec<_>>()
        );
        assert_eq!(forward.lines[2], (Pt(2300, 750), Pt(3600, 750), 2));
        assert!(flip(&run(&points), 0, Pt(2700, -350), 400, false).is_none());
        assert!(flip(&run(&points), 0, Pt(100, 350), 400, false).is_none());
    }
}
