use super::*;
use matrix::Z;
use std::f64::consts::TAU;
fn wave(d: &Part, t: f64) -> Res<(f64, f64)> {
    let w = &d.opt["wave"];
    let unit = d.kind.unit();
    let low = val(w, "low", unit, d.v)?;
    let delay = val(w, "delay", "s", 0.)?;
    if delay < 0. {
        return Err("E_RANGE delay".into());
    }
    let mut next = f64::INFINITY;
    let y = match name(&w["type"])? {
        "step" | "pulse" => {
            let high = num(&w["high"], unit)?;
            if t < delay {
                next = delay;
                low
            } else if w["type"] == "step" {
                high
            } else {
                let per = positive(num(&w["period"], "s")?)?;
                let width = positive(num(&w["width"], "s")?)?;
                if width >= per {
                    return Err("E_RANGE pulse width".into());
                }
                let start = delay + ((t - delay) / per).floor() * per;
                if t < start + width {
                    next = start + width;
                    high
                } else {
                    next = start + per;
                    low
                }
            }
        }
        "sine" => {
            let f = positive(num(&w["frequency"], "Hz")?)?;
            if t < delay {
                next = delay;
                low
            } else {
                low + num(&w["amplitude"], unit)? * (TAU * f * (t - delay)).sin()
            }
        }
        "pwl" => {
            let mut prev: Option<(f64, f64)> = None;
            let mut y = None;
            for p in w["points"].as_array().ok_or("E_MODEL pwl points")? {
                let x = num(&p[0], "s")? + delay;
                let v = num(&p[1], unit)?;
                if x < 0. || prev.is_some_and(|(a, _)| a >= x) {
                    return Err("E_RANGE PWL time order".into());
                }
                if t < x && y.is_none() {
                    next = x;
                    y = Some(prev.map_or(v, |(a, b)| b + (v - b) * (t - a) / (x - a)))
                }
                prev = Some((x, v));
            }
            y.or(prev.map(|p| p.1)).ok_or("E_MODEL empty pwl")?
        }
        _ => return Err("E_UNSUPPORTED wave".into()),
    };
    if !y.is_finite() {
        return Err("E_NUMERIC waveform".into());
    }
    Ok((y, next))
}
pub fn sample(d: &Part, t: f64) -> Res<f64> {
    wave(d, t).map(|p| p.0)
}
fn interpolation(a: f64, b: f64, t0: f64, t1: f64, target: f64) -> f64 {
    t0 + (t1 - t0) * (target - a) / (b - a)
}
fn timing(ts: &[f64], ys: &[f64], q: &Value) -> Res<Value> {
    let initial = ys[0];
    let end = *ys.last().unwrap();
    let peak = ys.iter().copied().fold(f64::NEG_INFINITY, f64::max);
    let min = ys.iter().copied().fold(f64::INFINITY, f64::min);
    let tail = &ys[ys.len() * 9 / 10..];
    let ripple = tail.iter().copied().fold(f64::NEG_INFINITY, f64::max)
        - tail.iter().copied().fold(f64::INFINITY, f64::min);
    let target = val(q, "final_v", "V", end)?;
    let up = target >= initial;
    let lo = val(
        q,
        "low_v",
        "V",
        if q.get("final_v").is_some() {
            target.min(initial)
        } else {
            min
        },
    )?;
    let hi = val(
        q,
        "high_v",
        "V",
        if q.get("final_v").is_some() {
            target.max(initial)
        } else {
            peak
        },
    )?;
    if hi < lo {
        return Err("E_RANGE high_v < low_v".into());
    }
    let level = |f: f64| lo + f * (hi - lo);
    let cross = |v: f64, rise: bool, after: f64| {
        ys.windows(2).enumerate().find_map(|(i, w)| {
            let (a, b) = (w[0], w[1]);
            if rise && a < v && b >= v || !rise && a > v && b <= v {
                let t = interpolation(a, b, ts[i], ts[i + 1], v);
                (t >= after).then_some(t)
            } else {
                None
            }
        })
    };
    let edge = |rise: bool| {
        let a = cross(level(if rise { 0.1 } else { 0.9 }), rise, 0.)?;
        let b = cross(level(if rise { 0.9 } else { 0.1 }), rise, a)?;
        Some(b - a)
    };
    let threshold = val(q, "threshold_v", "V", level(0.5))?;
    let band = positive(val(q, "settle_fraction", "", 0.02)?)? * (hi - lo);
    let settled = ys
        .iter()
        .rposition(|v| (v - target).abs() > band)
        .map_or(Some(0.), |i| ts.get(i + 1).copied());
    let tau = cross(target + (initial - target) / std::f64::consts::E, up, 0.);
    Ok(
        json!({"initial_v":initial,"peak_v":peak,"min_v":min,"end_v":end,"tail_mean_v":tail.iter().sum::<f64>()/tail.len() as f64,"tail_ripple_v":ripple,"rise_s":edge(true),"fall_s":edge(false),"cross_up_s":cross(threshold,true,0.),"cross_down_s":cross(threshold,false,0.),"tau_cross_s":tau,"settle_s":settled,"overshoot_v":(peak-target.max(initial)).max(0.),"undershoot_v":(target.min(initial)-min).max(0.)}),
    )
}
fn current(c: &Circuit, q: &Value) -> Res<Option<usize>> {
    q.get("current")
        .map(|s| {
            let id = name(s)?;
            c.parts
                .iter()
                .position(|d| d.id == id)
                .ok_or_else(|| format!("E_MODEL branch {id}"))
        })
        .transpose()
}
pub fn tran(
    c: &Circuit,
    q: &Value,
    solver: &mut Solver,
    out: &mut Value,
    limit: usize,
    checks: &mut Vec<Value>,
) -> Res<(Value, State)> {
    let probe = c.node(name(&q["out"])?)?;
    let branch = current(c, q)?;
    let stop = positive(num(&q["stop"], "s")?)?;
    let step = positive(num(&q["step"], "s")?)?;
    let trap = match q["method"].as_str().unwrap_or("be") {
        "trap" => true,
        "be" => false,
        _ => return Err("E_QUERY method".into()),
    };
    let tol = q.get("lte").map(|x| positive(num(x, "")?)).transpose()?;
    let mut old = solver.run(c, Mode::Initial, None, limit)?;
    // Collect worst signed margin at accepted samples. Do not apply DC power
    // limits as pulse ratings, which need independent time/thermal data.
    let mut margins = BTreeMap::<String, (f64, f64)>::new();
    let mut monitor = |s: &State, t: f64| -> Res<()> {
        let mut worst = |key: String, x: f64| {
            let entry = margins.entry(key).or_insert((x, t));
            if x < entry.0 {
                *entry = (x, t)
            }
        };
        for (d, i) in c.parts.iter().zip(&s.currents) {
            let u = d.drop(&s.x).0;
            for (k, y, f, unit) in [
                ("min_v", u, 1., "V"),
                ("max_v", u, -1., "V"),
                ("rated_v", u.abs(), -1., "V"),
                ("rated_a", i.0.abs(), -1., "A"),
            ] {
                if let Some(v) = d.opt.get(k) {
                    worst(format!("{k}:{}", d.id), f * (y - num(v, unit)?))
                }
            }
            if d.kind == Kind::Ldo {
                worst(
                    format!("headroom_v:{}", d.id),
                    at(&s.x, d.a).0 - at(&s.x, d.n).0 - u - num(&d.opt["dropout"], "V")?,
                );
                worst(format!("load_a:{}", d.id), -i.0);
            }
        }
        Ok(())
    };
    monitor(&old, 0.)?;
    let mut ts = vec![0.];
    let mut ys = vec![at(&old.x, probe).0];
    let mut rows = vec![];
    let mut peak = 0_f64;
    let mut worst_lte = 0_f64;
    let mut rejected = 0;
    let mut t = 0.;
    let mut h = step;
    let mut restart = true;
    let mut discontinuous = false;
    let record = q["waveform"] == true;
    let row = |t: f64, s: &State| {
        [
            t,
            at(&s.x, probe).0,
            branch.map_or_else(
                || s.currents.iter().map(|i| i.0.abs()).fold(0., f64::max),
                |i| s.currents[i].0,
            ),
        ]
    };
    let first = row(t, &old);
    peak = peak.max(first[2].abs());
    if record {
        rows.push(first)
    }
    let drives: Vec<_> = c
        .parts
        .iter()
        .filter(|d| d.opt.get("wave").is_some())
        .collect();
    for d in &drives {
        if !matches!(
            d.kind,
            Kind::V | Kind::I | Kind::Load | Kind::Output | Kind::Switch
        ) {
            return Err("E_UNSUPPORTED excitation on passive".into());
        }
    }
    while t < stop {
        if ts.len() + rejected > 100_000 {
            return Err("E_LIMIT transient steps".into());
        }
        let mut end = stop;
        let mut knot = f64::INFINITY;
        for d in &drives {
            let (_, event) = wave(d, t + step * 1e-10)?;
            knot = knot.min(event);
        }
        if (stop - t) - h > (step * 1e-9).max(stop * 1e-12) {
            end = t + h
        }
        if knot <= end + (step * 1e-9).max(stop * 1e-12) && knot <= stop {
            end = knot
        }
        h = end - t;
        if h <= 0. || h < step * 1e-12 {
            return Err("E_CONVERGE minimum step".into());
        }
        let boundary = knot == end;
        let eval_t = if boundary { end - h * 1e-9 } else { end };
        let use_trap = trap && !restart;
        let advance = |s: &mut Solver, old: &State, time: f64, h: f64| {
            s.run(
                c,
                Mode::Step {
                    t: time,
                    h,
                    old,
                    trap: use_trap,
                },
                Some(old),
                limit,
            )
        };
        let mut new = advance(solver, &old, eval_t, h)?;
        if let Some(tol) = tol {
            let mid = advance(solver, &old, t + h / 2., h / 2.)?;
            let fine = advance(solver, &mid, eval_t, h / 2.)?;
            let error = new
                .x
                .iter()
                .zip(&fine.x)
                .map(|(a, b)| (*a - *b).abs() / (1. + b.abs()))
                .fold(0., f64::max)
                / if use_trap { 3. } else { 1. };
            if error > tol {
                h *= 0.5;
                rejected += 1;
                continue;
            }
            worst_lte = worst_lte.max(error);
            new = fine;
            if error < tol / 8. {
                h = step.min(2. * h)
            }
        }
        if tol.is_none() || boundary {
            h = step
        }
        if boundary {
            discontinuous = true
        }
        restart = boundary;
        t = end;
        old = new;
        monitor(&old, t)?;
        let r = row(t, &old);
        ts.push(t);
        ys.push(r[1]);
        peak = peak.max(r[2].abs());
        if record {
            rows.push(r)
        }
    }
    for (label, (margin, t)) in margins {
        let mut item = check(
            &format!("margin_{label}"),
            margin,
            Some(0.),
            None,
            "worst sampled margin",
        );
        item["at_s"] = json!(t);
        checks.push(item)
    }
    let mut m = timing(&ts, &ys, q)?;
    if q.get("final_v").is_none() && drives.iter().any(|d| d.opt["wave"]["type"] != "step") {
        for k in ["tau_cross_s", "settle_s", "overshoot_v", "undershoot_v"] {
            m[k] = Value::Null
        }
    }
    m["max_abs_a"] = json!(peak);
    m["samples"] = json!(ts.len());
    out["integration"] = json!({"method":if trap{"trap + BE restart"}else{"BE"},"events":discontinuous,"rejected":rejected,"max_scaled_lte_est":tol.map(|_|worst_lte),"endpoint":"left at events, tail statistics over final 10% of samples"});
    if record {
        out["columns"] = json!(["s", "V", if branch.is_some() { "A" } else { "max_abs_A" }]);
        out["waveform"] = json!(rows)
    }
    Ok((m, old))
}

