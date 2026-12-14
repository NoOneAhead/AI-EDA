use super::*;
#[derive(Default)]
pub(super) struct Store {
    pub mesh: mesh::Store,
    prior: BTreeMap<String, Vec<f64>>,
    factors: BTreeMap<String, grid::Cached>,
    memoize: bool,
}
pub(super) type Heat = Vec<(Pt, usize, f64)>;
pub(super) struct Output {
    pub report: Value,
    pub joules: Heat,
    pub current: Vec<f64>,
}
struct Load {
    p: String,
    n: String,
    src: String,
    ret: String,
    volt: f64,
    i: f64,
}
impl Store {
    pub fn solve(
        &mut self,
        d: &Design,
        q: &Value,
        m: &ir::Material,
        temp: &dyn Fn(Pt, usize) -> f64,
    ) -> Res<Output> {
        let b = &d.board;
        let mut drives = BTreeMap::<String, BTreeMap<String, f64>>::new();
        let mut loads = vec![];
        let mut sources = BTreeSet::new();
        let mut refs = BTreeMap::new();
        for rail in list(q, "rails", 32)? {
            let pin = |v: &Value, k: &str| ir::port(b, string(v, k)?);
            let src = pin(rail, "source")?;
            let ret = pin(rail, "return")?;
            let volt = pos(rail, "volts")?;
            if src.net == ret.net || !sources.insert(src.net.clone()) {
                return Err(invalid("one supply per distinct positive rail"));
            }
            refs.insert(src.net.clone(), src.id.clone());
            refs.entry(ret.net.clone()).or_insert(ret.id.clone());
            for load in list(rail, "loads", 512)? {
                let p = pin(load, "pin")?;
                let n = pin(load, "return")?;
                if p.net != src.net || n.net != ret.net || p.id == src.id || n.id == ret.id {
                    return Err(format!("E_PIN invalid load pair {} {}", p.id, n.id));
                }
                let i = pos(load, "amps")?;
                for (port, sign) in [(src, 1.), (ret, -1.), (p, -1.), (n, 1.)] {
                    *drives
                        .entry(port.net.clone())
                        .or_default()
                        .entry(port.id.clone())
                        .or_default() += sign * i
                }
                loads.push(Load {
                    p: p.id.clone(),
                    n: n.id.clone(),
                    src: src.id.clone(),
                    ret: ret.id.clone(),
                    volt,
                    i,
                })
            }
        }
        if loads
            .iter()
            .any(|l| sources.contains(&b.pad(&l.ret).unwrap().net))
        {
            return Err(invalid("a return net cannot be a positive rail"));
        }
        let mut joules = vec![];
        let mut current = vec![];
        let mut values = BTreeMap::new();
        let mut nets = json!({});
        let mut field = json!({});
        let mut peak = 0.;
        let mut hot = json!(null);
        let mut via_peak = 0f64;
        let mut weighted_via_h = 0.;
        let (mut energy, mut err, mut kcl, mut order, mut nz, mut it) = (0., 0f64, 0f64, 0, 0, 0);
        let (built, hits) = (self.mesh.built, self.mesh.hits);
        let mut warm = 0;
        let mut factors = 0;
        for (net, inj) in &drives {
            let mesh = self.mesh.mesh(d, net, q)?;
            let mut a = Grid::new(mesh.cells.len());
            for (id, i) in inj {
                a.rhs[mesh.ports[id]] += i
            }
            let ground = mesh.ports[&refs[net]];
            a.fix(ground, 0.)?;
            let scale = inj.values().map(|x| x.abs()).sum::<f64>() / 2.;
            let tolerance = positive(scale, "net drive")? * 1e-10;
            for f in &mesh.faces {
                let (pa, l, _) = mesh.cells[f.a];
                let (pb, k, _) = mesh.cells[f.b];
                let t = (temp(pa, l) + temp(pb, k)) * 0.5;
                if !(-100.0..=250.).contains(&t) {
                    return Err(invalid("conductor temperature"));
                }
                let rho = m.resistivity(t)?;
                a.edge(f.a, f.b, f.area * 1e-6 / (rho * f.len))
            }
            let prior = self.prior.get(net).filter(|v| v.len() == a.rhs.len());
            let iterations = count(q, "iterations", 5000, 20000)?;
            let s = if self.memoize && a.rhs.len() <= 180000 {
                if self.factors.get(net).is_some_and(|old| old.matches(&a)) {
                    factors += 1
                } else {
                    if self.factors.len() >= 3 {
                        self.factors.clear()
                    }
                    self.factors.insert(net.clone(), a.cache()?);
                }
                a.cached(
                    &self.factors[net],
                    prior.map(Vec::as_slice),
                    tolerance,
                    iterations,
                )?
            } else {
                a.solve(prior.map(Vec::as_slice), tolerance, iterations)?
            };
            if prior.is_some() {
                warm += 1
            }
            order += s.x.len();
            it += s.iter;
            nz += s.nz;
            err = err.max(s.error);
            let mut supplied = 0.;
            for (id, &i) in &mesh.ports {
                values.insert(id.clone(), s.x[i]);
                supplied += a.rhs[i] * s.x[i]
            }
            let mut loss = 0.;
            let mut density = vec![0f64; s.x.len()];
            let mut ground_err = a.rhs[ground];
            let mut neck = 0f64;
            let mut via = vec![];
            let mut major = (0., Value::Null);
            for (&Link { a: u, b: v, g }, face) in a.edges.iter().zip(&mesh.faces) {
                let drop = s.x[u] - s.x[v];
                let amps = g * drop;
                current.push(amps);
                if u == ground {
                    ground_err -= amps
                }
                if v == ground {
                    ground_err += amps
                }
                let w = drop * amps;
                loss += w;
                let j = amps.abs() * 1e6 / face.area;
                let (p, l, _) = mesh.cells[u];
                let (z, k, _) = mesh.cells[v];
                if j > peak {
                    peak = j;
                    hot = json!([net, l, point(p)])
                }
                if w > major.0 {
                    major = (
                        w,
                        json!({"w":w,"a_um":point(p),"b_um":point(z),"layers":[l,k],"amps":amps,"drop_v":drop}),
                    )
                }
                if face.hole {
                    via_peak = via_peak.max(amps.abs());
                    weighted_via_h += super::dynamic::barrel_h(
                        face.len,
                        (face.area / PI / pos(q, "plating_um")?) - pos(q, "plating_um")?,
                    ) * (amps / scale).powi(2);
                    if q["detail"] == true {
                        via.push(json!([point(p), l, k, amps, w]))
                    }
                } else {
                    neck = neck.max(j)
                }
                for (idx, at, layer) in [(u, p, l), (v, z, k)] {
                    density[idx] = density[idx].max(j);
                    joules.push((at, layer, w / 2.))
                }
            }
            kcl = kcl.max(ground_err.abs());
            if ground_err.abs() > scale * 1e-5 || (loss - supplied).abs() > loss * 1e-5 + 1e-14 {
                return Err(format!(
                    "E_RESIDUAL {net} balance A={ground_err:e} W={:e}",
                    loss - supplied
                ));
            }
            energy += loss;
            let mut info = json!({"loss_w":loss,"nodes":s.x.len(),"raw_cells":mesh.raw,"loss_equivalent_ohm":loss/(scale*scale),"copper_peak_a_mm2":neck,"largest_face":major.1});
            if q["detail"] == true {
                info["barrels"] = json!(via);
                info["numeric"] = s.stats();
                info["pin_v"] = json!(
                    mesh.ports
                        .iter()
                        .map(|(id, &i)| (id, s.x[i]))
                        .collect::<BTreeMap<_, _>>()
                );
            }
            if q["matrix"] == true {
                info["system"] = a.export()
            }
            if q["field"] == true {
                let selected = region(q, b)?;
                field[net] = json!(
                    mesh.cells
                        .iter()
                        .enumerate()
                        .filter(|(_, (at, l, _))| selected(*at, *l))
                        .map(|(i, (p, l, w))| json!([p.0, p.1, l, w, s.x[i], density[i]]))
                        .collect::<Vec<_>>()
                )
            }
            nets[net] = info;
            if self.prior.len() >= 16 {
                self.prior.clear()
            }
            self.prior.insert(net.clone(), s.x);
        }
        let mut ports = vec![];
        let (mut worst, mut lift, mut min, mut forward, mut watts, mut which) =
            (0f64, 0f64, f64::INFINITY, 0f64, 0., String::new());
        for ld in &loads {
            let plus = values[&ld.src] - values[&ld.p];
            let gnd = values[&ld.n] - values[&ld.ret];
            let drop = plus + gnd;
            watts += ld.i * drop;
            if drop > worst {
                worst = drop;
                which = ld.p.clone()
            }
            lift = lift.max(gnd.abs());
            forward = forward.max(plus);
            min = min.min(ld.volt - drop);
            ports.push(json!({"pin":ld.p,"return":ld.n,"a":ld.i,"plus_v":plus,"lift_v":gnd,"drop_v":drop,"load_v":ld.volt-drop}))
        }
        if (watts - energy).abs() > 1e-14 + energy * 1e-5 {
            return Err("E_RESIDUAL rail power".into());
        }
        let mut r = json!({"level":3,"metrics":{"max_drop_v":worst,"min_load_v":min,"max_forward_v":forward,"max_ground_v":lift,"peak_a_mm2":peak,"weighted_via_h":weighted_via_h,"peak_via_a":via_peak,"loss_w":energy,"loop_ohm":(ports.len()==1).then(||worst/loads[0].i)},"worst_pin":which,"peak_at":hot,"numeric":{"nodes":order,"nonzero":nz,"iterations":it,"residual_a":err,"reference_kcl_a":kcl,"balance_w":(energy-watts).abs()},"reuse":{"layers":self.mesh.hits-hits,"rebuilt":self.mesh.built-built,"initials":warm,"factors":factors},"scope":"2.5D finite volumes, centre ports, bore collars, fixed loads, face-average density, refine for geometry error","pitch_um":count(q,"pitch_um",100,500)?,"temp_c":m.temp,"plating_um":q["plating_um"]});
        if q["adaptive"] == true {
            let h = mesh::pitch(q)?;
            r["mesh"] = json!({"raster_um":h,"largest_cell_um":h as usize*count(q,"block",16,32)?,"scheme":"fine contact and edge raster, dyadic interior volumes"});
        }
        if ports.len() <= 3 || q["detail"] == true {
            r["ports"] = Value::Array(ports)
        }
        if q["detail"] == true || q["matrix"] == true {
            r["nets"] = nets
        }
        if q["field"] == true {
            r["field"] = field
        }
        if min <= 0. {
            r["status"] = json!("fail");
            r["reason"] = json!("insufficient source voltage for specified fixed loads")
        }
        Ok(Output {
            report: r,
            joules,
            current,
        })
    }
    pub fn verified(&mut self, d: &Design, q: &Value, m: &ir::Material) -> V {
        self.memoize = true;
        let t = |_: Pt, _| m.temp;
        let mut r = self.solve(d, q, m, &t)?;
        if r.report["reuse"]["layers"] != 0 || r.report["reuse"]["initials"] != 0 {
            let cold = Store::default().solve(d, q, m, &t)?;
            let delta = r
                .current
                .iter()
                .zip(&cold.current)
                .map(|(a, b)| (a - b).abs())
                .fold(0., f64::max);
            if r.current.len() != cold.current.len()
                || delta > 1e-7
                || [
                    "max_drop_v",
                    "max_ground_v",
                    "min_load_v",
                    "loss_w",
                    "peak_a_mm2",
                ]
                .iter()
                .any(|&k| {
                    let a = cold.report["metrics"][k].as_f64().unwrap();
                    let b = r.report["metrics"][k].as_f64().unwrap();
                    (a - b).abs() > 1e-9 + 1e-5 * a.abs()
                })
            {
                return Err("E_INCONSISTENT field cold solve".into());
            }
            r.report["cold_max_delta_a"] = json!(delta)
        }
        Ok(r.report)
    }
}
