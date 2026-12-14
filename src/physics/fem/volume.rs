//! Port-normalized conduction bases on the copper CDT. Coordinates in metres.
//! Each prism carries the vector integral of J over volume per ampere at a port.
use super::*;
pub(in crate::physics) type Point = [f64; 3];
pub(in crate::physics) type Moments = Vec<(usize, Point)>;
pub(in crate::physics) struct Prism {
    pub face: [Point; 3],
    pub thickness: f64,
    pub currents: Moments,
}
pub(in crate::physics) struct Field {
    pub cells: Vec<Prism>,
    pub r: Vec<Vec<f64>>,
    pub kinds: Vec<String>,
    pub stats: Value,
}
fn dissipation(r: &mut [Vec<f64>], v: &Moments, c: f64) {
    for &(i, u) in v {
        for &(j, w) in v {
            r[i][j] += c * (u[0] * w[0] + u[1] * w[1] + u[2] * w[2]);
        }
    }
}
pub(in crate::physics) fn solve(d: &Design, q: &Value, rho: f64) -> Res<Field> {
    let b = &d.board;
    let groups = list(q, "loops", 24)?;
    let n = groups.len();
    let mut kinds = vec![];
    let mut nets = BTreeMap::<String, Vec<(usize, String, String)>>::new();
    for (j, g) in groups.iter().enumerate() {
        let kind = string(g, "kind")?.to_string();
        if kinds.contains(&kind) {
            return Err(invalid("unique loop name"));
        }
        kinds.push(kind);
        let paths = list(g, "paths", 24)?
            .iter()
            .map(|p| {
                serde_json::from_value::<[String; 2]>(p.clone())
                    .map_err(|_| invalid("physical path"))
            })
            .collect::<Res<Vec<_>>>()?;
        for ([x, y], next) in paths.iter().zip(paths.iter().cycle().skip(1)) {
            let (p, r) = (ir::port(b, x)?, ir::port(b, y)?);
            if p.net != r.net || p.id == r.id || y.split('.').next() != next[0].split('.').next() {
                return Err(invalid("closed oriented port path"));
            }
            nets.entry(p.net.clone())
                .or_default()
                .push((j, p.id.clone(), r.id.clone()))
        }
    }
    let h = real(q, "mesh_um", 650.)?;
    if !(100. ..=2500.).contains(&h) {
        return Err(invalid("mesh_um 100..2500"));
    }
    let sectors = count(q, "sectors", 12, 48)?;
    if sectors < 6 {
        return Err(invalid("barrel sectors"));
    }
    let mut job = q.clone();
    for (k, v) in [("seed_um", 1), ("port_diameter_um", 160)] {
        if job.get(k).is_none() {
            job[k] = json!(v)
        }
    }
    let mut cells = Vec::new();
    let mut r = vec![vec![0.; n]; n];
    let mut boundary = vec![vec![0.; n]; n];
    let (mut nodes, mut faces, mut via) = (0, 0, 0);
    let mut residual = 0_f64;
    let mut continuity = 0_f64;
    let mut iterations = 0;
    let mut joule = vec![0.; n];
    for (name, paths) in nets {
        let pins = paths
            .iter()
            .flat_map(|(_, x, y)| [x.clone(), y.clone()])
            .collect();
        let m = Mesh::build(d, &name, &pins, h, rho, &job)?;
        nodes += m.nodes;
        faces += m.triangles.len();
        if nodes > 420000 || faces > 650000 {
            return Err("E_LIMIT distributed field".into());
        }
        let ground = m.ports[&paths[0].2];
        let (mut a, _) = m.system(b, rho, ground)?;
        let f = a.precondition(true)?;
        let mut fields = vec![];
        for j in paths.iter().map(|x| x.0).collect::<BTreeSet<_>>() {
            a.rhs.fill(0.);
            let mut ret = 0.;
            for (_, x, y) in paths.iter().filter(|e| e.0 == j) {
                for (i, v) in [(m.ports[x], 1.), (m.ports[y], -1.)] {
                    if i != ground { a.rhs[i] += v } else { ret += v }
                }
            }
            if a.rhs.iter().all(|&u| u == 0.) {
                continue;
            }
            let s = a.cached(&f, None, 1e-10, 8000)?;
            iterations += s.iter;
            residual = residual.max(s.error);
            let ig = a
                .edges
                .iter()
                .map(|e| {
                    if e.a == ground {
                        -e.g * s.x[e.b]
                    } else if e.b == ground {
                        -e.g * s.x[e.a]
                    } else {
                        0.
                    }
                })
                .sum::<f64>();
            continuity = continuity.max((ig - ret).abs());
            for (i, x, y) in &paths {
                boundary[*i][j] += s.x[m.ports[x]] - s.x[m.ports[y]]
            }
            fields.push((j, s.x));
        }
        for &Tri { ix, p, layer } in &m.triangles {
            let u = sub(p[1], p[0]);
            let w = sub(p[2], p[0]);
            let det = cross(u, w);
            let t = b.stack.copper[layer - 1].thickness as f64 * 1e-6;
            let z = b.stack.distance(1, layer) as f64 * 1e-6;
            let scale = -0.5 * det.signum() * t * 1e-6 / rho;
            let v: Moments = fields
                .iter()
                .filter_map(|(j, x)| {
                    let a = x[ix[1]] - x[ix[0]];
                    let c = x[ix[2]] - x[ix[0]];
                    let m = [scale * (a * w.y - c * u.y), scale * (c * u.x - a * w.x), 0.];
                    (m[0] != 0. || m[1] != 0.).then_some((*j, m))
                })
                .collect();
            if !v.is_empty() {
                dissipation(&mut r, &v, 2. * rho / (det.abs() * 1e-12 * t));
                cells.push(Prism {
                    face: p.map(|v| [v.x * 1e-6, v.y * 1e-6, z]),
                    thickness: t,
                    currents: v,
                });
            }
        }
        let spans = copper::barrels(d, &name, q)?;
        for (&(at, l), e) in m.vertical.iter().zip(&m.barrels) {
            let b0 = spans
                .iter()
                .find(|v| v.at == at && v.first < l && v.last >= l)
                .ok_or("E_BARREL span")?;
            let t = b.stack.distance(l - 1, l) as f64 * 1e-6;
            let z = b.stack.distance(1, l - 1) as f64 * 1e-6 + t / 2.;
            let v: Moments = fields
                .iter()
                .map(|(j, x)| (*j, [0., 0., (x[e.a] - x[e.b]) * e.g * t]))
                .collect();
            dissipation(&mut r, &v, 1. / (e.g * t * t));
            let inner = b0.bore as f64 * 0.5;
            let outer = inner + b0.wall;
            let point = |i: usize, r: f64| {
                let a = 2. * PI * i as f64 / sectors as f64;
                [
                    (at.0 as f64 + r * a.cos()) * 1e-6,
                    (at.1 as f64 + r * a.sin()) * 1e-6,
                    z,
                ]
            };
            for i in 0..sectors {
                let (a, b, c, d) = (
                    point(i, inner),
                    point(i, outer),
                    point(i + 1, outer),
                    point(i + 1, inner),
                );
                for (face, rad) in [([a, b, c], outer), ([a, c, d], inner)] {
                    let frac = rad / (inner + outer) / sectors as f64;
                    cells.push(Prism {
                        face,
                        thickness: t,
                        currents: v.iter().map(|(j, w)| (*j, [0., 0., w[2] * frac])).collect(),
                    })
                }
            }
            via += 1
        }
    }
    let mut power_error = 0_f64;
    for i in 0..n {
        joule[i] = r[i][i];
        positive(joule[i], "port power")?;
        for j in 0..n {
            power_error =
                power_error.max((r[i][j] - boundary[i][j]).abs() / (r[i][i] * r[j][j]).sqrt())
        }
    }
    if power_error > 1e-5 || continuity > 1e-5 || residual > 1e-6 {
        return Err(format!(
            "E_FIELD_CONSERVATION {power_error} {continuity} {residual}"
        ));
    }
    let stats = json!({"mesh_um":h,"vertices":nodes,"triangles":faces,"barrel_spans":via,"sectors":sectors,"iterations":iterations,"residual":residual,"kcl_a":continuity,"work_relative":power_error,"joule_w_at_1a":joule});
    Ok(Field {
        cells,
        r,
        kinds,
        stats,
    })
}
