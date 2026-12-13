//! Coordinates are integer micrometres, Cartesian with origin at lower left.
use std::collections::BTreeMap;

pub type Res<T> = Result<T, String>;

#[derive(Debug, Default, Copy, Clone, PartialEq, Eq, PartialOrd, Ord, Hash)]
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
        }
    }
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Part {
    pub id: String,
    pub kind: String,
    pub value: String,
    pub center: Pt,
    pub rot: i32,
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Pad {
    pub id: String,
    pub at: Pt,
    pub size: Pt,
    pub round: bool,
    pub drill: i32,
    pub net: String,
}
impl Pad {
    pub fn layers(&self) -> u8 {
        if self.drill > 0 { 3 } else { 1 }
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
    pub name: String,
    pub size: Pt,
    pub rules: Rules,
    pub parts: Vec<Part>,
    pub pads: Vec<Pad>,
    pub nets: BTreeMap<String, Vec<usize>>,
    pub checks: Vec<(String, String, i32)>,
}
impl Board {
    pub fn pad(&self, name: &str) -> Res<&Pad> {
        self.pads
            .iter()
            .find(|p| p.id == name)
            .ok_or_else(|| format!("E_PIN unknown terminal {name}"))
    }
}
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Route {
    pub lines: Vec<(Pt, Pt, u8)>, // one layer bit (1=top, 2=bottom)
    pub vias: Vec<Pt>,
}
impl Route {
    pub fn length(&self) -> i32 {
        self.lines.iter().map(|(a, b, _)| a.taxicab(*b)).sum()
    }
    pub fn copper(&self, rules: &Rules) -> impl Iterator<Item = (Shape, u8)> + '_ {
        let width = rules.width;
        let via = rules.via;
        self.lines
            .iter()
            .map(move |&(a, b, l)| (Shape::stroke(a, b, width), l))
            .chain(self.vias.iter().map(move |&at| (Shape::circle(at, via), 3)))
    }
}
#[derive(Clone, Debug)]
pub struct Design {
    pub board: Board,
    pub routes: BTreeMap<String, Route>,
    pub reused: usize,
}

// Axis-aligned closed box dilated by a disk. Circles, rectangles and
// horizontal/vertical round-ended tracks are all exact with even widths.
#[derive(Copy, Clone, Debug, PartialEq, Eq)]
pub struct Shape {
    pub lo: Pt,
    pub hi: Pt,
    pub radius: i32,
}
impl Shape {
    pub fn circle(a: Pt, d: i32) -> Self {
        Self {
            lo: a,
            hi: a,
            radius: d / 2,
        }
    }
    pub fn rect(a: Pt, size: Pt) -> Self {
        let half = Pt(size.0 / 2, size.1 / 2);
        Self {
            lo: a.minus(half),
            hi: a.plus(half),
            radius: 0,
        }
    }
    pub fn stroke(a: Pt, b: Pt, d: i32) -> Self {
        debug_assert!(a.0 == b.0 || a.1 == b.1);
        Self {
            lo: Pt(a.0.min(b.0), a.1.min(b.1)),
            hi: Pt(a.0.max(b.0), a.1.max(b.1)),
            radius: d / 2,
        }
    }
    pub fn inside(self, size: Pt, edge: i32) -> bool {
        let margin = edge + self.radius;
        self.lo.0 >= margin
            && self.lo.1 >= margin
            && self.hi.0 <= size.0 - margin
            && self.hi.1 <= size.1 - margin
    }
    fn separation2(self, b: Self) -> i64 {
        let dx = (self.lo.0 - b.hi.0).max(b.lo.0 - self.hi.0).max(0) as i64;
        let dy = (self.lo.1 - b.hi.1).max(b.lo.1 - self.hi.1).max(0) as i64;
        dx * dx + dy * dy
    }
    pub fn touches(self, b: Self) -> bool {
        self.separation2(b) <= i64::from(self.radius + b.radius).pow(2)
    }
    pub fn too_close(self, b: Self, gap: i32) -> bool {
        self.separation2(b) < i64::from(self.radius + b.radius + gap).pow(2)
    }
}
