use super::*;
pub(super) fn passive(a: &[Vec<f64>]) -> Res<()> {
    let mut l = a.to_vec();
    for i in 0..l.len() {
        for j in 0..=i {
            let mut x = a[i][j];
            for k in 0..j {
                x -= l[i][k] * l[j][k]
            }
            if i == j {
                if x <= a[i][i].abs() * 1e-12 || !x.is_finite() {
                    return Err(invalid("singular or non-passive inductance matrix"));
                }
                l[i][j] = x.sqrt()
            } else {
                l[i][j] = x / l[j][j]
            }
        }
    }
    Ok(())
}
// Project the regularized Neumann kernel on a small set of oriented path currents.
// No panel-by-panel dense matrix is retained.
type P = [f64; 3];
fn sub(a: P, b: P) -> P {
    std::array::from_fn(|i| a[i] - b[i])
}
fn dot(a: P, b: P) -> f64 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}
#[derive(Default)]
struct Basis {
    panels: Vec<(P, P)>,
    length: f64,
}
impl Basis {
    fn add(&mut self, a: P, b: P, step: f64) -> Res<()> {
        let d = sub(b, a);
        let length = dot(d, d).sqrt();
        if !length.is_finite() || length > 3. {
            return Err(invalid("filament m"));
        }
        if length == 0. {
            return Ok(());
        }
        let n = (length / step).ceil().max(1.) as usize;
        if n > 8000 || self.panels.len() + n > 8000 {
            return Err(invalid("panels"));
        }
        self.length += length;
        let dl = d.map(|x| x / n as f64);
        for j in 0..n {
            self.panels
                .push((std::array::from_fn(|i| a[i] + (j as f64 + 0.5) * dl[i]), dl))
        }
        Ok(())
    }
    fn m(&self, b: &Self, a: f64) -> f64 {
        let mut s = 0.;
        for &(x, d) in &self.panels {
            for &(y, e) in &b.panels {
                let r = sub(x, y);
                s += dot(d, e) / (dot(r, r) + a * a).sqrt()
            }
        }
        1e-7 * s
    }
}
fn matrix(b: &[Basis], a: f64) -> Res<Vec<Vec<f64>>> {
    if b.iter().map(|s| s.panels.len()).sum::<usize>() > 12000 {
        return Err(invalid("panel budget"));
    }
    let mut m = vec![vec![0.; b.len()]; b.len()];
    for i in 0..b.len() {
        for j in 0..=i {
            let z = b[i].m(&b[j], a);
            m[i][j] = z;
            m[j][i] = z
        }
    }
    passive(&m)?;
    Ok(m)
}
const EPS: f64 = 8.8541878128e-12;
pub(super) fn run(q: &Value) -> V {
    if q.get("text").is_some() || q.get("board").is_some() {
        let mut a = board(&assemble(q)?, q)?;
        if q["detail"] != true {
            a["paths"] = Value::Null;
            a["capacitors"] = Value::Null;
            a["sections"] = Value::Null
        }
        return Ok(a);
    }
    if q.get("area_m2").is_some() {
        return Ok(json!({"ok":true,"plate_f":EPS*pos(q,"er")?*pos(q,"area_m2")?/pos(q,"gap_m")?}));
    }
    let a = pos(q, "radius_m")?;
    if q.get("outer_m").is_some() {
        let r = positive((pos(q, "outer_m")? / a).ln(), "coax radii")?;
        return Ok(json!({"ok":true,"c_f_m":2.*PI*EPS*pos(q,"er")?/r,"l_h_m":2e-7*r}));
    }
    if q.get("basis_m").is_some() {
        let mut v = vec![];
        let step = positive(real(q, "panel_m", a * 0.5)?, "panel_m")?;
        for line in list(q, "basis_m", 32)? {
            let pts: Vec<P> =
                serde_json::from_value(line.clone()).map_err(|_| invalid("basis_m"))?;
            let mut b = Basis::default();
            for p in pts.windows(2) {
                b.add(p[0], p[1], step)?
            }
            v.push(b)
        }
        let l = matrix(&v, a)?;
        return Ok(
            json!({"ok":true,"l_h":l,"panels":v.iter().map(|b|b.panels.len()).collect::<Vec<_>>(),"passive":true}),
        );
    }
    let l = pos(q, "length_m")?;
    let x = 2e-7 * (l * (l / a).asinh() - l.hypot(a) + a);
    Ok(json!({"ok":true,"partial_h":x}))
}
fn area(r: &Rings) -> f64 {
    let twice: i128 = r
        .iter()
        .flat_map(|s| s.iter().zip(s.iter().cycle().skip(1)))
        .map(|(x, y)| x.x as i128 * y.y as i128 - x.y as i128 * y.x as i128)
        .sum();
    twice.abs() as f64 * 0.5e-16
}
// Cross section through a triangle edge midpoint. The clipped strip cannot
// represent spreading on a wide plane, so R here is a reduced dynamic estimate.
fn span(r: &Rings, x: Pt, y: Pt, limit: f64) -> f64 {
    let u = (y.0 - x.0) as f64;
    let v = (y.1 - x.1) as f64;
    let d = u.hypot(v);
    let point = |p: &IP| {
        let a = p.x as f64 * 0.01 - (x.0 + y.0) as f64 * 0.5;
        let b = p.y as f64 * 0.01 - (x.1 + y.1) as f64 * 0.5;
        ((a * u + b * v) / d, (a * v - b * u) / d)
    };
    let (mut lo, mut hi) = (-limit / 2., limit / 2.);
    for s in r {
        for (a, b) in s.iter().zip(s.iter().cycle().skip(1)) {
            let (p, t) = point(a);
            let (q, w) = point(b);
            if (p < 0.) != (q < 0.) {
                let c = t - p * (w - t) / (q - p);
                if c < 0. {
                    lo = lo.max(c)
                } else {
                    hi = hi.min(c)
                }
            }
        }
    }
    hi - lo
}
pub(super) fn board(s: &Snapshot, q: &Value) -> V {
    let b = &s.d.board;
    let cu = s.d.work.physical.as_ref().ok_or("E_COPPER")?;
    let mat = ir::Material::load(q)?;
    let rho = mat.resistivity(real(q, "temp_c", 25.)?)?;
    let a = positive(real(q, "radius_m", 0.0001)?, "radius_m")?;
    let step = positive(real(q, "panel_m", 0.0001)?, "panel_m")?;
    let limit = positive(real(q, "spread_um", 1500.)?, "spread_um")?;
    let freq = positive(real(q, "skin_hz", 1e6)?, "skin_hz")?;
    let delta = (rho / (4e-7 * PI * PI * freq)).sqrt();
    let job = json!({"loops":q["loops"],"detail":true});
    let paths = fem::loops::run(&s.d, &job)?;
    let mut kinds = vec![];
    let mut bases = vec![];
    let mut sections = vec![];
    let mut shared = BTreeMap::new();
    let rows = paths.as_array().unwrap();
    let mut r = vec![vec![0.; rows.len()]; rows.len()];
    let mut rac = vec![0.; rows.len()];
    for (j, row) in rows.iter().enumerate() {
        let mut basis = Basis::default();
        let kind = string(row, "kind")?;
        if kinds.contains(&kind) {
            return Err(invalid("duplicate basis"));
        }
        kinds.push(kind);
        for p in list(row, "paths", 24)? {
            let name = p[0].as_str().unwrap();
            let line: Vec<(Pt, usize)> =
                serde_json::from_value(p[3].clone()).map_err(|_| invalid("copper path"))?;
            let mut record = Basis::default();
            let mut total = 0.;
            let mut via = 0.;
            let xyz = |(x, l): (Pt, usize)| {
                [
                    x.0 as f64 * 1e-6,
                    x.1 as f64 * 1e-6,
                    b.stack.distance(1, l) as f64 * 1e-6,
                ]
            };
            for edge in line.windows(2) {
                let [(x, l), (y, k)] = [edge[0], edge[1]];
                let start = xyz(edge[0]);
                let end = xyz(edge[1]);
                let d = sub(end, start);
                let length = dot(d, d).sqrt();
                if length == 0. {
                    continue;
                }
                basis.add(start, end, step)?;
                record.add(start, end, step)?;
                let (area, t) = if l == k {
                    let film = cu.films.get(&(l, name.into())).ok_or("E_FILM")?;
                    let width = span(film, x, y, limit);
                    let t = b.stack.copper[l - 1].thickness as f64;
                    (width * t, t)
                } else {
                    let v = cu
                        .holes
                        .get(name)
                        .and_then(|holes| {
                            holes
                                .iter()
                                .find(|v| v.at == x && v.first <= l.min(k) && v.last >= l.max(k))
                        })
                        .ok_or("E_BARREL path")?;
                    (PI * (v.bore as f64 + v.wall) * v.wall, v.wall)
                };
                let ohm = rho * length * 1e12 / positive(area, "filament area")?;
                total += ohm;
                if l != k {
                    via += ohm
                }
                rac[j] += ohm * (t * 1e-6 / (2. * delta)).max(1.);
                let mut key = [(x.0, x.1, l), (y.0, y.1, k)];
                let sign = if key[0] > key[1] {
                    key.swap(0, 1);
                    -1.
                } else {
                    1.
                };
                let h = shared
                    .entry((name, key))
                    .or_insert_with(|| vec![0.; rows.len()]);
                h[j] += sign * ohm.sqrt();
            }
            sections.push(json!({"kind":kind,"net":name,"from":p[1],"to":p[2],"r_ohm":total,"via_ohm":via,"length_m":record.length,"partial_h":record.m(&record,a)}))
        }
        bases.push(basis)
    }
    for v in shared.values() {
        for (i, w) in v.iter().enumerate() {
            for (j, z) in v.iter().enumerate() {
                r[i][j] += w * z
            }
        }
    }
    let l = matrix(&bases, a)?;
    let mut v = json!({"ok":true,"material":mat.digest,"radius_m":a,"panel_m":step,"max_strip_um":limit,"kinds":kinds,"l_h":l,"r_ohm":r,"skin_screen_ohm":rac,"skin_hz":freq,"panels":bases.iter().map(|b|b.panels.len()).collect::<Vec<_>>(),"paths":paths,"sections":sections,"scope":"PCB external partials along oriented mesh paths. Common regularizer. Adjacent-layer overlap C only. No die spans, redistribution, proximity or radiation."});
    overlaps(s, q, &mut v)?;
    Ok(v)
}
pub(super) fn overlaps(s: &Snapshot, q: &Value, v: &mut Value) -> Res<()> {
    let b = &s.d.board;
    let cu = s.d.work.physical.as_ref().ok_or("E_COPPER")?;
    let sw = string(q, "switch_net")?;
    let reference = string(q, "reference")?;
    let mut caps = BTreeMap::<String, f64>::new();
    let mut surface = 0.;
    for ((i, n), film) in &cu.films {
        if n != sw {
            continue;
        }
        surface += area(film);
        for ((k, m), other) in &cu.films {
            if i.abs_diff(*k) != 1 || m == sw {
                continue;
            }
            let dielectric = &b.stack.dielectrics[*i.min(k) - 1];
            let v = EPS
                * dielectric.er_milli as f64
                * 1e-3
                * area(&combine(film, other, OverlayRule::Intersect))
                / (dielectric.thickness as f64 * 1e-6);
            if v > 0. {
                *caps.entry(m.clone()).or_default() += v
            }
        }
    }
    if surface == 0. || reference == sw || !cu.films.keys().any(|(_, n)| n == reference) {
        return Err(invalid("switch or reference net"));
    }
    let revision = hash(&cu.report(b, true).to_string());
    if q.get("revision").is_some_and(|v| v != &revision) {
        return Err("E_CONFLICT stale copper".into());
    }

    v["revision"] = json!(revision);
    v["switch_m2"] = json!(surface);
    v["reference"] = json!(reference);
    v["reference_f"] = json!(caps.get(reference).copied().unwrap_or(0.));
    v["capacitors"] = json!(caps);
    Ok(())
}
