//! Rebind loaded RC candidates to routed copper, including their reference net.
//! Keep low-value wire currents as independent MNA unknowns for numerical scaling.
use super::*;
use crate::electric::matrix::{Factor, G, Matrix, Z, at};

const PORTS: [(&str, &str); 3] = [("TP_IN.1", "IN"), ("TP_OUT.1", "OUT"), ("TP_GND.1", "GND")];
type Key = (Pt, Layer);

#[derive(Clone, Copy)]
struct Range {
    lo: f64,
    hi: f64,
}
impl Range {
    fn read(q: &Value, lo: &str, hi: &str) -> Res<Self> {
        let r = Self {
            lo: num(q, lo)?,
            hi: pos(q, hi)?,
        };
        if r.lo < 0. || r.lo >= r.hi {
            return Err(invalid("feedback interval"));
        }
        Ok(r)
    }
    fn bound(self, value: f64) -> f64 {
        (value - self.lo).min(self.hi - value) / (self.hi - self.lo)
    }
}
fn fields(q: &Value, allowed: &[&str]) -> Res<()> {
    for k in q
        .as_object()
        .ok_or_else(|| invalid("feedback object"))?
        .keys()
    {
        if !allowed.contains(&k.as_str()) {
            return Err(format!("E_FIELD feedback.{k}"));
        }
    }
    Ok(())
}

struct Link {
    a: usize,
    b: usize,
    ohm: f64,
}

struct Graph {
    labels: Vec<String>,
    pads: BTreeMap<String, usize>,
    returns: Vec<usize>,
    copper: Vec<Link>,
    geometry: Vec<Value>,
}
impl Graph {
    fn name(&self, k: usize) -> &str {
        if k == G { "0" } else { &self.labels[k] }
    }
    fn extract(s: &Snapshot, f: &Value, material: &ir::Material) -> Res<Self> {
        let board = &s.d.board;
        let mut graph = Self {
            labels: vec!["IN".into(), "OUT".into()],
            pads: BTreeMap::new(),
            returns: vec![],
            copper: vec![],
            geometry: vec![],
        };
        for (net, ix) in &board.nets {
            if ix.len() < 2 {
                return Err(format!("E_MISSING second terminal {net}"));
            }
            let mut ids = Vec::new();
            let mut terminals = BTreeMap::<Key, String>::new();
            for &index in ix {
                let p = board.pads.get(index).ok_or("E_NODE missing pad")?;
                if p.net != *net || (p.drill == 0 && p.face != 1) {
                    return Err(format!("E_UNSUPPORTED reference or face {}", p.id));
                }
                let key = (p.entry(board.rules.grid), 1);
                if terminals.insert(key, p.id.clone()).is_some() {
                    return Err(format!("E_CONFLICT duplicate pad entry {net}"));
                }
                ids.push(&p.id);
            }
            // Probe only to construct and connectivity-check the complete split graph.
            // Probe currents, loads and voltages never enter the operating circuit.
            let mut query = json!({"from":ids[0],"net":net,"temp_c":material.temp,
                "rho20":material.rho,"alpha":material.alpha,"material":"copper",
                "loads":{(ids[1]):1.0},"detail":true});
            if let Some(v) = f.get("plating_um") {
                query["plating_um"] = v.clone();
            }
            crate::job::spend("simulations")?;
            let r = crate::electric::pcb::extract(&s.d, &query)?;
            let mut nodes = BTreeMap::<Key, usize>::new();
            for row in list(&r, "branches", 2048)? {
                let mut key = |index: usize| -> Res<usize> {
                    let (pt, layer) = if let Some(pt) = row.get("at_um") {
                        (pt, &row["layers"][index])
                    } else {
                        (&row[["a_um", "b_um"][index]], &row["layer"])
                    };
                    let point: Pt = serde_json::from_value(pt.clone())
                        .map_err(|_| invalid("copper endpoint"))?;
                    let key = (point, layer.as_u64().ok_or("E_NODE copper layer")? as usize);
                    if let Some(&n) = nodes.get(&key) {
                        return Ok(n);
                    }
                    let pad = terminals.get(&key);
                    let n = match pad.map(String::as_str) {
                        Some("TP_IN.1") => 0,
                        Some("TP_OUT.1") => 1,
                        Some("TP_GND.1") => G,
                        _ => {
                            let n = graph.labels.len();
                            graph.labels.push(format!("P{n}"));
                            n
                        }
                    };
                    if let Some(id) = pad {
                        graph.pads.insert(id.clone(), n);
                    }
                    if net == "GND" {
                        graph.returns.push(n)
                    }
                    nodes.insert(key, n);
                    Ok(n)
                };
                let (a, b) = (key(0)?, key(1)?);
                let ohm = pos(row, "ohm")?;
                if a == b || graph.copper.len() >= 2048 {
                    return Err("E_LIMIT invalid copper section or >2048 sections".into());
                }
                let mut geo = row.clone();
                let obj = geo.as_object_mut().ok_or("E_NODE section")?;
                obj.remove("loss_w");
                obj.remove("i_a");
                geo["net"] = json!(net);
                geo["ref"] = json!(format!("RCU{}", graph.copper.len()));
                graph.geometry.push(geo);
                graph.copper.push(Link { a, b, ohm });
            }
            if terminals.keys().any(|k| !nodes.contains_key(k)) {
                return Err(format!("E_NODE missing copper at {net}"));
            }
        }
        Ok(graph)
    }
}

