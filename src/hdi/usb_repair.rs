//! Offline, bounded generation of independent USB-C routing candidates.
use super::*;
mod hardware;
pub(super) use hardware::project;
mod planning;
mod ports;
mod thermal;
#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields)]
struct Options {
    width_um: Option<Vec<i32>>,
    pitch_um: Option<Vec<i32>>,
    outer_um: Option<Vec<i32>>,
    trials: Option<usize>,
    fold_reserve_um: Option<i32>,
    min_trace_reserve_um: Option<i32>,
    min_numeric_margin_ohm: Option<f64>,
    #[serde(default)]
    thermal_repair: bool,
    // Internal project policy. Never let a request claim a verified fill.
    #[serde(skip)]
    review_outer: bool,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    design: Value,
    #[serde(default)]
    options: Options,
    #[serde(default)]
    detail: bool,
}
fn request(d: &Value) -> Value {
    json!({"op":"check","detail":true,"board":d["board"],"routes":d["result"]["routes"],"link":d["link"]})
}
fn reverse(q: &Value, p: &ports::Ports) -> Value {
    let mut r = q.clone();
    r["board"]["coupled"][0]["pins"][0] = json!(p.alternate);
    r
}
fn verify(q: &Value, p: &ports::Ports, row: &mut Value) -> V {
    let mut screens = vec![];
    let mut spare = f64::INFINITY;
    for (side, test) in [("primary", q.clone()), ("reverse", reverse(q, p))] {
        let mut spec = test.clone();
        spec["op"] = json!("link_optimize");
        spec["options"] = json!({"width":false,"pitch":false,"stack":false,"trials":1});
        let mut result = pair::link::tune::run(&spec)?;
        let selected = &result["history"][0];
        row[side] = json!({"mesh":selected["mesh"],"ranges":selected["refined_ranges"],
                    "geometry":result["source_audit"]["coupled"][0],
                    "full_trunk":result["source_audit"]["link"]["metrics"]["full_trunk"]});
        require(
            result["source_ok"] == true && result["changed"] == false,
            "two-mesh link gate",
        )?;
        for (j, expected) in p.protection.iter().enumerate() {
            require(
                result["audit"]["coupled"][0]["stubs"][j]
                    .as_array()
                    .is_some_and(|list| {
                        list.iter()
                            .any(|x| x["pin"] == *expected && x["length_um"] == 0)
                    }),
                "data protection missing from path",
            )?;
        }
        spare = spare.min(parse(&selected["mesh"]["margin_after_delta_ohm"])?);
        screens.push(
            json!({"orientation":side,"candidate":result["candidate"].take(),
        "audit":result["audit"].take(),"refined_audit":result["refined_audit"].take(),
        "selected":result["selected"].take()}),
        );
    }
    row["min_margin_ohm"] = json!(spare);
    Ok(json!(screens))
}

// Apply before adding DFT access. Both orientations, the plane clearance
// audit, mesh checks, and all operating points must see the revised copper.
fn fill_for_review(d: &mut Value) -> Res<()> {
    let lib = library()?;
    let mut board = Board::compile(parse(&d["board"])?, &lib)?;
    let mut runs: Vec<Run> = parse(&d["result"]["routes"])?;
    if d["stock"].is_object() {
        let local = carrier::seams::repair::trim_outer(&board, &mut runs, &Set::new())?;
        require(
            local["before_sha256"] == hash(&d["result"]["routes"].to_string()),
            "local repair input mismatch",
        )?;
        if local["before_sha256"] != local["after_sha256"] {
            let r = &mut d["result"];
            r["before_local"] = r["routes"].take();
            r["routes"] = json!(runs);
        }
        d["local_cleanup"] = local;
    }
    let fill = carrier::fill::repair_unconstrained_outer(&board, &mut runs, &Set::new())?;
    require(
        fill["before_sha256"] == hash(&d["result"]["routes"].to_string()),
        "USB input routing mismatch",
    )?;
    let appended = fill["before_sha256"] != fill["after_sha256"];
    let mut spread = false;
    if d["stock"].is_object() {
        let corners = d["link"]["corners"]
            .as_array()
            .ok_or("E_USB missing corners")?;
        let mut scale = 1.0f64;
        for c in corners {
            scale = scale.max(parse::<f64>(&c["dielectric_scale"])?);
        }
        let (after, trial, log) =
            carrier::copper_bridge::balance_reference(&board, &runs, &lib, scale)?;
        spread = log["changed"] == true;
        if spread {
            require(
                log["before_sha256"] == fill["after_sha256"]
                    && log["after_sha256"] == hash(&json!(trial).to_string()),
                "bridge prefix",
            )?;
            d["before_surface"] = json!({"board":d["board"],"routes":runs,"key":board.key});
            d["board"] = json!(after.d);
            d["result"]["key"] = json!(after.key);
            board = after;
            runs = trial;
        }
        d["ground_bridge"] = log;
    }
    if spread || appended || d["result"].get("before_local").is_some() {
        let link = pair::link::audit(&board, &runs, d, &[])?;
        require(link["ok"] == true, "USB link after copper repair")?;
        let mut lengths = vec![0_i64; board.n()];
        for &(a, z, l) in runs.iter().flat_map(|r| &r.lines) {
            lengths[l - 1] += (a.d2(z) as f64).sqrt().round() as i64;
        }
        d["link_metrics"] = link["metrics"].clone();
        let r = &mut d["result"];
        r["link"] = link;
        r["coupled"] = json!(pair::review(&board, &runs)?);
        r["return_risk"] = json!(physics::risk(&board, &runs));
        r["physics"] = physics::report(&board, &runs);
        if appended {
            r["before_fill"] = r["routes"].take();
        }
        r["routes"] = json!(runs);
        r["revision"] = json!(session::digest(r));
        r["length_um"] = json!(lengths.iter().sum::<i64>());
        r["layer_um"] = json!(lengths);
    }
    d["outer_fill"] = fill;
    Ok(())
}

