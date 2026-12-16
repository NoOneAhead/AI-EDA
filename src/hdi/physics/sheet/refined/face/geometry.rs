//! Conservative straight copper corridors across a rectangular dual face.
//! Lengths in um. Both ends and the full swept strip must lie in metal.
//! A cut projects its entire forbidden chord onto a candidate strip.
type Span = [f64; 2];
type Box2 = [f64; 4];
const EPS: f64 = 1e-8;
type ResultOf<T> = Result<T, String>;

#[derive(Clone, Copy)]
pub(super) struct Primitive {
    pub bounds: Box2,
    pub radius: f64,
    pub slope: i32,
}

#[derive(Clone, Copy)]
pub(super) struct Disk {
    pub at: [f64; 2],
    pub radius: f64,
}

impl Disk {
    fn span(self, axis: usize, [a, b]: Span) -> Option<Span> {
        let x = self.at[axis];
        let d = x - x.clamp(a, b);
        let r = self.radius.powi(2) - d * d;
        if r <= 0. {
            return None;
        }
        let y = self.at[1 - axis];
        Some([y - r.sqrt(), y + r.sqrt()])
    }
    fn cuts(self, rect: Box2) -> bool {
        let [x, y] = self.at;
        (x - x.clamp(rect[0], rect[2])).powi(2) + (y - y.clamp(rect[1], rect[3])).powi(2)
            < self.radius.powi(2) - EPS
    }
}

fn clip([a, b]: Span, [u, v]: Span) -> Option<Span> {
    let (l, h) = (a.max(u), b.min(v));
    (h - l > EPS).then_some([l, h])
}

impl Primitive {
    // Segment swept by a disk, or axis-aligned box. On a diagonal, use
    // the two endpoint circles and both straight tangents between them.
    fn cut(self, axis: usize, x: f64) -> Option<Span> {
        let t = 1 - axis;
        let (a, b) = (self.bounds[axis], self.bounds[axis + 2]);
        let (u, v) = (self.bounds[t], self.bounds[t + 2]);
        let r = self.radius;
        if x < a - r || x > b + r {
            return None;
        }
        if self.slope == 0 {
            let d = x - x.clamp(a, b);
            let e = (r * r - d * d).max(0.).sqrt();
            return Some([u - e, v + e]);
        }
        let mut lo = f64::INFINITY;
        let mut hi = f64::NEG_INFINITY;
        let slope = f64::from(self.slope);
        let (left, right) = if slope > 0. { (u, v) } else { (v, u) };
        for (cx, cy) in [(a, left), (b, right)] {
            let q = r * r - (x - cx) * (x - cx);
            if q >= 0. {
                lo = lo.min(cy - q.sqrt());
                hi = hi.max(cy + q.sqrt());
            }
        }
        let d = r * std::f64::consts::SQRT_2;
        for shift in [-d, d] {
            let base = x + slope * shift * 0.5;
            if base >= a && base <= b {
                let y = left + slope * (x - a) + shift;
                lo = lo.min(y);
                hi = hi.max(y);
            }
        }
        (hi > lo).then_some([lo, hi])
    }

    fn band(self, axis: usize, [a, b]: Span, limits: Span) -> Option<Span> {
        // Convexity certifies the whole rectangle from its two ends.
        clip(clip(self.cut(axis, a)?, self.cut(axis, b)?)?, limits)
    }
}

fn normalize(spans: &mut Vec<Span>) {
    spans.sort_unstable_by(|a, b| a[0].total_cmp(&b[0]));
    let mut n = 0;
    for i in 0..spans.len() {
        let s = spans[i];
        if n > 0 && s[0] <= spans[n - 1][1] {
            spans[n - 1][1] = spans[n - 1][1].max(s[1]);
        } else {
            spans[n] = s;
            n += 1;
        }
    }
    spans.truncate(n);
}

fn subtract(spans: &mut Vec<Span>, axis: usize, range: Span, cuts: &[Disk]) {
    for d in cuts {
        let Some([u, v]) = d.span(axis, range) else {
            continue;
        };
        remove(spans, [u, v]);
    }
}

fn remove(spans: &mut Vec<Span>, [u, v]: Span) {
    let n = spans.len();
    for i in (0..n).rev() {
        let [a, b] = spans[i];
        if v <= a || b <= u {
            continue;
        }
        spans.swap_remove(i);
        if u - a > EPS {
            spans.push([a, u]);
        }
        if b - v > EPS {
            spans.push([v, b]);
        }
    }
}

fn touches(a: Box2, b: Box2) -> bool {
    let x = a[2].min(b[2]) - a[0].max(b[0]);
    let y = a[3].min(b[3]) - a[1].max(b[1]);
    // A common line segment is adequate. A lone shared vertex is not.
    x >= 0. && y >= 0. && x.max(y) > EPS
}

