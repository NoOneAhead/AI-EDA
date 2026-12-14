use super::*;
use std::cmp::Reverse;
use std::collections::BinaryHeap;
fn endpoint(b: &Board, n: &str, q: &Value, key: &str, idx: usize) -> Res<String> {
    let id = if q.get(key).is_some() {
        string(q, key)?
    } else {
        &b.pads[b.nets[n][idx]].id
    };
    let pin = ir::port(b, id)?;
    if pin.net != n {
        return Err(invalid(key));
    }
    Ok(pin.id.clone())
}
fn projection(a: Pt, z: Pt, u: Pt, v: Pt) -> Option<(f64, f64)> {
    let Pt(dx, dy) = z.minus(a);
    let (x, y) = (dx.signum(), dy.signum());
    let dot = |p: Pt| p.0 * x + p.1 * y;
    let norm = ((x * x + y * y) as f64).sqrt();
    let dist = |p: Pt| (p.0 * y - p.1 * x).abs() as f64 / norm;
    let b = u.minus(a);
    let c = v.minus(a);
    if x == 0 && y == 0 || b.0 * y - b.1 * x != c.0 * y - c.1 * x {
        return None;
    }
    let len = dot(b).max(dot(c)).min(dot(z.minus(a))) - 0.max(dot(b).min(dot(c)));
    (len > 0).then(|| (len as f64 / norm, dist(b)))
}
pub(super) fn adjacent(d: &Design, q: &Value, lines: &mut line::Lines) -> V {
    let b = &d.board;
    let tr = pos(q, "rise_s")?;
    let v = pos(q, "swing_v")?;
    let mut best = vec![];
    let mut work = 0;
    for (n, r) in &d.routes {
        if q.get("net").is_some() && q["net"] != *n {
            continue;
        }
        for (k, s) in &d.routes {
            if k == n || q.get("net").is_none() && k < n {
                continue;
            }
            if q.get("other").is_some() && q["other"] != *k {
                continue;
            }
            let mut pair = None;
            for &(a, z, l) in &r.lines {
                for &(u, t, m) in &s.lines {
                    work += 1;
                    if work > 15_000_000 {
                        return Err("E_LIMIT segment pairs".into());
                    }
                    if m != l {
                        continue;
                    }
                    if let Some((len, centre)) = projection(a, z, u, t) {
                        let gap = centre - (b.width_on(n, l) + b.width_on(k, l)) as f64 / 2.;
                        if gap <= 0. || gap > 5000. {
                            continue;
                        }
                        if pair.is_none_or(|(f, _, _, _)| f < len / gap) {
                            pair = Some((len / gap, len, gap, l))
                        }
                    }
                }
            }
            if let Some(x) = pair {
                best.push((n, k, x))
            }
        }
    }
    best.sort_by(|a, b| b.2.0.total_cmp(&a.2.0));
    let mut ranks = vec![];
    let mut unsupported = 0;
    for (n, k, (_, len, gap, l)) in best.iter().take(count(q, "screen", 24, 128)?).copied() {
        let w = (b.width_on(n, l) + b.width_on(k, l)) / 2;
        let Ok(mut c) = line::board_section(b, l, w) else {
            unsupported += 1;
            continue;
        };
        c["gap_um"] = json!(gap);
        let r = lines.section(&c)?;
        let a = &r["even"];
        let o = &r["odd"];
        let kl = num(&r["metrics"], "mutual_h_m")? * 2. / (num(a, "l_h_m")? + num(o, "l_h_m")?);
        let kc = num(&r["metrics"], "cm_f_m")? * 2. / (num(a, "c_f_m")? + num(o, "c_f_m")?);
        let dt = |p: &Value| len * 1e-6 * p["delay_s_m"].as_f64().unwrap();
        let near = v * (kl + kc).abs() / 4. * ((dt(a) + dt(o)) / tr).min(1.);
        let far = v * 0.5 * ((dt(a) - dt(o)) / tr).abs().min(1.);
        ranks.push(json!({"nets":[n,k],"layer":l,"run_um":len,"gap_um":gap,"near_v":near,"far_v":far,"peak_v":near.max(far),"c_mut_f":r["metrics"]["cm_f_m"].as_f64().unwrap()*len*1e-6,"m_h":r["metrics"]["mutual_h_m"].as_f64().unwrap()*len*1e-6}))
    }
    ranks.sort_by(|a, b| {
        b["peak_v"]
            .as_f64()
            .unwrap()
            .total_cmp(&a["peak_v"].as_f64().unwrap())
    });
    let high = ranks
        .first()
        .ok_or("E_UNSUPPORTED no eligible parallel runs with declared reference")?["peak_v"]
        .clone();
    if q["detail"] != true {
        ranks.truncate(3)
    }
    Ok(
        json!({"level":1,"scope":"weak coupling step estimate for matched lines using static modes, mean width, one longest normalized overlap per pair, not a global bound","metrics":{"crosstalk_v":high},"eligible_pairs":best.len(),"no_reference":unsupported,"risks":ranks}),
    )
}
fn wire(x: &Value, l: usize) -> String {
    format!("n{}_{}_{}", x[0], x[1], l)
}
fn shortest(paths: &[(String, String, f64)], start: &str, end: &str) -> Res<(f64, usize)> {
    let mut links = BTreeMap::<&str, Vec<(&str, u64)>>::new();
    for (a, b, t) in paths {
        let w = (t * 1e18) as u64;
        links.entry(a).or_default().push((b, w));
        links.entry(b).or_default().push((a, w))
    }
    let branches = links.values().filter(|v| v.len() > 2).count();
    let mut seen = BTreeSet::new();
    let mut q = BinaryHeap::from([Reverse((0u64, start))]);
    while let Some(Reverse((dist, a))) = q.pop() {
        if a == end {
            return Ok((dist as f64 * 1e-18, branches));
        }
        if !seen.insert(a) {
            continue;
        }
        if let Some(list) = links.get(a) {
            for &(b, t) in list {
                q.push(Reverse((dist.saturating_add(t), b)))
            }
        }
    }
    Err("E_UNSUPPORTED disconnected centerline".into())
}
pub(super) fn run(d: &Design, q: &Value, m: &ir::Material, lines: &mut line::Lines) -> V {
    let b = &d.board;
    let net = string(q, "net")?;
    let _pads = b
        .nets
        .get(net)
        .filter(|v| v.len() >= 2)
        .ok_or("E_NODE signal net")?;
    let (src, dst) = (
        endpoint(b, net, q, "from", 0)?,
        endpoint(b, net, q, "to", 1)?,
    );
    let label = |p: &str| -> Res<String> {
        let Pt(x, y) = b.pad(p)?.entry(b.rules.grid);
        Ok(format!("n{x}_{y}_1"))
    };
    let (start, end) = (label(&src)?, label(&dst)?);
    let copper = crate::electric::pcb::extract(
        d,
        &json!({"from":src,"net":net,"temp_c":m.temp,"rho20":m.rho,"alpha":m.alpha,"material":"copper","plating_um":q["plating_um"],"loads":{(dst.as_str()):1.0},"detail":true}),
    )?;
    let mut path = vec![];
    let mut parts = vec![];
    let mut details = vec![];
    let (mut low, mut high, mut lsum, mut csum, mut total) = (f64::INFINITY, 0f64, 0., 0., 0.);
    let freq = real(q, "frequency_hz", 0.)?;
    if freq < 0. {
        return Err(invalid("frequency_hz"));
    }
    let sections = count(q, "sections", 12, 256)?;
    let full = d.routes[net].length().max(1) as f64;
    let tan = if freq > 0. {
        m.at("fr4", "tan_delta", q)?
    } else {
        0.
    };
    let mut z0 = None;
    for (i, seg) in copper["branches"].as_array().unwrap().iter().enumerate() {
        let len = pos(seg, "length_um")?;
        let mut r = pos(seg, "ohm")?;
        let mut cap = 0.;
        let ind;
        let dt;
        let (a, z);
        let mut per = json!(null);
        if let Some(l) = seg["layer"].as_u64() {
            let k = l as usize;
            a = wire(&seg["a_um"], k);
            z = wire(&seg["b_um"], k);
            let mut x = if let Some(ref_layer) = q.get("assume_reference") {
                let ref_layer = if ref_layer == "opposite" && b.stack.count() == 2 {
                    3 - k
                } else {
                    ref_layer
                        .as_u64()
                        .filter(|&l| l > 0 && l as usize <= b.stack.count())
                        .ok_or("E_QUERY assume_reference")? as usize
                };
                if k == ref_layer {
                    return Err(invalid("reference on signal layer"));
                }
                let thick = b.stack.copper[k - 1].thickness;
                let sep = b.stack.distance(k, ref_layer) as f64
                    - (thick + b.stack.copper[ref_layer - 1].thickness) as f64 / 2.;
                json!({"height_um":sep,"copper_um":thick,"width_um":b.width_on(net,k),"er":pos(q,"er")?})
            } else {
                line::board_section(b, k, b.width_on(net, k))?
            };
            if q.get("gap_um").is_some() {
                x["gap_um"] = q["gap_um"].clone()
            }
            let solved = lines.section(&x)?;
            let mode = if q.get("gap_um").is_some() {
                &solved["odd"]
            } else {
                &solved["metrics"]
            };
            let impedance = pos(mode, "z_ohm")?;
            low = low.min(impedance);
            high = high.max(impedance);
            if a == start || z == start {
                z0 = Some(impedance)
            }
            let lpm = pos(mode, "l_h_m")?;
            let cpm = pos(mode, "c_f_m")?;
            cap = cpm * len * 1e-6;
            ind = lpm * len * 1e-6;
            dt = pos(mode, "delay_s_m")? * len * 1e-6;
            if freq > 0. {
                let depth = (m.resistivity(m.temp)? / (4e-7 * PI * PI * freq)).sqrt() * 1e6;
                r *= (pos(seg, "copper_um")? / (2. * depth)).max(1.);
            }
            per = json!({"layer":l,"z":impedance,"r_ohm_m":r*1e6/len,"l_h_m":lpm,"g_s_m":2.*PI*freq*tan*cpm,"c_f_m":cpm,"section":x,"mode":solved["metrics"]});
        } else {
            a = wire(&seg["at_um"], seg["layers"][0].as_u64().unwrap() as usize);
            z = wire(&seg["at_um"], seg["layers"][1].as_u64().unwrap() as usize);
            ind = dynamic::barrel_h(len, pos(seg, "finished_hole_um")?);
            dt = 0.;
        }
        path.push((a.clone(), z.clone(), dt));
        total += dt;
        lsum += ind;
        csum += cap;
        let cells = if cap == 0. {
            1
        } else {
            (len * sections as f64 / full).ceil().max(1.) as usize
        };
        let n = cells as f64;
        details
            .push(json!({"from":a,"to":z,"ohm":r,"henry":ind,"farad":cap,"delay_s":dt,"rlgc":per}));
        let mut last = a.clone();
        for j in 0..cells {
            let key = format!("_{i}_{j}");
            let next = if j + 1 == cells {
                z.clone()
            } else {
                format!("t{key}")
            };
            let mid = format!("m{key}");
            parts.push(json!([format!("r{key}"), "R", last, mid, r / n]));
            parts.push(json!([format!("l{key}"), "L", mid, next, ind / n]));
            if cap > 0. {
                for (h, node) in [last.as_str(), next.as_str()].into_iter().enumerate() {
                    parts.push(json!([
                        format!("c{key}_{h}"),
                        "C",
                        node,
                        "0",
                        cap / (2. * n)
                    ]));
                    if freq > 0. && tan > 0. {
                        parts.push(json!([
                            format!("g{key}_{h}"),
                            "R",
                            node,
                            "0",
                            n / (PI * freq * tan * cap)
                        ]))
                    }
                }
            }
            last = next;
            if parts.len() > 3000 {
                return Err("E_LIMIT pi sections".into());
            }
        }
    }
    let (delay, branches) = shortest(&path, &start, &end)?;
    let dc = &copper["drops"][&dst];
    let mut out = json!({"level":2,"scope":"segmented RLGC pi, ideal plane reference, centreline contacts, barrel partial L without delay, fixed loss frequency, modal gap if specified, no protocol compliance","metrics":{"r_dc_ohm":dc["path_ohm"],"sum_l_h":lsum,"sum_c_f":csum,"delay_s":delay,"extra_s":(total-delay).max(0.),"branches":branches,"z_min_ohm":low,"z_max_ohm":high},"ports":[src,dst],"nodes":[start,end],"elements":parts.len(),"frequency_hz":freq});
    if q["detail"] == true {
        out["segments"] = Value::Array(details)
    }
    if q["op"] == "extract" {
        if q["circuit"] == true {
            out["circuit"] = json!({"parts":parts,"ground":"0","ports":[start,end]})
        }
        return Ok(out);
    }
    let driver = pos(q, "driver_ohm")?;
    let load = pos(q, "load_ohm")?;
    let tr = pos(q, "rise_s")?;
    let swing = pos(q, "swing_v")?;
    let z0 = z0.unwrap_or(low);
    positive(z0, "launch impedance")?;
    let stop = positive(
        real(q, "stop_s", (12. * delay + 5. * tr).max(10. * tr))?,
        "stop_s",
    )?;
    let step = positive(real(q, "step_s", tr.min(delay.max(1e-13)) / 16.)?, "step_s")?;
    if stop / step > 10000. || stop < tr {
        return Err(invalid("signal time budget"));
    }
    let falling = q["falling"] == true;
    let (init, last) = if falling { (swing, 0.) } else { (0., swing) };
    parts.push(
        json!(["drive","V","drive","0",init,{"wave":{"type":"pwl","points":[[0,init],[tr,last]]}}]),
    );
    parts.push(json!(["load", "R", end, "0", load]));
    if q.get("load_f").is_some() {
        parts.push(json!(["loadC", "C", end, "0", pos(q, "load_f")?]))
    }
    let term = if q.get("terms_ohm").is_some() {
        list(q, "terms_ohm", 32)?.clone()
    } else {
        vec![json!(0), json!((z0 - driver).max(0.))]
    };
    let mut scores = vec![];
    let mut best = f64::INFINITY;
    for item in term {
        let t = item
            .as_f64()
            .filter(|&t| t >= 0.)
            .ok_or("E_QUERY termination")?;
        let mut circuit = parts.clone();
        circuit.push(json!(["ohmic", "R", "drive", start, t + driver]));
        let root = json!({"parts":circuit});
        let final_v = last * load / (load + t + driver + pos(dc, "path_ohm")?);
        let scan = json!({"op":"tran","method":"trap","out":end,"step":step,"stop":stop,"waveform":true,"final_v":final_v});
        let mut trial = json!({});
        let result = dynamic::simulate(&root, &scan, &mut trial, q)?;
        let k = &result["metrics"];
        let over = num(k, "overshoot_v")?;
        let under = num(k, "undershoot_v")?;
        let error = (num(k, "end_v")? - last).abs();
        let score = over + under + error;
        let row = json!({"series_ohm":t,"overshoot_v":over,"undershoot_v":under,"settle_s":k["settle_s"],"rise_s":k["rise_s"],"fall_s":k["fall_s"],"tail_vpp":k["tail_ripple_v"],"end_error_v":error,"source_gamma":(driver+t-z0)/(driver+t+z0),"cost_v":score});
        if score < best {
            best = score;
            if q.get("ui_s").is_some() {
                if falling {
                    return Err(invalid("eye requires rising step"));
                }
                let e = eye(&result["waveform"], pos(q, "ui_s")?, delay, final_v)?;
                out["metrics"]["eye_open_v"] = e["center_opening_v"].clone();
                out["eye_tail_error_v"] = e["tail_error_v"].clone();
                if q["detail"] == true {
                    out["eye"] = e
                }
            }
            for key in ["waveform", "columns", "numeric", "analysis", "circuit"] {
                if trial.get(key).is_some() {
                    out[key] = trial[key].take()
                }
            }
            for (key, v) in row.as_object().unwrap() {
                out["metrics"][key] = v.clone()
            }
        }
        scores.push(row)
    }
    out["metrics"]["load_gamma_dc"] = json!((load - z0) / (load + z0));
    out["metrics"]["flight_over_edge"] = json!(delay / tr);
    let excursion =
        num(&out["metrics"], "overshoot_v")?.max(num(&out["metrics"], "undershoot_v")?) / swing;
    out["metrics"]["excursion_fraction"] = json!(excursion);
    out["risk"] = json!(if excursion > 0.1 {
        "high"
    } else if excursion > 0.05 || delay / tr > 0.5 {
        "review"
    } else {
        "lower"
    });
    out["action"] = json!(if num(&out["metrics"], "series_ohm")? > 0. {
        "test chosen series resistor and compare the other edge"
    } else {
        "check receiving thresholds and opposite edge"
    });
    if q["detail"] == true {
        out["trials"] = json!(scores)
    } else {
        out["compared"] = json!(scores.len())
    }
    Ok(out)
}

