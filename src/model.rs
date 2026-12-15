//! Coordinates are integer micrometres, Cartesian with origin at lower left.
pub use crate::stack::{ALL, Layer, overlaps};
use std::collections::BTreeMap;

pub type Res<T> = Result<T, String>;

#[derive(
    Debug,
    Default,
    Copy,
    Clone,
    PartialEq,
    Eq,
    PartialOrd,
    Ord,
    Hash,
    serde::Serialize,
    serde::Deserialize,
)]
pub struct Pt(pub i32, pub i32);
impl Pt {
    pub fn plus(self, b: Pt) -> Self {
        Pt(self.0 + b.0, self.1 + b.1)
    }
    pub fn minus(self, b: Pt) -> Self {
        Pt(self.0 - b.0, self.1 - b.1)
    }
    pub fn rotate(self, deg: i32) -> Self {
        match deg {
            90 => Pt(-self.1, self.0),
            180 => Pt(-self.0, -self.1),
            270 => Pt(self.1, -self.0),
            _ => self,
        }
    }
    pub fn d2(self, b: Pt) -> i64 {
        (self.0 as i64 - b.0 as i64).pow(2) + (self.1 as i64 - b.1 as i64).pow(2)
    }
    pub fn snap(self, grid: i32) -> Pt {
        let round = |v: i32| (v + grid / 2).div_euclid(grid) * grid;
        Pt(round(self.0), round(self.1))
    }
    pub fn taxicab(self, b: Pt) -> i32 {
        (self.0 - b.0).abs() + (self.1 - b.1).abs()
    }
}
pub fn mm(n: i32) -> String {
    format!("{:.3}", n as f64 / 1000.)
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Rules {
    pub grid: i32,
    pub width: i32,
    pub gap: i32,
    pub edge: i32,
    pub via: i32,
    pub drill: i32,
    pub vias: bool,
    pub diagonal: bool,
    pub optimize: bool,
    pub clustered: bool,
    pub escape: bool,
    pub graph: bool,
    pub nodes: Option<usize>,
    pub time_ms: Option<u64>,
    pub mode: u8,
    pub via_cost: u32,
    pub heuristic: u32,
}
impl Default for Rules {
    fn default() -> Self {
        Self {
            grid: 200,
            width: 200,
            gap: 200,
            edge: 400,
            via: 600,
            drill: 300,
            vias: true,
            diagonal: false,
            optimize: false,
            clustered: false,
            escape: false,
            graph: false,
            nodes: None,
            time_ms: None,
            mode: 1,
            via_cost: 0,
            heuristic: 0,
        }
    }
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Part {
    pub face: Layer,
    pub id: String,
    pub kind: String,
    pub value: String,
    pub center: Pt,
    pub rot: i32,
    pub pattern: Option<crate::footprint::Pattern>,
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Pad {
    pub face: Layer,
    pub id: String,
    pub at: Pt,
    pub size: Pt,
    pub round: bool,
    pub window: bool,
    pub drill: i32,
    pub net: String,
}
impl Pad {
    // An off-grid SMT pad keeps its physical position. Route to a grid point inside it.
    pub fn entry(&self, grid: i32) -> Pt {
        self.at.snap(grid)
    }
    pub fn openings(&self, film: usize) -> Vec<(Pt, Pt)> {
        if film == 4 && self.round {
            return vec![];
        }
        if film == 4 && self.window {
            let k = self.size.0 / 4;
            let side = 2 * k - 200;
            return [Pt(-k, -k), Pt(k, -k), Pt(-k, k), Pt(k, k)]
                .into_iter()
                .map(|p| (self.at.plus(p), Pt(side, side)))
                .collect();
        }
        let extra = if matches!(film, 2 | 3) { 100 } else { 0 };
        vec![(self.at, self.size.plus(Pt(extra, extra)))]
    }
    pub fn layers(&self) -> Layer {
        if self.drill > 0 { ALL } else { self.face }
    }
    pub fn shape(&self) -> Shape {
        if self.round {
            Shape::circle(self.at, self.size.0)
        } else {
            Shape::rect(self.at, self.size)
        }
    }
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Board {
    pub partitions: serde_json::Value,
    pub mech: crate::mfg::mechanical::Domain,
    pub stack: crate::stack::Stack,
    pub poses: BTreeMap<String, crate::place::Placement>,
    pub constraints: crate::constraints::Set,
    pub electrical: crate::erc::Electrical,
    pub name: String,
    pub size: Pt,
    pub rules: Rules,
    pub parts: Vec<Part>,
    pub pads: Vec<Pad>,
    pub nets: BTreeMap<String, Vec<usize>>,
    pub checks: Vec<(String, String, i32)>,
    pub variant: u8,
    pub pour: Option<(String, Layer)>,
}
impl Board {
    pub fn width(&self, n: &str) -> i32 {
        self.constraints
            .class(n)
            .map_or(self.rules.width, |c| c.width)
    }
    pub fn gap(&self, n: &str) -> i32 {
        self.constraints.class(n).map_or(self.rules.gap, |c| c.gap)
    }
    pub fn pad(&self, name: &str) -> Res<&Pad> {
        self.pads
            .iter()
            .find(|p| p.id == name)
            .ok_or_else(|| format!("E_PIN unknown terminal {name}"))
    }
}
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Route {
    pub lines: Vec<(Pt, Pt, Layer)>,
    pub vias: Vec<Pt>,
}
impl Route {
    pub fn length(&self) -> i32 {
        self.lines
            .iter()
            .map(|(a, b, _)| {
                if a.0 == b.0 || a.1 == b.1 {
                    a.taxicab(*b)
                } else {
                    (a.d2(*b) as f64).sqrt().round() as i32
                }
            })
            .sum()
    }
    pub fn copper<'a>(
        &'a self,
        b: &'a Board,
        net: &'a str,
    ) -> impl Iterator<Item = (Shape, Layer)> + 'a {
        let barrel = b.through();
        let via = barrel.diameter;
        debug_assert_eq!(barrel.layers(), 1..=b.stack.count());
        self.lines
            .iter()
            .map(move |&(a, z, l)| (Shape::stroke(a, z, b.width_on(net, l)), l))
            .chain(
                self.vias
                    .iter()
                    .map(move |&at| (Shape::circle(at, via), ALL)),
            )
    }
}
#[derive(Clone, Debug, Default)]
pub struct Work {
    pub physical: Option<std::sync::Arc<crate::physics::copper::Copper>>,
    pub improved: usize,
    pub cached_zones: usize,
    pub plane_taps: usize,
    pub trimmed: usize,
    pub rerouted: Vec<String>,
    pub attempts: usize,
    pub expanded: usize,
    pub ripped: usize,
    pub moved: usize,
    pub mode: &'static str,
    pub fill_reused: bool,
    pub cached_rows: usize,
    pub spliced: Vec<String>,
    pub same_segments: usize,
}
#[derive(Clone, Debug)]
pub struct Design {
    pub work: Work,
    pub board: Board,
    pub routes: BTreeMap<String, Route>,
    pub reused: usize,
    pub fill: Vec<(Pt, Pt)>,
    pub scan: crate::fill::Scan,
    pub regions: Vec<crate::zones::Region>,
}

// An axis-aligned box or a 45-degree segment swept by a disk. Use twice
// squared distances because projections onto diagonals can land on half units.
#[derive(Copy, Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Shape {
    pub lo: Pt,
    pub hi: Pt,
    pub radius: i32,
    pub(crate) diagonal: i32,
}
impl Shape {
    pub fn circle(a: Pt, d: i32) -> Self {
        Self {
            lo: a,
            hi: a,
            radius: d / 2,
            diagonal: 0,
        }
    }
    pub fn rect(a: Pt, size: Pt) -> Self {
        let half = Pt(size.0 / 2, size.1 / 2);
        Self {
            lo: a.minus(half),
            hi: a.plus(half),
            radius: 0,
            diagonal: 0,
        }
    }
    pub fn stroke(a: Pt, b: Pt, d: i32) -> Self {
        let Pt(dx, dy) = b.minus(a);
        let diagonal = dx.signum() * dy.signum();
        debug_assert!(diagonal == 0 || dx.abs() == dy.abs());
        Self {
            lo: Pt(a.0.min(b.0), a.1.min(b.1)),
            hi: Pt(a.0.max(b.0), a.1.max(b.1)),
            diagonal,
            radius: d / 2,
        }
    }
    pub fn shifted(self, delta: Pt) -> Self {
        Self {
            lo: self.lo.plus(delta),
            hi: self.hi.plus(delta),
            ..self
        }
    }
    pub fn inside(self, size: Pt, edge: i32) -> bool {
        let margin = edge + self.radius;
        self.lo.0 >= margin
            && self.lo.1 >= margin
            && self.hi.0 <= size.0 - margin
            && self.hi.1 <= size.1 - margin
    }
    // Signed normal interval test against this diagonal's infinite line.
    // Together with overlapping XY projections these are all separating axes.
    fn spans(self, b: Self) -> bool {
        if self.diagonal == 0 {
            return true;
        }
        let n = |p: Pt| p.1 - self.diagonal * p.0;
        let (a, z) = self.ends();
        let (p, q) = if b.diagonal == 0 {
            if self.diagonal == 1 {
                (Pt(b.lo.0, b.hi.1), Pt(b.hi.0, b.lo.1))
            } else {
                (b.lo, b.hi)
            }
        } else {
            b.ends()
        };
        debug_assert_eq!(n(a), n(z));
        n(p).min(n(q)) <= n(a) && n(a) <= n(p).max(n(q))
    }
    pub fn ends(self) -> (Pt, Pt) {
        if self.diagonal < 0 {
            (Pt(self.lo.0, self.hi.1), Pt(self.hi.0, self.lo.1))
        } else {
            (self.lo, self.hi)
        }
    }
    fn point_dist(self, p: Pt) -> i64 {
        if self.diagonal == 0 {
            return 2 * p.d2(Pt(
                p.0.clamp(self.lo.0, self.hi.0),
                p.1.clamp(self.lo.1, self.hi.1),
            ));
        }
        let Pt(x, y) = p.minus(self.ends().0);
        let u = x + self.diagonal * y;
        let along = (-u).max(u - 2 * (self.hi.0 - self.lo.0)).max(0);
        i64::from(along).pow(2) + i64::from(x - self.diagonal * y).pow(2)
    }
    fn vertex_dist(self, other: Self) -> i64 {
        let (a, b) = self.ends();
        let d = other.point_dist(a).min(other.point_dist(b));
        if self.diagonal != 0 || a.0 == b.0 || a.1 == b.1 {
            d
        } else {
            d.min(other.point_dist(Pt(a.0, b.1)))
                .min(other.point_dist(Pt(b.0, a.1)))
        }
    }
    pub fn clearance(self, b: Self) -> f64 {
        let k = if self.within(b, 0) {
            0
        } else {
            self.vertex_dist(b).min(b.vertex_dist(self))
        };
        (k as f64 * 0.5).sqrt() - (self.radius + b.radius) as f64
    }
    fn within(self, b: Self, threshold: i64) -> bool {
        let dx = (self.lo.0 - b.hi.0).max(b.lo.0 - self.hi.0).max(0) as i64;
        let dy = (self.lo.1 - b.hi.1).max(b.lo.1 - self.hi.1).max(0) as i64;
        if 2 * (dx * dx + dy * dy) > threshold {
            return false;
        }
        if self.diagonal == 0 && b.diagonal == 0 {
            return true;
        }
        if dx == 0 && dy == 0 && self.spans(b) && b.spans(self) {
            return true;
        }
        self.vertex_dist(b).min(b.vertex_dist(self)) <= threshold
    }
    pub fn touches(self, b: Self) -> bool {
        self.within(b, 2 * i64::from(self.radius + b.radius).pow(2))
    }
    pub fn too_close(self, b: Self, gap: i32) -> bool {
        self.within(b, 2 * i64::from(self.radius + b.radius + gap).pow(2) - 1)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    // Independent lattice reference. Closest points of these integer boxes
    // and octilinear segments have coordinates in half-micrometre steps.
    fn samples(kind: usize, delta: Pt) -> (Shape, Vec<Pt>) {
        let mut points = vec![];
        let shape = match kind {
            0 => {
                points.push(Pt(0, 0));
                Shape::circle(Pt(0, 0), 2)
            }
            1 => {
                for x in -4..=4 {
                    for y in -2..=2 {
                        points.push(Pt(x, y))
                    }
                }
                Shape::rect(Pt(0, 0), Pt(4, 2))
            }
            _ => {
                let axis = [Pt(1, 0), Pt(0, 1), Pt(1, 1), Pt(1, -1)][kind - 2];
                for k in -4..=4 {
                    points.push(Pt(k * axis.0, k * axis.1))
                }
                let end = axis.plus(axis);
                Shape::stroke(Pt(0, 0).minus(end), end, 2)
            }
        };
        (
            shape.shifted(delta),
            points
                .into_iter()
                .map(|p| p.plus(delta).plus(delta))
                .collect(),
        )
    }
    #[test]
    fn clearance_matches_half_grid_oracle() {
        for i in 0..6 {
            let (a, ap) = samples(i, Pt(0, 0));
            for j in 0..6 {
                for x in -7..=7 {
                    for y in -7..=7 {
                        let (b, bp) = samples(j, Pt(x, y));
                        let d = ap
                            .iter()
                            .flat_map(|u| bp.iter().map(|v| u.d2(*v)))
                            .min()
                            .unwrap();
                        let r = a.radius + b.radius;
                        assert_eq!(a.touches(b), d <= i64::from(r * 2).pow(2), "{a:?} {b:?}");
                        for gap in [0, 1, 2, 3] {
                            assert_eq!(
                                a.too_close(b, gap),
                                d < i64::from(2 * (r + gap)).pow(2),
                                "{a:?} {b:?}"
                            );
                        }
                    }
                }
            }
        }
    }
}
