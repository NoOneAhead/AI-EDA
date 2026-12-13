//! Small-signal nodal prefilter. A finite open-loop constraint substitutes the output row.
//! All winners are subsequently simulated again with the actual board Electrical IR.
use super::*;
use crate::electric::matrix::Z;
use std::f64::consts::TAU;

const ZERO: Z = Z(0., 0.);
#[derive(Clone)]
struct Point {
    ids: Vec<usize>,
    margin: f64,
    worst: f64,
    unique: usize,
    rank: usize,
}
struct Space<'a> {
    g: &'a Graph,
    x: &'a Intent,
    s: &'a Stock,
    domains: Vec<Vec<usize>>,
    ideal: Value,
    order: usize,
}
impl Space<'_> {
    fn response(&self, values: &[f64], hz: f64, dc: bool) -> Option<Z> {
        let n = self.g.names.len();
        let mut a = [[ZERO; 11]; 10];
        let x = self.x;
        a[OUTPUT][OUTPUT] = Z(1. / x.load, 0.);
        for (e, &v) in self.g.elements.iter().zip(values) {
            if e.kind == 'A' {
                continue;
            }
            let [p, q, _] = e.nodes;
            let y = if e.kind == 'R' {
                Z(1. / v, 0.)
            } else {
                Z(0., TAU * hz * v)
            };
            a[p][p] = a[p][p] + y;
            a[q][q] = a[q][q] + y;
            a[p][q] = a[p][q] - y;
            a[q][p] = a[q][p] - y;
        }
        for e in &self.g.elements {
            if e.kind == 'A' {
                let [p, q, o] = e.nodes;
                a[o] = [ZERO; 11];
                a[o][o] = Z(1e-5, 0.);
                a[o][p] = a[o][p] - Z::ONE;
                a[o][q] = a[o][q] + Z::ONE;
            }
        }
        for (i, u) in [
            (GND, 0.),
            (REF, if dc { x.bias } else { 0. }),
            (INPUT, if dc { x.bias } else { 1. }),
        ] {
            if i == INPUT && x.rs > 0. {
                a[i][i] = a[i][i] + Z(1. / x.rs, 0.);
                a[i][n] = Z(u / x.rs, 0.)
            } else {
                a[i] = [ZERO; 11];
                a[i][i] = Z::ONE;
                a[i][n] = Z(u, 0.)
            }
        }
        for i in 0..n {
            let mut k = i;
            for j in i + 1..n {
                if a[j][i].abs() > a[k][i].abs() {
                    k = j
                }
            }
            a.swap(k, i);
            if a[i][i].abs() < 1e-16 {
                return None;
            }
            for j in i + 1..n {
                if a[j][i] == ZERO {
                    continue;
                }
                let m = a[j][i] / a[i][i];
                for t in i + 1..=n {
                    a[j][t] = a[j][t] - m * a[i][t]
                }
            }
        }
        for i in (0..n).rev() {
            let mut v = a[i][n];
            for k in i + 1..n {
                v = v - a[i][k] * a[k][n]
            }
            a[i][n] = v / a[i][i]
        }
        a[OUTPUT][n].finite().then_some(a[OUTPUT][n])
    }
    fn margin(&self, v: &[f64], prune: bool) -> Result<f64, &'static str> {
        let eval = |f| self.response(v, f, false).map(Z::abs).ok_or("singular");
        let mut m = 1e6_f64;
        let mut bad = None;
        macro_rules! check {
            ($key:literal,$slack:expr) => {{
                let a = $slack;
                if a < 0. {
                    if prune {
                        return Err($key);
                    }
                    bad.get_or_insert($key);
                }
                m = m.min(a);
            }};
        }
        let x = self.x;
        if let Some([f, db]) = x.pass {
            check!("pass_loss_db", (db + 20. * eval(f)?.log10()) / db.max(1.))
        }
        if let Some([f, db]) = x.stop {
            check!("stop_loss_db", (-20. * eval(f)?.log10() - db) / db.max(1.))
        }
        let h = self.response(v, 0., false).ok_or("singular")?.0;
        if let Some([lo, hi]) = x.gain {
            check!("signed_gain", (h - lo).min(hi - h) / (hi - lo).max(1e-12))
        }
        if let Some([lo, hi]) = x.fc {
            let threshold = h.abs() / 2f64.sqrt();
            check!("cutoff_low", (eval(lo)? - threshold) / threshold.max(1e-12));
            check!(
                "cutoff_high",
                (threshold - eval(hi)?) / threshold.max(1e-12)
            );
        }
        let dc = self.response(v, 0., true).ok_or("singular")?.0;
        if let Some([lo, hi]) = x.dc {
            check!("bias_v", (dc - lo).min(hi - dc) / (hi - lo).max(1e-12))
        }
        check!(
            "output_envelope",
            (dc.min(x.rail - dc) - h.abs() * x.peak) / x.rail
        );
        if let Some(k) = bad { Err(k) } else { Ok(m) }
    }
    fn values(&self, ids: &[usize]) -> Vec<f64> {
        ids.iter().map(|&i| self.s.all[i].value).collect()
    }
    fn evaluate(&self, ids: &[usize], prune: bool) -> Result<Point, &'static str> {
        let values = self.values(ids);
        let margin = self.margin(&values, prune)?;
        let mut unique = [usize::MAX; 12];
        let mut count = 0;
        let mut rank = 0;
        for &i in ids {
            if !unique[..count].contains(&i) {
                unique[count] = i;
                count += 1
            }
            rank += self.s.all[i].rank
        }
        // Evaluate independent signal component signs, not a correlated all-up/all-down sweep.
        let mut worst = margin;
        let free: Vec<_> = ids
            .iter()
            .enumerate()
            .filter(|(_, i)| self.s.all[**i].tol > 0.)
            .map(|(j, _)| j)
            .collect();
        if free.len() > 8 {
            return Err("corner_limit");
        }
        for mask in 0..1 << free.len() {
            let mut v = values.clone();
            for (j, &i) in free.iter().enumerate() {
                v[i] *= 1. + self.s.all[ids[i]].tol * if mask & (1 << j) != 0 { 1. } else { -1. };
            }
            if let Ok(m) = self.margin(&v, true) {
                worst = worst.min(m)
            } else {
                worst = f64::NEG_INFINITY;
                break;
            }
        }
        if worst.is_infinite() && self.x.raw["tolerance"] == "corners" {
            return Err("signal_corners");
        }
        Ok(Point {
            margin,
            worst,
            ids: ids.to_vec(),
            unique: count,
            rank,
        })
    }
    fn candidate(&self, p: Point) -> Res<Proposal> {
        let mut h = Hardware::base(self.x, self.s)?;
        let g = self.g;
        let s = self.s;
        h.record("grammar", read("topologies", "grammar")?);
        let mut params = json!({});
        let mut ports = vec![];
        let mut channels = vec![];
        if !g.reference() && self.x.raw["parts"].get("reference").is_some() {
            return Err("E_TARGET reference role absent".into());
        }
        if g.reference() {
            let mut pairs = vec![];
            for a in s.all.iter().filter(|p| p.role == "R") {
                for b in s.all.iter().filter(|p| p.role == "R") {
                    let err = (self.x.rail * b.value / (a.value + b.value) - self.x.bias).abs();
                    if err < 1e-6 {
                        pairs.push((a, b))
                    }
                }
            }
            pairs.sort_by(|(a, b), (c, d)| {
                let by_current = (c.value + d.value).total_cmp(&(a.value + b.value));
                if self.x.raw["tolerance"] == "corners"
                    && self.x.raw["parts"]["catalog"] == "qualified"
                {
                    (a.tol + b.tol).total_cmp(&(c.tol + d.tol)).then(by_current)
                } else {
                    by_current
                }
            });
            let (a, b) = pairs.first().ok_or("E_MISSING exact reference ratio")?;
            let separate = self.x.raw["parts"]["reference"].as_str();
            let top = h.passive(
                a,
                if separate.is_some() { "VREF" } else { "VCC" },
                "MID",
                "output.bias",
            )?;
            let bot = h.passive(b, "MID", "GND", "output.bias")?;
            let amps = self.x.rail / (a.value + b.value);
            let load = json!({"pin":format!("{top}.1"),"return":format!("{bot}.2"),"amps":amps});
            if let Some(id) = separate {
                let reference = s.get(id)?;
                let params = &reference.model["parameters"];
                if reference.role != "reference"
                    || self.x.supply == self.x.rail
                    || params["vout_v"] != self.x.rail
                    || amps > number(&params["rated_a"])?
                    || !reference.dev.range_mv.is_some_and(|(lo, hi)| {
                        (lo..=hi).contains(&((1000. * self.x.supply) as u32))
                    })
                {
                    return Err("E_CONFLICT reference operating range".into());
                }
                let u = h.add(reference, "V", "precision reference")?;
                for (pin, net) in [
                    ("IN", "VIN"),
                    ("EN", "VIN"),
                    ("GND_F", "GND"),
                    ("GND_S", "GND"),
                    ("OUT_F", "VREF"),
                    ("OUT_S", "VREF"),
                ] {
                    h.wire(&u, pin, net);
                }
                h.decouple(&u, reference, s)?;
                h.notes["reference_rail"] = json!({"source":format!("{u}.OUT_F"),"return":format!("{u}.GND_F"),"volts":self.x.rail,"loads":[load]});
            } else {
                h.loads.push(load);
            }
            h.passive(
                s.exact("C", 1e-6, self.x.rail)?,
                "MID",
                "GND",
                "output.bias",
            )?;
            h.record("reference", template("reference")?);
            h.record("follow", template("follow")?);
            channels.push(["MID", "REF", "REF"]);
        }
        for (e, &i) in g.elements.iter().zip(&p.ids) {
            let [a, b, c] = e.nodes.map(|j| g.names[j].as_str());
            let part = &s.all[i];
            let name = if e.kind == 'A' {
                channels.push([a, b, c]);
                format!("amp:{}", channels.len())
            } else {
                h.passive(part, a, b, &e.label)?
            };
            if a == "OUT" || b == "OUT" {
                ports.push(format!("{name}.{}", if a == "OUT" { 1 } else { 2 }))
            }
            params[&e.label] = json!({"part":name,"mpn":part.id(),"si":(e.kind!='A').then_some(part.value),"tolerance":part.tol,"nodes":if e.kind=='A'{json!([a,b,c])}else{json!([a,b])}});
        }
        if !channels.is_empty() {
            let amp = &s.all[p.ids[g.elements.iter().position(|e| e.kind == 'A').unwrap()]];
            for pair in channels.chunks(2) {
                let id = h.add(amp, "U", "amplification,buffer")?;
                h.notes["amplifier_scope"] = amp.model["screen"].clone();
                h.wire(&id, "VDD", "VCC");
                h.wire(&id, "VSS", "GND");
                for (k, ch) in ["A", "B"].iter().enumerate() {
                    let d = format!("IDLE{id}");
                    let [pos, neg, out] = pair.get(k).copied().unwrap_or(["GND", &d, &d]);
                    for (pin, net) in [
                        (format!("IN{ch}_P"), pos),
                        (format!("IN{ch}_N"), neg),
                        (format!("OUT{ch}"), out),
                    ] {
                        h.wire(&id, &pin, net)
                    }
                    if out == "OUT" {
                        ports.insert(0, format!("{id}.OUT{ch}"))
                    }
                }
                h.decouple(&id, amp, s)?;
                h.loads.push(
                    json!({"pin":format!("{id}.VDD"),"return":format!("{id}.VSS"),"amps":0.00012}),
                );
            }
        }
        h.io(
            self.x,
            s,
            g.reference(),
            ports.first().ok_or("E_PORT OUT not driven")?,
        )?;
        let values = self.values(&p.ids);
        let mut sensitivity = json!({});
        for (i, e) in g.elements.iter().enumerate() {
            if e.kind != 'A' {
                let mut v = values.clone();
                v[i] *= 1.001;
                let f = self.x.freq();
                if let (Some(a), Some(b)) = (
                    self.response(&v, f, false),
                    self.response(&values, f, false),
                ) {
                    sensitivity[&e.label] = json!((a.abs() / b.abs() - 1.) * 1000.)
                }
            }
        }
        let mut predicted = json!({});
        for (k, f) in [
            ("dc", 0.),
            ("pass", self.x.freq()),
            ("stop", self.x.stop.map_or(self.x.freq(), |v| v[0])),
        ] {
            predicted[k] = json!(self.response(&values, f, false).map(|v| v.abs()))
        }
        h.notes["signal"] = json!({"sequence":g.rule,"templates":g.origins,"structure":g.key,"bindings":params,"ideal":self.ideal,"poles_bound":self.order,"sensitivity_dln_gain":sensitivity,"predicted_v_per_v":predicted,"signal_corner_masks":if p.worst.is_finite(){"within"}else{"outside"},"minimum_screen_slack":p.margin,"used_channels":channels.len(),"packages":channels.len().div_ceil(2)});
        let mut slack = p.margin;
        if self.x.raw["tolerance"] == "corners" && self.x.raw["parts"]["catalog"] == "qualified" {
            h.notes["signal"]["worst_signal_slack"] = json!(p.worst);
            slack = p.worst;
        }
        h.finish(self.x, g.rule.join("+"), slack)
    }
}
fn space<'a>(g: &'a Graph, x: &'a Intent, s: &'a Stock) -> Res<Space<'a>> {
    let order = g.elements.iter().filter(|e| e.kind == 'C').count();
    let n = order.max(1) as f64;
    let edge = |[f, d]: [f64; 2]| f / (10f64.powf(d / (10. * n)) - 1.).sqrt().max(1e-15);
    let lo = x.pass.map(edge);
    let hi = x.stop.map(edge);
    let target =
        x.fc.map(|[a, b]| (a * b).sqrt())
            .or_else(|| lo.zip(hi).map(|(a, b)| (a * b).sqrt()))
            .unwrap_or(x.freq());
    let ideal = json!({"equal_isolated_poles_hz":[lo,hi],"seed_hz":target,"tau_s":1./(TAU*target),"gain_per_stage":x.gain.map(|[a,b]|((a+b)*0.5).abs().powf(1./g.active().max(1)as f64))});
    let series = x.raw["series"]
        .as_str()
        .map(electric::synth::preferred)
        .transpose()?;
    let mut domains = vec![];
    for e in &g.elements {
        let role = match e.kind {
            'A' => "amp",
            'R' => "R",
            _ => "C",
        };
        let mut domain = vec![];
        let mut unique = BTreeSet::new();
        for (i, p) in s.all.iter().enumerate().filter(|(_, p)| p.role == role) {
            if role == "amp" {
                if x.rail != 3.3
                    || p.dev.package != "D0008A"
                    || p.model["screen"]["parameters"]["channels"] != 2
                    || p.model["screen"]["parameters"]["rrio"] != true
                    || p.model["screen"]["parameters"]["gbw_typ_hz"]
                        .as_f64()
                        .is_none_or(|f| f < 20. * x.freq())
                    || p.model["branches"][1]["type"] != "amp"
                    || p.model["parameters"]["iq_per_ch_a"].as_f64().is_none()
                    || x.freq() > 1e4
                    || x.stop.is_some_and(|v| v[0] > 50000.)
                {
                    continue;
                }
            } else {
                if p.model["parameters"]["rated_v"]
                    .as_f64()
                    .is_none_or(|v| v < x.rail)
                {
                    continue;
                }
                if role == "R"
                    && series.as_ref().is_some_and(|a| {
                        !a.iter().any(|v| {
                            let d = (p.value / v).log10();
                            (d - d.round()).abs() < 1e-8
                        })
                    })
                {
                    continue;
                }
                let (key, u) = if role == "R" {
                    ("resistance", "Ohm")
                } else {
                    ("capacitance", "F")
                };
                if let Some(v) = x.raw["variables"].get(key) {
                    let r = intent::interval(v, u)?;
                    if !(r[0]..=r[1]).contains(&p.value) {
                        continue;
                    }
                }
                if !unique.insert((
                    p.value.to_bits(),
                    p.tol.to_bits(),
                    p.dev.raw["geometry"].to_string(),
                )) {
                    continue;
                }
            }
            domain.push(i)
        }
        if domain.is_empty() {
            return Err(format!("E_MISSING {role} range/model"));
        }
        let seed = if role == "C" {
            1e-7
        } else {
            1. / (TAU * target * 1e-7)
        };
        domain.sort_by(|&a, &b| {
            let d = |i: usize| (s.all[i].value / seed).ln().abs();
            d(a).total_cmp(&d(b))
        });
        domains.push(domain)
    }
    Ok(Space {
        g,
        x,
        s,
        domains,
        ideal,
        order,
    })
}
pub fn generate(x: &Intent, s: &Stock, b: &mut Budget, log: &mut Vec<Value>) -> Res<Vec<Proposal>> {
    let grammar = read("topologies", "grammar")?;
    let mut seen = BTreeSet::new();
    let mut result = vec![];
    for row in grammar["rules"][&x.kind]
        .as_array()
        .ok_or("E_TOPOLOGY no productions")?
    {
        let t = Instant::now();
        let g = Graph::new(&strings(row)?)?;
        let mut record = json!({"rule":row,"structure":g.key,"templates":g.origins});
        b.graph_us += t.elapsed().as_micros() as u64;
        if !seen.insert(g.key.clone()) && b.dedup {
            record["skip"] = json!("equivalent");
            log.push(record);
            continue;
        }
        if g.reference() && !matches!(x.kind.as_str(), "conditioner" | "amplifier") {
            record["skip"] = json!("E_PORT reference absent");
            log.push(record);
            continue;
        }
        let extra_channels = g.active() + usize::from(g.reference());
        let floor = 2 + g.elements.len() - g.active()
            + extra_channels.div_ceil(2) * 2
            + usize::from(g.reference()) * 3
            + usize::from(x.supply != x.rail) * 3;
        record["minimum_parts"] = json!(floor);
        if b.prune && x.limits.get("parts").is_some_and(|lim| *lim < floor as f64) {
            record["skip"] = json!(format!("E_TARGET parts lower bound {floor}"));
            log.push(record);
            continue;
        }
        let sp = match space(&g, x, s) {
            Ok(v) => v,
            Err(e) => {
                record["skip"] = json!(e);
                log.push(record);
                continue;
            }
        };
        let combinations = sp
            .domains
            .iter()
            .fold(1usize, |n, d| n.saturating_mul(d.len()));
        record["combinations"] = json!(combinations);
        record["seed"] = sp.ideal.clone();
        record["domains"] = json!(
            sp.domains
                .iter()
                .map(|a| a.iter().map(|i| s.all[*i].id()).collect::<Vec<_>>())
                .collect::<Vec<_>>()
        );
        let mut reasons = BTreeMap::new();
        let mut points = vec![];
        let mut tried = 0;
        let mut best_stop: Option<f64> = None;
        for j in 0..combinations {
            if b.tried >= b.params || b.expired() || points.len() >= 65536 {
                b.truncated = true;
                break;
            }
            let mut q = j;
            let ids: Vec<_> = sp
                .domains
                .iter()
                .map(|d| {
                    let i = d[q % d.len()];
                    q /= d.len();
                    i
                })
                .collect();
            tried += 1;
            b.tried += 1;
            if sp.order == 1
                && g.active() == 0
                && let (Some([f, a]), Some([z, _])) = (x.pass, x.stop)
            {
                let v = sp.values(&ids);
                if sp
                    .response(&v, f, false)
                    .is_some_and(|u| 20. * u.abs().log10() >= -a)
                    && let Some(u) = sp.response(&v, z, false)
                {
                    best_stop = Some(best_stop.unwrap_or(0.).max(-20. * u.abs().log10()))
                }
            }
            match sp.evaluate(&ids, b.prune) {
                Ok(p) => points.push(p),
                Err(k) => *reasons.entry(k).or_insert(0usize) += 1,
            }
        }
        points.sort_by(|a, c| {
            let score = |p: &Point| (!p.worst.is_finite(), p.rank, p.unique);
            if x.raw["tolerance"] == "corners" && x.raw["parts"]["catalog"] == "qualified" {
                a.rank
                    .cmp(&c.rank)
                    .then(c.worst.total_cmp(&a.worst))
                    .then(a.unique.cmp(&c.unique))
            } else {
                score(a).cmp(&score(c)).then(c.margin.total_cmp(&a.margin))
            }
        });
        record["tested"] = json!(tried);
        record["rejected"] = json!(reasons);
        record["screened_in"] = json!(points.len());
        record["single_best_stop_db_with_pass"] = json!(best_stop);
        let mut emitted = 0;
        let mut errors = BTreeMap::new();
        for p in points {
            if emitted == b.beam {
                break;
            }
            match sp.candidate(p) {
                Ok(proposal) => {
                    emitted += 1;
                    result.push(proposal)
                }
                Err(e) => {
                    *errors.entry(e).or_insert(0usize) += 1;
                    break;
                }
            }
        }
        record["binding_errors"] = json!(errors);
        record["queued"] = json!(emitted);
        record["heuristic_omitted"] =
            json!(record["screened_in"].as_u64().unwrap() - emitted as u64);
        if !record["binding_errors"].as_object().unwrap().is_empty() && emitted == 0 {
            record["skip"] = json!(
                record["binding_errors"]
                    .as_object()
                    .unwrap()
                    .keys()
                    .next()
                    .unwrap()
            )
        }
        log.push(record);
    }
    b.unique = seen.len();
    Ok(result)
}
