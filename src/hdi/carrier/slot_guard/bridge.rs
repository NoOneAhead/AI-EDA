//! Surface copper, before drilling. Work on a single net and face only.
//! Clip the entire family of shortest joins, not one arbitrary nearest pair.
//! Intervals shared by the end joins are covered throughout by convexity.
//! Unproved coverage at a subdivision or work limit is never a clean screen.
use crate::model::{Pt, Shape};

const EPS: f64 = 1e-6; // Same micrometre tolerance as the independent CAM projection.
const MAX_PAIRS: usize = 200_000;
const MAX_CLIPS: usize = 2_000_000;
const MAX_DEPTH: u32 = 32;
const MAX_HITS: usize = 64;

#[derive(Default)]
pub(super) struct Budget {
    pub pairs: usize,
    pub clips: usize,
    pub hits: usize,
}

#[derive(Debug)]
pub(super) struct Hit {
    pub pair: [usize; 2],
    pub gap_um: f64,
    pub open_um: f64,
    pub chord: [[f64; 2]; 2],
}

// Closest core projections lie on the half-micrometre lattice. For disjoint
// convex boxes or octilinear segments, at least one projected vertex attains
// each extreme of the closest-pair set. The separating vector is unique.
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
struct H(i64, i64);
fn twice(p: Pt) -> H {
    H(2 * i64::from(p.0), 2 * i64::from(p.1))
}
fn vertices(s: Shape) -> [H; 4] {
    let (p, q) = s.ends();
    let (a, b) = (twice(p), twice(q));
    if s.diagonal == 0 {
        [a, b, H(a.0, b.1), H(b.0, a.1)]
    } else {
        [a, b, a, b]
    }
}
fn project(p: H, s: Shape) -> H {
    if s.diagonal == 0 {
        let (a, b) = (twice(s.lo), twice(s.hi));
        return H(p.0.clamp(a.0, b.0), p.1.clamp(a.1, b.1));
    }
    let slope = i64::from(s.diagonal);
    let (a, z) = s.ends();
    let (a, z) = (twice(a), twice(z));
    let t = ((p.0 - a.0 + slope * (p.1 - a.1)) / 2).clamp(0, z.0 - a.0);
    H(a.0 + t, a.1 + t * slope)
}
type XY = [f64; 2];
fn xy(p: H) -> XY {
    [p.0 as f64 * 0.5, p.1 as f64 * 0.5]
}
fn dot(a: XY, b: XY) -> f64 {
    a[0] * b[0] + a[1] * b[1]
}
fn add(a: XY, b: XY, s: f64) -> XY {
    [a[0] + s * b[0], a[1] + s * b[1]]
}
fn sub(a: XY, b: XY) -> XY {
    [a[0] - b[0], a[1] - b[1]]
}

type Interval = (f64, f64);
fn slab(t: &mut Interval, x: f64, u: f64, lo: f64, hi: f64) -> bool {
    if u.abs() < 1e-14 {
        return x >= lo - 1e-9 && x <= hi + 1e-9;
    }
    let (a, b) = ((lo - x) / u, (hi - x) / u);
    t.0 = t.0.max(a.min(b));
    t.1 = t.1.min(a.max(b));
    t.1 >= t.0
}

#[derive(Clone, Copy)]
struct Join {
    start: XY,
    unit: XY,
    len: f64,
}
impl Join {
    fn clip(&self, s: Shape) -> Option<Interval> {
        let (p, u, h) = (self.start, self.unit, self.len);
        let mut interval = (0., h);
        let r = f64::from(s.radius);
        if r == 0. && s.diagonal == 0 {
            let x = slab(
                &mut interval,
                p[0],
                u[0],
                f64::from(s.lo.0),
                f64::from(s.hi.0),
            );
            let y = slab(
                &mut interval,
                p[1],
                u[1],
                f64::from(s.lo.1),
                f64::from(s.hi.1),
            );
            return (x && y).then_some(interval);
        }
        let (a, b) = s.ends();
        let (a, b) = (xy(twice(a)), xy(twice(b)));
        let axis = sub(b, a);
        let length = axis[0].hypot(axis[1]);
        let mut range = (h, 0_f64);
        // Rectangular shaft in a local orthonormal frame.
        if length > 0. {
            let t = [axis[0] / length, axis[1] / length];
            let n = [-t[1], t[0]];
            let rel = sub(p, a);
            if slab(&mut interval, dot(rel, t), dot(u, t), 0., length)
                && slab(&mut interval, dot(rel, n), dot(u, n), -r, r)
            {
                range = interval;
            }
        }
        // The shaft and its two round ends form one convex capsule.
        for c in [a, b] {
            let rel = sub(c, p);
            let along = dot(rel, u);
            let cross = dot(rel, [-u[1], u[0]]);
            let q = r * r - cross * cross;
            if q >= 0. {
                let half = q.sqrt();
                let lo = (along - half).max(0.);
                let hi = (along + half).min(h);
                if hi >= lo {
                    range = (range.0.min(lo), range.1.max(hi));
                }
            }
        }
        (range.1 >= range.0).then_some(range)
    }
}