#[derive(Default)]
pub(super) struct Contacts {
    unique_component: bool,
    ports: [Vec<Span>; 4],
}

#[derive(Default)]
pub(super) struct Stats {
    pub radial_arms: usize,
    pub radial_retained: usize,
    pub radial_width_um: f64,
    pub discarded: usize,
    pub disconnected: usize,
    pub no_wall_contact: usize,
    pub bands: usize,
    pub checks: usize,
}

pub(super) struct Local<'a> {
    pub marks: &'a [Primitive],
    pub plane: Option<Primitive>,
    pub clearances: &'a [Disk],
    pub bores: &'a [Disk],
    pub wall: Option<Disk>,
}

struct Arm {
    radial: bool,
    side: usize,
    span: Span,
    rect: Box2,
}

/// Nominal radius of the actual copper pad and the empty finished bore.
/// The plated cylinder has radius Local.wall.radius. No additional sink,
/// volume, or vertical conductance is introduced by the surface witness.
#[derive(Clone, Copy)]
pub(super) struct Seat {
    pub land: f64,
    pub bore: f64,
}

impl Local<'_> {
    pub fn contacts(&self, cell: [i32; 4], stats: &mut Stats) -> ResultOf<Contacts> {
        self.anchored(cell, stats, None)
    }
    pub fn anchored(
        &self,
        cell: [i32; 4],
        stats: &mut Stats,
        seat: Option<Seat>,
    ) -> ResultOf<Contacts> {
        let r = cell.map(f64::from);
        let mut rects = Vec::new();
        let mut set = Vec::new();
        for side in 0..4 {
            let axis = side / 2;
            let t = 1 - axis;
            let mid = (r[axis] + r[axis + 2]) * 0.5;
            let range = if side % 2 == 0 {
                [r[axis], mid]
            } else {
                [mid, r[axis + 2]]
            };
            let limits = [r[t], r[t + 2]];
            set.clear();
            if let Some(plane) = self.plane.and_then(|p| p.band(axis, range, limits)) {
                set.push(plane);
                subtract(&mut set, axis, range, self.clearances);
            }
            set.extend(
                self.marks
                    .iter()
                    .filter_map(|p| p.band(axis, range, limits)),
            );
            normalize(&mut set);
            subtract(&mut set, axis, range, self.bores);
            normalize(&mut set);
            for &span in &set {
                let mut rect = r;
                rect[axis] = range[0];
                rect[axis + 2] = range[1];
                rect[t] = span[0];
                rect[t + 2] = span[1];
                rects.push(Arm {
                    side,
                    span,
                    rect,
                    radial: false,
                });
            }
            if let (Some(wall), Some(seat)) = (self.wall, seat) {
                if !(seat.land >= wall.radius && wall.radius > seat.bore && seat.bore > 0.) {
                    return Err("E_REFINED wall radius".into());
                }
                let f = range[side % 2];
                let sign = if side % 2 == 0 { 1. } else { -1. };
                let d = sign * (wall.at[axis] - f);
                let half = range[1] - range[0];
                // A finite mouth, no deeper than one eighth of the wall
                // thickness except where a clear distance to the bore is
                // known. It is a subset of every certified corridor.
                let mouth = half.min((d - seat.bore).max((wall.radius - seat.bore) * 0.125));
                let near = f + sign * mouth;
                let stop = f + sign * d.clamp(mouth, half);
                let pad = Disk {
                    at: wall.at,
                    radius: seat.land,
                };
                let Some(metal) = pad.span(axis, [f, f]).and_then(|s| clip(s, limits)) else {
                    continue;
                };
                let Some(contact) = wall.span(axis, [stop, stop]).and_then(|s| clip(s, metal))
                else {
                    continue;
                };
                let span = [near.min(f), near.max(f)];
                let mut add = vec![contact];
                let drill = Disk {
                    at: wall.at,
                    radius: seat.bore,
                };
                subtract(&mut add, axis, span, &[drill]);
                // Every normal ray starts on this pad outside its bore.
                // At stop it is inside the outer cylinder. Because this
                // cell contains exactly one barrel and a convex via land,
                // the ray reaches the first plating before it can meet
                // any air. Stop there, never continue across the bore.
                // Only the guaranteed mouth is used for lateral joins.
                for &s in &set {
                    remove(&mut add, s);
                }
                normalize(&mut add);
                for s in add {
                    let mut rect = r;
                    rect[axis] = span[0];
                    rect[axis + 2] = span[1];
                    rect[t] = s[0];
                    rect[t + 2] = s[1];
                    stats.radial_arms += 1;
                    rects.push(Arm {
                        side,
                        span: s,
                        rect,
                        radial: true,
                    });
                }
            }
        }
        choose(&rects, self.wall, stats)
    }
}

