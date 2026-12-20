//! Fixed-temperature power and return extrema by reciprocal port responses.
//! Independent bounded current splits on each domain and return bank.
use super::*;
mod cut;

// The extrema and cut arguments both use the sign of every withdrawal.
// A DC signal circuit has additional signed sources on shared returns.
fn paired_case(row: &Value) -> Res<Case> {
    let case: Case = parse(&row["conditions"])?;
    require(
        case.bias_injections_a.is_empty(),
        "ordered rail proof requires paired loads without bias injections",
    )?;
    Ok(case)
}

type PairKey = (String, String);

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Domain {
    name: String,
    net: String,
    source: [String; 2],
    feed: Vec<String>,
    returns: Vec<String>,
    nominal_v: f64,
    current_a: f64,
    per_feed_max_a: Option<f64>,
    per_return_max_a: Option<f64>,
    basis: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    board: Deck,
    routes: Vec<Run>,
    domains: Vec<Domain>,
    copper_c: f64,
    max_drop_fraction: f64,
    pitch_um: i32,
    plane_refinement: Option<usize>,
    contact_refine_max: Option<usize>,
    #[serde(default)]
    circular_land: bool,
    #[serde(default)]
    polar_sheet: bool,
    #[serde(default)]
    detail: bool,
    #[serde(default)]
    matrices: bool,
}

impl Domain {
    fn bank(&self, i: usize) -> &[String] {
        if i == 0 { &self.feed } else { &self.returns }
    }
    fn cap(&self, i: usize) -> f64 {
        (if i == 0 {
            self.per_feed_max_a
        } else {
            self.per_return_max_a
        })
        .unwrap_or(self.current_a)
    }
}
struct Response {
    table: Map<PairKey, Map<String, f64>>,
    evidence: Value,
}
fn solve(g: &Net, requests: &Set<PairKey>, temp: &[f64], matrices: bool) -> Res<Response> {
    require(
        !matrices || g.rhs.len() <= 60000,
        "rail matrix export budget",
    )?;
    let edges = g.edges(temp)?;
    let mut op = crate::physics::RailOperator::new(g.rhs.len(), &edges)?;
    let mut table = Map::new();
    let mut peak: f64 = 0.;
    let mut iterations = 0;
    for (src, sink) in requests {
        let (a, z) = (g.ports[src], g.ports[sink]);
        let (v, it) = op.response(a, z)?;
        iterations += it;
        let mut residual = vec![0.; g.rhs.len()];
        residual[a] = 1.;
        residual[z] = -1.;
        for &(i, j, y) in &edges {
            let amps = (v[i] - v[j]) * y;
            residual[i] -= amps;
            residual[j] += amps;
        }
        peak = peak.max(residual.into_iter().map(f64::abs).fold(0., f64::max));
        require(peak < 1e-7 && v[a] >= v[z], "rail sensitivity residual")?;
        let ports = g.ports.iter().map(|(p, &i)| (p.clone(), v[i])).collect();
        table.insert((src.clone(), sink.clone()), ports);
    }
    let mut evidence = json!({"responses":table.len(),"reused":table.len().saturating_sub(1),
         "residual_a":peak,"iterations":iterations,"nodes":g.rhs.len(),"edges":edges.len(),"plane":g.plane});
    if matrices {
        evidence["ports"] = json!(g.ports);
        evidence["conductance_s"] = json!(edges);
    }
    Ok(Response { table, evidence })
}

// Compare the represented currents with one rounding. A rounded product
// can hide a deficit, even when the total equals the rounded product.
fn covers(total: f64, cap: f64, count: usize) -> bool {
    (1..=32).contains(&count)
        && (0.0..=10.).contains(&total)
        && (0.0..=100.).contains(&cap)
        && cap.mul_add(count as f64, -total) >= 0.
}

