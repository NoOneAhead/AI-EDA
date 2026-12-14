//! Ordered terminal paths, including explicit series resistors. Split the
//! electrical graph at projected overlap endpoints before calculating RLGC.
use super::*;
use std::{cmp::Reverse, collections::BinaryHeap};
type Key = (Pt, usize);
fn pt(v: &Value) -> Pt {
    Pt(v[0].as_i64().unwrap() as i32, v[1].as_i64().unwrap() as i32)
}
fn ends(x: &Value) -> [Key; 2] {
    if let Some(l) = x["layer"].as_u64() {
        [(pt(&x["a_um"]), l as usize), (pt(&x["b_um"]), l as usize)]
    } else {
        [0, 1].map(|k| (pt(&x["at_um"]), x["layers"][k].as_u64().unwrap() as usize))
    }
}
fn ordered(branches: &[Value], start: Key, stop: Key) -> Res<Vec<(usize, Key, Key)>> {
    let mut graph = BTreeMap::<Key, Vec<_>>::new();
    for (i, x) in branches.iter().enumerate() {
        let [a, b] = ends(x);
        let d = (pos(x, "length_um")? * 1e6) as u64;
        graph.entry(a).or_default().push((d, i, b));
        graph.entry(b).or_default().push((d, i, a));
    }
    let mut prior = BTreeMap::new();
    let mut heap = BinaryHeap::from([Reverse((0u64, start, start, 0usize))]);
    while let Some(Reverse((d, u, p, i))) = heap.pop() {
        if prior.contains_key(&u) {
            continue;
        }
        prior.insert(u, (p, i));
        if u == stop {
            let mut path = vec![];
            let mut a = u;
            while a != start {
                let (z, k) = prior[&a];
                path.push((k, z, a));
                a = z
            }
            path.reverse();
            return Ok(path);
        }
        for &(len, k, v) in graph.get(&u).ok_or("E_NODE launch")? {
            if !prior.contains_key(&v) {
                heap.push(Reverse((d + len, v, u, k)))
            }
        }
    }
    Err("E_NODE disconnected route".into())
}
fn intervals(
    b: &Board,
    n: &str,
    a: Pt,
    z: Pt,
    l: usize,
    mate: Option<(&str, &Route)>,
) -> Vec<(f64, f64, Option<f64>)> {
    let v = z.minus(a);
    let len = (a.d2(z) as f64).sqrt();
    let dot = |p: Pt| (p.0 as f64 * v.0 as f64 + p.1 as f64 * v.1 as f64) / len;
    let cross = |p: Pt| p.0 as i64 * v.1 as i64 - p.1 as i64 * v.0 as i64;
    let mut cuts = vec![0., len];
    let mut bands = vec![];
    if let Some((other, r)) = mate {
        for &(x, y, k) in &r.lines {
            if k != l || cross(y.minus(x)) != 0 {
                continue;
            }
            let (u, t) = (dot(x.minus(a)), dot(y.minus(a)));
            let (lo, hi) = (u.min(t).max(0.), t.max(u).min(len));
            let gap = cross(x.minus(a)).abs() as f64 / len
                - (b.width_on(n, l) + b.width_on(other, l)) as f64 * 0.5;
            if hi - lo > 1e-6 && gap > 0. {
                cuts.extend([lo, hi]);
                bands.push((lo, hi, gap))
            }
        }
    }
    cuts.sort_by(f64::total_cmp);
    cuts.dedup_by(|x, y| (*x - *y).abs() < 1e-6);
    cuts.windows(2)
        .map(|w| {
            let m = (w[0] + w[1]) / 2.;
            (
                w[0],
                w[1],
                bands
                    .iter()
                    .filter(|v| v.0 <= m && v.1 >= m)
                    .map(|v| v.2)
                    .min_by(f64::total_cmp),
            )
        })
        .collect()
}
fn path(
    d: &Design,
    q: &Value,
    m: &ir::Material,
    lines: &mut line::Lines,
    cuts: &BTreeSet<(String, Pt, Pt, usize)>,
) -> V {
    let b = &d.board;
    let from = ir::port(b, string(q, "from")?)?;
    let to = ir::port(b, string(q, "to")?)?;
    let other = if let Some(name) = q.get("mate") {
        let n = name.as_str().ok_or_else(|| invalid("mate"))?;
        if n == from.net {
            return Err(invalid("distinct mate"));
        }
        Some((n, d.routes.get(n).ok_or("E_NODE mate")?))
    } else {
        None
    };
    let mut legs = vec![];
    let mut cursor = from;
    if q.get("series").is_some() {
        for item in list(q, "series", 16)? {
            let id = item.as_str().ok_or_else(|| invalid("series id"))?;
            let part = b
                .parts
                .iter()
                .find(|p| p.id == id && p.kind.starts_with('R'))
                .ok_or("E_UNSUPPORTED series resistor")?;
            let a = b.pad(&format!("{id}.1"))?;
            let z = b.pad(&format!("{id}.2"))?;
            let (a, z) = if a.net == cursor.net { (a, z) } else { (z, a) };
            let value = crate::electric::ir::num(&json!(part.value), "Ohm")?;
            if value < 0. || a.net == z.net {
                return Err(invalid("series resistor"));
            }
            legs.push((cursor, a, Some((id, value))));
            cursor = z
        }
    }
    legs.push((cursor, to, None));
    let mut pieces = vec![];
    let mut chain = vec![];
    let mut even = vec![];
    let mut branches = vec![];
    let mut pads = vec![];
    let (
        mut min,
        mut max,
        mut length,
        mut parallel,
        mut delay,
        mut vias,
        mut near,
        mut far,
        mut largest,
    ) = (f64::INFINITY, 0f64, 0., 0., 0., 0, 0., 0., 0f64);
    let mut at = Value::Null;
    let mut hits = 0;
    let mut count = 0;
    let mut previous = 0.;
    let mut interruptions = 0;
    let tan = rf::nonnegative(q, "tan_delta")?;
    let tr = positive(real(q, "rise_s", 1e-9)?, "rise_s")?;
    let swing = positive(real(q, "swing_v", 1.)?, "swing_v")?;
    let mut stations = BTreeSet::new();
    for (p, t, r) in legs {
        if p.net != t.net || p.id == t.id || p.face > 1 || t.face > 1 || !stations.insert(&p.net) {
            return Err(invalid("ordered unique net legs and top launch"));
        }
        let n = &p.net;
        let start = p.entry(b.rules.grid);
        let stop = t.entry(b.rules.grid);
        pads.push(json!([
            [p.id, point(p.at), p.size.0, p.size.1],
            [t.id, point(t.at), t.size.0, t.size.1]
        ]));
        let graph = crate::electric::pcb::extract(
            d,
            &json!({"from":p.id,"net":n,"temp_c":m.temp,"rho20":m.rho,"alpha":m.alpha,"material":"copper","plating_um":q["plating_um"],"loads":{(t.id.as_str()):1.0},"detail":true}),
        )?;
        let rows = graph["branches"].as_array().unwrap();
        let path = ordered(rows, (start, 1), (stop, 1))?;
        let taken = path.iter().map(|a| a.0).collect::<BTreeSet<_>>();
        for (k, x) in rows.iter().enumerate() {
            if !taken.contains(&k) {
                branches.push(json!({"net":n,"off_path":x}))
            }
        }
        for (k, (a, l), (z, j)) in path {
            let row = &rows[k];
            if l != j {
                let len = pos(row, "length_um")?;
                let x = json!({"kind":"series","r_ohm":row["ohm"],"l_h":dynamic::barrel_h(len,pos(row,"finished_hole_um")?)});
                pieces.push(
                    json!({"net":n,"via_um":point(a),"layers":[l,j],"model":x,"at_um":length}),
                );
                chain.push(x.clone());
                even.push(x);
                vias += 1;
                continue;
            }
            let width = b.width_on(n, l);
            let dx = z.minus(a);
            let len = (a.d2(z) as f64).sqrt();
            let coord = |s: f64| {
                [
                    a.0 as f64 + dx.0 as f64 * s / len,
                    a.1 as f64 + dx.1 as f64 * s / len,
                ]
            };
            let has_cut = cuts.iter().any(|(name, u, v, layer)| {
                name == n
                    && *layer == l
                    && Shape::stroke(*u, *v, 0).touches(Shape::circle(a, 0))
                    && Shape::stroke(*u, *v, 0).touches(Shape::circle(z, 0))
            });
            interruptions += usize::from(has_cut);
            for (lo, hi, gap) in intervals(b, n, a, z, l, other) {
                let dist = hi - lo;
                let mut sec = line::board_section(b, l, width)?;
                if let Some(g) = gap {
                    if other.is_some_and(|(o, _)| b.width_on(o, l) != width) {
                        return Err(
                            "E_UNSUPPORTED unequal coupled widths, use section_matrix".into()
                        );
                    }
                    sec["gap_um"] = json!(g);
                    parallel += dist;
                }
                for key in ["mesh_um", "cover_um", "cover_er"] {
                    if q.get(key).is_some() {
                        sec[key] = q[key].clone()
                    }
                }
                let s = lines.section(&sec)?;
                count += 1;
                hits += usize::from(s["hit"] == true);
                let (o, e) = if gap.is_some() {
                    (&s["odd"], &s["even"])
                } else {
                    (&s["metrics"], &s["metrics"])
                };
                let z0 = pos(o, "z_ohm")?;
                let dt = pos(o, "delay_s_m")? * dist * 1e-6;
                if previous > 0. && (z0 - previous).abs() > largest {
                    largest = (z0 - previous).abs();
                    at = json!([n, l, coord(lo)])
                }
                previous = z0;
                let r_m = pos(row, "ohm")? * 1e6 / len;
                let skin = if q["skin"] == true {
                    (PI * 4e-7 * PI * m.resistivity(m.temp)?).sqrt() / (2e-6 * width as f64)
                } else {
                    0.
                };
                let model = |v: &Value| json!({"kind":"rlgc","length_m":dist*1e-6,"r_m":r_m,"skin_ohm_m_sqrt_hz":skin,"l_m":v["l_h_m"],"c_m":v["c_f_m"],"tan_delta":tan});
                chain.push(model(o));
                even.push(model(e));
                if gap.is_some() {
                    let coupling = |k: &str| -> Res<f64> {
                        let a = pos(o, k)?;
                        let b = pos(e, k)?;
                        Ok((a - b).abs() / (a + b))
                    };
                    near += swing
                        * 0.25
                        * (coupling("l_h_m")? + coupling("c_f_m")?)
                        * (2. * dt / tr).min(1.);
                    far += swing
                        * 0.5
                        * ((pos(e, "delay_s_m")? * dist * 1e-6 - dt) / tr)
                            .abs()
                            .min(1.);
                }
                pieces.push(json!({"net":n,"layer":l,"a":coord(lo),"b":coord(hi),"length_um":dist,"offset_um":length,"gap_um":gap,"width_um":width,"section":sec,"z_ohm":z0,"delay_s":dt,"reference_cut":has_cut,"rlgc":model(o),"even":model(e)}));
                length += dist;
                min = min.min(z0);
                max = max.max(z0);
                delay += dt;
            }
        }
        if let Some((id, ohm)) = r {
            let v = json!({"kind":"series","r_ohm":ohm});
            chain.push(v.clone());
            even.push(v);
            pieces.push(json!({"part":id,"ohm":ohm,"offset_um":length}))
        }
    }
    if count == 0 {
        return Err("E_NODE empty path".into());
    }
    Ok(
        json!({"metrics":{"length_um":length,"delay_s":delay,"parallel_um":parallel,"uncoupled_um":length-parallel,"min_ohm":min,"max_ohm":max,"max_step_ohm":largest,"vias":vias,"reference_cut_edges":interruptions,"off_path_edges":branches.len(),"next_sum_v":q.get("rise_s").map(|_|near),"fext_sum_v":q.get("rise_s").map(|_|far)},"max_step_at":at,"sections":count,"hits":hits,"pads":pads,"pieces":pieces,"branches":branches,"chain":chain,"even":even}),
    )
}