fn uncovered(v: &mut [Interval], h: f64) -> f64 {
    v.sort_unstable_by(|a, b| a.0.total_cmp(&b.0));
    let mut last = 0_f64;
    let mut open = 0.;
    for &(lo, hi) in v.iter() {
        open += (lo - last).max(0.);
        last = last.max(hi);
    }
    open + (h - last).max(0.)
}

// A sloping seam may partition the two end chords at different distances.
// If the same chain of intersecting convex pieces connects both ends on
// both chords, interpolation of each overlap point covers the whole strip.
fn chain(pairs: &[(Interval, Interval)], length: f64) -> bool {
    if pairs.len() > 64 {
        return false;
    }
    let mut reached = vec![false; pairs.len()];
    let mut queue = Vec::new();
    for (i, (a, b)) in pairs.iter().enumerate() {
        if a.0 <= 1e-9 && b.0 <= 1e-9 {
            queue.push(i);
            reached[i] = true
        }
    }
    let overlap = |a: Interval, b: Interval| a.0.max(b.0) <= a.1.min(b.1) + 1e-9;
    while let Some(i) = queue.pop() {
        let (x, y) = pairs[i];
        if x.1 >= length - 1e-9 && y.1 >= length - 1e-9 {
            return true;
        }
        for (j, &(a, b)) in pairs.iter().enumerate() {
            if !reached[j] && overlap(x, a) && overlap(y, b) {
                reached[j] = true;
                queue.push(j);
            }
        }
    }
    false
}

// Adjacent pieces can meet exactly on a seam that repeated bisection will
// never visit. Prefer an interior support point of an intersecting piece
// near the mid-line. Only a successful two-sided coverage proof can accept it.
fn split_at(a: Join, b: Join, metal: &[Shape], pair: [usize; 2]) -> Join {
    let dv = sub(b.start, a.start);
    let d = dv[0].hypot(dv[1]);
    let mut split = None;
    if d > 1e-9 {
        let axis = [dv[0] / d, dv[1] / d];
        for (idx, &s) in metal.iter().enumerate() {
            if pair.contains(&idx) {
                continue;
            }
            let mut lo = f64::INFINITY;
            let mut hi = f64::NEG_INFINITY;
            for p in vertices(s) {
                let t = dot(sub(xy(p), a.start), axis);
                lo = lo.min(t);
                hi = hi.max(t);
            }
            for t in [lo - f64::from(s.radius), hi + f64::from(s.radius)] {
                if t > 1e-9
                    && t < d - 1e-9
                    && split.is_none_or(|v: f64| (t - d * 0.5).abs() < (v - d * 0.5).abs())
                {
                    split = Some(t);
                }
            }
        }
    }
    let ratio = split.map_or(0.5, |t| t / d);
    Join {
        start: add(a.start, dv, ratio),
        ..a
    }
}

