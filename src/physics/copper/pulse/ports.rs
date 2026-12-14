//! Positive-real RL modes from the partial fraction expansion of x coth x.
//! Each diagonal mode is R || L; its DC inductance is removed from L0.
use super::*;
use rf::Z;
type Real = Vec<Vec<f64>>;
struct Network<'a> {
    r: &'a Real,
    l: Real,
    c: Vec<f64>,
    g: Vec<f64>,
    poles: Vec<Vec<f64>>,
    reference: f64,
}
impl Network<'_> {
    fn at(&self, hz: f64) -> V {
        let n = self.r.len();
        let w = Z(0., 2. * PI * hz);
        let series = rf::square(n, |i, j| {
            let mut z = Z(self.r[i][j], self.l[i][j] * w.1);
            if i == j {
                for &p in &self.poles[i] {
                    z = z + Z(2. * self.r[i][i], 0.) * w / (w + Z(p, 0.))
                }
            }
            z
        });
        let mut y = rf::inv(&series)?;
        for (i, row) in y.iter_mut().enumerate() {
            row[i] = row[i] + Z(self.g[i], w.1 * self.c[i])
        }
        let z = rf::inv(&y)?;
        let shifted = |s: f64| {
            rf::square(n, |i, j| {
                z[i][j] + Z(if i == j { s * self.reference } else { 0. }, 0.)
            })
        };
        let s = rf::mul(&shifted(-1.), &rf::inv(&shifted(1.))?);
        let passive = rf::passive(rf::square(n, |i, j| {
            (0..n).fold(Z(f64::from(i == j), 0.), |d, k| {
                d - Z(s[k][i].0, -s[k][i].1) * s[k][j]
            })
        }));
        if !passive {
            return Err("E_PASSIVITY multiport".into());
        }
        let mut v = json!({"hz":hz,"z":rf::dump(&z),"y":rf::dump(&y),"s":rf::dump(&s),"series":rf::dump(&series),"passive":true});
        if n > 1 {
            let sum = z[0][0] + z[1][1];
            let x = z[0][1] + z[1][0];
            let dm = sum - x;
            let cm = (sum + x) * Z(0.25, 0.);
            v["pair"] = json!({"dm_ohm":[dm.0,dm.1],"cm_ohm":[cm.0,cm.1],"transfer_ohm":[z[1][0].0,z[1][0].1]});
        }
        Ok(v)
    }
    // Ports p0..pN referenced to node 0. Real conductance cross stamps avoid
    // interpreting shared return losses as a negative physical resistor.
    fn deck(&self) -> V {
        let mut parts = vec![];
        let n = self.r.len();
        let inv = rf::inv(&rf::square(n, |i, j| Z(self.r[i][j], 0.)))?;
        let add = |kind: &str, p: String, b: String, v: f64, id: String| json!({"type":kind,"p":p,"n":b,"value":v,"id":id});
        for (i, row) in inv.iter().enumerate() {
            let p = format!("p{i}");
            for (k, x) in [("C", self.c[i]), ("R", self.g[i])] {
                if x > 0. {
                    parts.push(add(
                        k,
                        p.clone(),
                        "0".into(),
                        if k == "C" { x } else { 1. / x },
                        format!("{k}{i}"),
                    ))
                }
            }
            let mut last = p;
            for (k, &pole) in self.poles[i].iter().enumerate() {
                let next = format!("m{i}_{k}");
                let r = 2. * self.r[i][i];
                for (ty, val) in [("R", r), ("L", r / pole)] {
                    parts.push(add(
                        ty,
                        last.clone(),
                        next.clone(),
                        val,
                        format!("{ty}{next}"),
                    ))
                }
                last = next;
            }
            parts.push(add(
                "L",
                last,
                format!("r{i}"),
                self.l[i][i],
                format!("l{i}"),
            ));
            for (j, g) in row.iter().enumerate() {
                if g.0 != 0. {
                    parts.push(json!({"type":"G","id":format!("g{i}_{j}"),"p":format!("r{i}"),"n":"0","cp":format!("r{j}"),"cn":"0","value":g.0}))
                }
                if j < i && self.l[i][j] != 0. {
                    parts.push(json!({"type":"K","id":format!("k{i}_{j}"),"a":format!("l{i}"),"b":format!("l{j}"),"value":self.l[i][j]/(self.l[i][i]*self.l[j][j]).sqrt()}))
                }
            }
        }
        Ok(json!(parts))
    }
}
pub(super) fn network(q: &Value, l: &Real, r: &Real, rho: f64) -> V {
    let n = l.len();
    let vector = |k: &str| -> Res<Vec<f64>> {
        if let Some(value) = q.get(k) {
            let v: Vec<f64> = serde_json::from_value(value.clone()).map_err(|_| invalid(k))?;
            if v.len() != n || v.iter().any(|x| !x.is_finite() || *x < 0.) {
                return Err(invalid(k));
            }
            Ok(v)
        } else {
            Ok(vec![0.; n])
        }
    };
    let t = vector("slab_um")?;
    let m = count(q, "modes", 4, 8)?;
    let mut net = Network {
        r,
        l: l.clone(),
        c: vector("shunt_f")?,
        g: vector("shunt_s")?,
        reference: positive(real(q, "z0", 50.)?, "z0")?,
        poles: vec![vec![]; n],
    };
    for (i, thick) in t.iter().enumerate() {
        if *thick == 0. {
            continue;
        }
        for k in 1..=m {
            let pole = (2. * PI * k as f64 / (*thick * 1e-6)).powi(2) * rho / (4e-7 * PI);
            net.l[i][i] -= 2. * r[i][i] / pole;
            net.poles[i].push(positive(pole, "slab pole")?);
        }
    }
    em::passive(&net.l)?;
    let mut freq = if let Some(spec) = q.get("sweep") {
        let low = pos(spec, "start_hz")?;
        let high = pos(spec, "end_hz")?;
        let num = count(spec, "points", 16, 512)?;
        if high <= low || high > 1e14 || num < 2 {
            return Err(invalid("log sweep"));
        }
        (0..num)
            .map(|i| low * (high / low).powf(i as f64 / (num - 1) as f64))
            .collect()
    } else {
        rf::hz(q)?
    };
    if freq.len() * n * n > 100000 {
        return Err("E_LIMIT matrix sweep".into());
    }
    let mut rows = vec![];
    let mut depth = q["refinements"].as_u64().unwrap_or(0).min(4);
    let mut data = BTreeMap::new();
    loop {
        for &x in &freq {
            if let std::collections::btree_map::Entry::Vacant(u) = data.entry(x.to_bits()) {
                u.insert(net.at(x)?);
            }
        }
        if depth == 0 {
            break;
        }
        let mut add = vec![];
        for pair in freq.windows(2) {
            let z = |x: f64| {
                let p = &data[&x.to_bits()]["z"][0][0];
                Z(p[0].as_f64().unwrap(), p[1].as_f64().unwrap())
            };
            let (a, b) = (z(pair[0]), z(pair[1]));
            if (a - b).abs() > 0.15 * a.abs().max(b.abs()) {
                add.push((pair[0] + pair[1]) * 0.5)
            }
        }
        if (freq.len() + add.len()) * n * n > 100000 {
            return Err("E_LIMIT adaptive sweep".into());
        }
        freq.extend(add);
        freq.sort_by(f64::total_cmp);
        freq.dedup();
        depth -= 1;
    }
    for f in freq {
        rows.push(data.remove(&f.to_bits()).ok_or("E_SWEEP")?)
    }
    Ok(
        json!({"rows":rows,"parts":net.deck()?,"z0":net.reference,"residual_h":net.l,"poles_rad_s":net.poles,"c_f":net.c,"g_s":net.g,"scope":"common real references, explicit shunt and optional thickness diffusion modes. Constant DC current shapes. No proximity redistribution."}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn charge_passive_dc_and_pole() {
        let a = network(
            &json!({"hz":[0,1e6],"slab_um":[35]}),
            &vec![vec![1e-8]],
            &vec![vec![0.01]],
            1.7e-8,
        )
        .unwrap();
        assert!((a["rows"][0]["z"][0][0][0].as_f64().unwrap() - 0.01_f64).abs() < 1e-12);
        assert!(a["rows"][1]["z"][0][0][0].as_f64().unwrap() > 0.01);
        assert!(
            network(
                &json!({"hz":[1],"slab_um":[1000]}),
                &vec![vec![1e-12]],
                &vec![vec![0.01]],
                1.7e-8
            )
            .is_err()
        );
    }
}
