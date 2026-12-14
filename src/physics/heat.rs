//! Thermal RC network in rises over ambient, backward Euler with step doubling.
use super::*;
fn values(q: &Value, key: &str, n: usize) -> Res<Vec<f64>> {
    let a: Vec<f64> = serde_json::from_value(q[key].clone()).map_err(|_| invalid(key))?;
    if a.len() != n || a.iter().any(|v| !v.is_finite() || *v < 0.) {
        return Err(invalid(key));
    }
    Ok(a)
}
pub(super) fn run(q: &Value) -> V {
    let n = list(q, "watts", 10000)?.len();
    let amb = num(q, "ambient_c")?;
    let cap = values(q, "capacity_j_k", n)?;
    let mut sys = Grid::new(n);
    sys.rhs = values(q, "watts", n)?;
    sys.shunt = values(q, "boundary_w_k", n)?;
    if amb <= -273.15 || cap.iter().any(|v| *v <= 0.) {
        return Err(invalid("thermal mass/ambient"));
    }
    if q.get("links").is_some() {
        for z in list(q, "links", 50000)? {
            let (i, j, k): (usize, usize, f64) =
                serde_json::from_value(z.clone()).map_err(|_| invalid("thermal link"))?;
            if i >= n || j >= n || i == j {
                return Err(invalid("link indices"));
            }
            sys.edge(i, j, positive(k, "thermal conductance")?)
        }
    }
    if q.get("slope_w_k").is_some() {
        for (g, a) in sys.shunt.iter_mut().zip(values(q, "slope_w_k", n)?) {
            *g -= a;
            if *g < 0. || n == 1 && *g == 0. {
                return Err("E_STABILITY local generation slope exceeds ambient conductance; stability not established".into());
            }
        }
    }
    let mut out = if q.get("schedule").is_some() {
        let mut seq = vec![];
        for s in list(q, "schedule", 2048)? {
            let w = if s.get("watts").is_some() {
                values(s, "watts", n)?
            } else {
                let a = num(s, "scale")?;
                if a < 0. {
                    return Err(invalid("scale"));
                }
                sys.rhs.iter().map(|v| v * a).collect()
            };
            seq.push((pos(s, "seconds")?, w))
        }
        transient(&sys, &cap, amb, &seq, q)?
    } else {
        let s = sys.solve(None, 1e-11, 8000)?;
        let err = sys.rhs.iter().sum::<f64>() - dot(&s.x, &sys.shunt);
        let mut o =
            json!({"metrics":{"max_c":peak(&s.x)+amb,"balance_w":err.abs()},"numeric":s.stats()});
        if q["detail"] == true {
            o["c"] = json!(s.x.iter().map(|t| amb + t).collect::<Vec<_>>())
        }
        o
    };
    out["basis"] = json!(string(q, "basis")?);
    out["level"] = json!(2);
    out["scope"] = json!("declared thermal RC network; slope absorbed into net conductance");
    Ok(out)
}
pub(super) fn peak(x: &[f64]) -> f64 {
    x.iter().copied().fold(f64::NEG_INFINITY, f64::max)
}
pub(super) fn diff(x: &[f64], y: &[f64]) -> f64 {
    x.iter()
        .zip(y)
        .map(|(a, b)| (a - b).abs())
        .fold(0., f64::max)
}
fn dot(x: &[f64], y: &[f64]) -> f64 {
    x.iter().zip(y).map(|(a, b)| a * b).sum()
}
pub(super) fn transient(
    sys: &Grid,
    cap: &[f64],
    amb: f64,
    seq: &[(f64, Vec<f64>)],
    q: &Value,
) -> V {
    if sys.fixed.iter().flatten().any(|v| *v != 0.) {
        return Err(invalid("transient non-ambient fixed boundary"));
    }
    let max = positive(real(q, "step_s", 1.)?, "step_s")?;
    let tol = positive(real(q, "tol_k", 0.01)?, "tol_k")?;
    let mut step = max;
    let mut state = vec![0.; cap.len()];
    let mut a = sys.clone();
    let mut factors: [Option<grid::Cached>; 2] = [None, None];
    let (mut solves, mut reused) = (0, 0);
    let mut advance = |old: &[f64], w: &[f64], dt: f64, k: usize| -> Res<Vec<f64>> {
        for i in 0..cap.len() {
            a.shunt[i] = sys.shunt[i] + cap[i] / dt;
            a.rhs[i] = w[i] + cap[i] / dt * old[i];
        }
        let cache = &mut factors[k];
        if cache.as_ref().is_none_or(|p| !p.matches(&a)) {
            *cache = Some(a.cache()?)
        } else {
            reused += 1
        }
        solves += 1;
        Ok(a.cached(cache.as_ref().unwrap(), Some(old), 1e-10, 8000)?.x)
    };
    let mut samples = vec![json!([0., amb, amb])];
    let mut t = 0.;
    let (mut stored, mut generated, mut released, mut err, mut highest, mut average) =
        (0f64, 0., 0., 0f64, 0f64, 0.);
    let mut final_swing = 0.;
    let mut last = None;
    let cycles = count(q, "cycles", 1, 5000)?;
    let mut completed = 0;
    let probe = q["probe_index"].as_u64().unwrap_or(0) as usize;
    if probe >= cap.len() {
        return Err(invalid("probe"));
    }
    let mut attempts = 0;
    let fixed: Vec<_> = sys
        .fixed
        .iter()
        .enumerate()
        .filter(|(_, x)| x.is_some())
        .map(|x| x.0)
        .collect();
    let boundary: Vec<_> = sys
        .edges
        .iter()
        .filter(|e| sys.fixed[e.a].is_some() || sys.fixed[e.b].is_some())
        .collect();
    let gate = q
        .get("cycle_tol_k")
        .map(|_| pos(q, "cycle_tol_k"))
        .transpose()?;
    for _ in 0..cycles {
        let before = state.clone();
        let (mut lo, mut hi) = (state[probe], state[probe]);
        for (seconds, w) in seq {
            let mut left = *seconds;
            while left > seconds * 1e-12 {
                attempts += 1;
                if attempts > 100000 || attempts * state.len() > 100_000_000 {
                    return Err("E_LIMIT transient steps".into());
                }
                let dt = step.min(left);
                let full = advance(&state, w, dt, 0)?;
                let half = advance(&state, w, dt * 0.5, 1)?;
                let next = advance(&half, w, dt * 0.5, 1)?;
                let delta = diff(&full, &next);
                if delta > tol {
                    if dt < 1e-10 {
                        return Err("E_CONVERGE thermal time step".into());
                    }
                    step = dt / 2.;
                    continue;
                }
                err = err.max(delta);
                for v in [&half, &next] {
                    let power = w.iter().sum::<f64>();
                    let mut env = dot(v, &sys.shunt);
                    for &i in &fixed {
                        env += w[i]
                    }
                    for e in &boundary {
                        if sys.fixed[e.a].is_some() {
                            env += e.g * (v[e.b] - v[e.a])
                        }
                        if sys.fixed[e.b].is_some() {
                            env += e.g * (v[e.a] - v[e.b])
                        }
                    }
                    generated += power * dt / 2.;
                    released += env * dt / 2.;
                    highest = highest.max(peak(v));
                    lo = lo.min(v[probe]);
                    hi = hi.max(v[probe]);
                    average += v[probe] * dt / 2.;
                }
                stored = dot(&next, cap);
                state = next;
                t += dt;
                left -= dt;
                samples.push(json!([t, amb + peak(&state), amb + state[probe]]));
                if delta < tol * 0.18 {
                    step = max.min(2. * step)
                }
            }
        }
        completed += 1;
        last = Some(diff(&before, &state));
        final_swing = hi - lo;
        if gate.is_some_and(|a| last.unwrap() < a) {
            break;
        }
    }
    let balance = (generated - released - stored).abs();
    let ok = balance <= 1e-7 * (1. + generated) && gate.is_none_or(|a| last.unwrap() < a);
    let mut out = json!({"status":if ok{"computed"}else{"unconverged"},"metrics":{"max_c":amb+highest,"end_c":amb+state[probe],"mean_c":amb+average/t,"last_swing_k":final_swing,"stored_j":stored,"input_j":generated,"out_j":released,"balance_j":balance},"numeric":{"local_k":err,"steps":samples.len()-1,"solves":solves,"factor_hits":reused,"cycles":completed,"cycle_delta_k":last},"scope":"implicit thermal RC, event aligned, piecewise constant heat from operating points, no within-step electrical update"});
    if q["detail"] == true {
        let offset = q["offset"].as_u64().unwrap_or(0) as usize;
        out["samples"] = json!(
            samples
                .iter()
                .skip(offset)
                .take(count(q, "limit", 4096, 100000)?)
                .collect::<Vec<_>>()
        );
    }
    Ok(out)
}