pub(super) fn pair(d: &Design, q: &Value, m: &ir::Material, lines: &mut line::Lines) -> V {
    let name = string(q, "net")?;
    let (mate, _) = d
        .board
        .constraints
        .partner(name)
        .ok_or("E_PAIR needs declared hard differential pair")?;
    let gap = pos(q, "gap_um")?;
    let mut lanes = vec![];
    let mut delays = vec![];
    let mut z = vec![];
    for (i, net) in [name, mate].into_iter().enumerate() {
        let mut input = q.clone();
        input["net"] = json!(net);
        if i == 1 {
            for k in ["from", "to"] {
                input.as_object_mut().unwrap().remove(k);
                if let Some(pin) = q.get(format!("mate_{k}")) {
                    input[k] = pin.clone()
                }
            }
        }
        input["op"] = json!("extract");
        let path = run(d, &input, m, lines)?;
        delays.push(num(&path["metrics"], "delay_s")?);
        z.push(num(&path["metrics"], "z_min_ohm")?);
        input["op"] = json!("signal");
        input["falling"] = json!(i == 1);
        lanes.push(input);
    }
    let step = positive(
        real(
            q,
            "step_s",
            delays[0].min(delays[1]).max(1e-13).min(pos(q, "rise_s")?) / 16.,
        )?,
        "step_s",
    )?;
    let tr = pos(q, "rise_s")?;
    let stop = positive(
        real(
            q,
            "stop_s",
            (10. * tr).max(12. * delays[0].max(delays[1]) + 5. * tr),
        )?,
        "stop_s",
    )?;
    let mut trials = vec![];
    let mut winner = Value::Null;
    let mut best = f64::INFINITY;
    let terms = if q.get("terms_ohm").is_some() {
        list(q, "terms_ohm", 12)?.clone()
    } else {
        vec![
            json!(0),
            json!(((z[0] + z[1]) / 2. - pos(q, "driver_ohm")?).max(0.)),
        ]
    };
    for term in terms {
        let mut results = vec![];
        let mut cost = 0.;
        for lane in &mut lanes {
            lane["terms_ohm"] = json!([term]);
            lane["step_s"] = json!(step);
            lane["stop_s"] = json!(stop);
            let v = run(d, lane, m, lines)?;
            cost += num(&v["metrics"], "cost_v")?;
            results.push(v);
        }
        trials.push(json!([term, cost]));
        if cost < best {
            best = cost;
            winner = json!({"level":2,"scope":"two physical paths, complementary odd-mode pi lines at stipulated uniform edge gap, common series termination, no mode conversion or certification","nets":[name,mate],"gap_um":gap,"delays_s":delays,"metrics":{"series_ohm":term,"cost_v":cost,"skew_s":(delays[0]-delays[1]).abs(),"delay_s":delays[0].max(delays[1]),"diff_ohm":z[0]+z[1]}});
            if q["waveform"] == true {
                let a = results[0]["waveform"]
                    .as_array()
                    .ok_or("E_NUMERIC waveform")?;
                let b = results[1]["waveform"]
                    .as_array()
                    .ok_or("E_NUMERIC waveform")?;
                if a.len() != b.len() {
                    return Err(invalid("waveform grids"));
                }
                let mut waves = vec![];
                for (x, y) in a.iter().zip(b) {
                    if x[0] != y[0] {
                        return Err(invalid("waveform grid"));
                    }
                    waves.push(json!([
                        x[0],
                        x[1].as_f64().ok_or("E_NUMERIC V")? - y[1].as_f64().ok_or("E_NUMERIC V")?
                    ]));
                }
                winner["waveform"] = Value::Array(waves);
                winner["columns"] = json!(["s", "differential_v"]);
            }
            if q["detail"] == true {
                winner["lanes"] = Value::Array(results)
            }
        }
    }
    winner["overlap_at_gap"] = json!([parallel(d, name, mate, gap), parallel(d, mate, name, gap)]);
    winner["trials"] = Value::Array(trials);
    Ok(winner)
}