struct Device {
    a: usize,
    b: usize,
    nominal: f64,
    tolerance: f64,
    watts: Option<f64>,
    volts: f64,
}
impl Device {
    fn value(&self, index: usize, corner: usize) -> f64 {
        let sign = if corner == 0 {
            0.
        } else if ((corner - 1) >> index) & 1 == 0 {
            -1.
        } else {
            1.
        };
        self.nominal * (1. + sign * self.tolerance)
    }
}

struct Circuit {
    graph: Graph,
    devices: Vec<Device>,
    eir: Value,
    rs: f64,
    rl: f64,
    peak: f64,
}
impl Circuit {
    fn bind(s: &Snapshot, c: &Value, q: &Value, graph: Graph) -> Res<Self> {
        let board = &s.d.board;
        let rs = pos(q, "source_ohm")?;
        let rl = pos(q, "load_ohm")?;
        let peak = pos(q, "source_peak_v")?;
        let parts = list(c, "parts", 4)?;
        let pool = list(c, "pool", 16)?;
        let mut eir = list(&c["eir"], "parts", 7)?.clone();
        let fixture = [
            json!(["VS","V","DRIVE","0",1,{"ac":1}]),
            json!(["RS", "R", "DRIVE", "IN", rs]),
            json!(["RL", "R", "OUT", "0", rl]),
        ];
        if parts.len() + 3 != eir.len()
            || !eir.starts_with(&fixture)
            || parts.len() + 3 != board.parts.len()
            || 2 * parts.len() + 3 != board.pads.len()
            || graph.pads.len() != board.pads.len()
        {
            return Err("E_CONFLICT RC fixture or pad coverage".into());
        }
        for (id, net) in PORTS {
            if board.pad(id)?.net != net {
                return Err(format!("E_CONFLICT port {id}"));
            }
        }
        let mut used = BTreeSet::new();
        let mut devices = Vec::new();
        for (part, edge) in parts.iter().zip(&mut eir[3..]) {
            let id = string(part, "ref")?;
            let mpn = string(part, "mpn")?;
            let mut stock = pool.iter().filter(|sku| sku["mpn"] == mpn);
            let sku = stock.next().ok_or_else(|| format!("E_MISSING SKU {mpn}"))?;
            let profile = string(sku, "profile")?;
            let mounted = board
                .parts
                .iter()
                .find(|p| p.id == id)
                .ok_or("E_NODE missing RC part")?;
            if stock.next().is_some()
                || mounted.value != mpn
                || mounted.kind != format!("Sel_{profile}")
                || !used.insert(id)
            {
                return Err(format!("E_CONFLICT mounted part {id}"));
            }
            let watts = if sku["rated_w"].is_null() {
                None
            } else {
                Some(pos(sku, "rated_w")?)
            };
            let kind = if watts.is_some() { "R" } else { "C" };
            let nominal = pos(sku, "value")?;
            let tolerance = num(sku, "tolerance_pct")? / 100.;
            let volts = pos(sku, "rated_v")?;
            let pins = list(part, "pins", 2)?;
            if pins.len() != 2 || pins[0] == pins[1] || !(0.0..1.0).contains(&tolerance) {
                return Err(format!("E_CONFLICT RC pins or tolerance {id}"));
            }
            let pin = |k: usize| -> Res<(usize, String)> {
                let p = format!("{id}.{}", k + 1);
                let pad = board.pad(&p)?;
                if pad.net != pins[k] {
                    return Err(format!("E_CONFLICT RC binding {p}"));
                }
                let n = *graph.pads.get(&p).ok_or("E_NODE RC pad")?;
                Ok((
                    n,
                    if pad.net == "GND" {
                        "0".into()
                    } else {
                        pad.net.clone()
                    },
                ))
            };
            let (a, from) = pin(0)?;
            let (b, to) = pin(1)?;
            if *edge != json!([id, kind, from, to, nominal]) {
                return Err(format!("E_CONFLICT RC EIR {id}"));
            }
            edge[2] = json!(graph.name(a));
            edge[3] = json!(graph.name(b));
            devices.push(Device {
                a,
                b,
                nominal,
                tolerance,
                watts,
                volts,
            });
        }
        for (r, row) in graph.copper.iter().zip(&graph.geometry) {
            eir.push(json!([
                row["ref"],
                "R",
                graph.name(r.a),
                graph.name(r.b),
                r.ohm
            ]));
        }
        Ok(Self {
            graph,
            devices,
            eir: json!({"parts":eir}),
            rs,
            rl,
            peak,
        })
    }

