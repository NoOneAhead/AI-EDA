//! Terminal-pair copper resistance on one fully verified HDI board.
//! Independent DC injections, not sources added to the design under test.
use super::*;

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Contact {
    a: String,
    b: String,
    current_a: f64,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    board: Deck,
    routes: Vec<Run>,
    contacts: Vec<Contact>,
    copper_c: f64,
    pitch_um: i32,
    plane_refinement: Option<usize>,
    #[serde(default)]
    detail: bool,
    #[serde(default)]
    matrices: bool,
}

struct Probe<'a> {
    contacts: &'a [Contact],
    temp: &'a [f64],
    matrices: bool,
    detail: bool,
}

impl Probe<'_> {
    fn solve(&self, g: &Net, k: &str, ids: &[usize], rows: &mut [Value]) -> V {
        let edges = g.edges(self.temp)?;
        require(
            !edges.is_empty()
                && g.rhs.len() > 1
                && edges.iter().all(|&(_, _, y)| y.is_finite() && y > 0.),
            "empty or invalid conductor",
        )?;
        let mut op = crate::physics::RailOperator::new(g.rhs.len(), &edges)?;
        let endpoints = ids
            .iter()
            .map(|&i| {
                let c = &self.contacts[i];
                let a = *g.ports.get(&c.a).ok_or("E_PORT unresolved start")?;
                let z = *g.ports.get(&c.b).ok_or("E_PORT unresolved stop")?;
                require(a != z, "equipotential contact")?;
                Ok((a, z))
            })
            .collect::<Res<Vec<_>>>()?;
        let mut matrix: Vec<Vec<f64>> = Vec::new();
        let mut balance = 0_f64;
        let mut reciprocity = 0_f64;
        for (pos, &i) in ids.iter().enumerate() {
            crate::job::checkpoint()?;
            let (a, z) = endpoints[pos];
            let c = &self.contacts[i];
            let (u, it) = op.response(a, z)?;
            let transfer: Vec<_> = endpoints.iter().map(|&(x, y)| u[x] - u[y]).collect();
            let r = transfer[pos];
            require(
                transfer.iter().all(|x| x.is_finite())
                    && c.current_a.is_finite()
                    && c.current_a > 0.
                    && c.current_a <= 10.,
                "invalid transfer or excitation",
            )?;
            require(
                r > 0. && u.iter().all(|x| x.is_finite()),
                "nonpositive or invalid resistance",
            )?;
            let mut current = vec![0.; u.len()];
            let mut losses = [0_f64; 3];
            for (&(x, y, s), br) in edges.iter().zip(&g.branches) {
                let volts = (u[x] - u[y]) * c.current_a;
                let amps = volts * s;
                current[x] += amps;
                current[y] -= amps;
                let index = match br.kind {
                    Kind::Trace => 0,
                    Kind::Barrel => 1,
                    Kind::Sheet => 2,
                };
                losses[index] += volts * amps;
            }
            let drop = r * c.current_a;
            let joule = losses.iter().sum::<f64>();
            let energy = (joule - drop * c.current_a).abs();
            current[a] -= c.current_a;
            current[z] += c.current_a;
            let residual = current.iter().map(|x| x.abs()).fold(0., f64::max);
            require(
                drop.is_finite()
                    && (drop * 1000.).is_finite()
                    && current.iter().all(|x| x.is_finite())
                    && residual < 1e-7
                    && energy <= 1e-10 + 1e-7 * joule
                    && joule.is_finite(),
                "conductor current or energy residual",
            )?;
            balance = balance.max(residual);
            for (j, prev) in matrix.iter().enumerate() {
                let err = (prev[pos] - transfer[j]).abs();
                require(
                    err <= 1e-7 && transfer[j].abs() <= (prev[j] * r).sqrt() + 1e-7,
                    "contact reciprocity or passivity",
                )?;
                reciprocity = reciprocity.max(err);
            }
            matrix.push(transfer);
            rows[i] = json!({"net":k,"a":c.a,"b":c.b,"current_a":c.current_a,"resistance_mohm":r*1000.,
            "drop_mv":drop*1000.,"loss_w":joule,"trace_w":losses[0],"barrel_w":losses[1],
            "plane_w":losses[2],"residual_a":residual,"balance_w":energy,"iterations":it});
        }
        let mut info = json!({"indices":ids,"nodes":g.rhs.len(),"edges":edges.len(),"plane":g.plane,"residual_a":balance,
       "reciprocity_ohm":reciprocity,"factor_reuses":ids.len()-1});
        if self.detail {
            info["transfer_ohm"] = json!(matrix);
        }
        if self.matrices {
            info["ports"] = json!(g.ports);
            info["conductance_s"] = json!(edges);
        }
        Ok(info)
    }
}

