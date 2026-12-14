//! Conforming sheet FEM with equipotential contacts and interlayer barrel links.
use super::*;
use i_overlay::core::{
    fill_rule::FillRule,
    overlay::{Overlay, ShapeType},
    overlay_rule::OverlayRule,
};
use spade::{
    AngleLimit, ConstrainedDelaunayTriangulation as Cdt, Point2, RefinementParameters,
    Triangulation,
};

mod live;
pub(super) mod loops;
pub(super) mod volume;
pub(super) use i_overlay::i_float::int::point::IntPoint as IP;
pub(super) use live::Coupler;
pub(super) fn outlines(d: &Design, l: usize, arcs: usize) -> Vec<Vec<IP>> {
    if let Some(c) = &d.work.physical {
        return c.contours(l);
    }
    let mut o = Overlay::new(1024);
    for net in d.board.nets.keys() {
        for s in ir::shapes(d, net, l) {
            o.add_contour(&arc_ring(s, arcs), ShapeType::Subject);
        }
        for (p, dia) in ir::holes(d, net) {
            o.add_contour(&arc_ring(Shape::circle(p, dia), arcs), ShapeType::Clip);
        }
    }
    o.overlay(OverlayRule::Difference, FillRule::NonZero)
        .into_iter()
        .flatten()
        .collect()
}
pub(super) const SCALE: f64 = 100.;
const ARC: usize = 24;
pub(super) fn ring(s: Shape) -> Vec<IP> {
    arc_ring(s, ARC)
}
fn arc_ring(s: Shape, arcs: usize) -> Vec<IP> {
    let pt = |p: Pt, x: f64, y: f64| {
        IP::new(
            ((p.0 as f64 + x) * SCALE).round() as i32,
            ((p.1 as f64 + y) * SCALE).round() as i32,
        )
    };
    if s.radius == 0 {
        return [s.lo, Pt(s.hi.0, s.lo.1), s.hi, Pt(s.lo.0, s.hi.1)]
            .map(|p| pt(p, 0., 0.))
            .to_vec();
    }
    let (a, b) = s.ends();
    let phi = ((b.1 - a.1) as f64).atan2((b.0 - a.0) as f64);
    let mut v = vec![];
    for (i, p) in [b, a].into_iter().enumerate() {
        for j in 0..=arcs / 2 - usize::from(a == b) {
            let t = phi + PI * (i as f64 - 0.5 + 2. * j as f64 / arcs as f64);
            v.push(pt(p, s.radius as f64 * t.cos(), s.radius as f64 * t.sin()));
        }
    }
    v
}
type Xy = Point2<f64>;
struct Tri {
    ix: [usize; 3],
    p: [Xy; 3],
    layer: usize,
}
fn sub(a: Xy, b: Xy) -> Xy {
    Xy::new(a.x - b.x, a.y - b.y)
}
fn cross(a: Xy, b: Xy) -> f64 {
    a.x * b.y - b.x * a.y
}
#[derive(Default)]
struct Mesh {
    triangles: Vec<Tri>,
    nodes: usize,
    contacts: BTreeMap<(usize, Pt), usize>,
    barrels: Vec<Link>,
    vertical: Vec<(Pt, usize)>,
    ports: BTreeMap<String, usize>,
}
impl Mesh {
    fn alloc(&mut self) -> usize {
        self.nodes += 1;
        self.nodes - 1
    }
    fn layer(
        &mut self,
        shapes: Vec<Vec<IP>>,
        l: usize,
        holes: &ir::Holes,
        h: f64,
        active: &[Pt],
        radius_um: i64,
    ) -> Res<()> {
        if shapes.is_empty() {
            return Ok(());
        }
        let mut o = Overlay::new(4 * shapes.len());
        for s in shapes {
            o.add_contour(&s, ShapeType::Subject);
        }
        let mut bins = BTreeMap::<(i32, i32), Vec<(Pt, f64)>>::new();
        for (&p, &d) in holes {
            o.add_contour(&ring(Shape::circle(p, d)), ShapeType::Clip);
            let r = d / 2;
            for i in (p.0 - r - 1) / 1000..=(p.0 + r + 1) / 1000 {
                for j in (p.1 - r - 1) / 1000..=(p.1 + r + 1) / 1000 {
                    bins.entry((i, j)).or_default().push((p, r as f64));
                }
            }
        }
        let mut pts = Vec::new();
        let mut edges = Vec::new();
        let mut lookup = BTreeMap::new();
        for contour in o
            .overlay(OverlayRule::Difference, FillRule::NonZero)
            .into_iter()
            .flatten()
        {
            let mut ids = vec![];
            for p in contour {
                ids.push(*lookup.entry((p.x, p.y)).or_insert_with(|| {
                    pts.push(Xy::new(p.x as f64 / SCALE, p.y as f64 / SCALE));
                    pts.len() - 1
                }));
            }
            for (&a, &b) in ids.iter().zip(ids.iter().cycle().skip(1)) {
                edges.push([a, b]);
            }
        }
        // Concentric seeds resolve spreading resistance independently of plane pitch.
        for (&p, &d) in holes {
            if !active.iter().any(|x| x.d2(p) < radius_um * radius_um) {
                continue;
            }
            let r = (d / 2) as f64;
            let dr = (h / 12500.).clamp(0.04, 0.35);
            let mut t = dr;
            while t < 6.0 {
                for j in 0..ARC {
                    let a = 2. * PI * (j as f64 + 0.5) / ARC as f64;
                    pts.push(Xy::new(
                        p.0 as f64 + a.cos() * r * (1. + t),
                        p.1 as f64 + a.sin() * r * (1. + t),
                    ));
                }
                t = t * 1.5 + dr;
            }
        }
        if pts.len() > 400000 {
            return Err("E_LIMIT layer seeds".into());
        }
        let mut bad = false;
        let mut mesh = Cdt::<Xy>::try_bulk_load_cdt(pts, edges, |_| bad = true)
            .map_err(|_| invalid("triangulation"))?;
        if bad {
            return Err("E_MESH conflicting contour".into());
        }
        let result = mesh.refine(
            RefinementParameters::new()
                .exclude_outer_faces(true)
                .with_max_allowed_area(h * h / 2.)
                .with_min_required_area(10.)
                .with_angle_limit(AngleLimit::from_deg(23.))
                .with_max_additional_vertices(350000),
        );
        if !result.refinement_complete {
            return Err("E_LIMIT incomplete refinement".into());
        }
        let skip = result
            .excluded_faces
            .iter()
            .map(|i| i.index())
            .collect::<BTreeSet<_>>();
        let mut map = vec![None; mesh.num_vertices()];
        for f in mesh.inner_faces() {
            if skip.contains(&f.fix().index()) {
                continue;
            }
            let vs = f.vertices();
            let p = vs.map(|v| v.position());
            let ix = vs.map(|v| {
                *map[v.index()].get_or_insert_with(|| {
                    let a = v.position();
                    if let Some(hs) = bins.get(&(a.x as i32 / 1000, a.y as i32 / 1000)) {
                        for &(c, r) in hs {
                            let dx = a.x - c.0 as f64;
                            let dy = a.y - c.1 as f64;
                            let phi = 2. * PI / ARC as f64;
                            let angle = dy.atan2(dx).rem_euclid(phi) - phi / 2.;
                            if (dx.hypot(dy) * angle.cos() - r * (phi / 2.).cos()).abs() < 0.02 {
                                if let Some(&ix) = self.contacts.get(&(l, c)) {
                                    return ix;
                                }
                                let ix = self.alloc();
                                self.contacts.insert((l, c), ix);
                                return ix;
                            }
                        }
                    }
                    self.alloc()
                })
            });
            self.triangles.push(Tri { p, ix, layer: l });
        }
        Ok(())
    }
    fn build(
        d: &Design,
        n: &str,
        pins: &BTreeSet<String>,
        h: f64,
        rho: f64,
        q: &Value,
    ) -> Res<Self> {
        let b = &d.board;
        let mut a = Self::default();
        let spans = copper::barrels(d, n, q)?;
        let dia = count(q, "port_diameter_um", 300, 10000)? as i32;
        if dia < 10 || dia % 2 != 0 {
            return Err(invalid("even port diameter >=10 um"));
        }
        for l in 1..=b.stack.count() {
            let mut contacts = spans
                .iter()
                .filter(|v| v.first <= l && l <= v.last)
                .map(|v| (v.at, v.bore))
                .collect::<ir::Holes>();
            for id in pins {
                let p = b.pad(id)?;
                if p.drill == 0
                    && p.face == l
                    && !(d.work.physical.is_some() && contacts.contains_key(&p.at))
                    && (dia >= p.size.0.min(p.size.1) || contacts.insert(p.at, dia).is_some())
                {
                    return Err(format!("E_PORT contact size or conflict {id}"));
                }
            }
            let active = pins
                .iter()
                .map(|id| b.pad(id).unwrap().at)
                .collect::<Vec<_>>();
            a.layer(
                if let Some(c) = &d.work.physical {
                    c.get(n, l)
                } else {
                    ir::shapes(d, n, l).into_iter().map(ring).collect()
                },
                l,
                &contacts,
                h,
                &active,
                count(q, "seed_um", 5000, 10000)? as i64,
            )?;
            if a.nodes > 950000 {
                return Err("E_LIMIT FEM nodes".into());
            }
        }
        for id in pins {
            let p = b.pad(id)?;
            let l = p.face.max(1);
            let i = *a
                .contacts
                .get(&(l, p.at))
                .ok_or_else(|| format!("E_PORT missing {id} L{l}"))?;
            a.ports.insert(id.clone(), i);
        }
        for v in spans {
            let (p, dia, t) = (v.at, v.bore, v.wall);
            if t >= dia as f64 / 2. && d.work.physical.is_none() {
                return Err(invalid("plating_um"));
            }
            for l in v.first + 1..=v.last {
                let node = |l| {
                    a.contacts
                        .get(&(l, p))
                        .copied()
                        .ok_or_else(|| format!("E_MESH missing barrel {p:?} L{l}"))
                };
                let g = 1. / ir::barrel(b.stack.distance(l - 1, l) as f64, dia as f64, t, rho);
                a.vertical.push((p, l));
                a.barrels.push(Link {
                    a: node(l - 1)?,
                    b: node(l)?,
                    g,
                });
            }
        }
        Ok(a)
    }
    fn system(&self, b: &Board, rho: f64, reference: usize) -> Res<(Grid, usize)> {
        self.weighted(b, &|_| rho, &self.barrels, reference)
    }
    fn weighted(
        &self,
        b: &Board,
        resistivity: &dyn Fn(usize) -> f64,
        links: &[Link],
        reference: usize,
    ) -> Res<(Grid, usize)> {
        let mut g = Grid::new(self.nodes);
        g.edges.extend_from_slice(links);
        for (k, &Tri { p, ix, layer }) in self.triangles.iter().enumerate() {
            let rho = resistivity(k);
            let area2 = cross(sub(p[1], p[0]), sub(p[2], p[0])).abs();
            let c = b.stack.copper[layer - 1].thickness as f64 * 1e-6 / (2. * rho * area2);
            for (i, j, k) in [(0, 1, 2), (1, 2, 0), (2, 0, 1)] {
                let u = sub(p[i], p[k]);
                let v = sub(p[j], p[k]);
                g.edge(ix[i], ix[j], c * (u.x * v.x + u.y * v.y));
            }
        }
        for e in &mut g.edges {
            if e.a > e.b {
                std::mem::swap(&mut e.a, &mut e.b)
            }
        }
        g.edges.sort_unstable_by_key(|e| (e.a, e.b));
        g.edges.dedup_by(|x, y| {
            if (x.a, x.b) == (y.a, y.b) {
                y.g += x.g;
                true
            } else {
                false
            }
        });
        let mut parents = (0..self.nodes).collect::<Vec<_>>();
        fn root(p: &mut [usize], mut i: usize) -> usize {
            while p[i] != i {
                p[i] = p[p[i]];
                i = p[i]
            }
            i
        }
        for e in &g.edges {
            let i = root(&mut parents, e.a);
            let j = root(&mut parents, e.b);
            parents[i] = j;
        }
        let active = root(&mut parents, reference);
        for (id, &i) in &self.ports {
            if root(&mut parents, i) != active {
                return Err(format!("E_SINGULAR disconnected {id}"));
            }
        }
        g.fix(reference, 0.)?;
        let mut ignored = 0;
        for (i, &p) in parents.iter().enumerate() {
            if i == p && i != active {
                g.fix(i, 0.)?;
                ignored += 1
            }
        }
        Ok((g, ignored))
    }
}

