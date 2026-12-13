//! Integer design coordinates, with an explicit bounded-error chord approximation for arcs.
use super::*;
use std::f64::consts::TAU;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Hole {
    pub id: String,
    pub a: Pt,
    pub z: Pt,
    pub dia: i32,
    pub plated: bool,
    pub land: i32,
    pub guard: i32,
}
#[derive(Clone, Default, Debug, PartialEq, Eq)]
pub struct Domain {
    pub spec: Value,
    pub rings: Vec<Vec<Pt>>,
    pub holes: Vec<Hole>,
    pub fid: Vec<Pt>,
    pub exclusions: Vec<(Shape, Layer)>,
    pub shape: bool,
    pub margin: i32,
}

fn cross(a: Pt, b: Pt, p: Pt) -> i64 {
    let Pt(x, y) = b.minus(a);
    let Pt(u, v) = p.minus(a);
    x as i64 * v as i64 - y as i64 * u as i64
}
fn in_box(a: Pt, b: Pt, p: Pt) -> bool {
    (a.0.min(b.0)..=a.0.max(b.0)).contains(&p.0) && (a.1.min(b.1)..=a.1.max(b.1)).contains(&p.1)
}
fn hit(a: Pt, b: Pt, c: Pt, d: Pt) -> bool {
    let (u, v, w, z) = (
        cross(a, b, c),
        cross(a, b, d),
        cross(c, d, a),
        cross(c, d, b),
    );
    (u == 0 && in_box(a, b, c))
        || (v == 0 && in_box(a, b, d))
        || (w == 0 && in_box(c, d, a))
        || (z == 0 && in_box(c, d, b))
        || (u.signum() * v.signum() < 0 && w.signum() * z.signum() < 0)
}
fn inside(poly: &[Pt], p: Pt) -> bool {
    let mut odd = false;
    for edge in poly.windows(2) {
        let (a, b) = (edge[0], edge[1]);
        let k = cross(a, b, p);
        if k == 0 && in_box(a, b, p) {
            return true;
        }
        if (a.1 > p.1) != (b.1 > p.1) && (k > 0) == (b.1 > a.1) {
            odd = !odd
        }
    }
    odd
}
fn d2(a: Pt, b: Pt, p: Pt) -> f64 {
    let Pt(x, y) = b.minus(a);
    let Pt(u, v) = p.minus(a);
    let t = x as i64 * u as i64 + y as i64 * v as i64;
    if t <= 0 {
        return a.d2(p) as f64;
    }
    if t >= a.d2(b) {
        return b.d2(p) as f64;
    }
    (cross(a, b, p) as f64).powi(2) / a.d2(b) as f64
}
fn segment(a: Pt, b: Pt, c: Pt, d: Pt) -> f64 {
    if hit(a, b, c, d) {
        0.
    } else {
        d2(a, b, c)
            .min(d2(a, b, d))
            .min(d2(c, d, a))
            .min(d2(c, d, b))
    }
}
fn distance(a: Pt, b: Pt, s: Shape) -> f64 {
    let (x, y) = s.ends();
    if s.diagonal != 0 || x.0 == y.0 || x.1 == y.1 {
        return segment(a, b, x, y);
    }
    if in_box(x, y, a) || in_box(x, y, b) {
        return 0.;
    }
    let u = Pt(x.0, y.1);
    let v = Pt(y.0, x.1);
    segment(a, b, x, u)
        .min(segment(a, b, u, y))
        .min(segment(a, b, y, v))
        .min(segment(a, b, v, x))
}
pub fn area2(poly: &[Pt]) -> i64 {
    poly.windows(2)
        .map(|e| cross(Pt(0, 0), e[0], e[1]))
        .sum::<i64>()
        .abs()
}
fn arc(poly: &mut Vec<Pt>, center: Pt, to: Pt, cw: bool) -> Res<()> {
    let from = *poly.last().ok_or("E_CONTOUR missing start")?;
    let r = (from.d2(center) as f64).sqrt();
    ensure(
        r >= 20. && ((to.d2(center) as f64).sqrt() - r).abs() < 0.6,
        "arc radius",
    )?;
    let angle = |p: Pt| ((p.1 - center.1) as f64).atan2((p.0 - center.0) as f64);
    let a = angle(from);
    let mut delta = (angle(to) - a).rem_euclid(TAU);
    if cw {
        delta -= TAU
    } else if delta == 0. {
        delta = TAU
    }
    let n = (delta.abs() / (2. * (1. - 3. / r).acos())).ceil().max(1.) as usize;
    ensure(n + poly.len() <= 2049, "arc budget")?;
    for i in 1..n {
        let t = a + delta * (i as f64 / n as f64);
        poly.push(center.plus(Pt(
            (r * t.cos()).round() as i32,
            (r * t.sin()).round() as i32,
        )))
    }
    poly.push(to);
    Ok(())
}
fn ring(v: &Value, size: Pt) -> Res<Vec<Pt>> {
    let mut p = Vec::new();
    if let Some(c) = v.get("circle") {
        let center = pt(c)?;
        let start = center.plus(Pt(dim(v, "r")?, 0));
        p.push(start);
        arc(&mut p, center, start, false)?
    } else if let Some(rad) = v.get("rounded") {
        let r = int(rad)?;
        let Pt(w, h) = size;
        ensure(r > 0 && 2 * r < w.min(h), "rounding")?;
        for (a, c, b) in [
            (Pt(w - r, 0), Pt(w - r, r), Pt(w, r)),
            (Pt(w, h - r), Pt(w - r, h - r), Pt(w - r, h)),
            (Pt(r, h), Pt(r, h - r), Pt(0, h - r)),
            (Pt(0, r), Pt(r, r), Pt(r, 0)),
        ] {
            p.push(a);
            arc(&mut p, c, b, false)?
        }
        p.push(p[0]);
    } else {
        for t in v.as_array().ok_or("E_CONTOUR expected path")? {
            if t.is_object() {
                arc(
                    &mut p,
                    pt(&t["center"])?,
                    pt(&t["to"])?,
                    flag(t, "cw", false)?,
                )?
            } else {
                p.push(pt(t)?)
            }
        }
    }
    ensure(
        p.len() >= 4 && p.len() <= 2049 && p.first() == p.last() && area2(&p) > 0,
        "open or zero area contour",
    )?;
    for (i, e) in p.windows(2).enumerate() {
        ensure(
            e[0] != e[1] && in_box(Pt(0, 0), size, e[0]),
            "invalid contour point",
        )?;
        let prev = p[(i + p.len() - 2) % (p.len() - 1)];
        ensure(
            cross(prev, e[0], e[1]) != 0 || in_box(prev, e[1], e[0]),
            "folded contour",
        )?;
        for (j, z) in p.windows(2).take(i.saturating_sub(1)).enumerate() {
            ensure(
                i == p.len() - 2 && j == 0 || !hit(e[0], e[1], z[0], z[1]),
                "self intersection",
            )?
        }
    }
    Ok(p)
}
impl Domain {
    pub fn parse(v: &Value, size: Pt) -> Res<Self> {
        if v.is_null() {
            return Ok(Self::default());
        }
        ensure(v.is_object(), "manufacture object")?;
        let mut m = Domain {
            spec: v.clone(),
            margin: num(v, "assembly_gap", 0)?,
            ..Default::default()
        };
        if let Some(path) = v.get("outline") {
            m.rings.push(ring(path, size)?);
            m.shape = true
        }
        for path in array(v, "cutouts")? {
            let poly = ring(path, size)?;
            ensure(
                poly[..poly.len() - 1]
                    .iter()
                    .all(|p| p.0 > 0 && p.1 > 0 && p.0 < size.0 && p.1 < size.1),
                "internal contour touches border",
            )?;
            for (i, other) in m.rings.iter().enumerate() {
                ensure(
                    inside(other, poly[0]) == (i == 0 && m.shape)
                        && !inside(&poly, other[0])
                        && !poly
                            .windows(2)
                            .any(|a| other.windows(2).any(|b| hit(a[0], a[1], b[0], b[1]))),
                    "invalid cutout",
                )?
            }
            m.rings.push(poly)
        }
        ensure(
            m.rings.iter().map(Vec::len).sum::<usize>() <= 4096,
            "contour budget",
        )?;
        for h in array(v, "holes")? {
            let id = crate::lang::ident(h["id"].as_str().ok_or("E_HOLE id")?)?;
            ensure(!m.holes.iter().any(|x| x.id == id), "duplicate hole id")?;
            let a = pt(&h["at"])?;
            let z = h.get("end").map(pt).transpose()?.unwrap_or(a);
            let dia = dim(h, "diameter")?;
            let plated = match h["type"].as_str() {
                Some("PTH") => true,
                Some("NPTH") => false,
                _ => return Err("E_UNSUPPORTED only through PTH/NPTH".into()),
            };
            let land = num(h, "land", dia)?;
            let guard = num(h, "guard", land)?;
            ensure(
                (!plated && land == dia || plated && land > dia)
                    && guard >= land
                    && dia % 2 == 0
                    && land % 2 == 0
                    && guard % 2 == 0,
                "invalid bore/land/guard",
            )?;
            ensure(a.0 == z.0 || a.1 == z.1, "slots must be axial")?;
            ensure(
                m.edge(Shape::stroke(a, z, land), size) >= 0.,
                "hole outside substrate",
            )?;
            ensure(
                m.holes
                    .iter()
                    .all(|h| !h.shape(h.land).touches(Shape::stroke(a, z, land))),
                "duplicate or overlapping drill or land",
            )?;
            m.holes.push(Hole {
                id,
                a,
                z,
                dia,
                plated,
                land,
                guard,
            })
        }
        for f in array(v, "fiducials")? {
            let a = pt(f)?;
            ensure(
                m.edge(Shape::circle(a, 2000), size) >= 0.
                    && !m.fid.iter().any(|p| p.d2(a) < 4000000)
                    && !m
                        .holes
                        .iter()
                        .any(|h| h.shape(h.guard).too_close(Shape::circle(a, 2000), 0)),
                "fiducial collision",
            )?;
            m.fid.push(a)
        }
        for k in array(v, "side_keepout")? {
            let a = pt(&k["lo"])?;
            let b = pt(&k["hi"])?;
            ensure(a.0 < b.0 && a.1 < b.1, "side keepout")?;
            m.exclusions.push((
                Shape {
                    lo: a,
                    hi: b,
                    radius: 0,
                    diagonal: 0,
                },
                match k["side"].as_str() {
                    Some("top") => 1,
                    Some("bottom") => 2,
                    _ => return Err("E_SIDE".into()),
                },
            ))
        }
        Ok(m)
    }
    pub fn contains(&self, p: Pt) -> bool {
        self.rings
            .iter()
            .enumerate()
            .all(|(i, r)| inside(r, p) == (self.shape && i == 0))
    }
    pub fn edge(&self, s: Shape, size: Pt) -> f64 {
        let r = s.radius as f64;
        let mut dist = s.lo.0.min(s.lo.1).min(size.0 - s.hi.0).min(size.1 - s.hi.1) as f64;
        if self.rings.is_empty() {
            return dist - r;
        }
        if !self.contains(s.ends().0) {
            return -r - 1.;
        }
        for path in &self.rings {
            for e in path.windows(2) {
                dist = dist.min(distance(e[0], e[1], s).sqrt())
            }
        }
        if dist == 0. { -r - 1. } else { dist - r }
    }
    pub fn clear(&self, s: Shape, gap: i32, place: bool) -> bool {
        if !self.rings.is_empty() {
            if !self.contains(s.ends().0) {
                return false;
            }
            let d = (s.radius + gap).max(1);
            for path in &self.rings {
                for e in path.windows(2) {
                    let (a, b) = (e[0], e[1]);
                    if a.0.min(b.0) >= s.hi.0 + d
                        || a.1.min(b.1) >= s.hi.1 + d
                        || a.0.max(b.0) <= s.lo.0 - d
                        || a.1.max(b.1) <= s.lo.1 - d
                    {
                        continue;
                    }
                    if distance(a, b, s) < (d as f64).powi(2) {
                        return false;
                    }
                }
            }
        }
        !self
            .holes
            .iter()
            .any(|h| s.too_close(h.shape(if place { h.guard } else { h.land }), gap))
            && !self
                .fid
                .iter()
                .any(|&a| s.too_close(Shape::circle(a, 2000), gap))
    }
    pub fn material(&self, p: Pt) -> bool {
        self.contains(p)
            && !self
                .holes
                .iter()
                .any(|h| h.shape(h.dia).touches(Shape::circle(p, 0)))
    }
    pub fn area(&self, sz: Pt) -> f64 {
        let mut a = sz.0 as f64 * sz.1 as f64;
        for (i, r) in self.rings.iter().enumerate() {
            if self.shape && i == 0 {
                a = 0.5 * area2(r) as f64
            } else {
                a -= 0.5 * area2(r) as f64
            }
        }
        a - self
            .holes
            .iter()
            .map(|h| h.dia as f64 * ((h.a.d2(h.z) as f64).sqrt() + TAU * h.dia as f64 / 8.))
            .sum::<f64>()
    }
}
impl Hole {
    pub fn shape(&self, d: i32) -> Shape {
        Shape::stroke(self.a, self.z, d)
    }
}