// Linear step superposition over a full 7-bit maximal-length sequence.
// No clipping of a closed eye. Timing uses the receiver flight time.
fn eye(wave: &Value, ui: f64, delay: f64, final_v: f64) -> V {
    let a = wave.as_array().ok_or("E_NUMERIC samples")?;
    let mut points = Vec::new();
    for v in a {
        points.push((
            v[0].as_f64().ok_or("E_NUMERIC t")?,
            v[1].as_f64().ok_or("E_NUMERIC V")?,
        ))
    }
    if points.len() < 4
        || points
            .windows(2)
            .any(|w| w[1].0 <= w[0].0 || w[1].0 - w[0].0 > ui / 8.)
    {
        return Err(invalid("eye requires at least 8 samples per UI"));
    }
    let tail = points.last().unwrap().0;
    if tail < delay + ui || tail / ui > 128. {
        return Err(invalid("eye capture needs delay + UI through 128 UI"));
    }
    let step = |t: f64| {
        let i = points.partition_point(|p| p.0 < t);
        if i == 0 {
            return 0.;
        }
        if i == points.len() {
            return final_v;
        }
        let (t0, v) = points[i - 1];
        v + (points[i].1 - v) * (t - t0) / (points[i].0 - t0)
    };
    let mut state = 127u8;
    let bits = (0..127)
        .map(|_| {
            let x = state & 1;
            state = state >> 1 | (((state ^ (state >> 1)) & 1) << 6);
            f64::from(x)
        })
        .collect::<Vec<_>>();
    let mut envelope = vec![];
    for j in 0..32 {
        let sample = delay + ui * j as f64 / 32.;
        let mut low = f64::NEG_INFINITY;
        let mut high = f64::INFINITY;
        for i in 0..127 {
            let mut v = 0.;
            for k in 0..=(tail / ui).ceil() as usize + 1 {
                let t = sample + k as f64 * ui;
                v += bits[(i + 254 - k) % 127] * (step(t) - step(t - ui))
            }
            if bits[i] == 0. {
                low = low.max(v)
            } else {
                high = high.min(v)
            }
        }
        envelope.push(json!([j as f64 / 32., low, high, high - low]))
    }
    Ok(
        json!({"scope":"linear PRBS7, identical rise and fall, constant DC tail, no jitter, receiver, noise or mask certification","ui_s":ui,"tail_error_v":(points.last().unwrap().1-final_v).abs(),"center_opening_v":envelope[16][3],"phase_low_high_opening":envelope}),
    )
}

