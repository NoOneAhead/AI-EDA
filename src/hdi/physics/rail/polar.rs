//! P1 sheet on area-preserving polygonal holes and equipotential via lands.
//! Export an isothermal, passive graph, never use the auxiliary mesh as a
//! temperature sampler. Contact current lives on the original barrel nodes.
use super::*;
use spade::{DelaunayTriangulation, HasPosition, Point2, Triangulation};
use std::f64::consts::{PI, TAU};

type Xy = Point2<f64>;
#[derive(Clone, Copy)]
struct Site {
    xy: Xy,
    disk: Option<usize>,
    node: usize,
}
impl HasPosition for Site {
    type Scalar = f64;
    fn position(&self) -> Xy {
        self.xy
    }
}

struct Disk {
    x: f64,
    y: f64,
    r: f64,
    port: Option<usize>,
}
impl Disk {
    fn site(&self, extra: f64, j: usize, n: usize) -> Xy {
        let (s, c) = (TAU * j as f64 / n as f64).sin_cos();
        Xy::new(self.x + (self.r + extra) * c, self.y + (self.r + extra) * s)
    }
    fn distance(&self, p: Xy) -> f64 {
        (p.x - self.x).hypot(p.y - self.y)
    }
}

fn pair(a: usize, b: usize) -> (usize, usize) {
    (a.min(b), a.max(b))
}

struct Cloud {
    disks: Vec<Disk>,
    bounds: [f64; 4],
    step: f64,
    rim: usize,
    halo: f64,
    scale: f64,
    quota: usize,
    next: usize,
    sites: Vec<Site>,
    rings: Set<(usize, usize)>,
    bins: Map<(i32, i32), Vec<Xy>>,
}

