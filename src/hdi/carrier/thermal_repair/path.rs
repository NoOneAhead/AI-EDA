//! Ordered, bounded search for a new via with two electrical contacts.
//! A same-net plane is one contact. Unreferenced nets require a back-face
//! connection to an existing through barrel. Copper axes are never counted twice.
use super::*;

const MAX_OPTIONS: usize = 8192;
const MAX_POINTS: usize = 4096;
pub(super) const RADIUS: i32 = 2000;

#[derive(Clone)]
pub(super) struct Tap {
    pub at: Pt,
    front: Vec<Pt>,
    back: Vec<Pt>,
    top_widths: Vec<i32>,
    rear_widths: Vec<i32>,
    squares: f64,
}

impl Tap {
    fn new(front: &[Pt], back: &[Pt], top: &[i32], rear: &[i32]) -> Self {
        let units = |pts: &[Pt], width: &[i32]| {
            pts.windows(2)
                .zip(width)
                .map(|(pair, &w)| (pair[0].d2(pair[1]) as f64).sqrt() / f64::from(w))
                .sum::<f64>()
        };
        Self {
            at: front[front.len() - 1],
            front: front.to_vec(),
            back: back.to_vec(),
            top_widths: top.to_vec(),
            rear_widths: rear.to_vec(),
            squares: units(front, top) + units(back, rear),
        }
    }
    pub(super) fn record(&self) -> Value {
        json!({"at_um":self.at,"front":self.front,"front_um":self.top_widths,"back":self.back,"back_um":self.rear_widths,"path_squares":self.squares})
    }
    pub(super) fn build(&self, b: &Board, r: &Run) -> Option<Run> {
        let mut out = r.clone();
        let mut added = 0;
        for (l, path, widths) in [
            (1, &self.front, &self.top_widths),
            (b.n(), &self.back, &self.rear_widths),
        ] {
            for (edge, &width) in path.windows(2).zip(widths) {
                let mut a = edge[0];
                for z in cuts(r, l, a, edge[1]) {
                    if !r
                        .lines
                        .iter()
                        .any(|&(u, v, i)| i == l && on(u, v, a) && on(u, v, z))
                    {
                        if !free(b, &out, l, a, z, width) {
                            return None;
                        }
                        out.width_um.insert(out.lines.len(), width);
                        out.lines.push((a, z, l));
                        added += 1;
                    }
                    a = z;
                }
            }
        }
        if added == 0 || out.lines.len() > 880 || out.vias.len() >= 880 {
            return None;
        }
        out.vias.push(b.via(self.at, None));
        Some(out)
    }
}

fn cross(p: Pt, q: Pt) -> i64 {
    i64::from(p.0) * i64::from(q.1) - i64::from(p.1) * i64::from(q.0)
}

fn dot(p: Pt, q: Pt) -> i64 {
    i64::from(p.0) * i64::from(q.0) + i64::from(p.1) * i64::from(q.1)
}

pub(super) fn on(a: Pt, b: Pt, p: Pt) -> bool {
    let d = b.minus(a);
    let e = p.minus(a);
    cross(d, e) == 0 && (0..=a.d2(b)).contains(&dot(d, e)) && (a != b || a == p)
}

fn cuts(r: &Run, l: usize, a: Pt, z: Pt) -> Vec<Pt> {
    let mut points = Set::from([z]);
    for &(u, v, i) in &r.lines {
        if i == l && cross(z.minus(a), v.minus(u)) == 0 {
            for x in [u, v] {
                if x != a && on(a, z, x) {
                    points.insert(x);
                }
            }
        }
    }
    let mut out: Vec<_> = points.into_iter().collect();
    out.sort_by_key(|p| a.d2(*p));
    out
}

fn overlaps(a: Pt, z: Pt, width: i32, u: Pt, v: Pt, other: i32) -> bool {
    let d = z.minus(a);
    if cross(d, v.minus(u)) != 0 {
        return false;
    }
    let (x, y) = (dot(d, u.minus(a)), dot(d, v.minus(a)));
    x.min(y).max(0) < x.max(y).min(a.d2(z))
        && Shape::stroke(a, z, width).clearance(Shape::stroke(u, v, other)) < 0.
}

pub(super) fn free(b: &Board, r: &Run, l: usize, a: Pt, z: Pt, width: i32) -> bool {
    !r.lines
        .iter()
        .enumerate()
        .any(|(j, &(u, v, i))| i == l && overlaps(a, z, width, u, v, b.trace_width(r, j)))
}

pub(super) fn valid(a: Pt, b: Pt) -> bool {
    a != b && (a.0 == b.0 || a.1 == b.1 || a.0.abs_diff(b.0) == a.1.abs_diff(b.1))
}

fn widths(w: &World<'_>, k: &str, l: usize, path: &[Pt], limit: i32) -> Option<Vec<i32>> {
    let min = w.b.width(k);
    path.windows(2)
        .map(|pair| {
            let (a, z) = (pair[0], pair[1]);
            if !valid(a, z) || !w.clear(k, Shape::stroke(a, z, min), l) {
                return None;
            }
            let (mut lo, mut hi) = (min / 2, limit / 2);
            while lo < hi {
                let mid = (lo + hi + 1) / 2;
                if w.clear(k, Shape::stroke(a, z, 2 * mid), l) {
                    lo = mid;
                } else {
                    hi = mid - 1;
                }
            }
            Some(2 * lo)
        })
        .collect()
}

