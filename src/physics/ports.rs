//! Passive impedance matrix of a single supply domain. Shunt updates by KCL.
use super::*;
use rf::{Mat, Z, nonnegative};
fn read(q: &Value, k: &str, n: usize) -> Res<Vec<Vec<f64>>> {
    let a: Vec<Vec<f64>> = serde_json::from_value(q[k].clone()).map_err(|_| invalid(k))?;
    if a.len() != n || a.iter().any(|x| x.len() != n) {
        return Err(invalid(k));
    }
    let scale = a.iter().flatten().map(|x| x.abs()).fold(1e-20, f64::max);
    for i in 0..n {
        for j in 0..n {
            if (a[i][j] - a[j][i]).abs() > 1e-6 * scale {
                return Err(invalid("reciprocity"));
            }
        }
    }
    if !rf::passive(rf::square(n, |i, j| {
        Z((a[i][j] + a[j][i]) / (2. * scale), 0.)
    })) {
        return Err(invalid("non passive matrix"));
    }
    Ok(a)
}
struct Cap {
    p: usize,
    c: f64,
    r: f64,
    l: f64,
}
fn cap(x: &Value, n: usize) -> Res<Cap> {
    let p = x["port"]
        .as_u64()
        .filter(|&v| v < n as u64)
        .ok_or_else(|| invalid("cap port"))? as usize;
    for k in ["esr_ohm", "esl_h", "mount_h"] {
        num(x, k)?;
    }
    Ok(Cap {
        p,
        c: pos(x, "farads")?,
        r: nonnegative(x, "esr_ohm")?,
        l: nonnegative(x, "esl_h")? + nonnegative(x, "mount_h")?,
    })
}
fn evaluate(q: &Value, detail: bool) -> V {
    let n = list(q, "r_ohm", 32)?.len();
    let r = read(q, "r_ohm", n)?;
    let l = read(q, "l_h", n)?;
    let (rs, ls) = (
        nonnegative(q, "source_r_ohm")?,
        nonnegative(q, "source_l_h")?,
    );
    let mut caps = vec![];
    if let Some(xs) = q.get("caps") {
        for x in xs
            .as_array()
            .filter(|v| v.len() <= 128)
            .ok_or_else(|| invalid("caps"))?
        {
            caps.push(cap(x, n)?)
        }
    }
    let currents: Vec<f64> = if let Some(v) = q.get("amps") {
        serde_json::from_value(v.clone()).map_err(|_| invalid("amps"))?
    } else {
        vec![0.; n]
    };
    if currents.len() != n {
        return Err(invalid("amps length"));
    }
    let mut f = rf::hz(q)?;
    let max_f = f[f.len() - 1];
    let upper = real(q, "valid_to_hz", max_f)?;
    if max_f > upper {
        return Err("E_BAND model upper frequency".into());
    }
    let passes = count(q, "refine", 0, 8)?;
    let mut samples = BTreeMap::new();
    let mut best = (0., 0., 0);
    let mut peak_noise = 0f64;
    let mut transfer = 0f64;
    let mut curve = vec![];
    for step in 0..=passes {
        if n * n * (1 + caps.len()) * f.len() > 50_000_000 {
            return Err("E_LIMIT matrix scan".into());
        }
        curve.clear();
        for &freq in &f {
            let w = 2. * PI * freq;
            let z: &Mat = match samples.entry(freq.to_bits()) {
                std::collections::btree_map::Entry::Occupied(o) => o.into_mut(),
                std::collections::btree_map::Entry::Vacant(v) => {
                    let mut a = rf::square(n, |i, j| Z(rs + r[i][j], w * (ls + l[i][j])));
                    for c in &caps {
                        if w == 0. {
                            continue;
                        }
                        let p = c.p;
                        let k = Z::ONE / (Z(c.r, w * c.l - 1. / (w * c.c)) + a[p][p]);
                        let row = a[p].clone();
                        for target in &mut a {
                            let y = target[p] * k;
                            for (x, &v) in target.iter_mut().zip(&row) {
                                *x = *x - y * v
                            }
                        }
                    }
                    if a.iter().flatten().any(|z| !z.finite()) {
                        return Err("E_SINGULAR undamped resonance".into());
                    }
                    v.insert(a)
                }
            };
            let mut self_z = vec![];
            let mut noise = vec![];
            for (i, row) in z.iter().enumerate() {
                let a = row[i].abs();
                if a > best.0 {
                    best = (a, freq, i)
                }
                self_z.push(a);
                let mut u = Z::default();
                for (j, &v) in row.iter().enumerate() {
                    u = u + v * Z(currents[j], 0.);
                    if i != j {
                        transfer = transfer.max(v.abs())
                    }
                }
                noise.push(u.abs());
                peak_noise = peak_noise.max(u.abs());
            }
            curve.push((freq, self_z, noise));
        }
        if step == passes {
            break;
        }
        let mut more = vec![];
        for (i, win) in f.windows(2).enumerate() {
            if step == 0
                || (0..n).any(|p| {
                    let a = curve[i].1[p];
                    let b = curve[i + 1].1[p];
                    (a - b).abs() > 0.15 * a.max(b)
                        || i > 0 && a >= curve[i - 1].1[p] && a > b
                        || i + 2 < f.len() && b >= curve[i + 2].1[p] && b > a
                })
            {
                more.push(if win[0] > 0. {
                    (win[0] * win[1]).sqrt()
                } else {
                    win[1] / 2.
                })
            }
        }
        if best.1 == f[f.len() - 1] && best.1 < upper && q["extend"] == true && best.1 > 0. {
            more.push((best.1 * 1.25).min(upper))
        }
        if more.is_empty() {
            break;
        }
        f.extend(more);
        f.sort_by(f64::total_cmp);
        f.dedup();
        if f.len() > 8193 {
            return Err("E_LIMIT scan".into());
        }
    }
    let mut peaks = vec![];
    for win in curve.windows(3) {
        for i in 0..n {
            let v = win[1].1[i];
            if v > win[0].1[i] && v > win[2].1[i] {
                peaks.push((i, win[1].0, v))
            }
        }
    }
    peaks.sort_by(|a, b| b.2.total_cmp(&a.2));
    if !detail {
        peaks.truncate(4)
    }
    let mut a = json!({"level":2,"metrics":{"peak_ohm":best.0,"peak_noise_v":q.get("amps").map(|_|peak_noise),"max_transfer_ohm":transfer},"worst_port":best.2,"at_hz":best.1,"edge_limited":best.1==f[0]||best.1==f[f.len()-1],"band_hz":[f[0],f.last()],"samples":f.len(),"interior_peaks":peaks,"scope":"Reciprocal RL port reduction, common Thevenin source, simultaneous in-phase currents, effective shunt series RLC. No regulator stability or distributed plane modes."});
    if let Some(t) = q.get("target_ohm") {
        a["margin_ohm"] = json!(positive(t.as_f64().unwrap_or(0.), "target")? - best.0)
    }
    if detail {
        a["curve"] = json!(curve);
        a["z"] = json!(
            f.iter()
                .map(|v| rf::dump(&samples[&v.to_bits()]))
                .collect::<Vec<_>>()
        );
        if let Some(reference) = q.get("z0") {
            let z0 = positive(reference.as_f64().unwrap_or(0.), "z0")?;
            let mut s = vec![];
            for freq in &f {
                let z = &samples[&freq.to_bits()];
                let plus =
                    |scale| rf::square(n, |i, j| z[i][j] + Z(if i == j { scale } else { 0. }, 0.));
                s.push(rf::mul(&plus(-z0), &rf::inv(&plus(z0))?))
            }
            if matches!(n, 1 | 2 | 4) {
                a["touchstone"] = json!(rf::write(&f, &s, z0, "RI")?)
            }
        }
    }
    Ok(a)
}
pub(super) fn run(q: &Value) -> V {
    if q["op"] == "multiport" {
        return evaluate(q, q["detail"] == true);
    }
    let mut plans = vec![];
    let choices = list(q, "choices", 10)?;
    let limit = count(q, "max_caps", choices.len(), choices.len())?;
    let mut pairs = vec![];
    let base = q
        .get("caps")
        .map(|v| v.as_array().cloned().ok_or_else(|| invalid("caps")))
        .transpose()?
        .unwrap_or_default();
    for mask in 0..1usize << choices.len() {
        if mask.count_ones() as usize > limit {
            continue;
        }
        let mut caps = base.clone();
        let mut selected = vec![];
        let (mut cost, mut area) = (0., 0.);
        let mut sites = BTreeSet::new();
        let mut allowed = true;
        for (i, c) in choices.iter().enumerate() {
            if mask & (1 << i) == 0 {
                continue;
            }
            if !sites.insert(string(c, "site")?) {
                allowed = false;
                break;
            }
            cost += nonnegative(c, "cost")?;
            area += nonnegative(c, "area_mm2")?;
            caps.push(c.clone());
            selected.push(i);
        }
        if !allowed || cost > real(q, "budget", 1e30)? || area > real(q, "space_mm2", 1e30)? {
            continue;
        }
        let mut x = q.clone();
        x["caps"] = json!(caps);
        let v = evaluate(&x, false)?;
        let z = num(&v["metrics"], "peak_ohm")?;
        pairs.push([z, cost, area, selected.len() as f64]);
        plans.push(json!({"selected":selected,"cost":cost,"area_mm2":area,"peak_ohm":z,"at_hz":v["at_hz"],"margin_ohm":v["margin_ohm"],"edge_limited":v["edge_limited"]}));
    }
    let mut front = vec![];
    for (i, a) in pairs.iter().enumerate() {
        if !pairs
            .iter()
            .any(|b| a != b && a.iter().zip(b).all(|(x, y)| x >= y))
        {
            front.push(i)
        }
    }
    let i = (0..plans.len())
        .min_by(|&i, &j| {
            pairs[i][0]
                .total_cmp(&pairs[j][0])
                .then_with(|| pairs[i][1].total_cmp(&pairs[j][1]))
        })
        .ok_or_else(|| invalid("no feasible choices"))?;
    let mut a = json!({"level":2,"metrics":{"peak_ohm":pairs[i][0],"trials":plans.len()},"minimum_peak":plans[i],"front_count":front.len(),"scope":"Enumerated fixed candidate sites, added cost/area and sampled peak. Final geometry, dynamic source and assembly require recheck."});
    if q["detail"] == true {
        a["front"] = json!(front);
        a["plans"] = json!(plans)
    }
    Ok(a)
}
