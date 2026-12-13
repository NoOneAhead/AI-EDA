use super::*;
pub(super) fn run(q: &Value, m: &ir::Material) -> V {
    let op = string(q, "op")?;
    let rho = m.resistivity(m.temp)?;
    if op == "bars" || op == "barrel" {
        let mut gs = vec![];
        for b in list(q, "branches", 1024)? {
            let len = pos(b, "length_um")?;
            let r = if op == "bars" {
                rho * 1e6 * len / (pos(b, "width_um")? * pos(b, "thickness_um")?)
            } else {
                ir::barrel(len, pos(b, "drill_um")?, pos(b, "plating_um")?, rho)
            };
            gs.push(1. / positive(r, "R")?);
        }
        let r = 1. / gs.iter().sum::<f64>();
        return Ok(
            json!({"level":1,"metrics":{"resistance_ohm":r},"fractions":gs.iter().map(|g|g*r).collect::<Vec<_>>(),"scope":"parallel uniform conductors, no pad or crowding","temp_c":m.temp}),
        );
    }
    let limit = count(q, "iterations", 4000, 20000)?;
    if op == "network" {
        let n = count(q, "nodes", 0, 20000)?;
        if n == 0 {
            return Err(invalid("nodes"));
        }
        let idx = |x: &Value| {
            x.as_u64()
                .filter(|&i| i < n as u64)
                .map(|i| i as usize)
                .ok_or("E_QUERY index")
        };
        let mut a = Grid::new(n);
        for e in list(q, "thermal_links", 100000)? {
            a.edge(
                idx(&e[0])?,
                idx(&e[1])?,
                1. / positive(e[2].as_f64().unwrap_or(0.), "K/W")?,
            )
        }
        for item in list(q, "fixed_c", n)? {
            a.fix(idx(&item[0])?, item[1].as_f64().ok_or("E_QUERY C")?)?
        }
        for item in list(q, "sources_w", n)? {
            a.rhs[idx(&item[0])?] += item[1].as_f64().ok_or("E_QUERY W")?
        }
        let s = a.solve(None, 1e-10, limit)?;
        return Ok(
            json!({"level":2,"scope":"lumped K/W","numeric":s.stats(),"metrics":{"peak_c":s.x.iter().copied().fold(f64::NEG_INFINITY,f64::max)},"temperatures_c":s.x}),
        );
    }
    let nx = count(q, "nx", 64, 2000)?;
    let ny = count(q, "ny", 64, 2000)?;
    if nx < 2 || ny < 2 || nx * ny > 500000 {
        return Err(invalid("grid size"));
    }
    let dx = pos(q, "width_mm")? * 1e-3 / nx as f64;
    let dy = pos(q, "height_mm")? * 1e-3 / ny as f64;
    let thick = pos(q, "thickness_um")? * 1e-6;
    let thermal = op == "plate";
    let conductivity = if thermal { pos(q, "k")? } else { 1. / rho };
    let h = if thermal { real(q, "h", 0.)? } else { 0. };
    if h < 0. {
        return Err(invalid("h"));
    }
    let mut ids = vec![usize::MAX; nx * ny];
    let mut n = 0;
    if let Some(slots) = q.get("slots") {
        for rect in slots
            .as_array()
            .filter(|a| a.len() <= 200)
            .ok_or("E_QUERY slots")?
        {
            let mut xy = [0; 4];
            for j in 0..4 {
                xy[j] = rect[j].as_u64().ok_or("E_QUERY slot coordinate")? as usize
            }
            let [x, y, u, v] = xy;
            if x >= u || y >= v || u > nx || v > ny {
                return Err(invalid("slot"));
            }
            for j in y..v {
                ids[j * nx + x..j * nx + u].fill(0)
            }
        }
    }
    for i in &mut ids {
        if *i == 0 {
            *i = usize::MAX
        } else {
            *i = n;
            n += 1
        }
    }
    let mut a = Grid::new(n);
    let drive = if thermal {
        pos(q, "watts")?
    } else {
        pos(q, "amps")?
    };
    let pt = |k: &str| -> Res<usize> {
        let x = q[k][0].as_u64().unwrap_or(u64::MAX) as usize;
        let y = q[k][1].as_u64().unwrap_or(u64::MAX) as usize;
        if x >= nx || y >= ny || ids[y * nx + x] >= n {
            return Err(invalid(k));
        }
        Ok(ids[y * nx + x])
    };
    let mut boundary = vec![];
    let point = q.get("source").is_some();
    if point && thermal {
        return Err(invalid("plate source"));
    }
    let (src, snk) = if point {
        (pt("source")?, pt("sink")?)
    } else {
        (0, 0)
    };
    if point {
        if src == snk {
            return Err(invalid("port pair"));
        }
        a.fix(snk, 0.)?;
        a.rhs[src] = drive
    }
    let g = conductivity * thick;
    let gx = g * dy / dx;
    let gy = g * dx / dy;
    for y in 0..ny {
        for x in 0..nx {
            let j = y * nx + x;
            let i = ids[j];
            if i >= n {
                continue;
            }
            if x > 0 && ids[j - 1] < n {
                a.edge(i, ids[j - 1], gx)
            }
            if y > 0 && ids[j - nx] < n {
                a.edge(i, ids[j - nx], gy)
            }
            if thermal {
                a.shunt[i] = h * dx * dy;
                a.rhs[i] = drive / n as f64
            }
            if !point && x == 0 && !thermal {
                boundary.push(i)
            }
            if !point && x == nx - 1 && (!thermal || q["fixed_right"] == true) {
                a.shunt[i] += 2. * gx
            }
        }
    }
    if !thermal && !point {
        if boundary.len() != ny {
            return Err(invalid("use explicit contacts for slotted left edge"));
        }
        for &i in &boundary {
            a.rhs[i] = drive / ny as f64
        }
    }
    let tol = 1e-10 * drive.min(1.);
    let regular = n == nx * ny
        && !point
        && (!thermal || q["fixed_right"] == true)
        && (0.25..=4.).contains(&(gx / gy));
    let algorithm = if q.get("algorithm").is_some() {
        string(q, "algorithm")?
    } else {
        "auto"
    };
    let use_mg = match algorithm {
        "auto" => regular && n >= 1024,
        "multigrid" if regular => true,
        "ic0" => false,
        _ => return Err(invalid("algorithm or multigrid boundary")),
    };
    let mut solver = "ic0";
    let s = if use_mg {
        match multigrid::solve(&a, [nx, ny], [gx, gy, h * dx * dy], tol, limit) {
            Ok(x) => {
                solver = "multigrid";
                x
            }
            Err(_) if algorithm == "auto" => {
                solver = "multigrid->ic0";
                a.solve(None, tol, limit)?
            }
            Err(e) => return Err(e),
        }
    } else {
        a.solve(None, tol, limit)?
    };
    let max = s.x.iter().copied().fold(f64::NEG_INFINITY, f64::max);
    let loss = a
        .edges
        .iter()
        .map(|e| e.g * (s.x[e.a] - s.x[e.b]).powi(2))
        .sum::<f64>()
        + a.shunt
            .iter()
            .zip(&s.x)
            .map(|(g, v)| g * v * v)
            .sum::<f64>();
    let bal = (dot(&s.x, &a.rhs) - loss).abs();
    let exchanged = if point {
        a.edges
            .iter()
            .map(|e| {
                if e.a == snk {
                    e.g * s.x[e.b]
                } else if e.b == snk {
                    e.g * s.x[e.a]
                } else {
                    0.
                }
            })
            .sum()
    } else {
        dot(&a.shunt, &s.x)
    };
    if (exchanged - drive).abs() > drive * 1e-5 || bal > 1e-12 + loss * 1e-5 {
        return Err("E_RESIDUAL specimen balance".into());
    }
    let mut r = json!({"level":3,"numeric":s.stats(),"balance_error":(exchanged-drive).abs(),"quadratic_error":bal,"pitch_mm":[dx*1e3,dy*1e3],"scope":"cell centred FVM, insulated edges except specified ports, no fringe or contact loss"});
    r["algorithm"] = json!(solver);
    r["metrics"] = if thermal {
        json!({"rise_k":max,"mean_k":s.x.iter().sum::<f64>()/n as f64})
    } else {
        let v = if point {
            s.x[src]
        } else {
            boundary.iter().map(|&i| s.x[i]).sum::<f64>() / ny as f64
                + drive / (ny as f64 * 2. * gx)
        };
        json!({"resistance_ohm":v/drive,"voltage_v":v,"power_w":v*drive})
    };
    if q["matrix"] == true {
        r["system"] = a.export()
    }
    if q["field"] == true {
        r["values"] = json!(s.x)
    }
    Ok(r)
}
fn dot(a: &[f64], b: &[f64]) -> f64 {
    a.iter().zip(b).map(|(x, y)| x * y).sum()
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn uniform_sheet() {
        let mut cache = Cache::default();
        let mut q = json!({"op":"sheet","width_mm":21,"height_mm":10,"thickness_um":35,"amps":1,"nx":42,"ny":20});
        let a = cache.request(None, &q).unwrap();
        let r = a["metrics"]["resistance_ohm"].as_f64().unwrap();
        assert!((r / (1.724e-8 * 2.1 / 35e-6) - 1.).abs() < 1e-7);
        q["slots"] = json!([[18, 0, 22, 16]]);
        assert!(
            cache.request(None, &q).unwrap()["metrics"]["resistance_ohm"]
                .as_f64()
                .unwrap()
                > r
        );
        q["slots"] = json!([[18, 0, 22, 20]]);
        assert!(cache.request(None, &q).is_err())
    }
    #[test]
    fn plate() {
        let q = json!({"op":"plate","width_mm":40,"height_mm":20,"thickness_um":1600,"watts":0.04,"k":1,"h":10});
        let v = Cache::default().request(None, &q).unwrap();
        assert!((v["metrics"]["rise_k"].as_f64().unwrap() - 5.).abs() < 1e-6)
    }
}
