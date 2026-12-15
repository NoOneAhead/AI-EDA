//! Escape from both package rows onto exterior routing lanes. All geometry
//! comes from the current world, including already negotiated conductors.
use super::*;

#[derive(Default, Serialize)]
pub(super) struct Counters {
    attempts: usize,
    arms: usize,
    candidates: usize,
    turns: usize,
    drills: usize,
    feasible: usize,
}
impl Counters {
    fn total(&self) -> usize {
        self.arms + self.candidates + self.turns + self.drills
    }
}

pub(super) fn join(w: &World, k: &str, a: Pt, z: Pt, m: &mut Meter, priority: bool) -> Option<Run> {
    if !m.allow_exterior {
        return None;
    }
    let mut available = m.left(k);
    // On a rip-up retry, keep half of the remaining balance for the ordinary
    // visibility graph. A late attempt follows an already failed relay.
    if priority {
        available /= 2;
    }
    if available == 0 {
        return None;
    }
    let before = m.perimeter.total();
    let quota = available;
    m.perimeter.attempts += 1;
    let found = search(w, k, a, z, &mut available, &mut m.perimeter);
    debug_assert_eq!(m.perimeter.total() - before, quota - available);
    m.spend(k, quota - available);
    m.perimeter.feasible += usize::from(found.is_some());
    found
}

fn search(
    w: &World,
    k: &str,
    a: Pt,
    z: Pt,
    remaining: &mut usize,
    stats: &mut Counters,
) -> Option<Run> {
    let b = w.b;
    let vertical = a.0.abs_diff(z.0) < a.1.abs_diff(z.1);
    let orient = |pt: Pt| if vertical { Pt(pt.1, pt.0) } else { pt };
    let (u, v) = (orient(a), orient(z));
    let via = b.via(a, None);
    let spacing = b.d.line + b.spacing(k);
    let clearance = (via.land + b.d.line) / 2 + b.spacing(k);
    let mut left = u.0.min(v.0);
    let mut right = u.0.max(v.0);
    let mut lo = u.1.min(v.1);
    let mut hi = u.1.max(v.1);
    for m in &w.marks {
        let r = m.s.radius + b.spacing(&m.k).max(b.spacing(k)) + b.d.line / 2;
        left = left.min(orient(m.s.lo).0 - r);
        right = right.max(orient(m.s.hi).0 + r);
        lo = lo.min(orient(m.s.lo).1 - r);
        hi = hi.max(orient(m.s.hi).1 + r);
    }
    let mid = (u.0 + v.0) / 2;
    // Include hole clearance, the first two adjacent lanes and wider gaps.
    let mut offsets = vec![0];
    for shift in [
        clearance,
        spacing,
        spacing * 2,
        clearance * 2,
        spacing * 3,
        spacing * 4,
        spacing * 6,
    ] {
        if !offsets.contains(&shift) {
            offsets.extend([shift, -shift]);
        }
    }
    let clear = |a, z, ll| a == z || w.clear(k, Shape::stroke(a, z, b.d.line), ll);
    let mut arms = [vec![], vec![]];
    for (end, p) in arms.iter_mut().zip([u, v]) {
        let mut yset = [lo, hi];
        yset.sort_by_key(|y| p.1.abs_diff(*y));
        for y in yset {
            for l in (1..=b.n()).filter(|l| !b.d.planes.contains_key(l)) {
                for &dx in &offsets {
                    *remaining = remaining.checked_sub(1)?;
                    stats.arms += 1;
                    let strokes = [
                        orient(p),
                        orient(Pt(p.0 + dx, p.1)),
                        orient(Pt(p.0 + dx, y)),
                    ];
                    if strokes.windows(2).all(|e| clear(e[0], e[1], l)) {
                        end.push((y, l, strokes));
                        break;
                    }
                }
            }
        }
        if end.is_empty() {
            return None;
        }
    }
    // At most two arms per available layer on each side. Enumerate complete
    // lane proposals before ordering by extra barrel, length and stable geometry.
    let mut options = vec![];
    for &(y, l, x) in &arms[0] {
        for &(t, j, q) in &arms[1] {
            for col in [mid, left, right] {
                *remaining = remaining.checked_sub(1)?;
                stats.candidates += 1;
                let p = orient(Pt(col, y));
                let r = orient(Pt(col, t));
                let len = x[2].taxicab(p)
                    + p.taxicab(r)
                    + r.taxicab(q[2])
                    + x[0].taxicab(x[2])
                    + q[0].taxicab(q[2]);
                if y != t || x[2].taxicab(p) + p.taxicab(q[2]) == x[2].taxicab(q[2]) {
                    options.push((l != j, len, l, j, x, q, p, r));
                }
                if y == t {
                    break;
                }
            }
        }
    }
    options.sort_unstable();
    for (_, _, l, j, x, q, p, r) in options {
        if !clear(x[2], p, l) || !clear(q[2], r, j) {
            continue;
        }
        for &level in &[l, j][..if l == j || p == r { 1 } else { 2 }] {
            *remaining = remaining.checked_sub(1)?;
            stats.turns += 1;
            if !clear(p, r, level) {
                continue;
            }
            let mut run = Run {
                net: k.to_string(),
                ..Default::default()
            };
            if l != j {
                *remaining = remaining.checked_sub(1)?;
                stats.drills += 1;
                let h = b.via(if level == l { r } else { p }, None);
                if b.validate(&h).is_err() || !w.drill(k, &h) {
                    continue;
                }
                run.vias.push(h);
            }
            for (a, z, k) in [
                (x[0], x[1], l),
                (x[1], x[2], l),
                (x[2], p, l),
                (p, r, level),
                (r, q[2], j),
                (q[2], q[1], j),
                (q[1], q[0], j),
            ] {
                append(&mut run, a, z, k);
            }
            return Some(run);
        }
    }
    None
}
