//! DC Dirichlet-to-Neumann map for an arbitrary set of contacts on one net.
//! Clamp each contact in turn, use the integrated flux at the other contacts
//! as the off-diagonal admittance. A separate MNA solve verifies the reduction.
use super::*;
pub(super) fn run(d: &Design, q: &Value, m: &ir::Material) -> V {
    let b = &d.board;
    let pins = list(q, "ports", 24)?
        .iter()
        .map(|id| ir::port(b, id.as_str().ok_or("E_PIN contact")?))
        .collect::<Res<Vec<_>>>()?;
    let n = pins.len();
    let net = &pins[0].net;
    if n < 2
        || pins.iter().any(|p| &p.net != net)
        || pins.iter().map(|p| &p.id).collect::<BTreeSet<_>>().len() != n
    {
        return Err(invalid("unique ports on one net"));
    }
    let mesh = mesh::Store::default().mesh(d, net, q)?;
    if n * mesh.cells.len() > 3_000_000 {
        return Err("E_LIMIT multiport work".into());
    }
    let nodes = pins.iter().map(|p| mesh.ports[&p.id]).collect::<Vec<_>>();
    let mut a = Grid::new(mesh.cells.len());
    for f in &mesh.faces {
        a.edge(f.a, f.b, f.area * 1e-6 / (m.resistivity(m.temp)? * f.len))
    }
    let mut cols = vec![];
    let (mut residual, mut kcl, mut it) = (0f64, 0f64, 0);
    let mut nz = 0;
    for &p in &nodes {
        for &i in &nodes {
            a.fixed[i] = Some(f64::from(i == p))
        }
        let s = a.solve(None, 1e-9, count(q, "iterations", 5000, 20000)?)?;
        let mut current = vec![0.; s.x.len()];
        for f in &a.edges {
            let flow = f.g * (s.x[f.a] - s.x[f.b]);
            current[f.a] += flow;
            current[f.b] -= flow
        }
        let col = nodes.iter().map(|&i| current[i]).collect::<Vec<_>>();
        kcl = kcl.max(col.iter().sum::<f64>().abs());
        residual = residual.max(s.error);
        it += s.iter;
        nz = s.nz;
        cols.push(col);
    }
    let mut parts = vec![];
    let mut skew = 0f64;
    let mut omitted = 0.;
    for (i, row) in cols.iter().enumerate() {
        for (j, r) in cols[..i].iter().enumerate() {
            let g = -(row[j] + r[i]) / 2.;
            skew = skew.max((row[j] - r[i]).abs());
            if g > 1e-9 {
                parts.push(json!([
                    format!("mesh_{i}_{j}"),
                    "R",
                    pins[i].id,
                    pins[j].id,
                    1. / g
                ]))
            } else {
                omitted += g.abs()
            }
        }
    }
    if skew.max(kcl).max(omitted) > 1e-5 {
        return Err(format!(
            "E_RESIDUAL admittance asymmetry={skew} kcl={kcl} omitted={omitted}"
        ));
    }
    let root = json!({"ground":pins[0].id,"parts":parts,"temp_c":m.temp});
    let mut check = root.clone();
    let mut ref_sys = a;
    for &i in &nodes {
        ref_sys.fixed[i] = None
    }
    ref_sys.fix(nodes[0], 0.)?;
    for (i, &node) in nodes.iter().enumerate().skip(1) {
        let w = i as f64 / n as f64;
        ref_sys.rhs[node] = w;
        check["parts"].as_array_mut().unwrap().push(json!([
            format!("test{i}"),
            "I",
            pins[0].id,
            pins[i].id,
            w
        ]));
    }
    let res = crate::electric::run(&check, &json!({"op":"dc","detail":true}))?;
    let sheet = ref_sys.solve(None, 1e-10, 5000)?;
    let mut diff = 0f64;
    for (p, &node) in pins.iter().zip(&nodes).skip(1) {
        diff = diff.max((num(&res["metrics"], &format!("v:{}", p.id))? - sheet.x[node]).abs());
    }
    if diff > 1e-8 || res["status"] != "pass" {
        return Err(format!("E_RESIDUAL port reduction {diff} V"));
    }
    let mut out = json!({"level":3,"scope":"Isothermal passive DC Schur reduction, first pin is local datum. No frequency-dependent spreading or package contacts.","net":net,"ports":pins.iter().map(|p|&p.id).collect::<Vec<_>>(),"branches":parts.len(),"numeric":{"nodes":sheet.x.len(),"nonzero":nz,"iterations":it,"residual_a":residual,"kcl_a":kcl},"metrics":{"reciprocity_s":skew,"omitted_s":omitted,"mna_delta_v":diff}});
    if q["matrix"] == true {
        out["columns_s"] = json!(cols)
    }
    if q["circuit"] == true {
        out["circuit"] = root.clone()
    }
    if let Some(analysis) = q.get("analysis") {
        let mut circuit = root;
        circuit["parts"]
            .as_array_mut()
            .unwrap()
            .extend_from_slice(list(q, "extra", 256)?);
        out["electrical"] = crate::electric::run(&circuit, analysis)?;
        out["status"] = out["electrical"]["status"].clone();
    }
    Ok(out)
}