    fn open_at_dc(&self) -> bool {
        let mut edges = vec![Vec::new(); self.graph.labels.len()];
        let mut connect = |a: usize, b: usize| {
            if a != G {
                edges[a].push(b)
            }
            if b != G {
                edges[b].push(a)
            }
        };
        for r in &self.graph.copper {
            connect(r.a, r.b)
        }
        for d in &self.devices {
            if d.watts.is_some() {
                connect(d.a, d.b)
            }
        }
        let mut todo = vec![0];
        let mut seen = BTreeSet::new();
        while let Some(n) = todo.pop() {
            if n == 1 || n == G {
                return false;
            }
            if seen.insert(n) {
                todo.extend(&edges[n])
            }
        }
        true
    }

    fn sweep(&self, c: &Value, q: &Value, zin: Option<Range>) -> Res<Value> {
        let n = self.graph.labels.len();
        let mut labels = self.graph.labels.clone();
        labels.extend((0..self.graph.copper.len()).map(|k| format!("Icu{k}")));
        let mut m = Matrix::new(labels.len());
        let mut factor = Factor::default();
        let mut points = vec![];
        let mut failures = BTreeSet::new();
        let mut margin = 1.0_f64;
        let mut stress = 0.0_f64;
        let mut residual = 0.0_f64;
        let mut loss = 0.0_f64;
        let mut ground = 0.0_f64;
        let corners = 1 << self.devices.len();
        let open_dc = self.open_at_dc();
        let targets = list(q, "targets", 16)?;
        let ideal = list(c, "gain", 16)?;
        if ideal.len() != targets.len() {
            return Err(invalid("gain reference"));
        }
        for (target, ideal_gain) in targets.iter().zip(ideal) {
            let hz = num(target, "hz")?;
            if hz < 0. {
                return Err(invalid("hz"));
            }
            let ideal_gain = ideal_gain.as_f64().ok_or_else(|| invalid("gain"))?;
            let bounds = Range::read(target, "min_gain", "max_gain")?;
            let scale = self.peak.powi(2) * if hz == 0. { 1. } else { 0.5 };
            let open = hz == 0. && open_dc;
            let mut row = json!({"hz":hz,"ideal_gain":ideal_gain,"zin_open":open});
            let mut gmin = f64::INFINITY;
            let mut gmax = 0.0_f64;
            let mut zmin = f64::INFINITY;
            let mut zmax = 0.0_f64;
            let mut local = 1.0_f64;
            for corner in 0..=corners {
                crate::job::spend("simulations")?;
                m.zero();
                m.add(0, 0, Z(1. / self.rs, 0.));
                m.rhs(0, Z(1. / self.rs, 0.));
                m.add(1, 1, Z(1. / self.rl, 0.));
                for (k, d) in self.devices.iter().enumerate() {
                    let value = d.value(k, corner);
                    let y = if d.watts.is_some() {
                        Z(1. / value, 0.)
                    } else {
                        Z(0., 2. * PI * hz * value)
                    };
                    m.link(d.a, d.b, y);
                }
                // Each copper section stamps Va - Vb = R I. Avoid subtracting two
                // large nodal conductance terms at high-impedance signal ports.
                for (k, r) in self.graph.copper.iter().enumerate() {
                    let j = n + k;
                    m.add(r.a, j, Z::ONE);
                    m.add(r.b, j, -Z::ONE);
                    m.add(j, r.a, Z::ONE);
                    m.add(j, r.b, -Z::ONE);
                    m.add(j, j, Z(-r.ohm, 0.));
                }
                let x = factor.solve(&m, &labels)?.0;
                residual = residual.max(m.residual(&x, n)?.2);
                let gain = x[1].abs();
                gmin = gmin.min(gain);
                gmax = gmax.max(gain);
                local = local.min(bounds.bound(gain));
                if bounds.bound(gain) < 0. {
                    failures.insert("gain");
                }
                let mut input_current = Z::default();
                let mut copper_loss = 0.;
                for (k, r) in self.graph.copper.iter().enumerate() {
                    let i = x[n + k];
                    if r.a == 0 {
                        input_current = input_current + i;
                    }
                    if r.b == 0 {
                        input_current = input_current - i;
                    }
                    copper_loss += i.abs().powi(2) * scale * r.ohm;
                }
                loss = loss.max(copper_loss);
                for &i in &self.graph.returns {
                    ground = ground.max(at(&x, i).abs() * self.peak);
                }
                if (x[0] + input_current * Z(self.rs, 0.) - Z::ONE).abs() > 1e-8 {
                    return Err("E_RESIDUAL input port KVL".into());
                }
                let z = if open {
                    None
                } else {
                    Some(positive(
                        x[0].abs() / input_current.abs(),
                        "input impedance",
                    )?)
                };
                if let Some(z) = z {
                    zmin = zmin.min(z);
                    zmax = zmax.max(z);
                }
                if let Some(range) = zin {
                    let score = z.map_or(-1., |v| range.bound(v));
                    local = local.min(score);
                    if score < 0. {
                        failures.insert("zin_ohm");
                    }
                }
                if corner == 0 {
                    row["gain"] = json!(gain);
                    row["delta_gain"] = json!(gain - ideal_gain);
                    row["zin_ohm"] = json!(z);
                }
                for (k, d) in self.devices.iter().enumerate() {
                    let drop = (at(&x, d.a) - at(&x, d.b)).abs();
                    let peak = drop * self.peak;
                    stress = stress.max(peak / d.volts);
                    if peak > d.volts {
                        failures.insert("peak_voltage");
                    }
                    if let Some(w) = d.watts {
                        let power = drop * drop * scale / d.value(k, corner);
                        stress = stress.max(power / w);
                        if power > w {
                            failures.insert("mean_power");
                        }
                    }
                }
            }
            row["gain_range"] = json!([gmin, gmax]);
            row["zin_range"] = json!((!open).then_some([zmin, zmax]));
            row["margin_fraction"] = json!(local);
            margin = margin.min(local);
            points.push(row);
        }
        margin = margin.min(1. - stress);
        if [margin, stress, residual, loss, ground]
            .iter()
            .any(|v| !v.is_finite())
        {
            return Err("E_NUMERIC nonfinite feedback".into());
        }
        let ok = failures.is_empty();
        Ok(
            json!({"ok":ok,"status":if ok {"pass"}else{"fail"},"level":2,
            "points":points,"failures":failures,"margin_fraction":margin,"max_rating_fraction":stress,
            "max_copper_loss_w":loss,"max_ground_offset_v":ground,"residual_relative":residual,
            "corners":corners,"solves":(corners+1)*targets.len(),"sections":self.graph.copper.len(),
            "risk":"unknown","qualified":false,"measured":false,
            "scope":"Loaded RC, gains from DRIVE; Zin at TP_IN excluding RS. Centerline R, top pad entries, TP_GND reference. No planes, pad spreading, edge-only contacts, copper L/C, skin, bias, derating, SI or bench data."}),
        )
    }
}