impl Cloud {
    fn room(&self, p: Xy) -> f64 {
        let [x, y, u, v] = self.bounds;
        (p.x - x).min(u - p.x).min(p.y - y).min(v - p.y)
    }
    fn bin(&self, p: Xy) -> (i32, i32) {
        ((p.x / self.step) as i32, (p.y / self.step) as i32)
    }
    fn put(&mut self, p: Xy, disk: Option<usize>) -> Res<()> {
        require(self.sites.len() < 180_000, "sheet vertex budget")?;
        let node = disk.and_then(|j| self.disks[j].port).unwrap_or_else(|| {
            let k = self.next;
            self.next += 1;
            k
        });
        self.sites.push(Site { xy: p, disk, node });
        self.bins.entry(self.bin(p)).or_default().push(p);
        Ok(())
    }
    fn seed(&mut self, p: Xy, boundary: bool) -> Res<()> {
        if !boundary && self.room(p) <= 0.5 * self.step {
            return Ok(());
        }
        self.quota = self
            .quota
            .checked_sub(self.disks.len())
            .ok_or("E_RAIL sheet seed budget")?;
        let mut gap = f64::INFINITY;
        for d in &self.disks {
            let delta = d.distance(p);
            if delta <= self.halo * d.r {
                require(!boundary, "sheet rim near frame")?;
                return Ok(());
            }
            gap = gap.min(delta - d.r);
        }
        if !boundary {
            let dist = self.step.min(self.scale.max(0.23 * gap));
            if gap < 0.57 * dist {
                return Ok(());
            }
            let (i, j) = self.bin(p);
            for x in i - 1..=i + 1 {
                for y in j - 1..=j + 1 {
                    if let Some(v) = self.bins.get(&(x, y)) {
                        self.quota = self
                            .quota
                            .checked_sub(v.len())
                            .ok_or("E_RAIL proximity budget")?;
                        if v.iter().any(|s| {
                            (p.x - s.x).powi(2) + (p.y - s.y).powi(2) < (0.54 * dist).powi(2)
                        }) {
                            return Ok(());
                        }
                    }
                }
            }
        }
        self.put(p, None)
    }
    fn populate(&mut self) -> Res<()> {
        let n = self.rim;
        for i in 0..self.disks.len() {
            let start = self.sites.len();
            let d = &self.disks[i];
            require(
                self.room(Xy::new(d.x, d.y)) > d.r + self.step * 0.5,
                "sheet frame separation",
            )?;
            for other in &self.disks[..i] {
                let dist = other.distance(Xy::new(d.x, d.y));
                require(
                    dist > d.r + other.r + (self.halo - 1.) * d.r.max(other.r),
                    "sheet disk separation",
                )?;
            }
            for j in 0..n {
                self.rings.insert(pair(start + j, start + (j + 1) % n));
                self.put(self.disks[i].site(0., j, n), Some(i))?;
            }
        }
        let [x, y, u, v] = self.bounds;
        let nx = ((u - x) / self.step).ceil() as usize;
        let ny = ((v - y) / self.step).ceil() as usize;
        require(nx * ny <= 180_000, "sheet frame budget")?;
        // Reserve all four straight outer segments before interior sampling.
        let axis = |lo: f64, hi: f64, i: usize, m: usize| {
            if i == m {
                hi
            } else {
                lo + (hi - lo) * i as f64 / m as f64
            }
        };
        let mut outer = vec![];
        for i in 0..nx {
            outer.push(Xy::new(axis(x, u, i, nx), y))
        }
        for j in 0..ny {
            outer.push(Xy::new(u, axis(y, v, j, ny)))
        }
        for i in (1..=nx).rev() {
            outer.push(Xy::new(axis(x, u, i, nx), v))
        }
        for j in (1..=ny).rev() {
            outer.push(Xy::new(x, axis(y, v, j, ny)))
        }
        let start = self.sites.len();
        for (i, &p) in outer.iter().enumerate() {
            self.rings
                .insert(pair(start + i, start + (i + 1) % outer.len()));
            self.seed(p, true)?;
        }
        let chord = 2. * (PI / n as f64).sin();
        let mut step = chord;
        let mut dr = step;
        let mut layers = vec![];
        for _ in 0..16 {
            if self.disks.iter().all(|d| d.r * step > self.step) {
                break;
            }
            let count = (TAU * (1. + dr) / step).round().max(8.) as usize;
            layers.push((dr, count));
            step *= 1.32;
            dr += step;
        }
        for (dr, count) in layers.into_iter().rev() {
            for i in 0..self.disks.len() {
                for j in 0..count {
                    let d = &self.disks[i];
                    self.seed(d.site(dr * d.r, j, count), false)?;
                }
            }
        }
        for j in 1..ny {
            for i in 1..nx {
                self.seed(Xy::new(axis(x, u, i, nx), axis(y, v, j, ny)), false)?;
            }
        }
        Ok(())
    }
}
// At a shared end layer of a coaxial stack, the union of concentric
// circular land shapes (or their antipads) has the larger diameter.
// Only the planar shape is merged. Barrel resistance stays per span.
fn merge<'a>(rims: &mut Map<Pt, (&'a str, i32)>, at: Pt, net: &'a str, d: i32) -> Res<bool> {
    require(d > 0, "empty sheet rim")?;
    if let Some((old, diameter)) = rims.get_mut(&at) {
        require(*old == net, "coaxial net conflict")?;
        *diameter = (*diameter).max(d);
        Ok(true)
    } else {
        require(rims.len() < 1000, "sheet disk budget")?;
        rims.insert(at, (net, d));
        Ok(false)
    }
}

pub(super) fn assemble(
    g: &mut Net,
    b: &Board,
    runs: &[Run],
    r: &Run,
    m: &Mesh,
    l: usize,
) -> Res<()> {
    let mut rims: Map<Pt, (&str, i32)> = Map::new();
    let mut shared = 0;
    for (net, v) in b.barrels(runs).filter(|(_, v)| v.layers().contains(&l)) {
        let diameter = if net == r.net {
            require(v.pad(l) > v.tool, "missing polar annulus")?;
            v.pad(l)
        } else {
            v.anti
        };
        shared += usize::from(merge(&mut rims, v.at, net, diameter)?);
    }
    let mut disks: Vec<_> = rims
        .into_iter()
        .map(|(at, (net, dia))| Disk {
            x: at.0 as f64,
            y: at.1 as f64,
            r: dia as f64 / 2.,
            port: (net == r.net).then(|| g.id((at, l))),
        })
        .collect();
    for &(p, d) in &b.holes {
        disks.push(Disk {
            x: p.0 as f64,
            y: p.1 as f64,
            r: f64::from(b.d.rules.npth_antipad(d)) / 2.,
            port: None,
        });
    }
    let count = disks.iter().filter(|d| d.port.is_some()).count();
    require(
        disks.len() <= 1000 && count >= 2 && disks.iter().all(|d| d.r > 0.),
        "sheet port geometry",
    )?;
    let edge = b.d.rules.copper_edge() as f64;
    let size = b.d.size;
    let sheet = 0.01724 / f64::from(b.d.copper[l - 1]);
    require(
        g.mesh_nodes.max(g.node.len()) >= count,
        "sheet terminal keys",
    )?;
    build(
        g,
        m,
        disks,
        l,
        sheet,
        [edge, edge, size.0 as f64 - edge, size.1 as f64 - edge],
        shared,
    )
}

