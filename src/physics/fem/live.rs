//! One signed injection vector per physical net (including a shared return).
//! Project each element's actual dissipation, never a graph edge's signed energy.
use super::*;
use thermal::Stack;
type Map<T> = BTreeMap<String, T>;
struct Flow {
    owner: String,
    a: String,
    b: String,
    amps: f64,
    contact: f64,
}
#[derive(Default)]
struct Work {
    links: Map<Vec<Flow>>,
    debit: Map<f64>,
    ledger: Value,
    targets: Map<usize>,
}
fn site(b: &Board, t: &Stack, id: &str) -> Res<usize> {
    if id.contains('.') {
        let p = ir::port(b, id)?;
        return Ok(t.id(p.at, p.face.max(1)));
    }
    let p = b
        .parts
        .iter()
        .find(|x| x.id == id)
        .ok_or_else(|| format!("E_PIN thermal target {id}"))?;
    Ok(t.id(p.center, p.face.max(1)))
}
impl Work {
    fn path(
        &mut self,
        b: &Board,
        id: &str,
        from: &str,
        to: &str,
        amps: f64,
        contact: f64,
    ) -> Res<()> {
        let a = ir::port(b, from)?;
        let c = ir::port(b, to)?;
        if a.net != c.net || a.id == c.id || amps < 0. || contact < 0. {
            return Err(format!(
                "E_PIN {from} -> {to} must be distinct pins on one net"
            ));
        }
        self.links.entry(a.net.clone()).or_default().push(Flow {
            owner: id.into(),
            a: a.id.clone(),
            b: c.id.clone(),
            amps,
            contact,
        });
        Ok(())
    }
    fn new(b: &Board, t: &Stack, q: &Value, temp: &[f64]) -> Res<Self> {
        let mut a = Self::default();
        if let Some(tree) = q.get("tree") {
            string(tree, "basis")?;
            let mut z = tree.clone();
            z["detail"] = json!(true);
            let mut points = BTreeMap::new();
            let mut targets = BTreeMap::new();
            let mut observations = BTreeMap::new();
            let sample = |target: &str| -> Res<f64> {
                if q["spread"] == "area" {
                    Ok(t.contact(b, target)?
                        .iter()
                        .map(|(i, f)| temp[*i] * f)
                        .sum())
                } else {
                    Ok(temp[site(b, t, target)?])
                }
            };
            points.insert("input", (string(tree, "source")?, string(tree, "return")?));
            let stages = tree["stages"].as_array().ok_or_else(|| invalid("stages"))?;
            let loads = list(tree, "loads", 1024)?;
            for item in stages.iter().chain(loads) {
                let id = string(item, "id")?;
                let target = item["site"].as_str().unwrap_or(id);
                if item["external"] != true {
                    targets.insert(id.to_owned(), site(b, t, target)?);
                    observations.insert(id.to_owned(), sample(target)?);
                }
            }
            for s in z["stages"].as_array_mut().unwrap() {
                if let Some(v) = s["allocate"].as_object() {
                    let mut sensing = json!({});
                    for (target, terms) in v {
                        for item in terms.as_array().ok_or_else(|| invalid("loss allocation"))? {
                            let k = match item.as_str() {
                                Some("inductor") => "dcr_ohm",
                                Some("output_cap") => "esr_ohm",
                                Some("input_cap") => "cin_esr_ohm",
                                _ => continue,
                            };
                            sensing[k] = json!(t.amb + sample(target)?);
                        }
                    }
                    s["sensing_c"] = sensing;
                }
            }
            a.ledger = energy::tree(&z, &|id| {
                Ok(t.amb + observations.get(id).copied().unwrap_or_default())
            })?;
            a.targets = targets;
            for s in stages.iter().chain(loads) {
                let id = string(s, "id")?;
                let row = &a.ledger["items"][id];
                let parent = string(row, "parent")?;
                let (src, ground) = points[parent];
                let i = num(row, "input_a")?;
                let ret = string(s, "return")?;
                let n = string(s, "pin")?;
                if ir::port(b, n)?.net == ir::port(b, ret)?.net {
                    return Err(invalid("shorted load"));
                }
                if s.get("out_v").is_some() {
                    let op = string(s, "out")?;
                    if ir::port(b, op)?.net == ir::port(b, n)?.net
                        || ir::port(b, op)?.net == ir::port(b, ret)?.net
                    {
                        return Err(invalid("stage rail alias"));
                    }
                    points.insert(id, (op, ret));
                }
                a.path(b, id, src, n, i, rf::nonnegative(s, "contact_ohm")?)?;
                a.path(b, id, ret, ground, i, rf::nonnegative(s, "return_ohm")?)?;
                if let Some(seq) = s.get("through") {
                    for edge in seq
                        .as_array()
                        .filter(|a| a.len() <= 16)
                        .ok_or_else(|| invalid("intermediate conductors"))?
                    {
                        a.path(
                            b,
                            id,
                            edge[0].as_str().ok_or_else(|| invalid("via source"))?,
                            edge[1].as_str().ok_or_else(|| invalid("via target"))?,
                            i,
                            0.,
                        )?
                    }
                }
            }
        }
        if let Some(flows) = q.get("flows") {
            if !a.ledger.is_null() {
                return Err(invalid("use through on the powered path"));
            }
            for s in flows
                .as_array()
                .filter(|x| !x.is_empty() && x.len() <= 512)
                .ok_or_else(|| invalid("flows"))?
            {
                a.path(
                    b,
                    "",
                    string(s, "from")?,
                    string(s, "to")?,
                    pos(s, "amps")?,
                    rf::nonnegative(s, "contact_ohm")?,
                )?
            }
        }
        Ok(a)
    }
}
#[derive(Default)]
pub(in crate::physics) struct Coupler {
    key: String,
    meshes: Map<Mesh>,
    warm: Map<Vec<f64>>,
}
fn centroid(p: [Xy; 3]) -> Pt {
    Pt(
        ((p[0].x + p[1].x + p[2].x) / 3.).round() as i32,
        ((p[0].y + p[1].y + p[2].y) / 3.).round() as i32,
    )
}
#[derive(Default)]
struct Account {
    sharing: Vec<Value>,
    flux: Vec<Value>,
    sheet: f64,
    via: f64,
    contact: f64,
    peak: f64,
    avg: f64,
    residual: f64,
    kcl: f64,
    work: f64,
    hot: Value,
    barrels: Vec<Value>,
    ports: Vec<Value>,
    nets: Value,
    current: Vec<f64>,
    matched: usize,
    top: f64,
    top_at: Value,
}
struct Point<'a> {
    d: &'a Design,
    t: &'a Stack,
    m: &'a ir::Material,
    q: &'a Value,
    temp: &'a [f64],
}
impl Coupler {
    fn conduct(&mut self, p: &Point, w: &mut Work, heat: &mut [f64]) -> Res<Account> {
        let Point { d, t, m, q, temp } = *p;
        let b = &d.board;
        let mut a = Account::default();
        let h = pos(q, "h_um")?;
        if !(50.0..=20000.).contains(&h) {
            return Err(invalid("h_um"));
        }
        let mut seen = 0;
        let mut groups = BTreeMap::<String, Vec<(String, f64)>>::new();
        if q.get("contacts").is_some() {
            let mut used = BTreeSet::new();
            for z in list(q, "contacts", 64)? {
                let p = ir::port(b, string(z, "port")?)?;
                if !w
                    .links
                    .get(&p.net)
                    .is_some_and(|v| v.iter().any(|x| x.a == p.id || x.b == p.id))
                {
                    return Err(invalid("unused contact group"));
                }
                let mut nodes = vec![];
                for term in list(z, "pins", 128)? {
                    let site = ir::port(b, string(term, "id")?)?;
                    if site.net != p.net || !used.insert(site.id.clone()) {
                        return Err(invalid("cross-net or repeated terminal"));
                    }
                    nodes.push((site.id.clone(), pos(term, "ohm")?));
                }
                if !nodes.iter().any(|v| v.0 == p.id) {
                    return Err(invalid("group representative"));
                }
                groups.insert(p.id.clone(), nodes);
            }
        }
        for (net, flows) in &w.links {
            let mut pins = flows
                .iter()
                .flat_map(|x| [x.a.clone(), x.b.clone()])
                .collect::<BTreeSet<_>>();
            let sets = groups
                .iter()
                .filter(|(id, _)| pins.contains(*id))
                .collect::<Vec<_>>();
            for (_, a) in &sets {
                pins.extend(a.iter().map(|(k, _)| k.clone()))
            }
            if self
                .meshes
                .get(net)
                .is_none_or(|x| x.ports.keys().ne(pins.iter()))
            {
                self.warm.remove(net);
                let mesh = Mesh::build(d, net, &pins, h, 1., q)?;
                self.meshes.insert(net.clone(), mesh);
            } else {
                a.matched += 1
            }
            let mesh = &self.meshes[net];
            seen += mesh.nodes;
            if seen > 1_400_000 {
                return Err("E_LIMIT coupled mesh nodes".into());
            }
            let rho = |i: usize| {
                if q["fixed_rho"] == true {
                    m.resistivity(m.temp)
                } else {
                    m.resistivity(t.amb + temp[i])
                }
            };
            let dist = if q["spread"] == "area" {
                Some(
                    mesh.triangles
                        .iter()
                        .map(|z| t.triangle(z.p.map(|v| [v.x, v.y]), z.layer))
                        .collect::<Res<Vec<_>>>()?,
                )
            } else {
                None
            };
            let rh = mesh
                .triangles
                .iter()
                .enumerate()
                .map(|(i, z)| match &dist {
                    None => rho(t.id(centroid(z.p), z.layer)),
                    Some(d) => d[i]
                        .iter()
                        .map(|(j, f)| rho(*j).map(|x| x * f))
                        .sum::<Res<f64>>(),
                })
                .collect::<Res<Vec<_>>>()?;
            let mut barrels = mesh.barrels.clone();
            for (e, &(pt, l)) in barrels.iter_mut().zip(&mesh.vertical) {
                e.g /= 0.5 * (rho(t.id(pt, l - 1))? + rho(t.id(pt, l))?)
            }
            let reference = mesh.ports[&flows[0].a];
            let (mut sys, idle) = mesh.weighted(b, &|i| rh[i], &barrels, reference)?;
            let mut bonds = vec![];
            let mut injection = mesh.ports.clone();
            for (id, entries) in sets {
                let j = sys.rhs.len();
                sys.rhs.push(0.);
                sys.shunt.push(0.);
                sys.fixed.push(None);
                injection.insert(id.clone(), j);
                for (port, ohm) in entries {
                    let i = mesh.ports[port];
                    sys.edge(i, j, 1. / ohm);
                    bonds.push((id, port, i, j, *ohm));
                }
            }
            for x in flows {
                sys.rhs[injection[&x.a]] += x.amps;
                sys.rhs[injection[&x.b]] -= x.amps;
            }
            let total = sys.rhs.iter().sum::<f64>();
            if total.abs() > 1e-10 {
                return Err("E_BALANCE net injection".into());
            }
            let r = sys.solve_fem(
                self.warm
                    .get(net)
                    .filter(|x| x.len() == sys.rhs.len())
                    .map(Vec::as_slice),
                1e-10,
            )?;
            let mut kcl = -sys.rhs[reference];
            for e in &sys.edges {
                if e.a == reference || e.b == reference {
                    kcl -= e.g * (r.x[e.a] + r.x[e.b])
                }
            }
            a.residual = a.residual.max(r.error);
            a.kcl = a.kcl.max(kcl.abs());
            let mut watts = 0.;
            let mut cells = BTreeMap::<(usize, i32, i32), (f64, f64)>::new();
            for (index, (z, rho)) in mesh.triangles.iter().zip(rh).enumerate() {
                let v = z.ix.map(|j| r.x[j]);
                let u = sub(z.p[1], z.p[0]);
                let y = sub(z.p[2], z.p[0]);
                let det = cross(u, y).abs();
                let grad = ((v[1] - v[0]) * y.y - (v[2] - v[0]) * u.y)
                    .hypot((v[1] - v[0]) * y.x - (v[2] - v[0]) * u.x)
                    / det;
                let loss =
                    grad * grad * det * 0.5 * b.stack.copper[z.layer - 1].thickness as f64 * 1e-6
                        / rho;
                let pt = centroid(z.p);
                if let Some(d) = &dist {
                    for &(i, w) in &d[index] {
                        heat[i] += loss * w
                    }
                } else {
                    heat[t.id(pt, z.layer)] += loss
                }
                a.sheet += loss;
                watts += loss;
                let j = grad / rho;
                if q["flux"] == true
                    && q.get("flux_net").is_none_or(|k| k == net)
                    && a.flux.len() < count(q, "flux_limit", 100000, 350000)?
                {
                    a.flux.push(json!([
                        net,
                        z.layer,
                        pt.0,
                        pt.1,
                        j,
                        (v[0] + v[1] + v[2]) / 3.,
                        loss
                    ]));
                }
                let cell = cells
                    .entry((z.layer, pt.0 / 1000, pt.1 / 1000))
                    .or_default();
                cell.0 += det;
                cell.1 += det * j;
                if j > a.peak {
                    a.peak = j;
                    a.hot = json!([net, z.layer, pt.0, pt.1])
                }
            }
            for (area, j) in cells.values() {
                if *area >= 2e5 {
                    a.avg = a.avg.max(j / area)
                }
            }
            for (e, &(pt, l)) in barrels.iter().zip(&mesh.vertical) {
                let current = (r.x[e.a] - r.x[e.b]) * e.g;
                let loss = current * current / e.g;
                heat[t.id(pt, l - 1)] += loss * 0.5;
                heat[t.id(pt, l)] += loss * 0.5;
                a.current.push(current);
                a.via += loss;
                watts += loss;
                if current.abs() > a.top {
                    a.top = current.abs();
                    a.top_at = json!([net, pt.0, pt.1, l - 1, l])
                }
                if q["detail"] == true {
                    a.barrels
                        .push(json!([net, pt.0, pt.1, l - 1, l, current, loss]))
                }
            }
            for (id, port, i, j, ohm) in bonds {
                let current = (r.x[j] - r.x[i]) / ohm;
                let loss = current * current * ohm;
                a.current.push(current);
                heat[site(b, t, port)?] += loss;
                a.contact += loss;
                a.sharing.push(json!([id, port, current, loss]));
            }
            for x in flows {
                let drop = r.x[injection[&x.a]] - r.x[injection[&x.b]] + x.contact * x.amps;
                let loss = x.contact * x.amps * x.amps;
                if loss > 0. {
                    heat[site(b, t, &x.b)?] += loss;
                    a.contact += loss
                }
                a.work += drop * x.amps;
                *w.debit.entry(x.owner.clone()).or_default() += drop * x.amps;
                a.ports.push(json!([x.owner, x.a, x.b, x.amps, drop]));
            }
            a.nets[net] = json!({"stats":r.stats(),"inactive":idle,"w":watts,"triangles":mesh.triangles.len(),"barrels":mesh.barrels.len()});
            self.warm.insert(net.clone(), r.x);
        }
        if a.kcl > 1e-7 || a.residual > 1e-7 || (a.work - a.sheet - a.via - a.contact).abs() > 1e-7
        {
            return Err(format!(
                "E_BALANCE current {} work {}",
                a.kcl,
                a.work - a.sheet - a.via - a.contact
            ));
        }
        Ok(a)
    }