pub(super) fn response(u: Z, v: Z) -> Res<(f64, f64)> {
    if v.abs() == 0. {
        return Err("E_NUMERIC zero AC reference".into());
    }
    let h = u / v;
    let g = h.abs();
    let deg = h.1.atan2(h.0).to_degrees();
    if !g.is_finite() {
        return Err("E_NUMERIC gain".into());
    }
    Ok((g, deg))
}

pub fn ac(
    c: &Circuit,
    q: &Value,
    solver: &mut Solver,
    out: &mut Value,
    limit: usize,
) -> Res<(Value, State)> {
    let probe = c.node(name(&q["out"])?)?;
    let input = q.get("in").map(|v| c.node(name(v)?)).transpose()?;
    let branch = current(c, q)?;
    let start = positive(num(&q["start"], "Hz")?)?;
    let stop = positive(num(&q["stop"], "Hz")?)?;
    let n = count(q, "points", 101, 100_000)?;
    if stop < start || n == 1 && stop != start {
        return Err("E_RANGE AC sweep".into());
    }
    let bias = solver.run(c, Mode::Dc, None, limit)?;
    let mut fs = Vec::with_capacity(n);
    let mut gain = Vec::with_capacity(n);
    let mut rows = vec![];
    let mut peak = 0;
    let mut phase = 0.;
    let mut impedances = Value::Null;
    let has_source = c.parts.iter().any(|d| {
        matches!(d.kind, Kind::V | Kind::I | Kind::Load | Kind::Output) && d.opt.get("ac").is_some()
    });
    if !has_source {
        return Err("E_MISSING nonzero AC stimulus".into());
    }
    for k in 0..n {
        let f = start * (stop / start).powf(k as f64 / (n - 1).max(1) as f64);
        let omega = TAU * f;
        let mode = |test| Mode::Ac {
            omega,
            bias: &bias,
            test,
        };
        let r = solver.run(c, mode(None), None, limit)?;
        let u = at(&r.x, probe);
        let v = input.map_or(Z::ONE, |p| at(&r.x, p));
        let (g, deg) = response(u, v)?;
        let i = branch.map(|j| r.currents[j]);
        let zin = if input.is_some() {
            i.filter(|z| z.abs() > 0.).map(|z| (v / (-z)).abs())
        } else {
            None
        };
        let zout = if q["zout"] == true {
            Some(
                at(
                    &solver
                        .run(c, mode(Some((probe, matrix::G))), None, limit)?
                        .x,
                    probe,
                )
                .abs(),
            )
        } else {
            None
        };
        fs.push(f);
        gain.push(g);
        if k == 0 || g > gain[peak] {
            peak = k;
            phase = deg;
            impedances = json!({"zin_ohm":zin,"zout_ohm":zout})
        }
        if q["waveform"] == true {
            rows.push(json!([
                f,
                g,
                deg,
                u.0,
                u.1,
                i.map(|z| z.0),
                i.map(|z| z.1),
                zin,
                zout
            ]))
        }
    }
    if gain[peak] == 0. {
        return Err("E_MISSING no AC response or stimulus".into());
    }
    let target = gain[peak] / 2_f64.sqrt();
    let crossing =
        |i: usize| interpolation(gain[i], gain[i + 1], fs[i].ln(), fs[i + 1].ln(), target).exp();
    let low = (0..peak).rev().find(|&i| gain[i] < target).map(crossing);
    let high = (peak..n - 1).find(|&i| gain[i + 1] < target).map(crossing);
    if q["waveform"] == true {
        out["columns"] = json!([
            "Hz",
            "magnitude",
            "deg",
            "V_re",
            "V_im",
            "A_re",
            "A_im",
            "zin_ohm",
            "zout_ohm"
        ]);
        out["waveform"] = Value::Array(rows)
    }
    Ok((
        json!({"samples":n,"peak":gain[peak],"peak_db":20.*gain[peak].log10(),"peak_hz":fs[peak],"phase_deg":phase,"at_peak":impedances,"low_3db_hz":low,"high_3db_hz":high,"bandwidth_hz":low.zip(high).map(|(l,h)|h-l),"resonance_candidate_hz":(peak>0&&peak+1<n).then_some(fs[peak]),"reference":if input.is_some(){"V/V"}else{"V per declared excitation"}}),
        bias,
    ))
}
