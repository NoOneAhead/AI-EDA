//! Galerkin magnetic energy of distributed DC fields. Near and self terms
//! integrate the finite thickness. Symmetric tree contraction for distant cells.
use super::*;
use fem::volume::{Field, Moments, Point as P, Prism};
fn dot(a: P, b: P) -> f64 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}
fn sub(a: P, b: P) -> P {
    std::array::from_fn(|i| a[i] - b[i])
}
fn norm(a: P) -> f64 {
    dot(a, a).sqrt()
}
struct Element {
    c: P,
    size: f64,
    t: f64,
    p: [P; 3],
    moments: Moments,
}
impl From<Prism> for Element {
    fn from(pr: Prism) -> Self {
        let [a, b, c] = pr.face;
        let center = std::array::from_fn(|j| (a[j] + b[j] + c[j]) / 3.);
        let size = pr
            .face
            .iter()
            .map(|p| norm(sub(*p, center)))
            .fold(0., f64::max)
            .hypot(0.5 * pr.thickness);
        Self {
            c: center,
            t: pr.thickness,
            size,
            p: pr.face,
            moments: pr.currents,
        }
    }
}
// Integral over triangle differences: six wedges, translated overlap
// A (1-u)^2, Jacobian 2 A u, opposite wedges coincide.
pub(super) const G: [(f64, f64); 6] = [
    (0.033765242898424, 0.085662246189585),
    (0.169395306766868, 0.180380786524069),
    (0.380690406958402, 0.233956967286346),
    (0.619309593041598, 0.233956967286346),
    (0.830604693233132, 0.180380786524069),
    (0.966234757101576, 0.085662246189585),
];
fn diagonal(e: &Element) -> f64 {
    let mut s = 0.;
    for j in 0..3 {
        let a = sub(e.p[(j + 1) % 3], e.p[j]);
        let b = sub(e.p[(j + 2) % 3], e.p[j]);
        for (v, w) in G {
            let r = norm(std::array::from_fn(|i| a[i] + v * (b[i] - a[i])));
            for (x, k) in G {
                let u = x * x;
                let d = r * u;
                let y = e.t / d;
                let avg = 2. * (y.asinh() / e.t - 1. / ((e.t * e.t + d * d).sqrt() + d));
                s += 8. * w * k * x * u * (1. - u).powi(2) * avg
            }
        }
    }
    s
}
fn kernel(a: &Element, b: &Element) -> f64 {
    let d = sub(a.c, b.c);
    if dot(d, d) > 4. * (a.size + b.size).powi(2) {
        return 1. / norm(d);
    }
    let mut s = 0.;
    let dz = d[2];
    let (h, k) = ((a.t + b.t) * 0.5, (a.t - b.t) * 0.5);
    for p in a.p {
        for q in b.p {
            let r = 0.5 * ((d[0] + p[0] - q[0]).powi(2) + (d[1] + p[1] - q[1]).powi(2)).sqrt();
            let f = |z: f64| z * (z / r).asinh() - (z * z + r * r).sqrt();
            s += if r > h * 4. {
                let d2 = r * r + dz * dz;
                (1. + (3. * dz * dz / d2 - 1.) * (a.t * a.t + b.t * b.t) / (24. * d2)) / d2.sqrt()
            } else if r < h * 1e-9 && dz.abs() >= h * (1. - 1e-12) {
                let log = |z: f64| if z == 0. { 0. } else { z * z.abs().ln() };
                (log(dz + h) + log(dz - h) - log(dz + k) - log(dz - k)).abs() / (a.t * b.t)
            } else {
                (f(dz + h) + f(dz - h) - f(dz + k) - f(dz - k)) / (a.t * b.t)
            }
        }
    }
    s / 9.
}
struct Tree<'a> {
    c: P,
    rad: f64,
    m: Moments,
    ends: &'a [Element],
    children: Option<Box<[Tree<'a>; 2]>>,
}
impl<'a> Tree<'a> {
    fn build(e: &'a mut [Element], n: usize) -> Self {
        let mut lo = [f64::INFINITY; 3];
        let mut hi = [f64::NEG_INFINITY; 3];
        let mut m = vec![[0.; 3]; n];
        for x in e.iter() {
            for i in 0..3 {
                lo[i] = lo[i].min(x.c[i]);
                hi[i] = hi[i].max(x.c[i])
            }
            for &(j, v) in &x.moments {
                for (y, u) in m[j].iter_mut().zip(v) {
                    *y += u
                }
            }
        }
        let c = std::array::from_fn(|i| (lo[i] + hi[i]) * 0.5);
        let rad = e
            .iter()
            .map(|x| x.size + norm(sub(x.c, c)))
            .fold(0., f64::max);
        let m = m
            .into_iter()
            .enumerate()
            .filter(|(_, v)| *v != [0.; 3])
            .collect();
        if e.len() <= 5 {
            return Self {
                c,
                rad,
                m,
                ends: e,
                children: None,
            };
        }
        let span = sub(hi, lo);
        let k = (0..3).max_by(|&i, &j| span[i].total_cmp(&span[j])).unwrap();
        let h = e.len() / 2;
        e.select_nth_unstable_by(h, |x, y| x.c[k].total_cmp(&y.c[k]));
        let (l, r) = e.split_at_mut(h);
        let children = Some(Box::new([Self::build(l, n), Self::build(r, n)]));
        Self {
            c,
            rad,
            m,
            ends: &[],
            children,
        }
    }
}
struct Sum {
    l: Vec<Vec<f64>>,
    far: u64,
    near: u64,
    theta: f64,
}
impl Sum {
    fn add(&mut self, u: &Moments, v: &Moments, x: f64, same: bool) {
        for &(i, a) in u {
            for &(j, b) in v {
                let z = dot(a, b) * x * 1e-7;
                self.l[i][j] += z;
                if !same {
                    self.l[j][i] += z
                }
            }
        }
    }
    fn pair(&mut self, a: &Tree, b: &Tree, same: bool) {
        let r = sub(a.c, b.c);
        if !same && (a.rad + b.rad).powi(2) < self.theta * self.theta * dot(r, r) {
            self.add(&a.m, &b.m, 1. / norm(r), false);
            self.far += 1;
            return;
        }
        if let Some(k) = &a.children {
            if same {
                self.pair(&k[0], &k[0], true);
                self.pair(&k[1], &k[1], true);
                self.pair(&k[0], &k[1], false);
                return;
            }
            if b.children.is_none() || a.rad >= b.rad {
                for t in k.iter() {
                    self.pair(t, b, false)
                }
                return;
            }
        }
        if let Some(k) = &b.children {
            for t in k.iter() {
                self.pair(a, t, false)
            }
            return;
        }
        for (i, x) in a.ends.iter().enumerate() {
            if same {
                self.add(&x.moments, &x.moments, diagonal(x), true)
            }
            for y in b.ends.iter().skip(if same { i + 1 } else { 0 }) {
                self.add(&x.moments, &y.moments, kernel(x, y), false);
                self.near += 1
            }
        }
    }
}
fn specimen(q: &Value, rho: f64) -> Res<Field> {
    let bars = list(q, "bars", 16)?;
    let n = bars.len();
    let mut cells = vec![];
    let mut r = vec![vec![0.; n]; n];
    let mut kinds = vec![];
    for (i, b) in bars.iter().enumerate() {
        kinds.push(string(b, "kind")?.to_owned());
        for e in list(b, "segments", 64)? {
            let [a, z]: [P; 2] =
                serde_json::from_value(e["line_m"].clone()).map_err(|_| invalid("segment"))?;
            let t = pos(e, "thickness_m")?;
            let w = pos(e, "width_m")?;
            let d = sub(z, a);
            let l = positive(norm(d), "length")?;
            if d[2] != 0. || l > 1. || w > 1. || t > 1. {
                return Err(invalid("horizontal rectangular strip"));
            }
            let nx = count(e, "nx", 40, 512)?;
            let ny = count(e, "ny", 4, 64)?;
            if cells.len() + 2 * nx * ny > 100000 {
                return Err(invalid("bar panels"));
            }
            let point = |x: usize, y: usize| {
                let u = x as f64 / nx as f64;
                let v = (y as f64 / ny as f64 - 0.5) * w / l;
                [a[0] + u * d[0] - v * d[1], a[1] + u * d[1] + v * d[0], a[2]]
            };
            r[i][i] += rho * l / (w * t);
            for x in 0..nx {
                for y in 0..ny {
                    let (a, b, c, z) = (
                        point(x, y),
                        point(x + 1, y),
                        point(x + 1, y + 1),
                        point(x, y + 1),
                    );
                    for face in [[a, b, c], [a, c, z]] {
                        cells.push(Prism {
                            face,
                            thickness: t,
                            currents: vec![(i, d.map(|v| v / (2 * nx * ny) as f64))],
                        })
                    }
                }
            }
        }
    }
    Ok(Field {
        cells,
        kinds,
        r,
        stats: json!({"uniform_bar":true}),
    })
}
fn samples(q: &Value, cells: &[Element], n: usize) -> Res<Value> {
    let port = q["field_port"].as_u64().unwrap_or(0) as usize;
    if port >= n {
        return Err(invalid("field_port"));
    }
    let mut flux = vec![];
    if q.get("observe_m").is_some() {
        let probes: Vec<P> =
            serde_json::from_value(q["observe_m"].clone()).map_err(|_| invalid("probes"))?;
        if probes.len() > 4096 || cells.len() * probes.len() > 180_000_000 {
            return Err("E_LIMIT probes".into());
        }
        for p in probes {
            let mut b = [0.; 3];
            for e in cells {
                if let Some((_, j)) = e.moments.iter().find(|x| x.0 == port) {
                    let [x, y, z] = sub(p, e.c);
                    let r = positive(norm([x, y, z]), "external observation")?;
                    let s = 1e-7 / r.powi(3);
                    b[0] += s * (j[1] * z - j[2] * y);
                    b[1] += s * (j[2] * x - j[0] * z);
                    b[2] += s * (j[0] * y - j[1] * x)
                }
            }
            flux.push((p, b))
        }
    }
    let mut points = vec![];
    if q["current_map"] == true {
        for e in cells {
            if let Some((_, v)) = e.moments.iter().find(|x| x.0 == port) {
                let a = sub(e.p[1], e.p[0]);
                let b = sub(e.p[2], e.p[0]);
                let vol = (a[0] * b[1] - a[1] * b[0]).abs() * 0.5 * e.t;
                points.push((e.c, v.map(|x| x / vol)))
            }
        }
    }
    Ok(json!({"port":port,"current_a_m2":points,"probe_t_per_a":flux}))
}
pub(super) fn run(s: Option<&Snapshot>, q: &Value) -> V {
    if q.get("radius_m").is_some() {
        return Err(invalid("no filament radius in volume mode"));
    }
    let mat = ir::Material::load(q)?;
    let rho = mat.resistivity(real(q, "temp_c", 25.)?)?;
    let f = if let Some(s) = s {
        fem::volume::solve(&s.d, q, rho)?
    } else {
        specimen(q, rho)?
    };
    let n = f.kinds.len();
    let mut cells: Vec<Element> = f.cells.into_iter().map(Element::from).collect();
    let theta = real(q, "theta", 0.42)?;
    if !(0. ..=0.7).contains(&theta)
        || cells.is_empty()
        || cells.len() > 750000
        || theta < 0.15 && cells.len() > 12000
    {
        return Err(invalid("field size or opening"));
    }
    let mut sum = Sum {
        l: vec![vec![0.; n]; n],
        near: 0,
        far: 0,
        theta,
    };
    let tree = Tree::build(&mut cells, n);
    sum.pair(&tree, &tree, true);
    em::passive(&sum.l)?;
    em::passive(&f.r)?;
    let mut v = json!({"ok":true,"level":3,"l_h":sum.l,"r_ohm":f.r,"kinds":f.kinds,"rho_ohm_m":rho,"material":mat.digest,"mesh":f.stats,"prisms":cells.len(),"near":sum.near,"far":sum.far,"theta":theta,"passive":true,"scope":"DC port bases, volume magnetic energy, finite thickness. No die spans or high-frequency lateral redistribution."});
    if let Some(s) = s {
        em::overlaps(s, q, &mut v)?;
    }
    if q["detail"] == true && (q["current_map"] == true || q.get("observe_m").is_some()) {
        v["samples"] = samples(q, &cells, n)?
    }
    if q["hz"].is_array() || q.get("sweep").is_some() {
        v["network"] = super::ports::network(q, &sum.l, &f.r, rho)?
    }
    Ok(v)
}
