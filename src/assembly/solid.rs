//! Shared parametric solids. Triangles are only generated for profiles, explicit meshes and export.
use super::*;
pub type Tri = [usize; 3];
#[derive(Debug)]
pub struct Surface {
    pub pts: Vec<V>,
    pub faces: Vec<Tri>,
}
#[derive(Debug)]
pub struct Solid {
    pub def: Value,
    pub cells: Vec<Piece>,
    pub surface: Option<Surface>,
}
fn winding(r: &[V]) -> f64 {
    r.iter()
        .zip(r.iter().cycle().skip(1))
        .map(|(a, b)| a.cross(*b).2)
        .sum::<f64>()
        * 0.5
}
pub fn circle(c: V, r: f64, n: usize) -> Vec<V> {
    (0..n)
        .map(|i| {
            let (a, b) = (std::f64::consts::TAU * i as f64 / n as f64).sin_cos();
            c + V(b, a, 0.) * r
        })
        .collect()
}
pub fn capsule(a: V, b: V, r: f64, n: usize) -> Vec<V> {
    if a == b {
        return circle(a, r, n);
    }
    let d = (b - a).1.atan2((b - a).0);
    [b, a]
        .into_iter()
        .enumerate()
        .flat_map(|(j, c)| {
            (0..=n / 2).map(move |i| {
                let (s, t) = (d + std::f64::consts::PI
                    * (j as f64 - 0.5 + 2. * i as f64 / n as f64))
                    .sin_cos();
                c + V(t, s, 0.) * r
            })
        })
        .collect()
}
// Sweep on X and reject non-adjacent face contacts before using constrained triangulation.
fn boundaries(pts: &[V], edges: &[[usize; 2]]) -> Res<()> {
    let mut sorted = edges.to_vec();
    let span = |[i, j]: [usize; 2]| (pts[i].min(pts[j]), pts[i].max(pts[j]));
    sorted.sort_by(|a, b| span(*a).0.0.total_cmp(&span(*b).0.0));
    let mut examined = 0usize;
    for (i, &e) in sorted.iter().enumerate() {
        let (lo, hi) = span(e);
        ensure((hi - lo).norm() > 1e-9, "zero profile edge")?;
        let [a, b] = e.map(|k| pts[k]);
        for &other in &sorted[i + 1..] {
            let (p, q) = span(other);
            if p.0 > hi.0 {
                break;
            }
            examined += 1;
            ensure(examined <= 8_000_000, "profile complexity")?;
            if p.1 > hi.1 || lo.1 > q.1 || other.iter().any(|k| e.contains(k)) {
                continue;
            }
            let [c, d] = other.map(|k| pts[k]);
            let opposite =
                |x: V, y: V, u: V, v: V| (y - x).cross(u - x).2 * (y - x).cross(v - x).2 <= 0.;
            ensure(
                !(opposite(a, b, c, d) && opposite(c, d, a, b)),
                "crossing profile or overlapping holes",
            )?;
        }
    }
    Ok(())
}
fn profile(mut rings: Vec<Vec<V>>, h: f64) -> Res<(Surface, Vec<Piece>)> {
    ensure(!rings.is_empty() && h > 0., "empty profile")?;
    let (mut flat, mut holes, mut pts, mut edges) = (vec![], vec![], vec![], vec![]);
    let mut area = 0.;
    for (i, ring) in rings.iter_mut().enumerate() {
        if ring.first() == ring.last() {
            ring.pop();
        }
        let w = winding(ring);
        ensure(ring.len() >= 3 && w.abs() > 1e-8, "degenerate contour")?;
        if (w > 0.) != (i == 0) {
            ring.reverse();
        }
        area += winding(ring);
        let start = pts.len();
        if i > 0 {
            holes.push(start)
        }
        for (j, p) in ring.iter().enumerate() {
            flat.extend([p.0, p.1]);
            pts.push(*p - Z * (h * 0.5));
            edges.push([start + j, start + (j + 1) % ring.len()]);
        }
    }
    let n = pts.len();
    ensure(n <= 50000 && area > 0., "profile budget or area")?;
    boundaries(&pts, &edges)?;
    let top = earcutr::earcut(&flat, &holes, 2).map_err(|_| "E_3D triangulation")?;
    let mut cells = vec![];
    let mut faces = vec![];
    pts.extend((0..n).map(|i| pts[i] + Z * h).collect::<Vec<_>>());
    let mut measure = 0.;
    for t in top.as_chunks::<3>().0 {
        let [a, mut b, mut c] = [t[0], t[1], t[2]];
        let z = (pts[b] - pts[a]).cross(pts[c] - pts[a]).2;
        if z < 0. {
            std::mem::swap(&mut b, &mut c);
        }
        if z.abs() < 1e-10 {
            continue;
        }
        measure += z.abs() * 0.5;
        faces.extend([[a, c, b], [a + n, b + n, c + n]]);
        cells.push(Piece::Hull(
            [a, b, c, a + n, b + n, c + n].map(|i| pts[i]).to_vec(),
        ));
    }
    ensure(
        !cells.is_empty() && (area - measure).abs() <= 1e-7 * area.max(1.),
        "invalid profile area or overlapping holes",
    )?;
    for [a, b] in edges {
        faces.extend([[a, b, b + n], [a, b + n, a + n]])
    }
    Ok((Surface { pts, faces }, cells))
}
fn mesh(v: &Value) -> Res<Surface> {
    let pts = arr(&v["vertices"])
        .iter()
        .map(V::parse)
        .collect::<Res<Vec<_>>>()?;
    ensure(
        (4..=2048).contains(&pts.len()) && arr(&v["faces"]).len() <= 4096,
        "mesh budget",
    )?;
    let mut edges = BTreeMap::new();
    let mut faces = vec![];
    let mut volume = 0.;
    for row in arr(&v["faces"]) {
        let mut ids = [0; 3];
        ensure(arr(row).len() == 3, "triangles only")?;
        for (i, j) in ids.iter_mut().enumerate() {
            *j = row[i]
                .as_u64()
                .filter(|u| *u < pts.len() as u64)
                .ok_or("E_3D mesh index")? as usize;
        }
        let [a, b, c] = ids;
        let cross = (pts[b] - pts[a]).cross(pts[c] - pts[a]);
        ensure(cross.norm() > 1e-9, "degenerate face")?;
        for e in [(a, b), (b, c), (c, a)] {
            ensure(edges.insert(e, ()).is_none(), "nonmanifold mesh")?
        }
        volume += cross.dot(pts[a] - pts[0]);
        if pts.iter().any(|p| (*p - pts[a]).dot(cross.unit()) > EPS) {
            return Err("E_UNSUPPORTED convex outward mesh required".into());
        }
        faces.push(ids)
    }
    ensure(
        volume > 1e-10
            && edges.keys().all(|(a, b)| edges.contains_key(&(*b, *a)))
            && (0..pts.len()).all(|i| edges.range((i, 0)..=(i, usize::MAX)).next().is_some()),
        "open mesh or unused point",
    )?;
    Ok(Surface { pts, faces })
}
impl Solid {
    pub fn build(v: &Value) -> Res<Self> {
        ensure(
            v.get("unit").is_none_or(|u| u == "um"),
            "shape unit must be um",
        )?;
        let mut surface = None;
        let cells = match string(&v["kind"]) {
            "box" => {
                let d = V::parse(&v["size"])?;
                ensure(d.a().iter().all(|t| *t > 0.), "positive dimensions")?;
                vec![Piece::Box(d * 0.5)]
            }
            "sphere" => vec![Piece::Sphere(pos(&v["radius"])?)],
            "cylinder" => vec![Piece::Cylinder(
                pos(&v["radius"])?,
                pos(&v["height"])? * 0.5,
            )],
            "prism" | "extrude" => {
                let mut rings = vec![];
                for r in arr(&v["rings"]) {
                    rings.push(
                        arr(r)
                            .iter()
                            .map(|p| {
                                ensure(arr(p).len() == 2, "xy ring")?;
                                Ok(V(num(&p[0])?, num(&p[1])?, 0.))
                            })
                            .collect::<Res<Vec<_>>>()?,
                    )
                }
                let (s, c) = profile(rings, pos(&v["height"])?)?;
                surface = Some(s);
                c
            }
            "mesh" => {
                let s = mesh(v)?;
                let cells = vec![Piece::Hull(s.pts.clone())];
                surface = Some(s);
                cells
            }
            _ => return Err("E_UNSUPPORTED solid kind".into()),
        };
        Ok(Self {
            def: v.clone(),
            cells,
            surface,
        })
    }
    pub fn bounds(&self, f: Frame) -> Bounds {
        self.cells
            .iter()
            .map(|c| Convex::new(c, f).bounds())
            .reduce(Bounds::join)
            .unwrap()
    }
    pub fn surface(&self) -> Res<Surface> {
        if let Some(s) = &self.surface {
            return Ok(Surface {
                pts: s.pts.clone(),
                faces: s.faces.clone(),
            });
        }
        match self.cells[0] {
            Piece::Box(v) => Ok(profile(
                vec![vec![
                    V(-v.0, -v.1, 0.),
                    V(v.0, -v.1, 0.),
                    V(v.0, v.1, 0.),
                    V(-v.0, v.1, 0.),
                ]],
                2. * v.2,
            )?
            .0),
            Piece::Cylinder(r, h) => Ok(profile(vec![circle(O, r, 64)], 2. * h)?.0),
            Piece::Sphere(r) => {
                let mut pts = vec![-Z * r];
                let mut faces = vec![];
                let n = 48;
                for j in 1..24 {
                    let (z, xy) = (std::f64::consts::PI * (j as f64 / 24. - 0.5)).sin_cos();
                    let k = pts.len();
                    pts.extend(circle(Z * (z * r), xy * r, n));
                    for i in 0..n {
                        let a = k + i;
                        let b = k + (i + 1) % n;
                        if j == 1 {
                            faces.push([0, b, a]);
                        } else {
                            faces.extend([[a - n, b - n, b], [a - n, b, a]]);
                        }
                    }
                }
                let k = pts.len();
                pts.push(Z * r);
                for i in 0..n {
                    faces.push([k - n + i, k - n + (i + 1) % n, k]);
                }
                Ok(Surface { pts, faces })
            }
            _ => Err("E_3D no surface".into()),
        }
    }
}
pub fn rings(r: &[Vec<V>], height: f64) -> Value {
    json!({"kind":"extrude","height":height,"rings":r.iter().map(|path|path.iter().map(|p|[p.0,p.1]).collect::<Vec<_>>()).collect::<Vec<_>>()})
}
pub fn cuboid(x: f64, y: f64, z: f64) -> Value {
    json!({"kind":"box","size":[x,y,z]})
}
pub fn cylinder(radius: f64, height: f64) -> Value {
    json!({"kind":"cylinder","radius":radius,"height":height})
}