fn solve(d: &Design, q: &Value, m: &ir::Material, h: f64) -> V {
    let now = std::time::Instant::now();
    let b = &d.board;
    let rho = m.resistivity(m.temp)?;
    let rail = &list(q, "rails", 1)?[0];
    let src = ir::port(b, string(rail, "source")?)?;
    let ret = ir::port(b, string(rail, "return")?)?;
    let volts = pos(rail, "volts")?;
    if src.net == ret.net {
        return Err(invalid("shorted source"));
    }
    let mut loads = vec![];
    let matrix = q["transfer"] == true;
    for t in list(rail, "loads", if matrix { 32 } else { 256 })? {
        let p = ir::port(b, string(t, "pin")?)?;
        let n = ir::port(b, string(t, "return")?)?;
        if p.net != src.net || n.net != ret.net || p.id == src.id || n.id == ret.id {
            return Err(invalid("pin pair"));
        }
        loads.push(([p, n], pos(t, "amps")?))
    }
    let mut drops = vec![[0.; 2]; loads.len()];
    let mut r = vec![vec![0.; loads.len()]; loads.len()];
    let mut info = json!({});
    let mut field = json!({});
    let mut systems = json!({});
    let (mut nodes, mut nnz, mut iter) = (0, 0, 0);
    let (mut peak, mut avg, mut kcl, mut loss, mut residual) = (0f64, 0f64, 0f64, 0., 0f64);
    let mut hotspot = Value::Null;
    for (j, source) in [src, ret].iter().enumerate() {
        let n = &source.net;
        let mut pins = BTreeSet::from([source.id.clone()]);
        for (ps, _) in &loads {
            pins.insert(ps[j].id.clone());
        }
        let mesh = Mesh::build(d, n, &pins, h, rho, q)?;
        let ref_i = mesh.ports[&source.id];
        let (mut a, idle) = mesh.system(b, rho, ref_i)?;
        let factor = a.precondition(true)?;
        let indices = loads
            .iter()
            .map(|(p, _)| mesh.ports[&p[j].id])
            .collect::<Vec<_>>();
        let compute = |a: &Grid| a.cached(&factor, None, 1e-11, 6000);
        if matrix {
            for (k, &ix) in indices.iter().enumerate() {
                a.rhs[ix] = 1.;
                let y = compute(&a)?;
                for (i, &node) in indices.iter().enumerate() {
                    r[i][k] += y.x[node]
                }
                a.rhs[ix] = 0.;
                residual = residual.max(y.error);
            }
        }
        for (k, &ix) in indices.iter().enumerate() {
            a.rhs[ix] += loads[k].1
        }
        let s = compute(&a)?;
        if q["matrix"] == true {
            systems[n] = json!({"grid":a.export(),"loads":indices,"ref":ref_i});
        }
        for (k, &ix) in indices.iter().enumerate() {
            drops[k][j] = s.x[ix]
        }
        let ref_current: f64 = a
            .edges
            .iter()
            .map(|e| {
                if e.a == ref_i {
                    s.x[e.b] * e.g
                } else if e.b == ref_i {
                    s.x[e.a] * e.g
                } else {
                    0.
                }
            })
            .sum();
        kcl = kcl.max((ref_current - a.rhs.iter().sum::<f64>()).abs());
        residual = residual.max(s.error);
        nodes += mesh.nodes;
        nnz += s.nz;
        iter += s.iter;
        info[n] = json!({"solve":s.stats(),"elements":mesh.triangles.len(),"barrel_links":mesh.barrels.len(),"inactive_islands":idle,"source":source.id});
        let mut cells = BTreeMap::new();
        for &Tri { ix, p, layer } in &mesh.triangles {
            let v = ix.map(|t| s.x[t]);
            let u = sub(p[1], p[0]);
            let w = sub(p[2], p[0]);
            let det = cross(u, w).abs();
            let grad = ((v[1] - v[0]) * w.y - (v[2] - v[0]) * u.y)
                .hypot((v[1] - v[0]) * w.x - (v[2] - v[0]) * u.x)
                / det;
            let density = grad / rho;
            loss +=
                grad.powi(2) * det * 0.5 * b.stack.copper[layer - 1].thickness as f64 * 1e-6 / rho;
            let x = ((p[0].x + p[1].x + p[2].x) / 3.) as i32;
            let y = ((p[0].y + p[1].y + p[2].y) / 3.) as i32;
            let cell = cells.entry((layer, x / 1000, y / 1000)).or_insert([0.; 3]);
            cell[0] += det;
            cell[1] += density * det;
            cell[2] += (v[0] + v[1] + v[2]) * det / 3.;
            if density > peak {
                peak = density;
                hotspot = json!([n, layer, x, y])
            }
        }
        let mut samples = vec![];
        for ((l, x, y), [area, density, v]) in cells {
            if area >= 200000. {
                avg = avg.max(density / area)
            }
            if q["field"] == true {
                samples.push(json!([l, x, y, v / area, density / area, area / 2.]));
            }
        }
        field[n] = json!(samples);
        for e in &mesh.barrels {
            loss += e.g * (s.x[e.a] - s.x[e.b]).powi(2)
        }
    }
    let mut ports = vec![];
    let mut work = 0.;
    let mut worst = 0.;
    let mut pin = "";
    for (k, ([p, n], i)) in loads.iter().enumerate() {
        let [a, b] = drops[k];
        let v = a + b;
        work += i * v;
        if v > worst {
            worst = v;
            pin = &p.id
        }
        ports.push(json!({"pin":p.id,"return":n.id,"drop_v":v,"forward_v":a,"ground_v":b,"v":volts-v,"a":i}));
    }
    let mut result = json!({"level":3,"h_um":h,"metrics":{"max_drop_v":worst,"loss_w":loss,"peak_a_mm2":peak,"area_avg_a_mm2":avg},"worst_pin":pin,"peak_at":hotspot,"numeric":{"nodes":nodes,"nonzero":nnz,"iterations":iter,"residual_a":residual,"reference_kcl_a":kcl,"balance_w":(loss-work).abs()},"ports":ports,"time_us":now.elapsed().as_micros()});
    if matrix {
        result["r_ohm"] = json!(r)
    }
    if q["detail"] == true {
        result["mesh"] = info
    }
    if q["matrix"] == true {
        result["systems"] = systems
    }
    if q["field"] == true {
        result["field"] = field
    }
    Ok(result)
}
pub(super) fn run(d: &Design, q: &Value, m: &ir::Material) -> V {
    let adaptive = q["op"] == "converge";
    let hs = if adaptive {
        let v = list(q, "pitches_um", 8)?;
        if v.len() < 3 {
            return Err(invalid("three or more meshes"));
        }
        v.iter()
            .map(|p| p.as_f64().unwrap_or_default())
            .collect::<Vec<_>>()
    } else {
        vec![pos(q, "h_um")?]
    };
    if !hs.iter().all(|h| (50.0..=20000.).contains(h)) || hs.windows(2).any(|p| p[0] <= p[1]) {
        return Err(invalid("strictly decreasing pitches"));
    }
    let target = positive(real(q, "target", 0.01)?, "target")?;
    let mut previous = Value::Null;
    let mut history = vec![];
    let mut stable = 0;
    let mut all_ok = true;
    for h in hs {
        let mut row = solve(d, q, m, h)?;
        let g = &row["numeric"].clone();
        all_ok &= num(g, "residual_a")? < 1e-7
            && num(g, "reference_kcl_a")? < 1e-7
            && num(g, "balance_w")? < 1e-8;
        if !previous.is_null() {
            let delta = |a: &Value, b: &Value| -> Res<f64> {
                let x = pos(a, "drop_v")?;
                let y = pos(b, "drop_v")?;
                Ok((x - y).abs() / y)
            };
            let diffs = row["ports"]
                .as_array()
                .unwrap()
                .iter()
                .enumerate()
                .map(|(i, p)| delta(p, &previous["ports"][i]))
                .collect::<Res<Vec<_>>>()?;
            let change = diffs.iter().copied().fold(0f64, f64::max);
            row["relative_steps"] = json!(diffs);
            row["max_step"] = json!(change);
            row["worst_step"] = json!(
                (num(&row["metrics"], "max_drop_v")? / pos(&previous["metrics"], "max_drop_v")?
                    - 1.)
                    .abs()
            );
            stable = if change < target && num(g, "nodes")? > num(&previous["numeric"], "nodes")? {
                stable + 1
            } else {
                0
            };
            for key in ["systems", "field"] {
                previous.as_object_mut().unwrap().remove(key);
            }
            history.push(previous);
        }
        previous = row;
        if stable >= 2 && q["all"] != true {
            break;
        }
    }
    let mut result = previous;
    if adaptive {
        if !all_ok || stable < 2 {
            result["status"] = json!("unconverged")
        }
        result["stable_steps"] = json!(stable);
        result["target"] = json!(target);
        if q["detail"] == true {
            result["coarser"] = json!(history)
        }
    } else if !all_ok {
        result["status"] = json!("fail")
    }
    result["scope"] = json!(
        "P1 sheets, 24-gon contacts, barrel walls, ideal source, constant current. Triangle peak and centroid-binned 1 mm averages over >=0.1 mm2. Successive voltage steps only, no bound on edge singularities or fabrication."
    );
    Ok(result)
}

