//! Maxwell capacitance matrix using nodal finite volumes in the transverse plane.
use super::*;
use rf::Z;
const LIGHT: f64 = 299792458.;
fn axis(mut keys: Vec<f64>, pitch: f64) -> Res<Vec<f64>> {
    keys.sort_by(f64::total_cmp);
    keys.dedup_by(|a, b| (*a - *b).abs() < 1e-8);
    let mut x = vec![0.];
    for a in keys.windows(2) {
        let n = ((a[1] - a[0]) / pitch).ceil() as usize;
        if n > 2000 || x.len() + n > 2000 {
            return Err("E_LIMIT field axis".into());
        }
        for i in 1..=n {
            x.push(a[0] + (a[1] - a[0]) * i as f64 / n as f64)
        }
    }
    Ok(x)
}
fn dielectric(v: f64) -> Res<f64> {
    if (1.0..=100.).contains(&v) {
        Ok(v)
    } else {
        Err(invalid("er"))
    }
}
pub(super) fn run(q: &Value) -> V {
    let w = pos(q, "width_um")?;
    let h = pos(q, "height_um")?;
    let pitch = pos(q, "pitch_um")?;
    let er = dielectric(pos(q, "er")?)?;
    let mut layers = vec![];
    let mut xs = vec![0., w];
    let mut ys = vec![0., h];
    if let Some(v) = q.get("layers") {
        for x in v
            .as_array()
            .filter(|v| v.len() <= 20)
            .ok_or_else(|| invalid("layers"))?
        {
            let t = pos(x, "to_um")?;
            if t > h || layers.last().is_some_and(|&(y, _)| y >= t) {
                return Err(invalid("sorted dielectric interfaces"));
            }
            layers.push((t, dielectric(pos(x, "er")?)?));
            ys.push(t)
        }
    }
    let mut traces = vec![];
    let mut n = 0;
    for t in list(q, "traces", 16)? {
        let x = num(t, "x_um")?;
        let width = pos(t, "width_um")?;
        let y = real(t, "y_um", h)?;
        let thick = rf::nonnegative(t, "copper_um")?;
        let etch = rf::nonnegative(t, "etch_um")?;
        if x < 0.
            || x + width > w
            || y <= 0.
            || y + thick > h
            || 2. * etch >= width
            || etch > 0. && thick == 0.
        {
            return Err(invalid("trace bounds"));
        }
        let mut id = 0;
        if t["ground"] != true {
            n += 1;
            id = n
        }
        xs.extend([x, x + width, x + etch, x + width - etch]);
        ys.extend([y, y + thick]);
        traces.push((x, y, width, thick, etch, id))
    }
    if n == 0 || n > 8 {
        return Err(invalid("1..8 signal traces"));
    }
    let start = rf::nonnegative(q, "ground_x_um")?;
    let stop = start + real(q, "ground_width_um", w)?;
    if stop > w || stop <= start {
        return Err(invalid("bottom electrode"));
    }
    xs.extend([start, stop]);
    let x = axis(xs, pitch)?;
    let y = axis(ys, pitch)?;
    let nx = x.len();
    let ny = y.len();
    if nx * ny * n > 1_200_000 {
        return Err("E_LIMIT transverse system".into());
    }
    let mut electrode = vec![None; nx * ny];
    for (j, &v) in y.iter().enumerate() {
        for (i, &u) in x.iter().enumerate() {
            let e = &mut electrode[j * nx + i];
            if j == 0 && (start..=stop).contains(&u) || j + 1 == ny && q["top_ground"] == true {
                *e = Some(0)
            }
            for &(tx, ty, width, thick, etch, id) in &traces {
                let a = if thick > 0. {
                    etch * (v - ty) / thick
                } else {
                    0.
                };
                if v >= ty - 1e-8
                    && v <= ty + thick + 1e-8
                    && u >= tx + a - 1e-8
                    && u <= tx + width - a + 1e-8
                    && e.replace(id).is_some_and(|p| p != id)
                {
                    return Err("E_CONFLICT touching electrodes".into());
                }
            }
        }
    }
    let mut stats = vec![];
    let mut balance = 0f64;
    let mut energy = 0f64;
    let mut fields = vec![];
    let mut solve = |vacuum: bool| -> Res<Vec<Vec<f64>>> {
        let mut grid = Grid::new(nx * ny);
        for j in 0..ny - 1 {
            let dy = y[j + 1] - y[j];
            let e = if vacuum {
                1.
            } else {
                layers.iter().find(|a| a.0 > y[j]).map_or(er, |a| a.1)
            };
            for i in 0..nx - 1 {
                let dx = x[i + 1] - x[i];
                let p = j * nx + i;
                for t in [p, p + nx] {
                    grid.edge(t, t + 1, e * dy / (2. * dx))
                }
                for t in [p, p + 1] {
                    grid.edge(t, t + nx, e * dx / (2. * dy))
                }
            }
        }
        for (k, a) in electrode.iter().enumerate() {
            if a.is_some() {
                grid.fix(k, 0.)?
            }
        }
        let cache = grid.cache()?;
        let mut c = vec![vec![0.; n]; n];
        for m in 0..n {
            grid.rhs.fill(0.);
            let v = |p: usize| f64::from(electrode[p] == Some(m + 1));
            for &Link { a, b, g } in &grid.edges {
                if electrode[a].is_none() {
                    grid.rhs[a] += v(b) * g
                }
                if electrode[b].is_none() {
                    grid.rhs[b] += v(a) * g
                }
            }
            let s = grid.cached(&cache, None, 1e-11, 5000)?;
            let at = |p| s.x[p] + v(p);
            stats.push(s.stats());
            let mut charges = vec![0.; n + 1];
            let mut joules = 0.;
            for &Link { a, b, g } in &grid.edges {
                let delta = at(a) - at(b);
                let flux = delta * g;
                if let Some(i) = electrode[a] {
                    charges[i] += flux
                }
                if let Some(i) = electrode[b] {
                    charges[i] -= flux
                }
                joules += delta * flux;
            }
            let charge = positive(charges[m + 1], "excited charge")?;
            balance = balance.max(charges.iter().sum::<f64>().abs() / charge);
            energy = energy.max((joules / charge - 1.).abs());
            for i in 0..n {
                c[i][m] = line::EPS * charges[i + 1]
            }
            if !vacuum && m == 0 && q["field"] == true {
                for j in 0..ny - 1 {
                    for i in 0..nx - 1 {
                        let p = j * nx + i;
                        fields.push(
                            ((at(p + 1) - at(p)) / (x[i + 1] - x[i]))
                                .hypot((at(p + nx) - at(p)) / (y[j + 1] - y[j]))
                                * 1e6,
                        )
                    }
                }
            }
        }
        Ok(c)
    };
    let c0 = solve(true)?;
    let c = solve(false)?;
    let l = rf::inv(&rf::square(n, |i, j| Z(c0[i][j] * LIGHT.powi(2), 0.)))?
        .into_iter()
        .map(|a| a.into_iter().map(|v| v.0).collect::<Vec<_>>())
        .collect::<Vec<_>>();
    let mode = |a: f64, b: f64| json!({"z_ohm":1./(LIGHT*(a*b).sqrt()),"velocity_m_s":LIGHT*(b/a).sqrt(),"effective_er":a/b});
    let mut r = json!({"level":3,"metrics":{"charge_relative":balance,"energy_relative":energy,"nodes":nx*ny},"port_count":n,"rhs_per_factor":n,"port1_clamped":mode(c[0][0],c0[0][0]),"scope":"Quasi-TEM Maxwell C, L from vacuum inverse. Finite box Neumann sides, staircase copper, perfect electrodes. Refine pitch and expand open space."});
    if n == 2 {
        r["metrics"]["coupling"] = json!(-c[0][1] / (c[0][0] * c[1][1]).sqrt());
        if (c[0][0] / c[1][1] - 1.)
            .abs()
            .max((c0[0][0] / c0[1][1] - 1.).abs())
            < 1e-5
        {
            let odd = mode(c[0][0] - c[0][1], c0[0][0] - c0[0][1]);
            let even = mode(c[0][0] + c[0][1], c0[0][0] + c0[0][1]);
            r["metrics"]["diff_ohm"] = json!(2. * pos(&odd, "z_ohm")?);
            r["metrics"]["common_ohm"] = json!(pos(&even, "z_ohm")? / 2.);
            r["odd"] = odd;
            r["even"] = even;
        }
    }
    if balance.max(energy) > 1e-6 {
        r["status"] = json!("unconverged")
    }
    if q["detail"] == true {
        r["c_f_m"] = json!(c);
        r["l_h_m"] = json!(l);
        r["c0_f_m"] = json!(c0);
        r["numeric"] = json!(stats)
    }
    if !fields.is_empty() {
        r["field"] = json!({"x_um":x,"y_um":y,"v_m":fields})
    }
    Ok(r)
}