fn extreme(
    coefficients: &mut [(f64, &str)],
    total: f64,
    cap: f64,
    max: bool,
) -> Res<(f64, Map<String, f64>)> {
    require(
        covers(total, cap, coefficients.len()),
        "insufficient bank rating",
    )?;
    coefficients.sort_by(|a, b| {
        let order = a.0.total_cmp(&b.0);
        (if max { order.reverse() } else { order }).then(a.1.cmp(b.1))
    });
    let mut drop = 0.;
    let mut allocation = Map::new();
    for (i, &(gain, id)) in coefficients.iter().enumerate() {
        // All preceding terminals are filled to cap. Computing total-i*cap
        // directly avoids an accumulated residual or lost current tail.
        let left = cap.mul_add(-(i as f64), total);
        if left <= 0. {
            break;
        }
        let a = left.min(cap);
        drop += a * gain;
        allocation.insert(id.to_owned(), a);
    }
    Ok((drop, allocation))
}

pub(in crate::hdi) fn run(q: &Value) -> V {
    let r: Request = parse(q)?;
    let b = Board::compile(r.board, &library()?)?;
    let h = r.pitch_um;
    let mut refine = r.plane_refinement.unwrap_or(1);
    require(
        !r.polar_sheet || (refine > 1 && !r.circular_land && r.contact_refine_max.is_none()),
        "incompatible sheet mode",
    )?;
    let limit = r.contact_refine_max.unwrap_or(refine);
    require(
        !r.circular_land || refine > 1,
        "circular land needs adaptive mesh",
    )?;
    require(
        r.contact_refine_max.is_none()
            || (refine > 1 && limit >= refine && matches!(limit, 2 | 4 | 5 | 8)),
        "contact refinement needs adaptive mesh and a finite cap",
    )?;
    require(
        r.op == "rail_envelope"
            && (100..=1500).contains(&h)
            && b.d.size.0 % h == 0
            && b.d.size.1 % h == 0
            && matches!(refine, 1 | 2 | 4 | 5 | 8)
            && h % refine as i32 == 0
            && h / refine as i32 >= 40
            && (-50.0..=180.).contains(&r.copper_c)
            && (0.0..1.).contains(&r.max_drop_fraction)
            && r.max_drop_fraction > 0.
            && (1..=32).contains(&r.domains.len())
            && (!r.matrices || r.detail),
        "envelope limits",
    )?;
    require(
        b.verify(&r.routes)?.is_empty(),
        "envelope needs complete board",
    )?;
    let mut m = Mesh {
        nx: (b.d.size.0 / h) as usize,
        ny: (b.d.size.1 / h) as usize,
        pitch: h,
        refine,
    };
    let count = m.nx * m.ny * b.n();
    require(
        count <= 300000 && m.nx > 1 && m.ny > 1,
        "envelope grid budget",
    )?;
    let mut names = Set::new();
    let mut drivers = Map::new();
    let mut targets: Map<String, Set<PairKey>> = Map::new();
    let pins: Map<_, _> = b.pins.iter().map(|p| (p.id.as_str(), p)).collect();
    let mut work = 0;
    for d in &r.domains {
        require(
            !d.name.trim().is_empty()
                && names.insert(&d.name)
                && !d.basis.trim().is_empty()
                && !d.net.is_empty()
                && d.net != b.d.ground
                && (0.01..=100.).contains(&d.nominal_v)
                && (0.0..=10.).contains(&d.current_a)
                && d.feed.len() <= 32
                && d.returns.len() <= 32,
            "domain limits",
        )?;
        require(
            drivers
                .insert(&d.net, (&d.source, d.nominal_v))
                .is_none_or(|v| v == (&d.source, d.nominal_v)),
            "conflicting sources",
        )?;
        work += d.feed.len() * d.returns.len();
        require(work <= 2048, "envelope terminal budget")?;
        for i in 0..2 {
            let net = if i == 0 { &d.net } else { &b.d.ground };
            let src = &d.source[i];
            let p = pins.get(src.as_str()).ok_or("E_DOMAIN missing source")?;
            let terminals = d.bank(i);
            require(
                &p.net == net
                    && (i == 1 || p.role == "source")
                    && covers(d.current_a, d.cap(i), terminals.len()),
                "insufficient bank rating or polarity",
            )?;
            let mut seen = Set::new();
            for sink in terminals {
                let z = pins.get(sink.as_str()).ok_or("E_DOMAIN missing terminal")?;
                require(
                    &z.net == net && src != sink && seen.insert(sink),
                    "incorrect domain terminal",
                )?;
                targets
                    .entry(net.clone())
                    .or_default()
                    .insert((src.clone(), sink.clone()));
            }
        }
    }
    require(
        targets.len() <= 16 && targets.values().map(Set::len).sum::<usize>() <= 96,
        "port budget",
    )?;
    let temp = vec![r.copper_c; count];
    let mut responses = Map::new();
    let mut info = Map::new();
    let mut retries = Vec::new();
    // Restart every conductor at the same resolution. Only the explicit
    // missing-contact error is eligible for this retry, never non-convergence.
    'mesh: loop {
        responses.clear();
        info.clear();
        for (net, pairs) in &targets {
            let g =
                match Net::assemble_sheet(&b, &r.routes, net, &m, r.circular_land, r.polar_sheet) {
                    Ok(g) => g,
                    Err(e) if e == "E_HDI unresolved refined plane contact" => {
                        let next = [2, 4, 5, 8]
                            .into_iter()
                            .find(|&v| {
                                v > refine && v <= limit && h % v as i32 == 0 && h / v as i32 >= 40
                            })
                            .ok_or_else(|| e.clone())?;
                        retries.push(json!({"net":net,"error":e,"from":refine,"to":next}));
                        refine = next;
                        m.refine = refine;
                        continue 'mesh;
                    }
                    Err(e) => return Err(e),
                };
            let s = solve(&g, pairs, &temp, r.matrices)?;
            responses.insert(net.clone(), s.table);
            info.insert(net.clone(), s.evidence);
        }
        break;
    }
    let mut rows = vec![];
    let mut worst = f64::INFINITY;
    let mut limited = String::new();
    for d in &r.domains {
        let mut peak = -1.;
        let mut critical = Value::Null;
        for feed in &d.feed {
            for ret in &d.returns {
                let mut bounds = [0., 0.];
                let mut witnesses = [vec![], vec![]];
                for j in 0..2 {
                    let (net, port) = if j == 0 {
                        (&d.net, feed)
                    } else {
                        (&b.d.ground, ret)
                    };
                    let response = &responses[net][&(d.source[j].clone(), port.clone())];
                    for e in &r.domains {
                        if j == 0 && e.net != d.net {
                            continue;
                        }
                        let a = response[&e.source[j]];
                        let mut coefficients = e
                            .bank(j)
                            .iter()
                            .map(|id| (a - response[id], id.as_str()))
                            .collect::<Vec<_>>();
                        for k in 0..=1 {
                            let (drop, amps) =
                                extreme(&mut coefficients, e.current_a, e.cap(j), k == 1)?;
                            bounds[k] += drop;
                            if r.detail {
                                witnesses[k].push(json!({"domain":e.name,"bank":j,"source":e.source[j],"amps":amps,"drop_mv":drop*1000.}));
                            }
                        }
                    }
                }
                let k = usize::from(bounds[1].abs() >= bounds[0].abs());
                if bounds[k].abs() > peak {
                    peak = bounds[k].abs();
                    critical = json!({"terminals":[feed,ret],"range_mv":bounds.map(|x|x*1000.),"extreme_mv":bounds[k]*1000.});
                    if r.detail {
                        critical["witness"] = json!(witnesses[k]);
                    }
                }
            }
        }
        let margin = d.nominal_v * r.max_drop_fraction - peak;
        if margin < worst {
            worst = margin;
            limited = d.name.clone();
        }
        rows.push(json!({"name":d.name,"max_abs_mv":peak*1000.,"margin_mv":margin*1000.,"critical":critical}));
    }
    let mut out = json!({"ok":worst>=0.,"board":b.key,"domains":rows,"worst":limited,"min_margin_mv":worst*1000.,
        "pitch_um":h,"plane_refinement":refine,"copper_c":r.copper_c,"qualified":false,"measured":false,
        "scope":"Fixed-temperature linear DC envelope. Independent terminal banks, no package ties, dynamic loading, current-rating certification or mesh qualification."});
    if r.polar_sheet {
        out["polar_sheet"] = json!(true);
    }
    if r.circular_land {
        out["circular_land"] = json!(true);
    }
    if r.contact_refine_max.is_some() {
        out["contact_retries"] = json!(retries);
    }
    if r.detail {
        out["conductors"] = json!(info);
    }
    Ok(out)
}