pub(super) fn rectangle(length: i32, width: i32, thick: f64, rho: f64, h: f64) -> V {
    let mut mesh = Mesh::default();
    mesh.layer(
        vec![ring(Shape::rect(
            Pt(length / 2, width / 2),
            Pt(length, width),
        ))],
        1,
        &ir::Holes::new(),
        h,
        &[],
        0,
    )?;
    let mut g = Grid::new(mesh.nodes);
    let mut hot = BTreeSet::new();
    for z in &mesh.triangles {
        let p = z.p;
        let det = cross(sub(p[1], p[0]), sub(p[2], p[0])).abs();
        for (i, j, k) in [(0, 1, 2), (1, 2, 0), (2, 0, 1)] {
            let u = sub(p[i], p[k]);
            let v = sub(p[j], p[k]);
            g.edge(
                z.ix[i],
                z.ix[j],
                thick * 1e-6 * (u.x * v.x + u.y * v.y) / (2. * rho * det),
            );
            if p[i].x == 0. || p[i].x == f64::from(length) {
                let val = if p[i].x == 0. {
                    hot.insert(z.ix[i]);
                    1.
                } else {
                    0.
                };
                if g.fixed[z.ix[i]].is_none() {
                    g.fix(z.ix[i], val)?
                }
            }
        }
    }
    let r = g.solve_fem(None, 1e-11)?;
    let mut power = 0.;
    let mut amps = 0.;
    for e in &g.edges {
        let i = (r.x[e.a] - r.x[e.b]) * e.g;
        power += i * (r.x[e.a] - r.x[e.b]);
        if hot.contains(&e.a) {
            amps += i
        }
        if hot.contains(&e.b) {
            amps -= i
        }
    }
    if (power - amps).abs() > 1e-8 + 1e-7 * amps.abs() {
        return Err(invalid("bar energy"));
    }
    Ok(
        json!({"ohm":1./positive(amps,"conductance")?,"energy_residual":(power-amps).abs(),"mesh":r.stats()}),
    )
}