fn explore(d: &mut Value, p: &ports::Ports, original: &Value, row: &mut Value, opt: &Options) -> V {
    for key in ["nets", "nc", "bom", "electrical", "link"] {
        require(d[key] == original[key], "electrical intent changed")?;
    }
    require(
        d["routed"] == true && d["ok"] == true,
        "route or nominal limit failed",
    )?;
    if opt.review_outer {
        fill_for_review(d)?;
        row["outer_fill"] = d["outer_fill"].clone();
        if d["ground_bridge"]["changed"] == true {
            row["before_surface_key"] = row["key"].clone();
            row["key"] = d["result"]["key"].clone();
        }
        if let Some(log) = d.get("local_cleanup") {
            row["local_cleanup"] = log.clone();
        }
    }
    let mut req = request(d);
    req["op"] = json!("power_access");
    req["repair"] = json!(true);
    if opt.review_outer {
        let drill = carrier::project::drill::plan(&d["board"], 15)?;
        req["fixture"] = json!({"drill_pressure":{
            "xy_each_um":drill["position_axis_um"],
            "tool_plus_um":drill["tool_plus_um"]
        }});
    }
    let access = dft::run(&req, None)?;
    row["probe_status"] = access["status"].clone();
    require(access["ok"] == true, "power access failed")?;
    if d["electrical"].get("receptacle").is_some() {
        usb::check_assembly(&access["board"], &d["electrical"])?;
    }
    let deck = Board::compile(parse(&access["board"])?, &library()?)?;
    let runs = parse::<Vec<Run>>(&access["routes"])?;
    require(deck.verify(&runs)?.is_empty(), "geometry after access")?;
    if d["stock"].is_object() || d["cooling"]["profile"]["antipad_reserve"] == true {
        usb::cooling::check_plane(&deck, &runs)?;
    }
    let reserve = ports::margin(&deck, &runs)?;
    row["trace_reserve_um"] = json!(reserve);
    require(
        reserve >= opt.min_trace_reserve_um.unwrap_or(6),
        "trace clearance reserve",
    )?;
    let fresh = json!({"op":"check","detail":true,"board":access["board"],"routes":access["routes"],"link":d["link"]});
    let screens = verify(&fresh, p, row)?;
    require(
        parse::<f64>(&row["min_margin_ohm"])? >= opt.min_numeric_margin_ohm.unwrap_or(1.0),
        "insufficient post-mesh impedance margin",
    )?;
    Ok(json!({"access":access,"screens":screens}))
}
// Resolve the computed heat source to a stable wire representation before
// solving. The compatibility parser may shift a decimal by one ULP. Keep
// measured inputs, operating points, limits and all residual tests intact.
fn persisted_watts(watts: f64) -> Res<f64> {
    require(watts.is_finite() && watts > 0., "invalid feedback power")?;
    let bits = watts.to_bits();
    for delta in 0..=4 {
        for b in [bits.saturating_add(delta), bits.saturating_sub(delta)] {
            let w = f64::from_bits(b);
            if w.is_finite()
                && w > 0.
                && serde_json::from_str::<f64>(&json!(w).to_string())
                    .is_ok_and(|saved| saved.to_bits() == b)
            {
                return Ok(w);
            }
        }
    }
    Err("E_HDI unstable feedback power".into())
}