// Solve the adjoint voltage differences once per ordered pair, independent
// of the number of current patterns. Only same-net differences are meaningful.
pub(in crate::hdi) fn differences(
    b: &Board,
    runs: &[Run],
    net: &str,
    pairs: &Set<PairKey>,
    cases: &[Value],
    pitch: i32,
) -> V {
    require(
        (1..=16).contains(&pairs.len()) && (1..=32).contains(&cases.len()),
        "difference case count",
    )?;
    let (m, g) = ordered_mesh(b, runs, net, pitch)?;
    let count = m.nx * m.ny * b.n();
    require(
        pairs
            .iter()
            .all(|(a, z)| a != z && g.ports.contains_key(a) && g.ports.contains_key(z)),
        "unrelated ports",
    )?;
    let response = solve(&g, pairs, &vec![75.; count], false)?;
    let mut records = vec![];
    let mut least = f64::INFINITY;
    let transfer: Vec<Value> = response
        .table
        .iter()
        .map(|((high, low), v)| json!({"higher":high, "lower":low, "volts_per_amp":v}))
        .collect();
    for row in cases {
        let c = paired_case(row)?;
        require((1..=64).contains(&c.loads.len()), "ordered load count")?;
        for ((a, z), v) in &response.table {
            let mut voltage = 0.;
            let mut current = 0.;
            for load in &c.loads {
                require((0.0..=100.).contains(&load.amps), "ordered load magnitude")?;
                for j in 0..2 {
                    let i = v.get(&load.source[j]);
                    let k = v.get(&load.sink[j]);
                    match (i, k) {
                        (Some(&i), Some(&k)) => {
                            current += load.amps;
                            voltage += load.amps * (i - k) * if j == 0 { 1. } else { -1. };
                        }
                        (None, None) => (),
                        _ => return Err("E_HDI unrelated load endpoints".into()),
                    }
                }
            }
            require(
                voltage.is_finite() && current > 0.,
                "ordered port excitation",
            )?;
            least = least.min(voltage);
            records.push(json!({"case":row["id"],"higher":a,"lower":z,"margin_uv":voltage*1e6}));
        }
    }
    Ok(
        json!({"rows":records,"cut":cut::certificate(b,&g,net,pairs,cases)?,"transfer":transfer,"minimum_uv":least*1e6,"net":net,"pitch_um":pitch,
        "refinement":m.refine,"copper_c":75.,"solver":response.evidence}),
    )
}