// Union of overlapping projections so that bends or parallel branches do not
// count the same longitudinal interval twice. A screening metric per lane.
fn parallel(d: &Design, n: &str, m: &str, edge: f64) -> Value {
    let mut length = 0.;
    let mut longest = 0f64;
    let b = &d.board;
    for &(a, z, l) in &d.routes[n].lines {
        let mut spans = vec![];
        let Pt(x, y) = z.minus(a);
        let len = (z.d2(a) as f64).sqrt();
        if len == 0. {
            continue;
        }
        let axis = |p: Pt| {
            let Pt(u, v) = p.minus(a);
            (f64::from(x) * f64::from(u) + f64::from(y) * f64::from(v)) / len
        };
        let threshold = edge + f64::from(b.width_on(n, l) + b.width_on(m, l)) / 2.;
        for &(u, v, k) in &d.routes[m].lines {
            if k == l && projection(a, z, u, v).is_some_and(|(_, sep)| sep <= threshold) {
                spans.push((axis(u).min(axis(v)).max(0.), axis(u).max(axis(v)).min(len)))
            }
        }
        spans.sort_by(|u, v| u.0.total_cmp(&v.0));
        let (mut from, mut end) = (0., 0.);
        for (lo, hi) in spans {
            if lo > end {
                from = lo;
                end = lo
            }
            length += (hi - end).max(0.);
            end = end.max(hi);
            longest = longest.max(end - from)
        }
    }
    json!({"net":n,"parallel_um":length,"longest_straight_um":longest,"uncoupled_um":(f64::from(d.routes[n].length())-length).max(0.),"vias":d.routes[n].vias.len()})
}