    pub(in crate::physics) fn run(&mut self, snap: &Snapshot, q: &Value, m: &ir::Material) -> V {
        let basis = string(q, "basis")?;
        let d = &snap.d;
        let b = &d.board;
        let t = Stack::build(d, q, m)?;
        if q.get("mission").is_some() {
            let mut phases = vec![];
            for z in list(q, "mission", 128)? {
                let mut watts = vec![0.; t.sys.rhs.len()];
                let mut seen = BTreeSet::new();
                for pair in list(z, "deposits", watts.len())? {
                    let (i, w): (usize, f64) =
                        serde_json::from_value(pair.clone()).map_err(|_| invalid("cell, watts"))?;
                    if i >= watts.len() || !seen.insert(i) || w < 0. {
                        return Err(invalid("thermal deposits"));
                    }
                    watts[i] = w;
                }
                if string(z, "map")? != map_key(snap, q, m)
                    || (watts.iter().sum::<f64>() - pos(z, "heat_w")?).abs() > 1e-8
                {
                    return Err("E_CONFLICT mission geometry or heat".into());
                }
                phases.push((pos(z, "seconds")?, watts));
            }
            let mut result = heat::transient(&t.sys, &t.capacity, t.amb, &phases, q)?;
            result["level"] = json!(3);
            result["basis"] = json!(basis);
            return Ok(result);
        }
        let key = hash(&format!(
            "{}|{}|{}|{}|{}|{}|{}",
            snap.code,
            crate::fab::routes(d),
            q["h_um"],
            q["port_diameter_um"],
            q["plating_um"],
            q["seed_um"],
            m.digest
        ));
        if key != self.key || q["cold"] == true {
            self.meshes.clear();
            self.warm.clear();
            self.key = key;
        }
        let mut temperature = vec![real(q, "initial_c", t.amb)? - t.amb; t.sys.rhs.len()];
        let mut last: Vec<f64> = vec![];
        let mut previous = 1e30;
        let mut last_w = 0.;
        let mut history = vec![];
        let mut damp = real(q, "damping", 1.)?;
        if damp <= 0. || damp > 1. {
            return Err(invalid("damping"));
        }
        let kt = positive(real(q, "tol_k", 0.005)?, "tol_k")?;
        let ia = positive(real(q, "tol_a", 1e-5)?, "tol_a")?;
        let max = count(q, "rounds", 16, 60)?;
        let mut last_result = Value::Null;
        for step in 0..max {
            let mut sys = t.sys.clone();
            let mut power = vec![0.; sys.rhs.len()];
            let mut w = Work::new(b, &t, q, &temperature)?;
            let p = Point {
                d,
                t: &t,
                m,
                q,
                temp: &temperature,
            };
            let a = self.conduct(&p, &mut w, &mut power)?;
            let mapped = power.iter().sum::<f64>();
            let conductor = a.sheet + a.via + a.contact;
            let mismatch = (mapped - conductor).abs();
            if mismatch > 1e-10 * conductor.max(1.) {
                return Err("E_BALANCE Joule transfer".into());
            }
            let mut external = 0.;
            let mut ranked = Map::<f64>::new();
            let mut worst = 0f64;
            let mut worst_pin = String::new();
            if d.work.physical.is_some() && q.get("tree").is_none() {
                for z in &a.ports {
                    let drop = z[4].as_f64().ok_or("E_PORT drop")?.abs();
                    if drop > worst {
                        worst = drop;
                        worst_pin = format!("{} -> {}", z[1], z[2]);
                    }
                }
            }
            if let Some(tree) = q.get("tree") {
                for s in tree["stages"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .chain(tree["loads"].as_array().unwrap())
                {
                    let id = string(s, "id")?;
                    let row = &mut w.ledger["items"][id];
                    let i = num(row, "input_a")?;
                    let cost = w.debit[id];
                    let drop = if i > 0. { cost / i } else { 0. };
                    let volts = num(row, "in_v")? - drop;
                    if volts <= 0.
                        || volts < num_or_zero(s, "out_v")? + rf::nonnegative(s, "dropout_v")?
                    {
                        return Err(format!("E_RANGE insufficient terminal voltage {id}"));
                    }
                    row["terminal_v"] = json!(volts);
                    row["drop_v"] = json!(drop);
                    if drop > worst {
                        worst = drop;
                        worst_pin = id.into()
                    }
                    if s["external"] == true {
                        external += num(row, "external_w")? - cost;
                        row["delivered_w"] = json!(volts * i);
                        continue;
                    }
                    let remote = rf::nonnegative(s, "external_fraction")?;
                    if remote > 1. {
                        return Err(invalid("external_fraction"));
                    }
                    external += (num(row, "loss_w")? - cost) * remote;
                    let mut local = (num(row, "loss_w")? - cost) * (1. - remote);
                    if local < -1e-10 {
                        return Err(format!("E_BALANCE stage loss insufficient {id}"));
                    }
                    if let Some(alloc) = s.get("allocate") {
                        let mut used = BTreeSet::new();
                        for (target, keys) in alloc
                            .as_object()
                            .ok_or_else(|| invalid("loss allocation"))?
                        {
                            for k in keys.as_array().ok_or_else(|| invalid("term names"))? {
                                let name = k.as_str().ok_or_else(|| invalid("term"))?;
                                if !used.insert(name) {
                                    return Err(invalid("duplicate term"));
                                }
                                let watts = num(&row["state"]["terms_w"], name)?;
                                local -= watts;
                                sys.rhs[site(b, &t, target)?] += watts;
                                *ranked.entry(target.clone()).or_default() += watts;
                            }
                        }
                        if local < -1e-10 {
                            return Err(invalid("overallocated losses"));
                        }
                    }
                    if let Some(pair) = s.get("share") {
                        let (target, f): (String, f64) = serde_json::from_value(pair.clone())
                            .map_err(|_| invalid("thermal split"))?;
                        if !(0.0..=1.0).contains(&f) {
                            return Err(invalid("share"));
                        }
                        sys.rhs[site(b, &t, &target)?] += local * f;
                        *ranked.entry(target).or_default() += local * f;
                        local *= 1. - f;
                    }
                    row["local_w"] = json!(local);
                    sys.rhs[w.targets[id]] += local;
                    *ranked
                        .entry(s["site"].as_str().unwrap_or(id).to_owned())
                        .or_default() += local;
                }
                let budget = num(&w.ledger["metrics"], "input_w")?;
                let accounted = sys.rhs.iter().sum::<f64>() - t.sys.rhs.iter().sum::<f64>()
                    + external
                    + conductor;
                if (budget - accounted).abs() > 1e-7 {
                    return Err("E_BALANCE routed power".into());
                }
                w.ledger["routed"] = json!({"external_w":external,"internal_w":budget-external-conductor,"balance_w":budget-accounted,"wire_w":conductor});
            }
            let mut ledger = json!({});
            if let Some(parts) = q.get("switching") {
                for (id, v) in parts.as_object().ok_or("E_SWITCH")? {
                    let local = t
                        .contact(b, id)?
                        .iter()
                        .map(|(i, w)| temperature[*i] * w)
                        .sum::<f64>();
                    let loss = copper::switches::local(v, t.amb + local)?;
                    let watts = num(&loss, "local_w")?;
                    if ranked.insert(id.clone(), watts).is_some() {
                        return Err(invalid("duplicate switch"));
                    }
                    sys.rhs[site(b, &t, id)?] += watts;
                    ledger[id] = loss;
                }
            }
            if let Some(parts) = q.get("devices") {
                for (id, z) in parts.as_object().ok_or_else(|| invalid("devices"))? {
                    if ranked.contains_key(id) || q["watts"].get(id).is_some() {
                        return Err(invalid("duplicate source"));
                    }
                    let i = site(b, &t, id)?;
                    string(z, "basis")?;
                    let local_temp = if q["spread"] == "area" {
                        t.contact(b, id)?
                            .iter()
                            .map(|(j, f)| temperature[*j] * f)
                            .sum()
                    } else {
                        temperature[i]
                    };
                    let v = energy::loss(z, t.amb + local_temp)?;
                    let watts = num(&v["metrics"], "loss_w")?;
                    sys.rhs[i] += watts;
                    ranked.insert(id.clone(), watts);
                }
            }
            if let Some(items) = q["watts"].as_object() {
                for (id, v) in items {
                    if ranked.insert(id.clone(), v.as_f64().unwrap()).is_some() {
                        return Err(invalid("duplicate heat"));
                    }
                }
            }
            if q["spread"] == "area" {
                for (id, &amount) in &ranked {
                    if amount == 0. {
                        continue;
                    }
                    sys.rhs[site(b, &t, id)?] -= amount;
                    for (i, w) in t.contact(b, id)? {
                        sys.rhs[i] += amount * w
                    }
                }
            }
            if q["spread"] == "pads" {
                for (id, &amount) in &ranked {
                    let pads = b
                        .pads
                        .iter()
                        .filter(|p| p.id.split_once('.').is_some_and(|(r, _)| r == id))
                        .collect::<Vec<_>>();
                    if !pads.is_empty() {
                        let total = pads
                            .iter()
                            .map(|p| p.size.0 as f64 * p.size.1 as f64)
                            .sum::<f64>();
                        sys.rhs[site(b, &t, id)?] -= amount;
                        for pin in pads {
                            sys.rhs[t.id(pin.at, pin.face.max(1))] +=
                                amount * (pin.size.0 as f64 * pin.size.1 as f64) / total
                        }
                    }
                }
                for a in &mut sys.rhs {
                    if a.abs() < 1e-15 {
                        *a = 0.
                    }
                }
            }
            let devices = sys.rhs.iter().sum::<f64>();
            for (v, add) in sys.rhs.iter_mut().zip(&power) {
                *v += add
            }
            let total = positive(sys.rhs.iter().sum(), "heat")?;
            let solved = sys.solve(Some(&temperature), 1e-10, 8000)?;
            let next = &solved.x;
            let mut env = 0.;
            for (i, &v) in next.iter().enumerate() {
                env += if sys.fixed[i].is_some() {
                    sys.rhs[i]
                } else {
                    v * sys.shunt[i]
                }
            }
            for e in &sys.edges {
                if sys.fixed[e.a].is_some() {
                    env += e.g * (next[e.b] - next[e.a])
                }
                if sys.fixed[e.b].is_some() {
                    env += e.g * (next[e.a] - next[e.b])
                }
            }
            if (total - env).abs() > 1e-6 {
                return Err(format!("E_BALANCE heat {}", total - env));
            }
            let dt = heat::diff(next, &temperature);
            let di = heat::diff(&a.current, &last);
            if dt > 500. || !dt.is_finite() {
                return Err("E_CONVERGE outside thermal model, check feedback, no physical instability inference".into());
            }
            let dw = (total - last_w).abs();
            let ok =
                step > 0 && dt < kt && di < ia && dw < positive(real(q, "tol_w", 1e-5)?, "tol_w")?;
            last_w = total;
            history.push(json!({"delta_w":dw,"delta_k":dt,"delta_a":if step>0{Some(di)}else{None},"conductor_w":conductor,"devices_w":devices,"damping":damp,"reused":a.matched}));
            if ok || step + 1 == max || q["one_way"] == true {
                let (i, rise) = next
                    .iter()
                    .enumerate()
                    .max_by(|a, b| a.1.total_cmp(b.1))
                    .unwrap();
                let mut out = json!({"level":3,"status":if ok||q["one_way"]==true{"computed"}else{"unconverged"},"metrics":{"max_c":rise+t.amb,"rise_k":rise,"devices_w":devices,"external_w":external,"sheet_w":a.sheet,"barrel_w":a.via,"contact_w":a.contact,"heat_w":total,"max_drop_v":worst,"peak_a_mm2":a.peak,"mean_peak_a_mm2":a.avg,"peak_barrel_a":a.top},"critical":{"temperature":t.loc(i),"density":a.hot,"barrel":a.top_at,"drop":worst_pin,"source":ranked.iter().max_by(|a,b|a.1.total_cmp(b.1))},"numeric":{"rounds":step+1,"converged":ok,"delta_w":dw,"delta_k":dt,"delta_a":di,"residual_a":a.residual,"kcl_a":a.kcl,"electrical_w":(a.work-conductor).abs(),"mapping_w":mismatch,"thermal_w":(total-env).abs(),"residual_w":solved.error,"cells":next.len(),"reuse":a.matched},"basis":basis,"junction_c":null,"scope":"DC P1 copper, centroid transfer and half-barrel ends; lumped layer cells, package paths unknown, check mesh separately","fixed_rho":q["fixed_rho"]==true,"one_way":q["one_way"]==true});
                if q["spread"] == "area" {
                    let target = q["observe"].as_str().or_else(|| {
                        ranked
                            .iter()
                            .max_by(|a, b| a.1.total_cmp(b.1))
                            .map(|v| v.0.as_str())
                    });
                    if let Some(id) = target {
                        out["observation"] = t.readback(
                            b,
                            id,
                            positive(real(q, "side_um", 2000.)?, "side_um")?,
                            next,
                        )?
                    }
                    out["scope"] = json!(
                        "Conservative P1 loss overlap, area-weighted isoflux pad contacts, half-barrel end heating, layered sheet. Finite raster; package and junction unknown"
                    );
                    if q["integrate"] == "polygon" {
                        out["scope"] = json!(
                            "Conservative polygon area and face intersection, isoflux contacts, P1 heat. No junction model"
                        );
                    }
                    out["copper_faces"] = json!(q["copper_faces"] == true);
                }
                if q["detail"] == true {
                    out["temperature_c"] = json!(
                        ranked
                            .keys()
                            .map(|id| Ok((id, t.amb + next[site(b, &t, id)?])))
                            .collect::<Res<BTreeMap<_, _>>>()?
                    );
                    out["loss_w"] = json!(ranked);
                    if q.get("switching").is_some() {
                        out["switches"] = ledger;
                    }
                    out["history"] = json!(history);
                    out["barrels"] = json!(a.barrels);
                    if !a.sharing.is_empty() {
                        out["sharing"] = json!(a.sharing);
                    }
                    out["paths"] = json!(a.ports);
                    out["tree"] = w.ledger;
                    out["nets"] = a.nets;
                    out["thermal"] = solved.stats();
                }
                if q["deposits"] == true {
                    out["snapshot"] = json!({"map":map_key(snap,q,m),"heat_w":total,"deposits":sys.rhs.iter().enumerate().filter(|(_,v)|**v!=0.).collect::<Vec<_>>()});
                    out["probe"] = json!(i);
                }
                if q["flux"] == true {
                    out["flux"] = json!(a.flux);
                }
                if q["matrix"] == true {
                    out["system"] = sys.export();
                    out["capacity_j_k"] = json!(t.capacity)
                }
                if q["field"] == true {
                    let select = region(q, b)?;
                    out["field"] = json!(
                        next.iter()
                            .enumerate()
                            .filter_map(|(i, v)| {
                                let loc = t.loc(i);
                                select(Pt(loc[0] as i32, loc[1] as i32), loc[2]).then_some((
                                    loc,
                                    t.amb + v,
                                    sys.rhs[i],
                                    power[i],
                                ))
                            })
                            .skip(q["offset"].as_u64().unwrap_or(0) as usize)
                            .take(count(q, "limit", 50000, 300000)?)
                            .collect::<Vec<_>>()
                    )
                }
                if q.get("schedule").is_some() {
                    let mut seq = vec![];
                    for event in list(q, "schedule", 512)? {
                        num(event, "scale")?;
                        let a = rf::nonnegative(event, "scale")?;
                        let b = real(event, "current_scale", a)?;
                        if b < 0. {
                            return Err(invalid("current_scale"));
                        }
                        let mut rhs = sys.rhs.clone();
                        for (i, y) in rhs.iter_mut().enumerate() {
                            *y = (*y - power[i]) * a + power[i] * b * b;
                        }
                        seq.push((pos(event, "seconds")?, rhs));
                    }
                    let mut tq = q.clone();
                    tq["probe_index"] = json!(i);
                    out["transient"] = heat::transient(&sys, &t.capacity, t.amb, &seq, &tq)?;
                    if out["transient"]["status"] != "computed" {
                        out["status"] = json!("unconverged")
                    }
                }
                last_result = out;
                break;
            }
            if dt > previous {
                damp = (0.5 * damp).max(0.1)
            }
            previous = dt;
            for (x, y) in temperature.iter_mut().zip(next) {
                *x += damp * (y - *x)
            }
            last = a.current;
        }
        Ok(last_result)
    }
}
fn map_key(snap: &Snapshot, q: &Value, m: &ir::Material) -> String {
    hash(&format!(
        "{}|{}|{}|{}|{}|{}",
        snap.code,
        crate::fab::routes(&snap.d),
        if q.get("refine").is_none()
            && q.get("thermal_nodes").is_none()
            && q["spread"] != "area"
            && q["copper_faces"] != true
            && q.get("fr4_cross_w_mk").is_none()
        {
            q["thermal_um"].clone()
        } else {
            json!([
                q["thermal_um"],
                q["refine"],
                q["spread"],
                q["copper_faces"],
                if q.get("thermal_nodes").is_some() {
                    json!([q["fr4_cross_w_mk"], q["thermal_nodes"]])
                } else {
                    q["fr4_cross_w_mk"].clone()
                }
            ])
        },
        if q["integrate"] == "polygon" {
            json!(["polygon", q["raster_um"], q["arc_density"]])
        } else {
            q["raster_um"].clone()
        },
        q["plating_um"],
        m.digest
    ))
}
fn num_or_zero(v: &Value, key: &str) -> Res<f64> {
    real(v, key, 0.)
}