fn ordered_mesh(b: &Board, runs: &[Run], net: &str, pitch: i32) -> Res<(Mesh, Net)> {
    require(
        (100..=1500).contains(&pitch)
            && pitch % 4 == 0
            && pitch / 4 >= 40
            && b.d.size.0 % pitch == 0
            && b.d.size.1 % pitch == 0,
        "difference mesh or port budget",
    )?;
    let mut m = Mesh {
        nx: (b.d.size.0 / pitch) as usize,
        ny: (b.d.size.1 / pitch) as usize,
        pitch,
        refine: 4,
    };
    let count = m.nx * m.ny * b.n();
    require(
        count <= 300000 && b.verify(runs)?.is_empty(),
        "ordered port geometry",
    )?;
    let g = match Net::assemble(b, runs, net, &m) {
        Ok(g) => g,
        Err(e)
            if e == "E_HDI unresolved refined plane contact"
                && pitch % 5 == 0
                && pitch / 5 >= 40 =>
        {
            m.refine = 5;
            Net::assemble(b, runs, net, &m)?
        }
        Err(e) => return Err(e),
    };
    Ok((m, g))
}

// Structural test only. Remove the controlled pad and require every
// generator contact to be separated from every constrained lower port.
// Extra passive links between generator contacts cannot spoil this cut.
// This grants no load or voltage claim on the replacement assembly.
pub(in crate::hdi) fn bank_cut(
    b: &Board,
    runs: &[Run],
    net: &str,
    pairs: &Set<PairKey>,
    sources: &Set<String>,
    pitch: i32,
) -> V {
    let all: Set<_> = b
        .pins
        .iter()
        .filter(|p| p.net == net && p.role == "source")
        .map(|p| p.id.clone())
        .collect();
    require(
        &all == sources && (2..=8).contains(&all.len()) && (1..=16).contains(&pairs.len()),
        "bank cut source coverage",
    )?;
    let (_, g) = ordered_mesh(b, runs, net, pitch)?;
    let mut rows = vec![];
    for leader in sources {
        rows.push(cut::one_contact(&g, leader, pairs));
    }
    Ok(
        json!({"pitch_um":pitch,"net":net,"contacts":rows,"proved":rows.iter().all(|r|r["proved"]==true),
        "scope":"Structural DC separation for all listed source contacts, positive copper and passive sinks. No load, package, transient or numerical rail guarantee."}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn signed_return_currents_cannot_enter_a_paired_load_proof() {
        let mut row = json!({"conditions":{"basis":"test","pitch_um":500,"ambient_c":25,"h_w_m2k":10,
            "watts":{},"max_rise_c":30,"max_drop_fraction":0.03,
            "loads":[{"source":["F","G"],"sink":["A","B"],"voltage_v":3.3,"amps":0.02}]}});
        assert!(paired_case(&row).is_ok());
        row["conditions"]["bias_injections_a"] = json!({"G":0.005,"B":-0.005});
        assert!(paired_case(&row).is_err());
    }

    #[test]
    fn caps_and_signed_transfer() {
        let mut x = [(-0.2, "a"), (0.3, "b"), (0.7, "c")];
        let (v, a) = extreme(&mut x, 0.15, 0.1, true).unwrap();
        assert!((v - 0.085).abs() < 1e-12 && a["c"] == 0.1 && !a.contains_key("a"));
        let (v, a) = extreme(&mut x, 0.15, 0.1, false).unwrap();
        assert!((v + 0.005).abs() < 1e-12 && a["a"] == 0.1 && !a.contains_key("c"));
    }
    #[test]
    fn strict_bank_capacity() {
        let mut coeffs = [(1., "a"), (2., "b"), (3., "c")];
        let tiny = f64::from_bits(1);
        let cap = 0.1f64;
        let rounded_up = 3. * cap;
        assert!(rounded_up > 0.3);
        for total in [tiny, 9e-15] {
            assert!(extreme(&mut coeffs, total, 0., true).is_err());
        }
        assert!(!covers(0., 0., 0));
        assert!(extreme(&mut coeffs, rounded_up, cap, false).is_err());
        assert!(extreme(&mut coeffs, 0., 0., true).unwrap().1.is_empty());
        let (_, a) = extreme(&mut coeffs, 0.3, cap, true).unwrap();
        assert_eq!(a["c"], cap);
        assert_eq!(a["b"], cap);
        assert_eq!(a["a"], 0.3 - 2. * cap);
        assert!(covers(3. * tiny, tiny, 3));
        assert!(!covers(4. * tiny, tiny, 3));
    }
    #[test]
    fn bank_witness_does_not_lose_the_last_bit() {
        let mut coeffs = [
            (0., "a"),
            (0., "b"),
            (0., "c"),
            (0., "d"),
            (0., "e"),
            (1., "f"),
        ];
        // The f64 value of 0.3 is slightly below 3/10. Five payments of it
        // cannot fill the represented 1.5 A demand, even though 5*0.3 == 1.5.
        assert!(!covers(1.5, 0.3, 5));
        let (drop, a) = extreme(&mut coeffs, 1.5, 0.3, false).unwrap();
        assert_eq!(a["f"], 2f64.powi(-54));
        assert_eq!(drop, a["f"]);
    }
}