#[test]
fn heat_feedback_survives_json_reopen() {
    let power = 5.25_f64 * 90.0 * 0.001 - 0.0006338196266715834;
    for center in [power, 1e-6, 0.01, 30.0, 1e3] {
        for bits in (center.to_bits() - 64)..=(center.to_bits() + 64) {
            let w = persisted_watts(f64::from_bits(bits)).unwrap();
            let request = json!({"conditions":{"watts":{"U.1":w}}});
            let wire = serde_json::to_vec(&request).unwrap();
            let saved: Value = serde_json::from_slice(&wire).unwrap();
            assert_eq!(
                saved["conditions"]["watts"]["U.1"]
                    .as_f64()
                    .unwrap()
                    .to_bits(),
                w.to_bits()
            );
            assert_eq!(serde_json::to_vec(&saved).unwrap(), wire);
            assert!(w.to_bits().abs_diff(bits) <= 4);
            assert_eq!(persisted_watts(w).unwrap().to_bits(), w.to_bits());
        }
    }
    for w in [0., -1., f64::NAN, f64::INFINITY] {
        assert!(persisted_watts(w).is_err());
    }
}

fn heat(p: &ports::Ports, request: &Value, chosen: &Value) -> V {
    assess(p, request, chosen, 500, 4, false)
}
fn assess(
    p: &ports::Ports,
    request: &Value,
    chosen: &Value,
    pitch: i32,
    refinement: usize,
    stress_only: bool,
) -> V {
    let q = &chosen["source"];
    let e = &chosen["design"]["electrical"];
    let [lo, hi] = parse::<[f64; 2]>(&q["vbus_v"])?;
    let nominal = parse::<f64>(if e["topology"] == "bus_ldo_io" {
        &e["normal_typ_ma"]
    } else {
        &e["bridge_and_pullup_typ_ma"]
    })?;
    let rated = parse::<f64>(&q["max_ma"])?;
    let mut cases = vec![];
    for (kind, v, i) in [
        ("bridge_typical_only", (lo + hi) / 2., nominal),
        ("budget_stress", hi, rated),
    ] {
        if stress_only && kind != "budget_stress" {
            continue;
        }
        let power = v * i * 0.001;
        let mut c = json!({"basis":"Offline, all input power becomes heat in copper and bridge. One return pair. No package, cable, useful exported power or clamp model.",
        "ambient_c":45,"h_w_m2k":10,"pitch_um":pitch,"plane_refinement":refinement,"max_rise_c":30,"max_drop_fraction":0.03,
        "heat_model":"slices","loads":[{"source":p.source,"sink":p.sink,"amps":i*0.001,"voltage_v":v}],"watts":{}});
        let mut feedback = vec![];
        let mut injected = power;
        for _ in 0..5 {
            c["watts"][&p.sink[1]] = json!(injected);
            let audit = query(
                &json!({"op":"rail_audit","board":request["board"],"routes":request["routes"],"conditions":c}),
                None,
            )?;
            if q["launch"]["thermal"].is_object() {
                require(
                    audit["board"].is_string() && audit["board"] == request["key"],
                    "thermal board identity",
                )?;
            }
            let loss = parse::<f64>(&audit["copper_w"])?;
            let residual = power - loss - injected;
            feedback
                .push(json!({"watts":injected,"residual_w":residual,"rise_k":audit["max_rise_k"]}));
            if residual.abs() <= 1e-7
                || audit["converged"] != true
                || feedback.len() == 5
                || power <= loss
            {
                cases.push(json!({"name":kind,"screened":residual.abs()<=1e-7&&audit["ok"]==true&&audit["converged"]==true,
                        "conditions":c,"power_balance":feedback,"audit":audit}));
                break;
            }
            injected = persisted_watts(power - loss)?;
        }
    }
    Ok(json!(cases))
}

pub(super) fn run(input: &Value) -> V {
    search(input, false)
}