pub(in crate::hdi) fn run(q: &Value) -> V {
    let r: Request = parse(q)?;
    let h = r.pitch_um;
    let refine = r.plane_refinement.unwrap_or(1);
    require(
        r.op == "conductor_drop"
            && (1..=96).contains(&r.contacts.len())
            && (!r.matrices || r.detail)
            && (-50.0..=180.).contains(&r.copper_c)
            && (100..=1500).contains(&h)
            && matches!(refine, 1 | 2 | 4 | 5 | 8)
            && h % refine as i32 == 0
            && h / refine as i32 >= 40,
        "contact limits",
    )?;
    let b = Board::compile(r.board, &library()?)?;
    require(
        b.verify(&r.routes)?.is_empty(),
        "contacts require complete copper",
    )?;
    if b.d.rules.power.is_some() {
        route::power_audit(&b, &r.routes)?;
    }
    let mesh = Mesh {
        pitch: h,
        refine,
        nx: (b.d.size.0 / h) as usize,
        ny: (b.d.size.1 / h) as usize,
    };
    let cells = mesh.nx * mesh.ny * b.n();
    require(
        b.d.size.0 % h == 0 && b.d.size.1 % h == 0 && cells <= 300000 && mesh.nx > 1 && mesh.ny > 1,
        "contact mesh budget",
    )?;
    let mut groups: Map<&str, Vec<usize>> = Map::new();
    let pins: Map<_, _> = b
        .pins
        .iter()
        .map(|p| (p.id.as_str(), p.net.as_str()))
        .collect();
    for (i, c) in r.contacts.iter().enumerate() {
        let net = *pins.get(c.a.as_str()).ok_or("E_PORT unknown pin")?;
        require(
            c.a != c.b
                && pins.get(c.b.as_str()) == Some(&net)
                && !net.is_empty()
                && b.nets.contains_key(net)
                && c.current_a > 0.
                && c.current_a <= 10.,
            "contact polarity, net or current",
        )?;
        groups.entry(net).or_default().push(i);
    }
    require(groups.len() <= 16, "contact domain budget")?;
    let options = Probe {
        contacts: &r.contacts,
        temp: &vec![r.copper_c; cells],
        matrices: r.matrices,
        detail: r.detail,
    };
    let mut rows = vec![Value::Null; r.contacts.len()];
    let mut conductors = Map::new();
    let mut work = 0usize;
    let mut export = 0usize;
    for (k, ids) in &groups {
        let g = Net::assemble(&b, &r.routes, k, &mesh)?;
        work += ids.len() * g.rhs.len();
        export += g.branches.len();
        require(
            work <= 6_000_000 && (!r.matrices || (g.rhs.len() <= 60000 && export <= 300000)),
            "contact solve budget",
        )?;
        conductors.insert(k, options.solve(&g, k, ids, &mut rows)?);
    }
    let worst = rows
        .iter()
        .max_by(|x, y| {
            x["drop_mv"]
                .as_f64()
                .unwrap()
                .total_cmp(&y["drop_mv"].as_f64().unwrap())
        })
        .unwrap();
    let mut out = json!({"ok":true,"status":"computed","board":b.key,"routes_sha256":hash(&serde_json::to_string(&r.routes).unwrap()),
        "copper_c":r.copper_c,"pitch_um":h,"plane_refinement":refine,"probes":rows.len(),
        "worst":worst,"level":if groups.keys().any(|k|b.plane(k).is_some()){3}else{2},
        "qualified":false,"measured":false,"mesh_qualified":false,
        "scope":"Independent fixed-temperature same-net probes. Centreline copper, via walls and ideal contact nodes. No simultaneous load, contact impedance, package tie, switching, ampacity or thermal qualification."});
    if r.detail {
        out["contacts"] = Value::Array(rows);
        out["conductors"] = json!(conductors);
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn signed_transfer_and_faults() {
        let g = Net {
            ports: Map::from([
                ("A".into(), 0),
                ("B".into(), 1),
                ("C".into(), 2),
                ("X".into(), 0),
            ]),
            rhs: vec![0.; 3],
            branches: vec![
                Branch {
                    a: 0,
                    z: 1,
                    r20: 0.001,
                    kind: Kind::Trace,
                    cells: vec![0],
                },
                Branch {
                    a: 0,
                    z: 1,
                    r20: 0.001,
                    kind: Kind::Trace,
                    cells: vec![0],
                },
                Branch {
                    a: 1,
                    z: 2,
                    r20: 0.002,
                    kind: Kind::Barrel,
                    cells: vec![0],
                },
            ],
            ..Default::default()
        };
        let c = |a: &str, b: &str, current_a| Contact {
            a: a.into(),
            b: b.into(),
            current_a,
        };
        let contacts = [
            c("A", "C", 3.),
            c("C", "B", 0.1),
            c("X", "A", 1.),
            c("Q", "A", 1.),
            c("A", "B", f64::NAN),
        ];
        let options = Probe {
            contacts: &contacts,
            temp: &[20.],
            matrices: false,
            detail: true,
        };
        let mut rows = vec![Value::Null; 5];
        let m = options.solve(&g, "t", &[0, 1], &mut rows).unwrap();
        assert!((rows[0]["drop_mv"].as_f64().unwrap() - 7.5).abs() < 1e-10);
        assert!((rows[0]["loss_w"].as_f64().unwrap() - 0.0225).abs() < 1e-10);
        for (a, b) in [(0, 1), (1, 0)] {
            assert!((m["transfer_ohm"][a][b].as_f64().unwrap() + 0.002).abs() < 1e-11);
        }
        for i in 2..5 {
            assert!(options.solve(&g, "t", &[i], &mut rows).is_err());
        }
    }
}