pub(crate) fn evaluate(s: &Snapshot, circuit: &Value, input: &Value) -> Res<Value> {
    let f = &input["feedback"];
    fields(f, &["temp_c", "plating_um", "zin_ohm", "library"])?;
    num(f, "temp_c")?;
    if f.get("plating_um").is_some() {
        pos(f, "plating_um")?;
    }
    let zin = if let Some(z) = f.get("zin_ohm") {
        fields(z, &["min", "max"])?;
        Some(Range::read(z, "min", "max")?)
    } else {
        None
    };
    let material = ir::Material::load(f)?;
    let graph = Graph::extract(s, f, &material)?;
    let board = Circuit::bind(s, circuit, input, graph)?;
    let mut result = board.sweep(circuit, input, zin)?;
    result["trace"] = json!({"material_sha256":material.digest,"temp_c":material.temp,"rho_ohm_m":material.resistivity(material.temp)?,
        "source_sha256":hash(&s.code),"routes_sha256":hash(&crate::fab::routes(&s.d)),
        "eir_sha256":hash(&board.eir.to_string()),"pool_sha256":hash(&circuit["pool"].to_string()),
        "conditions_sha256":hash(&input.to_string()),"probe_solves":s.d.board.nets.len()});
    if input["detail"] == true {
        let mut bindings = json!({});
        for (id, &n) in &board.graph.pads {
            let pad = s.d.board.pad(id)?;
            bindings[id] = json!({"node":board.graph.name(n),"net":pad.net,"entry_um":pad.entry(s.d.board.rules.grid),"layer":1});
        }
        result["bindings"] = bindings;
        result["eir"] = board.eir;
        result["branches"] = Value::Array(board.graph.geometry);
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn divider() -> (Snapshot, Value, Value) {
        let mut query = json!({"op":"passive_synthesize","detail":true,"source_ohm":50,"load_ohm":10000,
            "source_peak_v":1.0,"max_parts":2,"width":"28mm","height":"20mm",
            "pool":[{"package":"R0805","value":"1k"}],
            "targets":[{"hz":0,"min_gain":0.45,"max_gain":0.50}]});
        let data = crate::physics::copper::pulse::run(&query).unwrap();
        let mut c = data["candidates"][0].clone();
        c["pool"] = data["pool"].clone();
        let s = Snapshot::build(c["text"].as_str().unwrap().to_owned(), None).unwrap();
        query["feedback"] = json!({"temp_c":25,"plating_um":20,"zin_ohm":{"min":1800,"max":2000}});
        (s, c, query)
    }

    #[test]
    fn ground_is_a_physical_return_and_eir_replays() {
        let (s, c, q) = divider();
        let out = evaluate(&s, &c, &q).unwrap();
        assert_eq!(out["ok"], true, "{out}");
        let p = &out["points"][0];
        assert!(p["delta_gain"].as_f64().unwrap().abs() > 1e-12);
        assert!(out["max_ground_offset_v"].as_f64().unwrap() > 0.);
        let gnd = &out["bindings"];
        assert_eq!(gnd["TP_GND.1"]["node"], "0");
        assert_ne!(gnd["R2.2"]["node"], "0");
        assert_eq!(gnd["R2.2"]["net"], "GND");
        let dc = crate::electric::run(&out["eir"], &json!({"op":"dc","select":["v:OUT","v:IN"]}))
            .unwrap();
        let v = num(&dc["metrics"], "v:IN").unwrap();
        assert!((num(&dc["metrics"], "v:OUT").unwrap() - num(p, "gain").unwrap()).abs() < 1e-8);
        assert!((v * 50. / (1. - v) - num(p, "zin_ohm").unwrap()).abs() < 1e-4);
        assert_eq!(out["corners"], 4);
    }

    #[test]
    fn hard_limit_and_unverifiable_binding_are_distinct() {
        let (mut s, c, mut q) = divider();
        q["feedback"]["zin_ohm"]["max"] = json!(1850.);
        let r = evaluate(&s, &c, &q).unwrap();
        assert_eq!(r["ok"], false);
        assert_eq!(r["failures"], json!(["zin_ohm"]));
        let mut shifted = c.clone();
        shifted["eir"]["parts"][3][2] = json!("OUT");
        assert!(
            evaluate(&s, &shifted, &q)
                .unwrap_err()
                .contains("E_CONFLICT")
        );
        let mut wrong = c.clone();
        wrong["pool"][0]["mpn"] = json!("unknown");
        assert!(evaluate(&s, &wrong, &q).unwrap_err().contains("E_MISSING"));
        let mut missing = q.clone();
        missing["feedback"] = json!({});
        assert!(evaluate(&s, &c, &missing).unwrap_err().contains("temp_c"));
        missing["feedback"] = json!({"temp_c":30,"z_in":10});
        assert!(evaluate(&s, &c, &missing).unwrap_err().contains("E_FIELD"));
        let mut broken = s.d.routes.remove("GND").unwrap();
        assert!(evaluate(&s, &c, &q).is_err());
        broken.lines.clear();
        s.d.routes.insert("GND".to_string(), broken);
        assert!(evaluate(&s, &c, &q).is_err());
    }

    #[test]
    fn barrel_requires_plating_and_preserves_return_network() {
        let (mut s, c, mut q) = divider();
        // Isolated graph fixture. Insert two plated transitions in a return stroke
        // to exercise extraction. This manipulation is not an artwork/DRC sign-off.
        let g = s.d.routes.get_mut("GND").unwrap();
        let k = g
            .lines
            .iter()
            .position(|&(a, b, l)| l == 1 && a.taxicab(b) >= 800)
            .unwrap();
        let (a, b, _) = g.lines.remove(k);
        let step = b.minus(a);
        let p = a.plus(Pt(step.0 / 3, step.1 / 3));
        let z = b.minus(Pt(step.0 / 3, step.1 / 3));
        g.lines.extend([(a, p, 1), (p, z, 2), (z, b, 1)]);
        g.vias.extend([p, z]);
        q["feedback"].as_object_mut().unwrap().remove("plating_um");
        assert!(evaluate(&s, &c, &q).unwrap_err().contains("plating_um"));
        q["feedback"]["plating_um"] = json!(20);
        let r = evaluate(&s, &c, &q).unwrap();
        let barrels = r["branches"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|v| v["net"] == "GND" && v.get("layers").is_some())
            .count();
        assert_eq!(barrels, 2);
        q["feedback"]["plating_um"] = json!(10);
        let thin = evaluate(&s, &c, &q).unwrap();
        assert!(
            num(&thin, "max_ground_offset_v").unwrap() > num(&r, "max_ground_offset_v").unwrap()
        );
    }
}