fn search(input: &Value, review_outer: bool) -> V {
    let mut req: Request = parse(input)?;
    req.options.review_outer = review_outer;
    let opt = &req.options;
    let expanded;
    let base = if req.design["op"] == "hardware_brief" {
        require(
            req.design["stage"] == "review",
            "USB recovery requires a review request",
        )?;
        let mut q = req.design.clone();
        q["stage"] = json!("compile");
        expanded = brief::run(&q, None)?;
        &expanded["spec"]
    } else {
        &req.design
    };
    let reserve = opt.fold_reserve_um.unwrap_or(10);
    let trials = opt.trials.unwrap_or(4);
    require(
        req.op == "usb_repair"
            && base["op"] == "usb_uart"
            && base["stage"] == "route"
            && base["launch"].is_object()
            && base["link"]["full_trunk"] == true
            && base["link"]["corners"]
                .as_array()
                .is_some_and(|c| (1..=8).contains(&c.len()))
            && (1..=8).contains(&trials)
            && (0..=40).contains(&reserve)
            && opt
                .min_trace_reserve_um
                .is_none_or(|x| (0..=200).contains(&x))
            && opt
                .min_numeric_margin_ohm
                .is_none_or(|x| (0.0..=100.0).contains(&x))
            && base["budget"]
                .as_u64()
                .is_some_and(|n| n > 0 && n <= 2_000_000 / (trials as u64 + 1)),
        "USB repair needs a full route source, original link and bounded options",
    )?;
    if opt.thermal_repair {
        let plans = trials as u64 + 1 + thermal::EXTRA;
        require(
            base["launch"].get("thermal").is_none()
                && base["budget"]
                    .as_u64()
                    .is_some_and(|n| n <= 2_000_000 / (4 * plans)),
            "thermal search needs an unmodified source and bounded routing budget",
        )?;
    }
    let all = Instant::now();
    let mut original = base.clone();
    original["detail"] = json!(true);
    let start = Instant::now();
    let initial = usb::generate(&original, None, review_outer)?;
    let base_us = start.elapsed().as_micros();
    let b = Board::compile(parse(&initial["board"])?, &library()?)?;
    let ports = ports::read(&b, &initial)?;
    let old = request(&initial);
    let mut prior = json!({"routed":initial["routed"],"route_us":base_us,"trials":initial["trials"],
     "key":b.key,"metrics":initial["link_metrics"]});
    if initial["routed"] == true {
        let check = reverse(&old, &ports);
        prior["reverse"] = match query(&check, None) {
            Ok(v) => json!({"ok":v["ok"],"coupled":v["coupled"]}),
            Err(e) => json!({"ok":false,"reason":e}),
        };
        let mut opt = old.clone();
        opt["op"] = json!("link_optimize");
        prior["previous_optimization"] = match pair::link::tune::run(&opt) {
            Ok(v) => json!({"ok":v["ok"],"selected":v["selected"],"history":v["history"]}),
            Err(e) => json!({"ok":false,"reason":e}),
        };
    }
    let fixed = review_outer && initial["stock"].is_object();
    let reserve = if fixed && opt.fold_reserve_um.is_none() {
        opt.min_trace_reserve_um.unwrap_or(6)
    } else {
        reserve
    };
    let (plans, field_calls) = if fixed {
        planning::fixed(&b, &ports, &base["link"])?
    } else {
        planning::proposals(&b, &ports, &base["link"], opt)?
    };
    let mut history = vec![];
    let mut winner = None;
    for plan in plans.iter().take(trials) {
        let mut source = plan.request(base, reserve);
        if fixed {
            source["launch"]["via_pitch_um"] = json!(planning::drill_pitch(&b)?);
        } else if review_outer {
            source["launch"]["ep_corners"] = json!(true);
        }
        let start = Instant::now();
        let routed = usb::generate(&source, None, review_outer);
        let mut row = json!({"line_um":plan.width,"pitch_um":plan.pitch,"outer_um":plan.outer,"fold_reserve_um":reserve,
        "screen_estimate_ohm":plan.estimate,"estimated_margin_ohm":plan.score,"route_us":start.elapsed().as_micros()});
        if fixed {
            row["via_pitch_um"] = source["launch"]["via_pitch_um"].clone();
        }
        let t = Instant::now();
        let result = routed.and_then(|mut d| {
            row["trials"] = d["trials"].clone();
            row["open"] = d["result"]["open"].clone();
            row["failures"] = d["failures"].clone();
            if fixed {
                row["link_metrics"] = d["link_metrics"].clone();
            }
            row["key"] = d["result"]["key"].clone();
            let mut candidate = explore(&mut d, &ports, &initial, &mut row, opt)?;
            candidate["source"] = source;
            candidate["design"] = d;
            Ok(candidate)
        });
        row["audit_us"] = json!(t.elapsed().as_micros());
        row["link_ok"] = json!(result.is_ok());
        match result {
            Ok(v) => winner = Some(v),
            Err(e) => row["reason"] = json!(e),
        }
        history.push(row);
        if winner.is_some() {
            break;
        }
    }
    let mut out = json!({"ok":false,"link_ok":winner.is_some(),"status":"no_candidate","acceptance":"unknown",
     "source_sha256":hash(&base.to_string()),"trials":history.len(),"proposals":plans.len(),"planning_field_calls":field_calls,
     "protocol":false,"qualified":false,"measured":false,
     "scope":"Offline geometry and two-orientation sectional screen. No guarantee of maximum current, thermal limits, CC immunity, EMI, endpoint SI, assembly capability or compliance."});
    if req.design["op"] == "hardware_brief" {
        out["brief_sha256"] = json!(hash(&req.design.to_string()));
    }
    if let Some(mut v) = winner {
        let power = heat(&ports, &v["access"], &v);
        match power {
            Ok(cases) => {
                let ok = cases
                    .as_array()
                    .is_some_and(|a| a.len() == 2 && a.iter().all(|s| s["screened"] == true));
                out["ok"] = json!(ok);
                out["status"] = json!(if ok {
                    "conditional_screen"
                } else {
                    "stress_failed"
                });
                out["rise_k"] = cases[1]["audit"]["max_rise_k"].clone();
                v["power"] = cases;
            }
            Err(e) => {
                out["status"] = json!("power_unverified");
                out["reason"] = json!(e);
            }
        }
        let last = history.last().unwrap();
        out["selected"] = json!({"line_um":last["line_um"],"pitch_um":last["pitch_um"],"outer_um":last["outer_um"],
       "fold_reserve_um":reserve,"min_margin_ohm":last["min_margin_ohm"],"trace_reserve_um":last["trace_reserve_um"]});
        if fixed {
            out["thermal"] = json!({"status":if out["ok"]==true{"not_needed"}else{"stock_limit"}});
        } else if opt.thermal_repair {
            thermal::recover(&b, &ports, opt, &mut v, &mut out)?;
        }
        if req.detail {
            out["candidate"] = v;
        }
    }
    if opt.thermal_repair {
        let mut routes = 0u64;
        let mut attempts = 0u64;
        let mut placement = 0u64;
        let mut expansions = 0u64;
        let mut reroute = 0u64;
        let mut estimate = field_calls as u64;
        for job in std::iter::once(&prior)
            .chain(history.iter())
            .chain(out["thermal"]["history"].as_array().into_iter().flatten())
        {
            if let Some(cost) = job["route_us"].as_u64() {
                routes += 1;
                reroute += cost;
            }
            estimate += job["field_calls"].as_u64().unwrap_or(0);
            for attempt in job["trials"].as_array().into_iter().flatten() {
                attempts += 1;
                placement += attempt["placement_trials"].as_u64().unwrap_or(0);
                expansions += attempt["expanded"].as_u64().unwrap_or(0);
            }
        }
        out["search_cost"] = json!({"route_jobs":routes,"route_us":reroute,"layout_attempts":attempts,"placement_trials":placement,
           "expanded":expansions,"estimator_calls":estimate,"budget_per_route":base["budget"]});
        if !req.detail
            && let Some(t) = out["thermal"].as_object_mut()
        {
            t.remove("history");
            if let Some(prior) = t.get_mut("prior").and_then(Value::as_object_mut) {
                prior.remove("power");
                prior.remove("source");
            }
        }
    }
    out["elapsed_us"] = json!(all.elapsed().as_micros());
    if req.detail {
        out["ports"] = ports.report;
        out["baseline"] = prior;
        out["history"] = json!(history);
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn budget_rejected_before_build() {
        let base = json!({"op":"usb_uart","stage":"route","launch":{},"link":{"corners":[{}],"full_trunk":true}});
        for n in [0u64, 400001, u64::MAX] {
            let mut d = base.clone();
            d["budget"] = json!(n);
            let v = run(&json!({"op":"usb_repair","design":d})).unwrap_err();
            assert!(v.contains("bounded options"));
        }
    }

    #[test]
    fn isolated_branch_preserves_source() {
        let q = json!({"link":{"max_ohm":93.0},"launch":{"via_pitch_um":1110},"line_um":130});
        let p = planning::Plan {
            width: 140,
            pitch: 410,
            outer: 68,
            estimate: [1., 2.],
            score: 0.,
        };
        let v = p.request(&q, 8);
        assert_eq!(q["line_um"], 130);
        assert!(q["launch"].get("outer_um").is_none());
        assert_eq!(v["link"], q["link"]);
        assert_eq!(v["launch"]["via_pitch_um"], 1110);
        assert_eq!(v["pitch_um"], 410);
        assert_eq!(v["launch"]["fold_reserve_um"], 8);
    }
}
