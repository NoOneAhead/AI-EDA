//! Period map of an externally forced charge/flux DAE. All coordinates,
//! including algebraic unknowns, must close. The accelerated iterates are
//! only predictors. Certification always uses an unmodified end state.
use super::V;
use super::*;
use Law::*;
use net::{Circuit, Device, Law, State};

fn branch(d: &Device, s: &State) -> (f64, f64, bool) {
    let x = &s.x;
    let v = x[d.p] - x[d.n];
    let (i, source) = match &d.law {
        L(k, _) => (x[*k], false),
        V(k, _) | Vcvs(_, _, k, _) => (x[*k], true),
        I(w) => (w.at(s.t), true),
        Vccs(a, b, g) => (g * (x[*a] - x[*b]), true),
        Buffer(w, r, m) => (w.at(s.t) * m * (v / (m * r)).tanh(), false),
        Switch(a, b, r, h, u, e) => {
            let z = ((x[*a] - x[*b] - u) / e).tanh();
            (v * 0.5 * ((1. + z) / r + (1. - z) / h), false)
        }
        Channel(a, m) => (m.current(v, x[*a] - x[d.n]).0, false),
        _ => (d.law.passive(v).unwrap().0, false),
    };
    (v, i, source)
}
fn energy(c: &Circuit, s: &State) -> f64 {
    let x = &s.x;
    c.parts
        .iter()
        .map(|d| match d.law {
            L(k, l) => 0.5 * l * x[k] * x[k],
            _ => d.law.storage(x[d.p] - x[d.n]),
        })
        .sum::<f64>()
        + c.mutual
            .iter()
            .map(|&(a, b, m)| m * x[a] * x[b])
            .sum::<f64>()
}
fn ledger(c: &Circuit, ss: &[State], cfg: &Value) -> V {
    let last = ss.last().unwrap();
    let period = last.t;
    let (u0, u1) = (energy(c, &ss[0]), energy(c, last));
    let (mut sources, mut loss, mut delivered, mut absorbed) = (0., 0., 0., 0.);
    let mut table = BTreeMap::new();
    let mut breaks: Vec<f64> =
        serde_json::from_value(cfg.get("bins_s").cloned().unwrap_or(json!([])))
            .map_err(|_| invalid("bins_s"))?;
    if breaks.len() > 128
        || breaks.iter().any(|&t| t <= 0. || t >= period)
        || breaks.windows(2).any(|p| p[1] <= p[0])
    {
        return Err(invalid("ordered loss intervals"));
    }
    breaks.push(period);
    for d in &c.parts {
        let (mut v, mut a, src) = branch(d, &ss[0]);
        let mut bins = vec![0.; breaks.len()];
        let (mut lo, mut hi, mut peak, mut ip, mut rms, mut avg) = (
            v,
            v,
            if matches!(d.law, L(..)) { 0. } else { v * a },
            a.abs(),
            0.,
            0.,
        );
        let mut k = 0;
        for w in ss.windows(2) {
            let (b, i, _) = branch(d, &w[1]);
            let t = w[0].t;
            let end = w[1].t;
            let dt = end - t;
            let p = if matches!(d.law, L(..)) { 0. } else { v * a };
            let q = if matches!(d.law, L(..)) { 0. } else { b * i };
            let mut f = 0.;
            loop {
                let g = ((breaks[k] - t) / dt).min(1.);
                bins[k] += dt * (g - f) * (p + 0.5 * (f + g) * (q - p));
                if breaks[k] >= end {
                    break;
                }
                k += 1;
                f = g;
            }
            lo = lo.min(b);
            hi = hi.max(b);
            peak = peak.max(q);
            ip = ip.max(i.abs());
            rms += 0.5 * dt * (a * a + i * i);
            avg += 0.5 * dt * (a + i);
            a = i;
            v = b;
        }
        let joules = bins.iter().sum::<f64>();
        if src {
            sources -= joules;
            delivered += (-joules).max(0.);
            absorbed += joules.max(0.)
        } else {
            loss += joules
        }
        table.insert(&d.id,json!({"w":joules/period,"source":src,"j":joules,"interval_j":bins,"max_w":peak,"v":[lo,hi],"peak_a":ip,"rms_a":(rms/period).sqrt(),"mean_a":avg/period}));
    }
    let delta = u1 - u0;
    let error = sources - loss - delta;
    let limit =
        pos(cfg, "energy_j")? + pos(cfg, "energy_rel")? * (delivered + absorbed).max(loss.abs());
    Ok(
        json!({"branches":table,"stored_j":[u0,u1],"delta_j":delta,"input_w":delivered/period,"export_w":absorbed/period,"net_w":sources/period,"heat_w":loss/period,"error_j":error,"limit_j":limit,"balanced":error.abs()<=limit,"closed":delta.abs()<=limit,"bin_end_s":breaks}),
    )
}
fn dot(a: &[f64], b: &[f64]) -> f64 {
    a.iter().zip(b).map(|(x, y)| x * y).sum()
}
fn add(a: &mut [f64], b: &[f64], s: f64) {
    for (x, y) in a.iter_mut().zip(b) {
        *x += s * y
    }
}
fn diff(a: &[f64], b: &[f64]) -> Vec<f64> {
    a.iter().zip(b).map(|(x, y)| x - y).collect()
}