// All four faces of one finite volume share one temperature. To avoid
// shorting disconnected copper within that volume, retain just one
// witnessed component of strips. An aperture cell must reach its wall.
fn choose(rects: &[Arm], wall: Option<Disk>, stats: &mut Stats) -> ResultOf<Contacts> {
    let n = rects.len();
    stats.checks += n * n;
    stats.bands += n;
    if n > 64 || stats.checks > 16_000_000 || stats.bands > 2_000_000 {
        return Err("E_REFINED strip topology budget".into());
    }
    let mut out = Contacts::default();
    if n == 0 {
        stats.no_wall_contact += usize::from(wall.is_some());
        return Ok(out);
    }
    let mut group = [0usize; 64];
    let mut pending = [0usize; 64];
    let mut count = 0;
    let mut winner = 0;
    let mut best = 0.;
    for root in 0..n {
        if group[root] != 0 {
            continue;
        }
        count += 1;
        group[root] = count;
        let mut size = 1;
        pending[0] = root;
        let mut anchored = wall.is_none();
        let mut score = 0.;
        while size > 0 {
            size -= 1;
            let u = pending[size];
            let a = &rects[u];
            anchored |= a.radial || wall.is_some_and(|d| d.cuts(a.rect));
            score += a.span[1] - a.span[0];
            for (j, b) in rects.iter().enumerate() {
                if group[j] == 0 && touches(a.rect, b.rect) {
                    group[j] = count;
                    pending[size] = j;
                    size += 1;
                }
            }
        }
        if anchored && score > best {
            best = score;
            winner = count;
        }
    }
    stats.no_wall_contact += usize::from(winner == 0);
    stats.disconnected += usize::from(count > 1);
    out.unique_component = winner != 0 && count == 1;
    for (i, r) in rects.iter().enumerate() {
        if winner == group[i] {
            if r.radial {
                stats.radial_retained += 1;
                stats.radial_width_um += r.span[1] - r.span[0];
            }
            out.ports[r.side].push(r.span);
        } else {
            stats.discarded += 1;
        }
    }
    Ok(out)
}

impl Contacts {
    /// Empty apertures and competing disconnected components cannot
    /// identify the owner of a stroke endpoint for geometry diagnostics.
    pub fn unambiguous(&self) -> bool {
        self.unique_component
    }

    pub fn full(&self, cell: [i32; 4]) -> bool {
        self.ports.iter().enumerate().all(|(side, p)| {
            let t = 1 - side / 2;
            p.len() == 1 && p[0] == [f64::from(cell[t]), f64::from(cell[t + 2])]
        })
    }

