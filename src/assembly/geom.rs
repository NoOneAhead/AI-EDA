//! Rigid frames, support functions, closest witnesses and translation sweeps in micrometres.
use super::*;
use std::ops::{Add, Mul, Neg, Sub};
pub const EPS: f64 = 1e-5;
#[derive(Copy, Clone, Default, Debug, PartialEq)]
pub struct V(pub f64, pub f64, pub f64);
pub const O: V = V(0., 0., 0.);
pub const X: V = V(1., 0., 0.);
pub const Y: V = V(0., 1., 0.);
pub const Z: V = V(0., 0., 1.);
impl Add for V {
    type Output = Self;
    fn add(self, b: Self) -> Self {
        Self(self.0 + b.0, self.1 + b.1, self.2 + b.2)
    }
}
impl Sub for V {
    type Output = Self;
    fn sub(self, b: Self) -> Self {
        self + (-b)
    }
}
impl Neg for V {
    type Output = Self;
    fn neg(self) -> Self {
        self * -1.
    }
}
impl Mul<f64> for V {
    type Output = Self;
    fn mul(self, k: f64) -> Self {
        Self(self.0 * k, self.1 * k, self.2 * k)
    }
}
impl V {
    pub fn a(self) -> [f64; 3] {
        [self.0, self.1, self.2]
    }
    pub fn dot(self, b: V) -> f64 {
        self.0 * b.0 + self.1 * b.1 + self.2 * b.2
    }
    pub fn cross(self, b: V) -> V {
        V(
            self.1 * b.2 - self.2 * b.1,
            self.2 * b.0 - self.0 * b.2,
            self.0 * b.1 - self.1 * b.0,
        )
    }
    pub fn norm(self) -> f64 {
        self.dot(self).sqrt()
    }
    pub fn unit(self) -> V {
        if self.norm() < 1e-15 {
            X
        } else {
            self * (1. / self.norm())
        }
    }
    pub fn min(self, b: V) -> V {
        V(self.0.min(b.0), self.1.min(b.1), self.2.min(b.2))
    }
    pub fn max(self, b: V) -> V {
        V(self.0.max(b.0), self.1.max(b.1), self.2.max(b.2))
    }
    pub fn max_axis(self) -> usize {
        if self.0 >= self.1.max(self.2) {
            0
        } else if self.1 > self.2 {
            1
        } else {
            2
        }
    }
    pub fn abs(self) -> V {
        V(self.0.abs(), self.1.abs(), self.2.abs())
    }
    pub fn parse(v: &Value) -> Res<V> {
        ensure(arr(v).len() == 3, "xyz")?;
        Ok(V(num(&v[0])?, num(&v[1])?, num(&v[2])?))
    }
}
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Frame {
    pub p: V,
    pub x: V,
    pub y: V,
    pub z: V,
}
impl Default for Frame {
    fn default() -> Self {
        Self {
            p: O,
            x: X,
            y: Y,
            z: Z,
        }
    }
}
impl Frame {
    pub fn new(p: V, angle: V, mirror: [bool; 3]) -> Self {
        let (a, b) = angle.0.to_radians().sin_cos();
        let (c, d) = angle.1.to_radians().sin_cos();
        let (e, f) = angle.2.to_radians().sin_cos();
        let t = |v: V, i: usize| {
            let r = |q: f64| if q.abs() < 1e-14 { 0. } else { q };
            V(r(v.0), r(v.1), r(v.2)) * if mirror[i] { -1. } else { 1. }
        };
        Self {
            p,
            x: t(V(f * d, e * d, -c), 0),
            y: t(V(f * c * a - e * b, e * c * a + f * b, d * a), 1),
            z: t(V(f * c * b + e * a, e * c * b - f * a, d * b), 2),
        }
    }
    pub fn vector(self, v: V) -> V {
        self.x * v.0 + self.y * v.1 + self.z * v.2
    }
    pub fn point(self, v: V) -> V {
        self.p + self.vector(v)
    }
    pub fn inv(self, v: V) -> V {
        V(v.dot(self.x), v.dot(self.y), v.dot(self.z))
    }
    pub fn local(self, v: V) -> V {
        self.inv(v - self.p)
    }
    pub fn then(self, b: Self) -> Self {
        Self {
            p: self.point(b.p),
            x: self.vector(b.x),
            y: self.vector(b.y),
            z: self.vector(b.z),
        }
    }
    pub fn det(self) -> f64 {
        self.x.cross(self.y).dot(self.z)
    }
    pub fn data(self) -> Value {
        json!({"at":self.p.a(),"axes":[self.x.a(),self.y.a(),self.z.a()],"handedness":self.det().round()})
    }
    pub fn read(v: &Value) -> Res<Self> {
        let mut mirror = [false; 3];
        if let Some(m) = v.get("mirror") {
            for a in text(m)?.chars() {
                mirror[match a {
                    'x' => 0,
                    'y' => 1,
                    'z' => 2,
                    _ => return Err("E_3D mirror xyz".into()),
                }] = true;
            }
        }
        let angle = match v.get("rotation") {
            None => O,
            Some(a) if a.is_number() => Z * num(a)?,
            Some(a) => V::parse(a)?,
        };
        Ok(Self::new(
            v.get("at").map(V::parse).transpose()?.unwrap_or(O),
            angle,
            mirror,
        ))
    }
}
#[derive(Copy, Clone, Debug, PartialEq)]
pub struct Bounds {
    pub lo: V,
    pub hi: V,
}
impl Bounds {
    pub fn join(self, b: Self) -> Self {
        Self {
            lo: self.lo.min(b.lo),
            hi: self.hi.max(b.hi),
        }
    }
    pub fn shift(self, v: V) -> Self {
        Self {
            lo: self.lo + v,
            hi: self.hi + v,
        }
    }
    pub fn grow(self, r: f64) -> Self {
        let d = V(r, r, r);
        Self {
            lo: self.lo - d,
            hi: self.hi + d,
        }
    }
    pub fn hits(self, b: Self) -> bool {
        let v = self.hi.min(b.hi) - self.lo.max(b.lo);
        v.0 >= -EPS && v.1 >= -EPS && v.2 >= -EPS
    }
    pub fn mid(self) -> V {
        (self.lo + self.hi) * 0.5
    }
    pub fn size(self) -> V {
        self.hi - self.lo
    }
    pub fn data(self) -> Value {
        json!([self.lo.a(), self.hi.a()])
    }
    fn witnesses(self, b: Self) -> (V, V) {
        let p = (self.lo.max(b.lo) + self.hi.min(b.hi)) * 0.5;
        (p.min(self.hi).max(self.lo), p.min(b.hi).max(b.lo))
    }
}
#[derive(Debug, Clone)]
pub enum Piece {
    Box(V),
    Cylinder(f64, f64),
    Sphere(f64),
    Hull(Vec<V>),
}
impl Piece {
    pub fn support(&self, d: V) -> V {
        match self {
            Self::Box(h) => V(h.0 * d.0.signum(), h.1 * d.1.signum(), h.2 * d.2.signum()),
            Self::Sphere(r) => d.unit() * *r,
            Self::Cylinder(r, h) => V(d.0, d.1, 0.).unit() * *r + Z * (*h * d.2.signum()),
            Self::Hull(pts) => *pts
                .iter()
                .max_by(|a, b| a.dot(d).total_cmp(&b.dot(d)))
                .unwrap(),
        }
    }
    fn center(&self) -> V {
        if let Self::Hull(v) = self {
            v.iter().copied().fold(O, |a, b| a + b) * (1. / v.len() as f64)
        } else {
            O
        }
    }
}
#[derive(Copy, Clone)]
pub struct Convex<'a> {
    pub part: &'a Piece,
    pub frame: Frame,
    pub sweep: V,
}
impl<'a> Convex<'a> {
    pub fn new(part: &'a Piece, frame: Frame) -> Self {
        Self {
            part,
            frame,
            sweep: O,
        }
    }
    fn support(self, d: V) -> V {
        self.frame.point(self.part.support(self.frame.inv(d)))
            + if d.dot(self.sweep) > 0. {
                self.sweep
            } else {
                O
            }
    }
    pub fn bounds(self) -> Bounds {
        let s = |d: V| self.support(d).dot(d);
        Bounds {
            lo: -V(s(-X), s(-Y), s(-Z)),
            hi: V(s(X), s(Y), s(Z)),
        }
    }
    fn aligned(self) -> bool {
        matches!(self.part, Piece::Box(_))
            && self.sweep == O
            && [self.frame.x, self.frame.y, self.frame.z]
                .iter()
                .all(|v| v.abs().a().iter().filter(|t| **t > 1e-14).count() == 1)
    }
}
#[derive(Clone, Copy, Debug)]
pub struct Gap {
    pub a: V,
    pub b: V,
    pub distance: f64,
    pub overlap: bool,
    pub error: f64,
    pub depth: f64,
}
impl Gap {
    pub fn data(self) -> Value {
        json!({"closest_um":[self.a.a(),self.b.a()],"distance_um":self.distance,"contact":self.distance<=EPS&&!self.overlap,"intersects":self.overlap,"depth_lower_um":self.depth,"numeric_gap_um":self.error})
    }
}
#[derive(Copy, Clone)]
struct Pair(V, V);
impl Pair {
    fn delta(self) -> V {
        self.0 - self.1
    }
}
// Closest point to the origin on a simplex. Test all faces, keep positive barycentric weights.
fn reduce(s: &mut Vec<Pair>) -> Pair {
    let mut best = f64::INFINITY;
    let mut selected = 0;
    let mut witness = s[0];
    for mask in 1u32..(1 << s.len()) {
        let mut p = [s[0]; 4];
        let mut n = 0;
        if mask.count_ones() > 4 {
            continue;
        }
        for (i, v) in s.iter().enumerate() {
            if mask & (1 << i) != 0 {
                p[n] = *v;
                n += 1;
            }
        }
        let a = p[0].delta();
        let x = p[1].delta() - a;
        let y = p[2].delta() - a;
        let z = p[3].delta() - a;
        let (u, v, w) = match n {
            1 => (0., 0., 0.),
            2 => {
                let d = x.dot(x);
                if d < 1e-26 {
                    continue;
                }
                (-a.dot(x) / d, 0., 0.)
            }
            3 => {
                let c = x.cross(y);
                let d = c.dot(c);
                if d < 1e-26 {
                    continue;
                }
                ((-a).cross(y).dot(c) / d, x.cross(-a).dot(c) / d, 0.)
            }
            _ => {
                let d = x.cross(y).dot(z);
                if d.abs() < 1e-24 {
                    continue;
                }
                (
                    (-a).cross(y).dot(z) / d,
                    x.cross(-a).dot(z) / d,
                    x.cross(y).dot(-a) / d,
                )
            }
        };
        let weights = [1. - u - v - w, u, v, w];
        if weights.iter().any(|t| *t < 0.) {
            continue;
        }
        let mut r = Pair(O, O);
        for (i, &t) in weights.iter().enumerate() {
            r.0 = r.0 + p[i].0 * t;
            r.1 = r.1 + p[i].1 * t
        }
        let d = r.delta().dot(r.delta());
        if d < best {
            best = d;
            selected = mask;
            witness = r
        }
    }
    let mut i = 0;
    s.retain(|_| {
        i += 1;
        selected & (1 << (i - 1)) != 0
    });
    witness
}
fn gjk(a: Convex, b: Convex, scale: f64) -> Gap {
    let ca = a.frame.point(a.part.center());
    let cb = b.frame.point(b.part.center());
    let support = |d: V| {
        Pair(
            ca + (a.support(d) - ca) * scale,
            cb + (b.support(-d) - cb) * scale,
        )
    };
    let mut simplex = vec![support((cb - ca).unit())];
    let mut near = simplex[0];
    let mut lower = 0f64;
    for _ in 0..96 {
        let v = near.delta();
        let l = v.norm();
        if l < 1e-8 || simplex.len() >= 4 {
            break;
        }
        let dir = v * (1. / l);
        let next = support(-dir);
        lower = lower.max(next.delta().dot(dir));
        if l - lower <= 1e-8
            || simplex
                .iter()
                .any(|x| (x.delta() - next.delta()).norm() < 1e-10)
        {
            break;
        }
        simplex.push(next);
        near = reduce(&mut simplex);
    }
    let distance = near.delta().norm();
    Gap {
        a: near.0,
        b: near.1,
        distance,
        error: (distance - lower).max(0.),
        overlap: false,
        depth: 0.,
    }
}
pub fn gap(a: Convex, b: Convex) -> Gap {
    if a.aligned() && b.aligned() {
        let (u, v) = (a.bounds(), b.bounds());
        let (x, y) = u.witnesses(v);
        let t = (u.hi - v.lo).min(v.hi - u.lo);
        let d = t.0.min(t.1).min(t.2).max(0.);
        return Gap {
            a: x,
            b: y,
            distance: (x - y).norm(),
            overlap: d > EPS,
            error: 0.,
            depth: d,
        };
    }
    if let (Piece::Sphere(r), Piece::Sphere(s)) = (a.part, b.part)
        && a.sweep == O
        && b.sweep == O
    {
        let delta = b.frame.p - a.frame.p;
        let v = delta.unit();
        let d = delta.norm() - r - s;
        let x = a.frame.p + v * (*r).min(delta.norm());
        let y = b.frame.p - v * *s;
        return Gap {
            a: x,
            b: if d <= 0. { x } else { y },
            distance: d.max(0.),
            overlap: d < -EPS,
            error: 0.,
            depth: (-d).max(0.),
        };
    }
    let mut g = gjk(a, b, 1.);
    if g.distance <= EPS {
        g.overlap = gjk(a, b, 1. - 1e-7).distance < 1e-8;
    }
    g
}