pub(super) fn run(d: &Design, q: &Value, m: &ir::Material, lines: &mut line::Lines) -> V {
    let mut cuts = BTreeSet::new();
    crate::quality::walk(&d.board, &d.routes, &d.regions, |n, a, z, l, _| {
        cuts.insert((n.to_owned(), a, z, l));
    })?;
    let mut request = q.clone();
    let mut mate = None;
    if let Some(p) = q.get("pair") {
        let a = ir::port(&d.board, string(q, "from")?)?;
        let b = ir::port(&d.board, string(p, "from")?)?;
        request["mate"] = json!(b.net);
        let mut t = q.clone();
        t.as_object_mut().unwrap().remove("series");
        for (k, v) in p.as_object().ok_or("E_QUERY pair")? {
            t[k] = v.clone()
        }
        t["mate"] = json!(a.net);
        mate = Some(path(d, &t, m, lines, &cuts)?)
    }
    let mut a = path(d, &request, m, lines, &cuts)?;
    let mut out = json!({"level":2,"metrics":a["metrics"],"max_step_at":a["max_step_at"],"sections":a["sections"],"hits":a["hits"],"scope":"Ordered shortest top-pad path, 2D local quasi-TEM, matched weak-coupling absolute sums. Cuts flagged, ideal planes assumed. Pad discontinuities, bends and off-path loading excluded. Via series RL. No protocol evidence."});
    if let Some(t) = &mate {
        out["mate_metrics"] = t["metrics"].clone();
        out["metrics"]["skew_s"] =
            json!((pos(&a["metrics"], "delay_s")? - pos(&t["metrics"], "delay_s")?).abs());
        out["metrics"]["diff_range_ohm"] = json!([
            2. * pos(&a["metrics"], "min_ohm")?.min(pos(&t["metrics"], "min_ohm")?),
            2. * pos(&a["metrics"], "max_ohm")?.max(pos(&t["metrics"], "max_ohm")?)
        ]);
    }
    if q.get("hz").is_some() {
        if num(&a["metrics"], "off_path_edges")? > 0. && q["allow_unloaded"] != true {
            return Err("E_UNSUPPORTED off-path branches require explicit allow_unloaded".into());
        }
        let f = rf::hz(q)?;
        let z = pos(q, "z0")?;
        let s = rf::line(&a, &f, z)?;
        let mut waves = rf::report(q, &f, &s, z)?;
        if let Some(t) = &mate {
            if num(&t["metrics"], "off_path_edges")? > 0. && q["allow_unloaded"] != true {
                return Err("E_UNSUPPORTED off-path mate".into());
            }
            let v = rf::line(t, &f, z)?;
            let even = |p: &Value| rf::line(&json!({"chain":p["even"]}), &f, z);
            let (u, w) = (even(&a)?, even(t)?);
            let mut single = vec![];
            let mut diff = vec![];
            let mut peak = 0f64;
            for k in 0..f.len() {
                // Differential skew as a matched receiver-side rotation. Unitary
                // congruence preserves passivity and reciprocal symmetry.
                let phi =
                    PI * f[k] * (pos(&a["metrics"], "delay_s")? - pos(&t["metrics"], "delay_s")?);
                let rotate = rf::square(4, |i, j| match (i, j) {
                    (0, 0) | (2, 2) => rf::Z::ONE,
                    (1, 1) | (3, 3) => rf::Z(phi.cos(), 0.),
                    (1, 3) | (3, 1) => rf::Z(0., -phi.sin()),
                    _ => rf::Z::default(),
                });
                let modes = rf::square(4, |i, j| {
                    let (p, r) = (i % 2, j % 2);
                    let val = match (i < 2, j < 2) {
                        (true, true) => s[k][p][r] + v[k][p][r],
                        (false, false) => u[k][p][r] + w[k][p][r],
                        _ => rf::Z::default(),
                    };
                    val * rf::Z(0.5, 0.)
                });
                let m = rf::mul(&rf::mul(&rotate, &modes), &rotate);
                peak = peak.max(m[3][0].abs());
                diff.push(rf::square(2, |i, j| m[i][j]));
                let unit = rf::square(4, |i, j| {
                    rf::Z(
                        (if j % 2 != i / 2 {
                            0.
                        } else if j < 2 && i % 2 == 1 {
                            -1.
                        } else {
                            1.
                        }) / 2f64.sqrt(),
                        0.,
                    )
                });
                single.push(rf::mul(
                    &rf::mul(&unit, &m),
                    &rf::square(4, |i, j| unit[j][i]),
                ))
            }
            out["metrics"]["scd21_proxy"] = json!(peak);
            out["conversion_model"] = json!(
                "Average separately segmented odd/even paths. Skew-only receiver rotation about mean delay. Single-ended order +in,-in,+out,-out. Approximation only."
            );
            let mut opts = q.clone();
            opts["time"] = json!(false);
            out["four_port"] = rf::report(&opts, &f, &single, z)?;
            if out["four_port"]["passive_samples"] != true {
                out["status"] = json!("review")
            }
            waves = rf::report(q, &f, &diff, z)?;
        }
        out["response"] = waves;
    }
    if q["detail"] == true {
        for t in std::iter::once(&mut a).chain(mate.iter_mut()) {
            t.as_object_mut().unwrap().remove("chain");
            t.as_object_mut().unwrap().remove("even");
        }
        out["path"] = a;
        out["mate"] = json!(mate)
    }
    Ok(out)
}