struct Strip<'a> {
    shapes: &'a [Shape],
    pair: [usize; 2],
    budget: &'a mut Budget,
}
impl Strip<'_> {
    fn visit(&mut self, left: Join, right: Join, depth: u32) -> Result<Option<Hit>, &'static str> {
        let mut overlap = Vec::new();
        let (mut a, mut b, mut both) = (Vec::new(), Vec::new(), Vec::new());
        for (id, &shape) in self.shapes.iter().enumerate() {
            if self.pair.contains(&id) {
                continue;
            }
            self.budget.clips += 2;
            if self.budget.clips > MAX_CLIPS {
                return Err("clip budget");
            }
            let lo = left.clip(shape);
            let hi = right.clip(shape);
            if let Some(interval) = lo {
                a.push(interval)
            }
            if let Some(interval) = hi {
                b.push(interval)
            }
            if let (Some((x, y)), Some((z, w))) = (lo, hi) {
                overlap.push(((x, y), (z, w)));
                let t = (x.max(z), y.min(w));
                if t.0 <= t.1 {
                    both.push(t)
                }
            }
        }
        if uncovered(&mut both, left.len) <= EPS || chain(&overlap, left.len) {
            return Ok(None);
        }
        for (mut v, c) in [(a, left), (b, right)] {
            let gap = uncovered(&mut v, c.len);
            if gap > EPS {
                return Ok(Some(Hit {
                    pair: self.pair,
                    gap_um: c.len,
                    open_um: gap,
                    chord: [c.start, add(c.start, c.unit, c.len)],
                }));
            }
        }
        if depth == MAX_DEPTH {
            return Err("coverage unresolved");
        }
        let mid = split_at(left, right, self.shapes, self.pair);
        if let Some(hit) = self.visit(left, mid, depth + 1)? {
            return Ok(Some(hit));
        }
        self.visit(mid, right, depth + 1)
    }
    fn inspect(&mut self, a: Shape, b: Shape) -> Result<Option<Hit>, &'static str> {
        let choices = vertices(a)
            .into_iter()
            .map(|p| (p, project(p, b)))
            .chain(vertices(b).into_iter().map(|q| (project(q, a), q)));
        let mut best = i128::MAX;
        let mut near = Vec::with_capacity(8);
        for (p, q) in choices {
            let d = i128::from(q.0 - p.0).pow(2) + i128::from(q.1 - p.1).pow(2);
            if d < best {
                best = d;
                near.clear()
            }
            if d == best {
                near.push((p, q))
            }
        }
        near.sort_unstable();
        let (l, z) = near[0];
        let (r, t) = near[near.len() - 1];
        if z.0 - l.0 != t.0 - r.0 || z.1 - l.1 != t.1 - r.1 {
            return Err("unsupported separation");
        }
        let v = sub(xy(z), xy(l));
        let d = v[0].hypot(v[1]);
        let len = d - f64::from(a.radius + b.radius);
        if len <= EPS || (len - a.clearance(b)).abs() > EPS {
            return Err("uncertain clearance");
        }
        let u = [v[0] / d, v[1] / d];
        let edge = |p| Join {
            start: add(xy(p), u, f64::from(a.radius)),
            unit: u,
            len,
        };
        self.visit(edge(l), edge(r), 0)
    }
}

/// For a candidate parallel slot, retain it unless the complete strip is
/// proved covered. Bound this local test by the original sampling work.
pub(in crate::hdi::carrier) fn covered(a: Shape, b: Shape, shapes: &[Shape]) -> bool {
    let mut budget = Budget {
        clips: MAX_CLIPS.saturating_sub(512 * shapes.len()),
        ..Budget::default()
    };
    let pair = [a, b].map(|s| shapes.iter().position(|x| *x == s).unwrap_or(usize::MAX));
    matches!(
        Strip {
            shapes,
            pair,
            budget: &mut budget
        }
        .inspect(a, b),
        Ok(None)
    )
}

pub(super) fn inspect(
    shapes: &[Shape],
    gap: i32,
    budget: &mut Budget,
) -> Result<Vec<Hit>, &'static str> {
    if gap <= 0 {
        return Err("invalid clearance");
    }
    let mut hits = Vec::new();
    for (i, &a) in shapes.iter().enumerate() {
        for (j, &b) in shapes.iter().enumerate().skip(i + 1) {
            budget.pairs += 1;
            if budget.pairs > MAX_PAIRS {
                return Err("pair budget");
            }
            if a.touches(b) || !a.too_close(b, gap) {
                continue;
            }
            let mut strip = Strip {
                shapes,
                pair: [i, j],
                budget,
            };
            if let Some(hit) = strip.inspect(a, b)? {
                budget.hits += 1;
                if budget.hits > MAX_HITS {
                    return Err("witness budget");
                }
                hits.push(hit)
            }
        }
    }
    Ok(hits)
}