    pub fn width(&self, other: &Self, axis: usize) -> f64 {
        let mut width = 0.;
        for &a in &self.ports[axis * 2 + 1] {
            for &b in &other.ports[axis * 2] {
                if let Some([l, h]) = clip(a, b) {
                    width += h - l;
                }
            }
        }
        width
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn radial(at: [f64; 2], bore: f64, tool: f64, land: f64) -> (f64, f64, Stats) {
        let disk = Primitive {
            bounds: [at[0], at[1], at[0], at[1]],
            radius: land,
            slope: 0,
        };
        let marks = [disk];
        let bores = [Disk { at, radius: bore }];
        let mut local = make(&marks);
        local.bores = &bores;
        local.wall = Some(Disk { at, radius: tool });
        let tile = [0, 0, 100, 100];
        let mut s = Stats::default();
        let before = local.contacts(tile, &mut Stats::default()).unwrap();
        let after = local
            .anchored(tile, &mut s, Some(Seat { land, bore }))
            .unwrap();
        let solid = make(&[rect(100., 0., 200., 100.)])
            .contacts([100, 0, 200, 100], &mut Stats::default())
            .unwrap();
        (before.width(&solid, 0), after.width(&solid, 0), s)
    }
    #[test]
    fn reaches_barrel_before_half_plane() {
        let (prior, gain, s) = radial([60., 50.], 27., 30., 90.);
        assert!(gain > prior);
        assert!((gain - 100.).abs() < 1e-7);
        assert!(s.radial_retained > 0);
        // The neighbouring copper never starts inside the empty drill.
        let (_, partial, _) = radial([80., 50.], 30., 35., 80.);
        let chord = 2. * (30_f64.powi(2) - 20_f64.powi(2)).sqrt();
        assert!(partial > 0. && partial <= 100. - chord + 1e-7);
        let (_, closed, _) = radial([100., 50.], 55., 65., 100.);
        assert_eq!(closed, 0.);
    }
    #[test]
    fn no_bridge_across_cut_through_tile() {
        let at = [50., 50.];
        let marks = [rect(0., 0., 100., 100.)];
        let bores = [Disk { at, radius: 52. }];
        let mut local = make(&marks);
        local.bores = &bores;
        local.wall = Some(Disk { at, radius: 58. });
        let mut s = Stats::default();
        let one = local
            .anchored(
                [0, 0, 100, 100],
                &mut s,
                Some(Seat {
                    land: 80.,
                    bore: 52.,
                }),
            )
            .unwrap();
        assert!(s.disconnected > 0);
        // Four disjoint corners. No connected witness can reach both sides.
        for a in [0, 2] {
            assert!(one.ports[a].is_empty() || one.ports[a + 1].is_empty());
        }
    }
    fn rect(x: f64, y: f64, u: f64, v: f64) -> Primitive {
        Primitive {
            bounds: [x, y, u, v],
            radius: 0.,
            slope: 0,
        }
    }
    fn make(marks: &[Primitive]) -> Local<'_> {
        Local {
            marks,
            plane: None,
            bores: &[],
            clearances: &[],
            wall: None,
        }
    }
    fn width(local: &Local, axis: usize) -> f64 {
        let mut s = Stats::default();
        let a = local.contacts([0, 0, 100, 100], &mut s).unwrap();
        let b = local
            .contacts(
                if axis == 0 {
                    [100, 0, 200, 100]
                } else {
                    [0, 100, 100, 200]
                },
                &mut s,
            )
            .unwrap();
        a.width(&b, axis)
    }
    #[test]
    fn width_and_missing_face() {
        let tile = [0, 0, 100, 100];
        let solid = make(&[rect(0., 0., 100., 100.)])
            .contacts(tile, &mut Stats::default())
            .unwrap();
        assert!(solid.full(tile));
        let bar = rect(0., 23., 200., 25.);
        assert_eq!(width(&make(&[bar, bar]), 0), 2.);
        assert_eq!(width(&make(&[bar]), 1), 0.);
        assert_eq!(
            width(
                &make(&[rect(0., 0., 99., 100.), rect(101., 0., 200., 100.)]),
                0
            ),
            0.
        );
        assert_eq!(
            width(
                &make(&[rect(0., 0., 100., 50.), rect(100., 50., 200., 100.)]),
                0
            ),
            0.
        );
        assert_eq!(
            width(
                &make(&[rect(0., 0., 100., 53.), rect(100., 50., 200., 100.)]),
                0
            ),
            3.
        );
        assert_eq!(width(&make(&[rect(0., 0., 200., 100.)]), 0), 100.);
    }
    #[test]
    fn no_join_disconnected() {
        let strips = [rect(0., 0., 100., 30.), rect(100., 70., 200., 100.)];
        assert_eq!(width(&make(&strips), 0), 0.);
        let mut s = Stats::default();
        let a = make(&[rect(0., 0., 50., 40.), rect(50., 60., 100., 100.)])
            .contacts([0, 0, 100, 100], &mut s)
            .unwrap();
        assert_eq!(s.disconnected, 1);
        assert!(s.discarded > 0);
        assert!(a.ports[0].is_empty() || a.ports[1].is_empty());
        let joined = make(&[rect(0., 0., 50., 51.), rect(50., 50., 100., 100.)])
            .contacts([0, 0, 100, 100], &mut s)
            .unwrap();
        assert!(!joined.ports[0].is_empty() && !joined.ports[1].is_empty());
    }
    #[test]
    fn bores_antipads_and_isolated_branches() {
        let p = rect(0., 0., 200., 100.);
        let d = Disk {
            at: [100., 50.],
            radius: 15.,
        };
        let mut plane = make(&[]);
        plane.plane = Some(p);
        let ds = [d];
        plane.clearances = &ds;
        // Opposite sides of each half disk connect through the intact
        // interior, so both corridors contribute, excluding the hole.
        assert_eq!(width(&plane, 0), 70.);
        let mut plated = make(std::slice::from_ref(&p));
        plated.bores = &ds;
        plated.wall = Some(Disk { radius: 18., ..d });
        assert_eq!(width(&plated, 0), 70.);
        let remote = [rect(0., 0., 200., 20.)];
        plated.marks = &remote;
        assert_eq!(width(&plated, 0), 0.);
    }
    #[test]
    fn diagonal_and_radius() {
        for slope in [-1, 1] {
            let segment = Primitive {
                bounds: [0., 0., 200., 200.],
                radius: 20.,
                slope,
            };
            for axis in [0, 1] {
                let [u, v] = segment.cut(axis, 100.).unwrap();
                assert!((v - u - 40. * 2_f64.sqrt()).abs() < 1e-10);
                let [u, v] = segment.cut(axis, 0.).unwrap();
                assert!((v - u - (20. + 20. * 2_f64.sqrt())).abs() < 1e-10);
            }
        }
        let disk = Primitive {
            bounds: [100., 50., 100., 50.],
            radius: 60.,
            slope: 0,
        };
        assert!((width(&make(&[disk]), 0) - 2. * 1100_f64.sqrt()).abs() < 1e-10);
    }
}
