//! Explicit, shared thermal nodes. No automatic mapping from a JC Foster fit.
use super::*;
pub(super) fn run(q: &Value) -> V {
    let nodes = list(q, "nodes", 64)?;
    let n = nodes.len();
    let mut capacity = vec![];
    let mut temps = vec![];
    let mut names = BTreeSet::new();
    let mut sink = vec![0.; n];
    let mut fixed = vec![0.; n];
    let mut connected = BTreeSet::new();
    for (i, x) in nodes.iter().enumerate() {
        if !names.insert(string(x, "name")?) {
            return Err(invalid("duplicate node"));
        }
        capacity.push(pos(x, "j_k")?);
        temps.push(num(x, "initial_c")?);
        if let Some(b) = x.get("boundary") {
            sink[i] = 1. / pos(b, "k_w")?;
            fixed[i] = num(b, "temp_c")?;
            connected.insert(i);
        }
    }
    let mut links = vec![];
    for e in list(q, "links", 1024)? {
        let (i, j, k): (usize, usize, f64) =
            serde_json::from_value(e.clone()).map_err(|_| invalid("link"))?;
        if i >= n || j >= n || i == j {
            return Err(invalid("thermal node"));
        }
        links.push((i, j, 1. / positive(k, "thermal resistance")?));
    }
    for _ in 0..n {
        for &(i, j, _) in &links {
            if connected.contains(&i) || connected.contains(&j) {
                connected.extend([i, j])
            }
        }
    }
    if n == 0 || connected.len() != n {
        return Err(invalid("missing physical boundary"));
    }
    let source = string(q, "basis")?;
    let dt = pos(q, "step_s")?;
    let mut peak = temps.clone();
    let mut trace = vec![];
    let mut elapsed = 0.;
    let mut count = 0usize;
    let mut input = 0.;
    let mut heat = 0.;
    let mut stored = 0.;
    for d in list(q, "power", 4096)? {
        let t = pos(d, "duration_s")?;
        let steps = (t / dt).ceil().max(1.) as usize;
        if steps > 100000 - count {
            return Err("E_LIMIT thermal steps".into());
        }
        count += steps;
        let h = t / steps as f64;
        let w: Vec<f64> = serde_json::from_value(d["w"].clone()).map_err(|_| invalid("power"))?;
        if w.len() != n || w.iter().any(|p| *p < 0.) {
            return Err(invalid("heat sources"));
        }
        let diag: Vec<_> = (0..n).map(|i| capacity[i] / h + sink[i]).collect();
        for _ in 0..steps {
            let rhs = (0..n)
                .map(|i| w[i] + temps[i] * capacity[i] / h + fixed[i] * sink[i])
                .collect();
            let (next, _) = crate::physics::layered_solve(rhs, diag.clone(), &links, None)?;
            for i in 0..n {
                input += w[i] * h;
                heat += (next[i] - fixed[i]) * sink[i] * h;
                stored += (next[i] - temps[i]) * capacity[i];
                peak[i] = peak[i].max(next[i]);
            }
            temps = next;
        }
        elapsed += t;
        trace.push(json!([elapsed, temps]));
    }
    let error = (input - stored - heat).abs();
    let mut v = json!({"ok":error<1e-7*(input+heat.abs()+1.),"steps":count,"peak_c":peak,"end_c":temps,"source_j":input,"boundary_j":heat,"delta_j":stored,"residual_j":error,"basis":source,"qualified":false,"junction_c":null,"scope":"Explicit lumped thermal nodes, backward Euler. No inferred die-to-board path."});
    if q["detail"] == true {
        v["trace"] = json!(trace)
    }
    Ok(v)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn no_implicit_sink() {
        let mut q = json!({"basis":"test","nodes":[{"name":"a","j_k":1,"initial_c":25},{"name":"b","j_k":1,"initial_c":25}],"links":[[0,1,1]],"step_s":0.01,"power":[{"duration_s":2,"w":[1,0]}],"detail":true});
        assert!(run(&q).is_err());
        q["nodes"][1]["boundary"] = json!({"k_w":1,"temp_c":25});
        let r = run(&q).unwrap();
        assert!(r["ok"] == true && r["end_c"][1].as_f64().unwrap() > 25.);
    }
}