fn build(
    g: &mut Net,
    m: &Mesh,
    mut disks: Vec<Disk>,
    l: usize,
    sheet: f64,
    bounds: [f64; 4],
    shared: usize,
) -> Res<()> {
    let count = disks.iter().filter(|d| d.port.is_some()).count();
    let max = disks.iter().map(|d| d.r).fold(0., f64::max);
    let step = m.pitch as f64;
    let n = ((TAU * max * m.refine as f64 / step).ceil() as usize)
        .max(16)
        .next_multiple_of(8);
    require(n <= 128 && n * disks.len() <= 180_000, "sheet rim budget")?;
    let phi = PI / n as f64;
    let size = (2. * phi / (2. * phi).sin()).sqrt();
    let mut area = 0.;
    let mut scale = step;
    for d in &mut disks {
        area += PI * d.r * d.r;
        d.r *= size;
        scale = scale.min(2. * phi * d.r);
    }
    let edge = bounds[0];
    let exact = (bounds[2] - edge) * (bounds[3] - edge) - area;
    require(
        exact > 0. && bounds[2] > edge && bounds[3] > edge,
        "sheet frame",
    )?;
    let first = g.mesh_nodes.max(g.node.len());
    let mut cloud = Cloud {
        disks,
        bounds,
        step,
        rim: n,
        halo: phi.sin() + phi.cos(),
        scale,
        quota: 50_000_000,
        next: first,
        sites: vec![],
        rings: Set::new(),
        bins: Map::new(),
    };
    cloud.populate()?;
    let sites = cloud.sites.len();
    // Site insertion order labels every mandatory frame edge and disk edge.
    let mesh = DelaunayTriangulation::<Site>::bulk_load_stable(cloud.sites)
        .map_err(|_| "E_RAIL polar triangulation")?;
    require(mesh.num_vertices() == sites, "sheet duplicate site")?;
    let mut spans: Map<(usize, usize), (usize, f64)> = Map::new();
    let mut sum = 0.;
    let mut triangles = 0usize;
    for f in mesh.inner_faces() {
        let v = f.vertices();
        let disk = v.map(|p| p.data().disk);
        if disk[0].is_some() && disk[0] == disk[1] && disk[0] == disk[2] {
            continue;
        }
        let p = v.map(|p| p.position());
        let twice =
            ((p[1].x - p[0].x) * (p[2].y - p[0].y) - (p[2].x - p[0].x) * (p[1].y - p[0].y)).abs();
        require(twice > 1e-8, "sheet collapsed triangle")?;
        sum += 0.5 * twice;
        triangles += 1;
        for i in 0..3 {
            let (j, k) = ((i + 1) % 3, (i + 2) % 3);
            let dot = (p[j].x - p[i].x) * (p[k].x - p[i].x) + (p[j].y - p[i].y) * (p[k].y - p[i].y);
            let value = spans.entry(pair(v[j].index(), v[k].index())).or_default();
            value.0 += 1;
            value.1 += 0.5 * dot / twice;
        }
    }
    require((sum - exact).abs() <= 1e-9 * exact, "sheet coverage")?;
    let mut assigned = Set::new();
    let mut tiny = 0.;
    let mut dropped = 0;

    let vertex: Vec<_> = mesh.vertices().map(|v| *v.data()).collect();
    let mut min_len = f64::INFINITY;
    let mut edges = 0usize;
    for ((i, j), (degree, weight)) in spans {
        require(
            if degree == 1 {
                cloud.rings.remove(&(i, j))
            } else {
                degree == 2
            },
            "sheet broken boundary",
        )?;
        let (u, v) = (vertex[i], vertex[j]);
        min_len = min_len.min((u.xy.x - v.xy.x).hypot(u.xy.y - v.xy.y));
        if u.node == v.node {
            continue;
        }
        require(
            weight.is_finite() && weight >= -1e-10,
            "sheet negative conductance",
        )?;
        if weight <= 1e-10 {
            tiny += weight.abs();
            dropped += 1;
            continue;
        }
        let mid = Pt(
            ((u.xy.x + v.xy.x) / 2.) as i32,
            ((u.xy.y + v.xy.y) / 2.) as i32,
        );
        g.branches.push(Branch {
            a: u.node,
            z: v.node,
            r20: sheet / weight,
            kind: Kind::Sheet,
            cells: vec![m.cell((mid, l))],
        });
        edges += 1;
        assigned.insert(u.node);
        assigned.insert(v.node);
    }
    require(
        cloud.rings.is_empty() && assigned.len() == cloud.next - first + count,
        "sheet missing contact or boundary",
    )?;
    g.mesh_nodes = cloud.next;
    g.plane = Some(json!({"layer":l,"tap_model":"polygonal_p1","bonded":count,
        "segments":n,"vertices":sites,"triangles":triangles,"links":edges,
        "area_um2":sum,"area_error_um2":sum-exact,"negligible_links":dropped,
        "omitted_squares_inverse":tiny,"requested_pitch_um":step/m.refine as f64,
        "minimum_edge_um":min_len,"coaxial_merges":shared,
        "scope":"Isothermal area-preserving polygonal contacts and antipads. P1 planar conduction. No rating or error certification."}));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn coaxial_union_is_order_independent() {
        for (u, v) in [(500, 720), (720, 500), (720, 720)] {
            let mut rims = Map::new();
            let p = Pt(1000, 1000);
            assert!(!merge(&mut rims, p, "V", u).unwrap());
            assert!(merge(&mut rims, p, "V", v).unwrap());
            assert_eq!(rims[&p], ("V", 720));
            assert!(merge(&mut rims, p, "S", 800).is_err());
            assert!(merge(&mut rims, p, "V", 0).is_err());
            assert_eq!(rims[&p], ("V", 720));
        }
    }

    fn example(h: i32, offset: f64) -> Res<Net> {
        let mut g = Net {
            mesh_nodes: 2,
            ..Net::default()
        };
        let m = Mesh {
            nx: 24,
            ny: 20,
            pitch: h,
            refine: 4,
        };
        let ds = vec![
            Disk {
                x: 1700.,
                y: 3750.,
                r: 300.,
                port: Some(0),
            },
            Disk {
                x: 7900.,
                y: 3750.,
                r: 300.,
                port: Some(1),
            },
            Disk {
                x: 4800. + offset,
                y: 3750.,
                r: 510.,
                port: None,
            },
        ];
        build(&mut g, &m, ds, 1, 0.001, [350., 350., 9250., 7150.], 0)?;
        Ok(g)
    }

    #[test]
    fn isothermal_mesh_is_passive_and_covers_the_polygon() {
        for h in [500, 400] {
            let g = example(h, 0.).unwrap();
            let review = g.plane.as_ref().unwrap();
            assert!(review["minimum_edge_um"].as_f64().unwrap() > 0.);
            assert!(review["minimum_edge_um"].as_f64().unwrap() < h as f64 / 4.);
            let wanted = 8900. * 6800. - PI * (2. * 300. * 300. + 510. * 510.);
            assert!((review["area_um2"].as_f64().unwrap() - wanted).abs() < 1e-4);
            assert_eq!(review["bonded"], 2);
            assert_eq!(review["links"], g.branches.len());
            let mut used = vec![false; g.mesh_nodes];
            for e in &g.branches {
                assert!(e.r20 > 0. && e.r20.is_finite() && e.a != e.z);
                used[e.a] = true;
                used[e.z] = true;
            }
            assert!(used.into_iter().all(|v| v));
        }
    }

    #[test]
    fn overlapping_or_outside_cut_never_silently_disappears() {
        for offset in [3100., -3050., 4200., -4200.] {
            assert!(example(400, offset).is_err());
        }
    }
}
