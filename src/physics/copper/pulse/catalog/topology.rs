//! Enumerate simple two-port graphs with zero or one internal node.
//! Source and load terminate the ports in the test fixture, outside the board.
use super::*;
use crate::electric::matrix::{Factor, G, Matrix, Z, at};
use std::f64::consts::TAU;

type Edge = (usize, usize);
fn name(i: usize) -> &'static str {
    match i {
        0 => "IN",
        1 => "OUT",
        2 => "MID",
        _ => "GND",
    }
}
fn graphs(max: usize) -> Vec<Vec<Edge>> {
    let mut all = vec![];
    for nodes in [2, 3] {
        let mut edges = vec![];
        for i in 0..nodes {
            edges.push((i, G));
            for j in i + 1..nodes {
                edges.push((i, j))
            }
        }
        for mask in 0..(1usize << edges.len()) {
            if mask.count_ones() as usize > max {
                continue;
            }
            let g = edges
                .iter()
                .copied()
                .enumerate()
                .filter_map(|(i, e)| (mask & (1 << i) != 0).then_some(e))
                .collect::<Vec<_>>();
            let degree = |n| g.iter().filter(|&&(a, b)| a == n || b == n).count();
            if degree(G) == 0 || nodes == 3 && degree(2) < 2 {
                continue;
            }
            if g.contains(&(0, 1)) || g.contains(&(0, 2)) && g.contains(&(1, 2)) {
                all.push(g)
            }
        }
    }
    all.sort_by_key(Vec::len);
    all
}
#[derive(Clone)]
struct Trial<'a> {
    g: Vec<Edge>,
    parts: Vec<&'a Sku>,
    nominal: Vec<f64>,
    margin: f64,
    worst_power: f64,
    stress: f64,
    residual: f64,
}
struct Sweep {
    rs: f64,
    rl: f64,
    peak: f64,
    targets: Vec<(f64, f64, f64)>,
}
impl Sweep {
    fn screen(&self, t: &mut Trial) -> Res<Option<&'static str>> {
        let n = if t.g.iter().any(|&(i, j)| i == 2 || j == 2) {
            3
        } else {
            2
        };
        if n == 3
            && !t
                .g
                .iter()
                .zip(&t.parts)
                .any(|(&(i, j), s)| (i == 2 || j == 2) && s.resistor())
        {
            return Ok(Some("floating_dc_midpoint"));
        }
        let labels = (0..n).map(|i| name(i).to_owned()).collect::<Vec<_>>();
        let mut factor = Factor::default();
        let mut m = Matrix::new(n);
        for corner in 0..=(1 << t.g.len()) {
            let nominal = corner == 0;
            let value = |k: usize, s: &Sku| {
                if nominal {
                    s.value
                } else if (corner - 1) & (1 << k) == 0 {
                    s.lower()
                } else {
                    s.upper()
                }
            };
            for &(hz, lo, hi) in &self.targets {
                m.zero();
                m.add(0, 0, Z(1. / self.rs, 0.));
                m.rhs(0, Z(1. / self.rs, 0.));
                m.add(1, 1, Z(1. / self.rl, 0.));
                for (k, (&(a, b), s)) in t.g.iter().zip(&t.parts).enumerate() {
                    let v = value(k, s);
                    m.link(
                        a,
                        b,
                        if s.resistor() {
                            Z(1. / v, 0.)
                        } else {
                            Z(0., TAU * hz * v)
                        },
                    );
                }
                let x = factor.solve(&m, &labels)?.0;
                t.residual = t.residual.max(m.residual(&x, n)?.2);
                let gain = x[1].abs();
                if !(lo..=hi).contains(&gain) {
                    return Ok(Some(if nominal {
                        "nominal_gain"
                    } else {
                        "corner_gain"
                    }));
                }
                if nominal {
                    t.nominal.push(gain)
                }
                t.margin = t.margin.min((gain - lo).min(hi - gain) / (hi - lo));
                let mut heat = 0.;
                for (k, (&(a, b), s)) in t.g.iter().zip(&t.parts).enumerate() {
                    let peak = (at(&x, a) - at(&x, b)).abs() * self.peak;
                    if peak > s.rated_v {
                        return Ok(Some("peak_voltage"));
                    }
                    t.stress = t.stress.max(peak / s.rated_v);
                    if let Some(w) = s.rated_w {
                        let factor = if hz == 0. { 1. } else { 0.5 };
                        let power = peak.powi(2) * factor / value(k, s);
                        if power > w {
                            return Ok(Some("mean_power"));
                        }
                        t.stress = t.stress.max(power / w);
                        heat += power;
                    }
                }
                t.worst_power = t.worst_power.max(heat)
            }
        }
        Ok(None)
    }

    fn emit(&self, t: &Trial, db: &Store, header: &str, detail: bool) -> V {
        let mut circuit = vec![
            json!(["VS","V","DRIVE","0",1,{"ac":1}]),
            json!(["RS", "R", "DRIVE", "IN", self.rs]),
            json!(["RL", "R", "OUT", "0", self.rl]),
        ];
        let mut text = String::from(header);
        let mut nets = BTreeMap::<&str, Vec<String>>::new();
        let mut declared = BTreeSet::new();
        let mut parts = vec![];
        for net in ["IN", "OUT", "GND"] {
            text.push_str(&format!("TP_{net} = part(\"TP\") | auto()\n"));
            nets.entry(net).or_default().push(format!("TP_{net}.1"));
        }
        // The input test pad is driven, the output terminates in a passive load.
        text.push_str("pin TP_IN.1 = output\npin TP_OUT.1 = passive\npin TP_GND.1 = ground\n");
        for (k, (&(a, b), s)) in t.g.iter().zip(&t.parts).enumerate() {
            let profile = &db.profiles[&s.profile];
            let id = format!("{}{}", profile.kind, k + 1);
            let node = |i| if i == G { "0" } else { name(i) };
            circuit.push(json!([id, profile.kind, node(a), node(b), s.value]));
            if declared.insert(&s.profile) {
                text.push_str(&format!(
                    "footprint Sel_{} = {}\n",
                    s.profile, profile.geometry
                ));
            }
            text.push_str(&format!(
                "{id} = part(\"Sel_{}\", \"{}\") | auto()\n",
                s.profile, s.mpn
            ));
            nets.entry(name(a)).or_default().push(format!("{id}.1"));
            nets.entry(name(b)).or_default().push(format!("{id}.2"));
            parts.push(json!({"ref":id,"mpn":s.mpn,"pins":[name(a),name(b)],"legacy_projection_blocked":s.blocked_projection()}));
            text.push_str(&format!("pin {id}.1 = passive\npin {id}.2 = passive\n"));
        }
        for (net, pins) in &nets {
            text.push_str(&format!("net {net} = [{}]\n", pins.join(", ")))
        }
        let board = crate::lang::compile(&text, true)?;
        board.electrical.enforce()?;
        for (net, pins) in &nets {
            for p in pins {
                if board.pad(p)?.net != *net {
                    return Err("E_CONFLICT topology pin".into());
                }
            }
        }
        let eir = json!({"parts":circuit});
        let mut delta: f64 = 0.;
        for (&(hz, _, _), &gain) in self.targets.iter().zip(&t.nominal) {
            let (query, metric) = if hz == 0. {
                (json!({"op":"dc","select":["v:OUT"]}), "v:OUT")
            } else {
                (
                    json!({"op":"ac","out":"OUT","in":"DRIVE","start":hz,"stop":hz,"points":1}),
                    "peak",
                )
            };
            let out = crate::electric::run(&eir, &query)?;
            if out["status"] != "pass" {
                return Err("E_NUMERIC topology replay".into());
            }
            delta = delta.max((num(&out["metrics"], metric)?.abs() - gain).abs());
        }
        if delta > 1e-8 {
            return Err("E_NUMERIC two-port replay".into());
        }
        let mut v = json!({"parts":parts,"gain":t.nominal,"margin_fraction":t.margin,"max_resistor_loss_w":t.worst_power,"max_rating_fraction":t.stress,
            "residual_relative":t.residual,"replay_abs":delta,"corners":1<<t.g.len(),"erc":board.electrical.status()});
        if detail {
            v["text"] = json!(text);
            v["eir"] = eir
        }
        Ok(v)
    }
}
fn order(a: &Trial, b: &Trial) -> std::cmp::Ordering {
    b.margin
        .total_cmp(&a.margin)
        .then(a.g.len().cmp(&b.g.len()))
        .then(a.worst_power.total_cmp(&b.worst_power))
}
pub(super) fn run(q: &Value) -> V {
    fn fields(q: &Value, names: &[&str]) -> Res<()> {
        for k in q.as_object().ok_or("E_FIELD object")?.keys() {
            if !names.contains(&k.as_str()) {
                return Err(format!("E_FIELD passive_synthesize {k}"));
            }
        }
        Ok(())
    }
    fields(
        q,
        &[
            "op",
            "source_ohm",
            "load_ohm",
            "source_peak_v",
            "pool",
            "targets",
            "width",
            "height",
            "layers",
            "budget",
            "detail",
            "keep",
            "max_parts",
        ],
    )?;
    let mut db = Store::open()?;
    let mut pool = vec![];
    let mut seen = BTreeSet::new();
    for v in list(q, "pool", 16)? {
        fields(v, &["package", "value", "limits"])?;
        let package = string(v, "package")?;
        let kind = db.kind(package).ok_or("E_UNSUPPORTED selection package")?;
        let (value, voltage) = stock::parse(string(v, "value")?, kind)?;
        let lim: Limits = serde_json::from_value(v.get("limits").cloned().unwrap_or(json!({})))
            .map_err(|e| format!("E_FIELD limits {e}"))?;
        lim.validate()?;
        let selected = db
            .candidates(package, value)?
            .into_iter()
            .find(|s| lim.check(s, voltage).is_none())
            .ok_or("E_MISSING passive stock or rating")?;
        if seen.insert(selected.mpn.clone()) {
            pool.push(selected)
        }
    }
    let mut targets = vec![];
    for demand in list(q, "targets", 16)? {
        fields(demand, &["hz", "min_gain", "max_gain"])?;
        let hz = num(demand, "hz")?;
        let lo = num(demand, "min_gain")?;
        let hi = pos(demand, "max_gain")?;
        if hz < 0. || lo < 0. || hi <= lo {
            return Err(invalid("gain interval"));
        }
        targets.push((hz, lo, hi))
    }
    let sweep = Sweep {
        rs: pos(q, "source_ohm")?,
        rl: pos(q, "load_ohm")?,
        peak: pos(q, "source_peak_v")?,
        targets,
    };
    let limit = count(q, "max_parts", 3, 4)?;
    let budget = count(q, "budget", 5000, 50000)?;
    let keep = count(q, "keep", 3, 8)?;
    let w = crate::lang::dimension(string(q, "width")?)?;
    let h = crate::lang::dimension(string(q, "height")?)?;
    let layers = count(q, "layers", 2, 16)?;
    crate::stack::Stack::new(layers)?;
    if w < 4000 || h < 4000 || limit < 2 {
        return Err(invalid("two-port board or graph size"));
    }
    let header = format!(
        "board network = rect({}mm,{}mm) | layers({layers})\n",
        mm(w),
        mm(h)
    );
    let mut best = BTreeMap::new();
    let mut rejects = BTreeMap::new();
    let mut tried = 0;
    let mut passed = 0;
    let mut truncated = false;
    'search: for g in graphs(limit) {
        for mut i in 0..pool.len().pow(g.len() as u32) {
            if tried == budget {
                truncated = true;
                break 'search;
            }
            tried += 1;
            let parts = g
                .iter()
                .map(|_| {
                    let s = &pool[i % pool.len()];
                    i /= pool.len();
                    s
                })
                .collect::<Vec<_>>();
            let mut t = Trial {
                g: g.clone(),
                parts,
                nominal: vec![],
                margin: 1.,
                worst_power: 0.,
                stress: 0.,
                residual: 0.,
            };
            if let Some(reason) = sweep.screen(&mut t)? {
                *rejects.entry(reason).or_insert(0) += 1;
            } else {
                passed += 1;
                let key = (
                    g.clone(),
                    t.parts.iter().map(|s| s.resistor()).collect::<Vec<_>>(),
                );
                if best.get(&key).is_none_or(|prev| order(&t, prev).is_lt()) {
                    best.insert(key, t);
                }
            }
        }
    }
    let mut front = best.into_values().collect::<Vec<_>>();
    front.sort_by(order);
    let detail = q["detail"] == true;
    let mut rows = vec![];
    for t in front.iter().take(keep) {
        rows.push(sweep.emit(t, &db, &header, detail)?)
    }
    let summary = json!({"tested":tried,"accepted":passed,"topologies":front.len(),"truncated":truncated,"rejections":rejects,"best":rows.first().map(|r|if detail{json!({"margin_fraction":r["margin_fraction"],"gain":r["gain"]})}else{r.clone()}),
      "selection_sha256":db.digest,"qualified":false,
      "scope":"Loaded RC simple graphs. Separate DC and single tones, nominal and endpoint combinations only. No bias model, ripple, production, temperature or layout approval."});
    let mut out = json!({"ok":!rows.is_empty(),"summary":summary});
    if detail {
        out["candidates"] = json!(rows);
        out["pool"] = json!(pool);
        out["profiles"] = json!(db.profiles)
    }
    Ok(out)
}
