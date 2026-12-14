//! Layer-resolved thermal resistance network with prescribed boundary conditions.
use super::*;
mod area;
mod integral;
pub(super) struct Stack {
    pub(super) capacity: Vec<f64>,
    nx: usize,
    ny: usize,
    uniform: Option<(f64, f64)>,
    x: Vec<f64>,
    y: Vec<f64>,
    pub(super) sys: Grid,
    pub(super) amb: f64,
    metal: Vec<f64>,
}
impl Stack {
    pub(super) fn id(&self, p: Pt, l: usize) -> usize {
        if let Some((dx, dy)) = self.uniform {
            let x = (p.0.max(0) as f64 / dx) as usize;
            let y = (p.1.max(0) as f64 / dy) as usize;
            return ((l - 1) * self.ny + y.min(self.ny - 1)) * self.nx + x.min(self.nx - 1);
        }
        let x = self
            .x
            .partition_point(|&x| x <= p.0 as f64)
            .saturating_sub(1);
        let y = self
            .y
            .partition_point(|&y| y <= p.1 as f64)
            .saturating_sub(1);
        ((l - 1) * self.ny + y.min(self.ny - 1)) * self.nx + x.min(self.nx - 1)
    }
    pub(super) fn loc(&self, i: usize) -> [usize; 3] {
        if let Some((dx, dy)) = self.uniform {
            return [
                ((i % self.nx) as f64 * dx + dx / 2.) as usize,
                ((i / self.nx % self.ny) as f64 * dy + dy / 2.) as usize,
                i / (self.nx * self.ny) + 1,
            ];
        }
        [
            ((self.x[i % self.nx] + self.x[i % self.nx + 1]) / 2.) as usize,
            ((self.y[i / self.nx % self.ny] + self.y[i / self.nx % self.ny + 1]) / 2.) as usize,
            i / (self.nx * self.ny) + 1,
        ]
    }
    pub(super) fn build(d: &Design, q: &Value, m: &ir::Material) -> Res<Self> {
        let b = &d.board;
        let p = count(q, "thermal_um", 1500, 10000)? as i32;
        let nx = ((b.size.0 + p - 1) / p) as usize;
        let ny = ((b.size.1 + p - 1) / p) as usize;
        if nx * ny > 300000 {
            return Err(invalid("thermal mesh budget"));
        }
        let roi = if let Some(r) = q.get("refine") {
            let pin = ir::port(b, string(r, "pin")?)?;
            Some((pin.at, pos(r, "radius_um")?, count(r, "factor", 2, 8)?))
        } else {
            None
        };
        let axis = |size, n, coord: fn(Pt) -> i32| {
            let zone = roi.map(|(pt, r, k)| (coord(pt) as f64, r, k));
            if q["refine"].get("contact_um").is_some() {
                let pin = ir::port(b, string(&q["refine"], "pin")?)?;
                let part = pin.id.split('.').next();
                let lands = b
                    .pads
                    .iter()
                    .filter(|p| p.id.split('.').next() == part)
                    .map(|p| (coord(p.at), coord(p.size)))
                    .collect::<Vec<_>>();
                area::conformal(
                    size,
                    n,
                    zone.ok_or_else(|| invalid("refine"))?,
                    &lands,
                    count(&q["refine"], "contact_um", 100, 500)?,
                )
            } else if q["refine"]["anchored"] == true {
                area::anchored(size, n, zone.ok_or_else(|| invalid("refine"))?)
            } else {
                Ok(area::axis(size, n, zone))
            }
        };
        let x = axis(b.size.0, nx, |p| p.0)?;
        let y = axis(b.size.1, ny, |p| p.1)?;
        let (nx, ny) = (x.len() - 1, y.len() - 1);
        let n = nx * ny;
        let layers = b.stack.count();
        if n * layers > count(q, "thermal_nodes", 300000, 500000)? {
            return Err(invalid("thermal mesh budget"));
        }
        // Archived uniform-grid calculations are hashed; preserve their arithmetic order.
        let uniform = (roi.is_none() && q["spread"] != "area" && q["copper_faces"] != true)
            .then_some((b.size.0 as f64 / nx as f64, b.size.1 as f64 / ny as f64));
        let mut t = Self {
            uniform,
            nx,
            ny,
            x,
            y,
            sys: Grid::new(n * layers),
            capacity: vec![0.; n * layers],
            amb: num(q, "ambient_c")?,
            metal: vec![0.; layers],
        };
        let cu = positive(m.at("copper", "k", q)?, "copper k")?;
        let fr = positive(m.at("fr4", "k", q)?, "dielectric k")?;
        let mass = |id| -> Res<f64> {
            Ok(positive(m.at(id, "cp", q)?, "heat capacity")?
                * positive(m.at(id, "density", q)?, "density")?)
        };
        let (cv, frv) = if q["op"] == "electrothermal" {
            (mass("copper")?, mass("fr4")?)
        } else {
            (0., 0.)
        };
        let convection = num(q, "h_w_m2k")?;
        if convection < 0. || t.amb <= -273.15 {
            return Err(invalid("ambient or h"));
        }
        let pixel = count(q, "raster_um", 100, 250)? as i32;
        let exact = q["integrate"] == "polygon";
        let (rx, ry) = if exact { (0, 0) } else { mesh::dims(b, pixel)? };
        let widths = |v: &[f64]| v.windows(2).map(|a| a[1] - a[0]).collect::<Vec<_>>();
        let (dx, dy) = if let Some((a, b)) = uniform {
            (vec![a; nx], vec![b; ny])
        } else {
            (widths(&t.x), widths(&t.y))
        };
        if !exact && dx.iter().chain(&dy).any(|d| *d + 1e-9 < pixel as f64) {
            return Err(invalid("raster finer than thermal grid"));
        }
        let area = |i: usize| dx[i % nx] * dy[i / nx] * 1e-12;
        let connected = q["copper_faces"] == true;
        let cross = positive(real(q, "fr4_cross_w_mk", fr)?, "cross thermal k")?;
        let active: Vec<_> = (0..n)
            .map(|i| {
                let [x, y, _] = t.loc(i);
                b.mech.material(Pt(x as i32, y as i32))
            })
            .collect();
        for l in 1..=layers {
            let mut buf = vec![0u8; rx * ry];
            let mut faces = vec![[0u32; 4]; if connected { n } else { 0 }];
            let mut metal = vec![0.; n];
            let mut samples = vec![0.; n];
            let mut coverage = Vec::new();
            if exact {
                let (m, f) = integral::integrate(
                    &t,
                    &fem::outlines(d, l, 12 * count(q, "arc_density", 2, 8)?),
                )?;
                metal = m;
                samples.fill(1.);
                coverage = f;
            } else {
                for net in b.nets.keys() {
                    for shape in ir::shapes(d, net, l) {
                        mesh::paint(&mut buf, rx, pixel, shape, 1)
                    }
                }
                for net in b.nets.keys() {
                    for (point, dia) in ir::holes(d, net) {
                        mesh::paint(&mut buf, rx, pixel, Shape::circle(point, dia), 0)
                    }
                }
                for (i, &v) in buf.iter().enumerate() {
                    let pt = Pt(
                        (i % rx) as i32 * pixel + pixel / 2,
                        (i / rx) as i32 * pixel + pixel / 2,
                    );
                    if pt.0 >= b.size.0 || pt.1 >= b.size.1 || !b.mech.material(pt) {
                        continue;
                    }
                    let j = t.id(pt, 1);
                    if connected {
                        for (axis, step, p) in [
                            (0, 1, Pt(pt.0 - pixel, pt.1)),
                            (1, rx, Pt(pt.0, pt.1 - pixel)),
                        ] {
                            if p.0 >= 0 && p.1 >= 0 && j != t.id(p, 1) {
                                faces[j][axis + 2] += 1;
                                if v != 0 && buf[i - step] != 0 {
                                    faces[j][axis] += 1
                                }
                            }
                        }
                    }
                    metal[j] += v as f64;
                    samples[j] += 1.;
                }
            }
            let mut dielectric = 0.;
            if l > 1 {
                dielectric += b.stack.dielectrics[l - 2].thickness as f64 * 0.5
            }
            if l < layers {
                dielectric += b.stack.dielectrics[l - 1].thickness as f64 * 0.5
            }
            let sheet: Vec<f64> = metal
                .iter()
                .zip(samples)
                .enumerate()
                .map(|(cell, (v, c))| {
                    let fraction = if c > 0. { v / c } else { 0. };
                    t.capacity[cell + (l - 1) * n] = area(cell)
                        * 1e-6
                        * (cv * fraction * b.stack.copper[l - 1].thickness as f64
                            + frv * dielectric);
                    t.metal[l - 1] += fraction * area(cell) * 1e6;
                    (cu * b.stack.copper[l - 1].thickness as f64 * fraction + fr * dielectric)
                        * 1e-6
                })
                .collect();
            for i in 0..n {
                let j = i + (l - 1) * n;
                let area = area(i);
                let x = i % nx;
                let y = i / nx;
                let g = |k: usize, axis: usize, left: f64, right: f64| {
                    let conductance = 2. / (left / sheet[k] + right / sheet[i]);
                    if !connected {
                        return conductance;
                    }
                    let c = if exact {
                        coverage[i][axis]
                    } else {
                        faces[i][axis] as f64 / faces[i][axis + 2].max(1) as f64
                    };
                    let face =
                        (fr * dielectric + c * cu * b.stack.copper[l - 1].thickness as f64) * 1e-6;
                    conductance.min(2. * face / (left + right))
                };
                if !active[i] {
                    t.sys.fix(j, 0.)?;
                    continue;
                }
                if i % nx > 0 && active[i - 1] {
                    t.sys.edge(
                        j - 1,
                        j,
                        if let Some((a, b)) = uniform {
                            2. / (1. / sheet[i] + 1. / sheet[i - 1]) * b / a
                        } else {
                            g(i - 1, 0, dx[x - 1], dx[x]) * dy[y]
                        },
                    )
                }
                if i >= nx && active[i - nx] {
                    t.sys.edge(
                        j - nx,
                        j,
                        if let Some((a, b)) = uniform {
                            2. / (1. / sheet[i] + 1. / sheet[i - nx]) * a / b
                        } else {
                            g(i - nx, 1, dy[y - 1], dy[y]) * dx[x]
                        },
                    )
                }
                if l == 1 || l == layers {
                    t.sys.shunt[j] = area * convection
                }
                if l > 1 {
                    t.sys.edge(
                        j - n,
                        j,
                        cross * area / (b.stack.dielectrics[l - 2].thickness as f64 * 1e-6),
                    )
                }
            }
        }
        for net in b.nets.keys() {
            for via in copper::barrels(d, net, q)? {
                let (p, dia, wall) = (via.at, via.bore, via.wall);
                for l in via.first..via.last {
                    let g = 1.
                        / ir::barrel(b.stack.distance(l, l + 1) as f64, dia as f64, wall, 1. / cu);
                    let half =
                        cv * 0.5 * g / cu * (b.stack.distance(l, l + 1) as f64 * 1e-6).powi(2);
                    // Wall touches the annulus, not a fictitious disk inside the drill.
                    if connected {
                        for k in 0..24 {
                            let theta = (k as f64 + 0.5) * PI / 12.;
                            let r = dia as f64 / 2. + wall * 0.5;
                            let q = Pt(
                                p.0 + (r * theta.cos()).round() as i32,
                                p.1 + (r * theta.sin()).round() as i32,
                            );
                            let (i, j) = (t.id(q, l), t.id(q, l + 1));
                            t.capacity[i] += half / 24.;
                            t.capacity[j] += half / 24.;
                            t.sys.edge(i, j, g / 24.);
                        }
                        continue;
                    }
                    let (a, b) = (t.id(p, l), t.id(p, l + 1));
                    t.capacity[a] += half;
                    t.capacity[b] += half;
                    t.sys.edge(a, b, g)
                }
            }
        }
        if q.get("fixed").is_some() {
            for boundary in list(q, "fixed", 256)? {
                let pad = ir::port(b, string(boundary, "pin")?)?;
                let idx = t.id(pad.at, count(boundary, "layer", pad.face, layers)?);
                t.sys.fix(idx, num(boundary, "c")? - t.amb)?
            }
        }
        if q["op"] == "electrothermal"
            && let Some(v) = q.get("sinks")
        {
            for s in v
                .as_array()
                .filter(|a| a.len() <= 256)
                .ok_or_else(|| invalid("sinks"))?
            {
                string(s, "basis")?;
                let pad = ir::port(b, string(s, "pin")?)?;
                let i = t.id(pad.at, pad.face.max(1));
                let interface = if s.get("tim_um").is_some() {
                    pos(s, "tim_um")? / pos(s, "tim_k")? / pos(s, "area_mm2")?
                } else {
                    0.
                };
                let r = interface + rf::nonnegative(s, "contact_k_w")? + pos(s, "sink_k_w")?;
                t.sys.shunt[i] += 1. / r;
            }
        }
        if let Some(heat) = q.get("watts") {
            for (part, w) in heat.as_object().ok_or("E_QUERY watts by reference")? {
                let part = b
                    .parts
                    .iter()
                    .find(|a| a.id == *part)
                    .ok_or_else(|| invalid(part))?;
                let idx = t.id(part.center, part.face);
                if !active[idx % n] {
                    return Err(invalid("heat source in cutout, refine grid"));
                }
                t.sys.rhs[idx] += positive(w.as_f64().unwrap_or(0.), "dissipation W")?;
            }
        }
        Ok(t)
    }
    fn solve(
        &self,
        b: &Board,
        q: &Value,
        heat: &power::Heat,
        last: &[f64],
    ) -> Res<(Value, Vec<f64>)> {
        let mut sys = self.sys.clone();
        for &(p, l, w) in heat {
            sys.rhs[self.id(p, l)] += w
        }
        let total = positive(sys.rhs.iter().sum(), "positive heat source")?;
        let s = sys.solve(
            Some(last),
            1e-11 * total.min(1.),
            count(q, "iterations", 4000, 20000)?,
        )?;
        let mut flow = 0.;
        let mut conv = 0.;
        for (i, x) in s.x.iter().enumerate() {
            conv += sys.shunt[i] * x;
            if sys.fixed[i].is_some() {
                flow += sys.rhs[i] - sys.shunt[i] * x
            }
        }
        let mut max = 0.;
        let mut path = json!(null);
        for &Link { a, b, g } in &sys.edges {
            let w = g * (s.x[a] - s.x[b]);
            if sys.fixed[a].is_some() {
                flow -= w
            }
            if sys.fixed[b].is_some() {
                flow += w
            }
            if w.abs() > max {
                max = w.abs();
                path = json!([self.loc(a), self.loc(b), w])
            }
        }
        let error = (total - conv - flow).abs();
        if error > total * 1e-5 + 1e-11 {
            return Err(format!("E_RESIDUAL heat W={error:e}"));
        }
        let (i, &peak) =
            s.x.iter()
                .enumerate()
                .max_by(|a, b| a.1.total_cmp(b.1))
                .unwrap();
        if let Some(map) = q.get("package")
            && !map
                .as_object()
                .is_some_and(|v| v.keys().all(|k| b.parts.iter().any(|p| &p.id == k)))
        {
            return Err(invalid("package reference"));
        }
        let mut parts = json!({});
        for p in &b.parts {
            let t = s.x[self.id(p.center, p.face)] + self.amb;
            if q["detail"] == true || q["watts"].get(&p.id).is_some() {
                parts[&p.id] = json!({"board_c":t})
            }
            if let Some(r) = q["package"].get(&p.id) {
                string(r, "basis")?;
                let jc = t + pos(r, "junction_board_k_w")? * pos(&q["watts"], &p.id)?;
                parts[&p.id] = json!({"board_c":t,"estimated_junction_c":jc});
            }
        }
        let mut out = json!({"level":3,"metrics":{"rise_k":peak,"max_c":self.amb+peak,"effective_k_w":if q.get("fixed").is_none(){Some(peak/total)}else{None},"loss_w":total},"hotspot":self.loc(i),"flux_peak_w":path,"balance_w":error,"convected_w":conv,"sink_w":flow,"power_w":{"devices":self.sys.rhs.iter().sum::<f64>(),"copper":heat.iter().map(|x|x.2).sum::<f64>()},"parts":parts,"numeric":s.stats(),"scope":"steady homogenized Cu-area sheet, point heat into top cell, two-face convection, insulated edges, no airflow or radiation, refine for geometry error"});
        if q["detail"] != true && q.get("package").is_none() && parts.as_object().unwrap().len() > 3
        {
            out.as_object_mut().unwrap().remove("parts");
        }
        if let Some(v) = q.get("max_rise_k")
            && q.get("fixed").is_none()
        {
            out["metrics"]["power_margin_w"] = json!(
                positive(v.as_f64().unwrap_or(0.), "max_rise_k")? * total / positive(peak, "peak")?
                    - total
            )
        }
        if q["detail"] == true {
            out["copper_mm2"] = json!(self.metal)
        }
        if q["field"] == true {
            let selected = region(q, b)?;
            out["field"] = json!(
                s.x.iter()
                    .enumerate()
                    .filter(|(i, _)| {
                        let [x, y, l] = self.loc(*i);
                        selected(Pt(x as i32, y as i32), l)
                    })
                    .map(|(i, x)| json!([self.loc(i), x + self.amb]))
                    .collect::<Vec<_>>()
            )
        }
        if q["matrix"] == true {
            out["system"] = sys.export()
        }
        Ok((out, s.x))
    }
}
pub(super) fn run(d: &Design, q: &Value, m: &ir::Material) -> V {
    let t = Stack::build(d, q, m)?;
    let coupled = q["op"] == "coupled";
    let mut last = vec![0.; t.sys.rhs.len()];
    let mut currents: Vec<f64> = vec![];
    let mut history = vec![];
    let mut power = power::Store::default();
    let beta = positive(real(q, "damping", 0.75)?, "damping")?;
    if beta > 1. {
        return Err(invalid("damping"));
    }
    let kt = positive(real(q, "tol_k", 0.01)?, "tol_k")?;
    let ka = positive(real(q, "tol_a", 1e-6)?, "tol_a")?;
    for step in 0..count(q, "rounds", 20, 50)? {
        let mut p = if coupled || q.get("rails").is_some() {
            Some(power.solve(d, q, m, &|pt, l| t.amb + last[t.id(pt, l)])?)
        } else {
            None
        };
        let (mut out, next) = t.solve(
            &d.board,
            q,
            p.as_ref().map_or(&vec![], |v| &v.joules),
            &last,
        )?;
        if let Some(pi) = &mut p {
            let dt = last
                .iter()
                .zip(&next)
                .map(|(a, b)| (a - b).abs())
                .fold(0., f64::max);
            let di = currents
                .iter()
                .zip(&pi.current)
                .map(|(a, b)| (a - b).abs())
                .fold(0., f64::max);
            history.push(json!([
                dt,
                if step == 0 { None } else { Some(di) },
                pi.report["metrics"]["loss_w"]
            ]));
            if !dt.is_finite() || dt > 500. {
                return Err(format!("E_CONVERGE thermal runaway K={dt}"));
            }
            if !coupled || step > 0 && dt <= kt && di <= ka {
                if coupled {
                    let cold = power::Store::default()
                        .solve(d, q, m, &|pt, l| t.amb + last[t.id(pt, l)])?;
                    let da = pi
                        .current
                        .iter()
                        .zip(&cold.current)
                        .map(|(a, b)| (a - b).abs())
                        .fold(0., f64::max);
                    let (_, reference) = t.solve(&d.board, q, &cold.joules, &[])?;
                    let dk = next
                        .iter()
                        .zip(&reference)
                        .map(|(a, b)| (a - b).abs())
                        .fold(0., f64::max);
                    if pi.current.len() != cold.current.len() || da > 1e-7 || dk > 1e-5 {
                        return Err("E_INCONSISTENT coupled cold check".into());
                    }
                    out["cold_delta"] = json!({"a":da,"k":dk});
                }
                out["metrics"]["thermal_w"] = out["metrics"]["loss_w"].clone();
                for (k, v) in pi.report["metrics"].as_object().unwrap() {
                    out["metrics"][k] = v.clone()
                }
                if pi.report["status"] == "fail" {
                    out["status"] = json!("fail")
                }
                if q["detail"] == true {
                    out["electrical"] = pi.report.take();
                    out["history"] = json!(history)
                }
                out["feedback"] = json!({"rounds":step+1,"coupled":coupled,"last_delta_k":dt,"last_delta_a":(step>0).then_some(di),"damping":beta});
                return Ok(out);
            }
            for (v, target) in last.iter_mut().zip(next) {
                *v += beta * (target - *v)
            }
            currents = std::mem::take(&mut pi.current)
        } else {
            return Ok(out);
        }
    }
    Err(format!(
        "E_CONVERGE electrothermal limit last={}",
        history.last().unwrap()
    ))
}