/// Foster branches represent a measured one-port impedance, not physical layers.
pub(super) fn impedance(q: &Value) -> V {
    let basis = string(q, "basis")?;
    let boundary = string(q, "boundary")?;
    if !matches!(boundary, "fixed_case" | "fixed_board") || q["model"] != "foster" {
        return Err("E_MODEL explicit Foster Zth and fixed reference required".into());
    }
    let tc = num(q, "boundary_c")?;
    if tc <= -273.15 {
        return Err(invalid("boundary_c"));
    }
    let mut poles = Vec::new();
    for row in list(q, "poles", 64)? {
        poles.push((pos(row, "k_w")?, pos(row, "tau_s")?, 0.))
    }
    let mut samples = vec![];
    let (mut t, mut highest, mut e) = (0., tc, 0.);
    let mut prev = 0.;
    for _ in 0..count(q, "cycles", 1, 2000)? {
        for row in list(q, "schedule", 2048)? {
            let dt = pos(row, "seconds")?;
            let w = num(row, "watts")?;
            if w < 0. || samples.len() > 100000 {
                return Err(invalid("pulse train"));
            }
            let mut rise = 0.;
            for (r, tau, x) in &mut poles {
                *x += (*r * w - *x) * (-(-dt / *tau).exp_m1());
                rise += *x
            }
            t += dt;
            e += dt * w;
            highest = highest.max(rise + tc);
            samples.push([t, tc + rise]);
            prev = rise;
        }
    }
    let mut v = json!({"level":2,"basis":basis,"boundary":boundary,"metrics":{"max_sample_c":highest,"end_c":tc+prev,"pulse_j":e},"scope":"junction estimate at interval ends only for supplied one-port Foster boundary; no extrapolation to a PCB"});
    if q["detail"] == true {
        v["samples"] = json!(samples)
    }
    Ok(v)
}