fn fronts(a: Pt, z: Pt) -> Vec<Vec<Pt>> {
    let Pt(x, y) = a;
    let Pt(u, v) = z;
    let step = (x - u).abs().min((y - v).abs());
    let delta = Pt((u - x).signum() * step, (v - y).signum() * step);
    let mut list = vec![vec![a, z]];
    for turn in Set::from([Pt(x, v), Pt(u, y), a.plus(delta), z.minus(delta)]) {
        if turn != a && turn != z {
            list.push(vec![a, turn, z]);
        }
    }
    list
}

fn legal(w: &World<'_>, k: &str, at: Pt) -> bool {
    let b = w.b;
    let v = b.via(at, None);
    if b.validate(&v).is_err() || !w.drill(k, &v) {
        return false;
    }
    // Independent drill centre budgets of 50 um per axis, tool +75 um
    // diameter. Additional engineering margins do not replace native DRC.
    for (_, other) in &w.holes {
        let min = (v.land + other.land) / 2 + b.d.gap;
        let drill = f64::from((v.tool + other.tool) / 2 + b.proc.hole_gap + 75)
            + 100. * std::f64::consts::SQRT_2;
        if (at.d2(other.at) as f64) < drill.max(f64::from(min)).powi(2) {
            return false;
        }
    }
    true
}

fn backs(w: &World<'_>, k: &str, at: Pt, limit: i32, anchors: &[Pt]) -> Vec<(Vec<Pt>, Vec<i32>)> {
    if w.b.plane(k).is_some() {
        return vec![(vec![], vec![])];
    }
    let mut result = vec![];
    for &z in anchors {
        let mut add = |pts: Vec<Pt>| {
            if let Some(width) = widths(w, k, w.b.n(), &pts, limit) {
                result.push((pts, width));
            }
        };
        if valid(at, z) {
            add(vec![at, z]);
        } else if at != z {
            add(vec![at, Pt(at.0, z.1), z]);
            add(vec![at, Pt(z.0, at.1), z]);
        }
    }
    result
}

pub(super) fn options(b: &Board, runs: &[Run], pin: &Pin, stats: &mut Stats) -> Res<Vec<Tap>> {
    let w = route::replay(b, runs)?;
    let k = &pin.net;
    let limit =
        b.d.rules
            .power
            .as_ref()
            .and_then(|v| v["spread_max_um"].as_i64())
            .filter(|v| (2..=1600).contains(v))
            .unwrap_or(0) as i32;
    let limit = limit.max(b.width(k));
    let mut anchors: Vec<_> = b
        .barrels(runs)
        .filter_map(|(net, v)| {
            (net == k && v.first == 1 && v.last == b.n() && v.nfp.is_empty()).then_some(v.at)
        })
        .collect();
    anchors.sort_by_key(|p| (p.d2(pin.at), *p));
    anchors.truncate(32);
    let mut taps = vec![];
    let mut points = 0;
    let pitch = b.d.grid as usize;
    'grid: for dx in (-RADIUS..=RADIUS).step_by(pitch) {
        for dy in (-RADIUS..=RADIUS).step_by(pitch) {
            if dx == 0 && dy == 0 {
                continue;
            }
            if points >= MAX_POINTS || stats.drill_trials >= 48000 {
                stats.truncated = true;
                break 'grid;
            }
            stats.drill_trials += 1;
            points += 1;
            let at = pin.at.plus(Pt(dx, dy));
            if !legal(&w, k, at) {
                continue;
            }
            stats.clear_drills += 1;
            let front: Vec<_> = fronts(pin.at, at)
                .into_iter()
                .filter_map(|path| widths(&w, k, 1, &path, limit).map(|ws| (path, ws)))
                .collect();
            if front.is_empty() {
                continue;
            }
            for (back, bw) in backs(&w, k, at, limit, &anchors) {
                for (pts, fw) in &front {
                    if taps.len() >= MAX_OPTIONS {
                        stats.truncated = true;
                        break 'grid;
                    }
                    taps.push(Tap::new(pts, &back, fw, &bw));
                }
            }
        }
    }
    taps.sort_by(|a, b| {
        a.squares
            .total_cmp(&b.squares)
            .then(a.front.len().cmp(&b.front.len()))
            .then(a.front.cmp(&b.front))
            .then(a.back.cmp(&b.back))
    });
    stats.paths += taps.len();
    Ok(taps)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn partial_reuse_is_split_and_not_double_counted() {
        let r = Run {
            lines: vec![(Pt(50, 0), Pt(110, 0), 1), (Pt(24, 0), Pt(32, 0), 4)],
            ..Run::default()
        };
        assert_eq!(
            cuts(&r, 1, Pt(0, 0), Pt(100, 0)),
            vec![Pt(50, 0), Pt(100, 0)]
        );
        assert!(overlaps(
            Pt(10, 10),
            Pt(30, 30),
            10,
            Pt(20, 21),
            Pt(40, 41),
            10
        ));
        assert!(!overlaps(Pt(0, 0), Pt(10, 0), 10, Pt(10, 0), Pt(20, 0), 10));
        assert!(!overlaps(
            Pt(0, 0),
            Pt(20, 0),
            10,
            Pt(0, 10),
            Pt(20, 10),
            10
        ));
    }
    #[test]
    fn elbows_are_always_on_lattice() {
        for end in [Pt(-30, 10), Pt(10, -10), Pt(0, 50), Pt(55, 66)] {
            assert!(
                fronts(Pt(0, 0), end)
                    .into_iter()
                    .any(|s| s.windows(2).all(|e| valid(e[0], e[1])))
            );
        }
    }
}