// Multisecant Newton on r=P(x)-x, modified Gram-Schmidt with newest
// pair first. Orthogonalize the paired change in P by exactly the same Q.
fn predict(history: &[(Vec<f64>, Vec<f64>)], damping: f64) -> Vec<f64> {
    let (y, r) = history.last().unwrap();
    let mut next = y.clone();
    let mut basis: Vec<(Vec<f64>, Vec<f64>)> = vec![];
    for w in history.windows(2).rev() {
        let (mut dy, mut dr) = (diff(&w[1].0, &w[0].0), diff(&w[1].1, &w[0].1));
        let norm = dot(&dr, &dr).sqrt();
        for (p, z) in &basis {
            let a = dot(z, &dr);
            add(&mut dy, p, -a);
            add(&mut dr, z, -a)
        }
        let length = dot(&dr, &dr).sqrt();
        if length < 1e-10 + norm * 1e-6 {
            continue;
        }
        for a in dy.iter_mut().chain(&mut dr) {
            *a /= length
        }
        let k = -damping * dot(r, &dr);
        add(&mut next, &dy, k);
        basis.push((dy, dr))
    }
    if next
        .iter()
        .zip(y)
        .any(|(a, b)| !a.is_finite() || (a - b).abs() > 100.)
    {
        return y.clone();
    }
    next
}
pub(super) fn shoot(c: &Circuit, q: &Value) -> Res<(Vec<State>, Value)> {
    let spec = &q["pss"];
    let stop = pos(q, "stop_s")?;
    let count = count(spec, "cycles", 20, 512)?;
    let atol = pos(spec, "abs")?;
    let rtol = pos(spec, "rel")?;
    let (charge, flux) = (pos(spec, "charge_c")?, pos(spec, "flux_wb")?);
    let mode = string(spec, "method")?;
    let damp = positive(real(spec, "damping", 1.)?, "damping")?;
    if !matches!(mode, "fixed" | "newton" | "window")
        || damp > 1.
        || rtol > 0.1
        || pos(spec, "energy_rel")? > 0.1
    {
        return Err(invalid("periodic solver options"));
    }
    if mode != "window" {
        if spec["common_period"] != true {
            return Err(invalid("declare common period or use window"));
        }
        for d in &c.parts {
            if let V(_, u) | I(u) | Buffer(u, ..) = &d.law
                && (u.at(stop) != u.at(0.) || u.0.last().unwrap()[0] > stop)
            {
                return Err(format!("E_PERIOD drive {}", d.id));
            }
        }
    } else if count != 1 {
        return Err(invalid("window integrates a single explicit time record"));
    }
    let mut history = vec![];
    let mut reports = vec![];
    let mut seed: Option<Vec<f64>> = if let Some(w) = spec.get("initial") {
        if w["names"] != json!(c.names) || mode == "window" {
            return Err(invalid("warm start coordinate mismatch"));
        }
        Some(serde_json::from_value(w["x"].clone()).map_err(|_| invalid("warm vector"))?)
    } else {
        None
    };
    let warm = seed.is_some();
    let mut certify = false;
    let mut prev = 0.;
    let mut startup = Value::Null;
    for k in 0..count {
        let (states, numeric) = c
            .period_map(q, seed.take())
            .map_err(|e| format!("cycle={k} {e}"))?;
        let a = &states[0];
        let b = states.last().unwrap();
        let r = diff(&b.x, &a.x);
        let mut worst = 0.;
        let mut row = 0;
        let mut storage = 0_f64;
        for (j, dx) in r.iter().enumerate().skip(1) {
            let e = dx.abs() / (atol + rtol * b.x[j].abs().max(a.x[j].abs()));
            if e > worst {
                worst = e;
                row = j
            }
            let scale = if c.names[j].starts_with('@') {
                flux
            } else {
                charge
            };
            storage = storage
                .max((a.q[j] - b.q[j]).abs() / (scale + rtol * a.q[j].abs().max(b.q[j].abs())));
        }
        let mut stats = ledger(c, &states, spec)?;
        let norm = dot(&r, &r).sqrt();
        let ratio = (prev > 0.).then(|| norm / prev);
        let closed = worst <= 1. && storage <= 1. && stats["closed"] == true;
        let done = closed && certify && k > 0;
        let trace = stats["branches"].get("snub_r").cloned();
        reports.push(json!({"iteration":k,"natural":certify||mode=="fixed","max_ratio":worst,"row":c.names[row],"charge_flux_ratio":storage,"residual_l2":norm,"contraction":ratio,"error_j":stats["error_j"],"delta_j":stats["delta_j"],"input_w":stats["input_w"],"heat_w":stats["heat_w"],"snubber":trace,"steps":numeric["steps"],"all_lte_if_storage":numeric["all_state_lte_if_storage"]}));
        if k == 0 {
            startup = stats.clone()
        }
        if done || k + 1 == count {
            let all = numeric["all_state_lte_if_storage"].as_f64().unwrap_or(0.) <= 1.;
            let converged = done && mode != "window";
            let ok = (converged || mode == "window") && stats["balanced"] == true && all;
            if q["detail"] != true {
                stats["branches"] = Value::Null;
                startup = Value::Null
            }
            let mut answer = json!({"ok":ok,"converged":converged,"period_s":stop,"iterations":k+1,"max_ratio":worst,"charge_flux_ratio":storage,"full_error_control":all,"ledger":stats,"numeric":numeric,"last_natural_ratio":if done{ratio}else{None},"scope":"Finite external forcing. Empirical contraction is not a Floquet proof. Signed source work and dissipative channel currents, no separate recovery heat adder. No avalanche, production or safety rating."});
            answer["initialization"] = json!(if warm { "warm predictor" } else { "dc" });
            if q["detail"] == true {
                answer["history"] = json!(reports);
                if warm {
                    answer["predictor"] = startup
                } else {
                    answer["startup"] = startup
                }
                answer["names"] = json!(c.names);
                answer["initial"] = json!(a.x);
                answer["end"] = json!(b.x)
            }
            return Ok((states, answer));
        }
        if norm > 4. * prev {
            history.clear()
        }
        prev = norm;
        history.push((b.x.clone(), r));
        if history.len() > 6 {
            history.remove(0);
        }
        certify = closed || mode == "fixed";
        seed = Some(if certify {
            b.x.clone()
        } else {
            predict(&history, damp)
        });
    }
    Err(invalid("no period"))
}
pub(super) fn run(q: &Value) -> V {
    if q.get("phases").is_some() {
        return three::run(q);
    }
    let (mut deck, em) = if q.get("edges").is_some() {
        let em = if q.get("text").is_some() || q.get("board").is_some() {
            let s = assemble(q)?;
            feedback::binding(q, &s)?;
            volume::run(Some(&s), q)?
        } else {
            Value::Null
        };
        let cmd = three::commands(q, &q["driver"], pos(q, "stop_s")?)?;
        let mut deck = bridge::with_drive(q, &em, Some(&cmd))?;
        let parts = deck["parts"].as_array_mut().ok_or("E_DECK")?;
        parts.retain(|r| r["id"] != "load");
        parts.extend([
            json!({"id":"phase","type":"L","p":"sw","n":"lr","value":pos(q,"load_h")?}),
            json!({"id":"load_r","type":"R","p":"lr","n":"emf","value":pos(q,"load_ohm")?}),
            json!({"id":"back","type":"V","p":"emf","n":"0","value":num(q,"emf_v")?}),
        ]);
        (deck, em)
    } else {
        (json!({"parts":q["parts"]}), Value::Null)
    };
    let circuit = Circuit::read(&deck)?;
    let (states, cycle) = shoot(&circuit, q)?;
    let mut answer =
        json!({"ok":cycle["ok"],"scope":cycle["scope"],"samples":states.len(),"cycle":cycle});
    if q["detail"] == true {
        answer["wave"] = json!(states.iter().map(|s| (s.t, &s.x)).collect::<Vec<_>>());
        answer["extraction"] = em;
        answer["deck"] = deck.take()
    }
    Ok(answer)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn deck() -> Value {
        json!({"op":"periodic","detail":true,"method":"trbdf2","stop_s":1e-3,"step_s":2e-5,"rtol":1e-5,"atol":1e-7,
        "pss":{"common_period":true,"cycles":20,"method":"newton","abs":1e-6,"rel":1e-5,"charge_c":1e-11,"flux_wb":1e-11,"energy_j":1e-10,"energy_rel":0.001},
        "parts":[{"id":"src","p":"p","n":"0","type":"V","pwl":[[0,0],[5e-4,1],[1e-3,0]]},{"id":"r","p":"p","n":"a","type":"R","value":1000},{"id":"c","p":"a","n":"0","type":"C","value":1e-6}]})
    }
    #[test]
    fn triangular_charge() {
        let mut q = deck();
        let z = run(&q).unwrap();
        assert_eq!(z["ok"], true);
        let a = &z["cycle"];
        assert_eq!(
            a["history"].as_array().unwrap().last().unwrap()["natural"],
            true
        );
        let expected = 2. * 0.25f64.tanh();
        let v = a["end"][a["names"]
            .as_array()
            .unwrap()
            .iter()
            .position(|x| x == "a")
            .unwrap()]
        .as_f64()
        .unwrap();
        assert!((v - expected).abs() < 2e-5);
        q["pss"]["initial"] = json!({"names":a["names"],"x":a["end"]});
        let short = run(&q).unwrap();
        assert_eq!(short["cycle"]["initialization"], "warm predictor");
        assert!(short["cycle"]["iterations"].as_u64() < a["iterations"].as_u64());
    }
    #[test]
    fn forced_record_is_not_periodic() {
        let mut q = deck();
        q["parts"][0]["pwl"][2][1] = json!(1.);
        assert!(run(&q).is_err());
        q["pss"]["cycles"] = json!(1);
        q["pss"]["method"] = json!("window");
        assert_eq!(run(&q).unwrap()["cycle"]["converged"], false)
    }
    #[test]
    fn budget_is_not_convergence() {
        let mut q = deck();
        q["pss"]["cycles"] = json!(1);
        assert_eq!(run(&q).unwrap()["ok"], false);
        q["pss"]["initial"] = json!({"names":[],"x":[]});
        assert!(run(&q).is_err());
    }
    #[test]
    fn mirror_and_pin_conflicts_are_detected() {
        let b = |id: &str, role: &str| json!({"id":id,"text":"board unit = rect(20mm,10mm) | layers(2)\nJ = part(\"HDR2\", \"header\") | at(4mm,5mm)\nK = part(\"HDR2\", \"header\") | at(16mm,5mm)\nnet I = [J.1,K.1]\nnet G = [J.2,K.2]\n","plating_um":20,"ports":{"J.1":{"net":"I","role":role},"J.2":{"net":"G","role":"return"}},"blocks":[{"id":"IO","components":["J","K"]}],"expected":{"J.1":"I","K.1":"I","J.2":"G","K.2":"G"},"bom":{"J":"header","K":"header"}});
        let mut z = json!({"op":"hardware_system","detail":true,"boards":[b("a","out"),b("b","in")],"links":[{"a":"a","b":"b","contact_ohm":0.01,"lead_h":1e-9,"orientation":"aligned","map":[{"left":"J.1","right":"J.1","net":"I","max_a":1,"amps":0.2},{"left":"J.2","right":"J.2","net":"G","max_a":1,"amps":0}]}]});
        for k in 0..2 {
            let board = assemble(&z["boards"][k]).unwrap();
            for p in board.d.board.pads.iter().filter(|p| p.id.starts_with("J.")) {
                z["boards"][k]["ports"][&p.id]["at"] = json!(p.at)
            }
        }
        assert_eq!(super::super::hardware::run(&z).unwrap()["ok"], true);
        z["links"][0]["orientation"] = json!("mirror");
        assert_eq!(super::super::hardware::run(&z).unwrap()["ok"], false);
        z["links"][0]["orientation"] = json!("aligned");
        z["boards"][1]["ports"]["J.1"]["role"] = json!("out");
        assert_eq!(super::super::hardware::run(&z).unwrap()["ok"], false)
    }
}
