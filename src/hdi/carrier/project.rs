//! Compile a controller intent, rank supply networks and repair contact
//! geometry before a fresh DFT and rail review of the actual copper.
use super::*;
pub(in crate::hdi) mod drill;
mod reinforce;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Limits {
    ambient_c: [f64; 2],
    outline: String,
    solder_mask: String,
    finish: String,
    max_temperature_rise_c: f64,
    minimum_trace_gap_mm: [f64; 2],
    min_finished_via_mm: f64,
    dc_path_drop_fraction_max: f64,
    interface: String,
    manufacture: String,
    budget: Budget,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Budget {
    time_s: u64,
    rss_mib: u64,
    logical_cpus: usize,
    manual_edits: usize,
}
fn limits(v: &Value, source: &Value) -> Res<Limits> {
    let r: Limits = parse(v)?;
    let ambient: [f64; 2] = parse(&source["ambient_c"])?;
    require(
        r.ambient_c == ambient
            && r.outline == "rect"
            && r.solder_mask == "both"
            && r.finish == "ENIG"
            && (1.0..=number(source, "max_rise_c")?).contains(&r.max_temperature_rise_c)
            && (0.0001..=number(source, "max_drop_fraction")?)
                .contains(&r.dc_path_drop_fraction_max)
            && r.minimum_trace_gap_mm
                .iter()
                .all(|x| (0.001..=0.15).contains(x))
            && (0.001..=0.275).contains(&r.min_finished_via_mm)
            && !r.interface.trim().is_empty()
            && !r.manufacture.trim().is_empty()
            && r.budget.time_s > 0
            && r.budget.logical_cpus > 0
            && r.budget.rss_mib > 0
            && r.budget.manual_edits == 0,
        "unsupported physical requirements or resource bounds",
    )?;
    Ok(r)
}

pub(in crate::hdi) fn check_conditions(v: &Value, spec: &Value) -> Res<()> {
    let l: Limits = parse(v)?;
    require(
        l.ambient_c.iter().all(|t| t.is_finite())
            && l.ambient_c[0] <= l.ambient_c[1]
            && spec
                .get("ambient_c")
                .is_none_or(|ts| parse::<[f64; 2]>(ts).ok() == Some(l.ambient_c))
            && l.outline == "rect"
            && l.solder_mask == "both"
            && l.finish == "ENIG"
            && l.max_temperature_rise_c > 0.
            && l.dc_path_drop_fraction_max > 0.
            && l.dc_path_drop_fraction_max < 1.
            && l.budget.manual_edits == 0
            && l.budget.time_s > 0
            && l.budget.rss_mib > 0
            && l.budget.logical_cpus > 0
            && !l.interface.trim().is_empty()
            && !l.manufacture.trim().is_empty(),
        "unsupported common design conditions",
    )
}
pub(in crate::hdi) fn check_rules(v: &Value, spec: &Value, d: &Value) -> Res<()> {
    let l: Limits = parse(v)?;
    let allows = |field: &str, minimum: f64| {
        d[field]
            .as_f64()
            .is_some_and(|n| minimum > 0. && n >= minimum * 1000.)
    };
    require(
        d["size"] == spec["size_um"]
            && d["copper"]
                .as_array()
                .is_some_and(|rows| spec["layers"] == rows.len())
            && allows("line", l.minimum_trace_gap_mm[0])
            && allows("gap", l.minimum_trace_gap_mm[1])
            && allows("min_finished_um", l.min_finished_via_mm),
        "board outside declared outline, layers, line or hole limits",
    )
}

fn traced(mut plan: Value, stock: &Value) -> V {
    let d = &mut plan["board"];
    d["rules"]["probe_opening_um"] = json!(600);
    d["copper"] = stock["copper_um"].clone();
    d["dielectric"] = stock["dielectric_um"].clone();
    d["through_um"] = stock["through_um"].clone();
    d["rules"]["power"]["spread_max_um"] = json!(1200);
    for p in d["parts"].as_array_mut().ok_or("E_PROJECT parts")? {
        for l in p["package"]["lands"]
            .as_object_mut()
            .ok_or("E_PROJECT lands")?
            .values_mut()
        {
            let size: Pt = parse(&l["size"])?;
            let mask: Pt = parse(&l["mask"])?;
            l["mask"] = json!(Pt(mask.0.max(size.0 + 100), mask.1.max(size.1 + 100)));
        }
    }
    Ok(plan)
}

fn base(t: &Value, c: &Circuit, plan: &Value, lib: &Value, mode: Layout, evidence: &Value) -> V {
    let mut priority = Set::new();
    if mode == Layout::Surface {
        for (up, _) in balance::orders(
            &evidence["source"]["controller"],
            &evidence["supply_groups"],
        )? {
            priority.insert(up);
        }
    }
    let result = layout_policy(t, c, plan, lib, mode, &priority)?;
    if result["ok"] != true {
        return Ok(
            json!({"ok":false,"stage":"routing","history":result["history"],"open":result["open"]}),
        );
    }
    let swapped;
    let c = if mode == Layout::Surface {
        swapped = smt_headers::rebind(c, &result["substitution"])?;
        &swapped
    } else {
        c
    };
    // Fixture position plus diagonal drill misregistration and the radius
    // increment from tool tolerance. The acceptance fixture stays unchanged.
    let reserve = (mode == Layout::Surface).then_some(170);
    let access = dft::run(
        &json!({"op":"power_access","board":result["board"],"routes":result["routes"],"search_reserve_um":reserve,"repair":true,"detail":true}),
        None,
    )?;
    require(access["ok"] == true, "test access")?;
    let b = Board::compile(parse(&access["board"])?, lib)?;
    let copper: Vec<Run> = parse(&access["routes"])?;
    let schematic = json!({"bom":c.a.bom,"nets":c.a.nets,"nc":c.a.nc});
    fabrication::terminals(&schematic, &b)?;
    require(b.verify(&copper)?.is_empty(), "project connectivity")?;
    let bypass = json!(c.bypass);
    check_links(&b, &copper, &bypass)?;
    let mut assigned = json!({"ok":true,"status":"review_only","board":access["board"],"key":b.key,"base_key":b.key,
        "routes":copper,"open":[],"fixture":access["fixture"],"contacts":access["contacts"],
        "bypass":bypass,"schematic":schematic,"headers":c.interface.get("headers_override").unwrap_or(&t["headers"]),"mux":t["mux"],
        "terminal_map":c.map,"roles":c.roles,"changes":c.moves,"history":result["history"],
        "qualified":false,"measured":false,"production":false});
    if mode == Layout::Surface {
        assigned["substitution"] = result["substitution"].clone();
    }
    Ok(assigned)
}

fn check(d: &Value, b: &Board, runs: &[Run], s: &Value) -> V {
    check_links(b, runs, &d["bypass"])?;
    let q = physics::rail::audit(b, runs, &json!({"conditions":s}))?;
    let g = &d["regulation"];
    check_rail(g, &g["limits"], s.clone(), q)
}
fn worst_case(d: &Value) -> Res<&Value> {
    let cases = d["physical"]["cases"].as_array().ok_or("E_PROJECT cases")?;
    let mut winner = None;
    let mut peak = 0.;
    for c in cases {
        let loads: Map<String, f64> = parse(&c["conditions"]["watts"])?;
        require(
            !loads.is_empty() && loads.values().all(|v| v.is_finite() && *v >= 0.),
            "heat source values",
        )?;
        let total = loads.values().sum::<f64>();
        if total > peak {
            winner = Some(c);
            peak = total;
        }
    }
    winner.ok_or_else(|| "E_PROJECT missing heat cases".into())
}

fn repair(d: &mut Value, lib: &Value, evidence: &Value, records: &mut Vec<Value>) -> Res<bool> {
    let b = Board::compile(parse(&d["board"])?, lib)?;
    let origin: Vec<Run> = parse(&d["routes"])?;
    // The final fabrication review still solves every supplied load.
    // Multi-resolution stress testing follows the highest total injection,
    // never the last row of the input.
    let screen = worst_case(d)?;
    let c = screen["conditions"].clone();
    let stress_id = screen["id"].clone();
    for (count, parallel) in [
        (None, false),
        (Some(0), false),
        (Some(0), true),
        (Some(1), false),
        (Some(2), false),
        (Some(1), true),
    ] {
        let mut routes = origin.clone();
        let branch = if parallel {
            match flare::parallel::reinforce(&b, &mut routes, &c) {
                Ok(v) => Some(v),
                Err(e) => {
                    records.push(json!({"parallel":true,"spokes":count,"error":e}));
                    continue;
                }
            }
        } else {
            None
        };
        let mut changes = match count {
            None => json!({}),
            Some(n) => match flare::reshape(&b, &mut routes, &c, n) {
                Ok(v) => v,
                Err(e) => {
                    records.push(json!({"spokes":n,"error":e}));
                    continue;
                }
            },
        };
        if let Some(alternative) = branch {
            changes["parallel"] = alternative;
        }
        let cleaned = seams::repair(&b, &mut routes, &d["bypass"])?;
        if cleaned["tried"] != 0 || cleaned["held"].as_array().is_some_and(|v| !v.is_empty()) {
            changes["surface"] = cleaned;
        }
        let mut record = json!({"spokes_per_pin":count,"stress":stress_id,"changes":changes,"key":b.key,"route_sha256":hash(&json!(routes).to_string()),"assess":[]});
        let assess = |b: &Board, routes: &[Run], record: &mut Value| {
            let mut clear = true;
            for (pitch, model) in [
                (500, "slices"),
                (500, "point"),
                (250, "slices"),
                (200, "slices"),
            ] {
                if b.d.size.0 % pitch != 0 || b.d.size.1 % pitch != 0 {
                    record["error"] = json!("mesh does not divide outline");
                    clear = false;
                    break;
                }
                let mut cond = c.clone();
                cond["pitch_um"] = json!(pitch);
                cond["heat_model"] = json!(model);
                cond["plane_refinement"] = json!(1);
                match check(d, b, routes, &cond) {
                    Ok(v) => {
                        record["assess"].as_array_mut().unwrap().push(
                            json!({"pitch_um":pitch,"model":model,
                     "rise_k":v["result"]["max_rise_k"],"status":v["result"]["status"],"ok":v["ok"],
                     "margin_v":v["rail_margin_v"],"balance_w":v["result"]["balance_w"]}),
                        );
                        if v["ok"] != true {
                            clear = false;
                            break;
                        }
                    }
                    Err(e) => {
                        record["error"] = json!(e);
                        clear = false;
                        break;
                    }
                }
            }
            clear
        };
        let clear = assess(&b, &routes, &mut record);
        if clear && evidence["supply_groups"].is_object() {
            let mut alt = routes.clone();
            let cases = d["physical"]["cases"].as_array().ok_or("E_PROJECT cases")?;
            let mut result = balance::search(&b, &mut alt, &d["bypass"], evidence, cases)?;
            if alt != routes {
                let mut revised = json!({"assess":[]});
                let valid = assess(&b, &alt, &mut revised);
                result["thermal_ok"] = json!(valid);
                if valid {
                    result["baseline_thermal"] = record["assess"].take();
                    record["assess"] = revised["assess"].take();
                    routes = alt;
                    record["route_sha256"] = json!(hash(&json!(routes).to_string()));
                } else {
                    result["rejected"] = revised;
                }
            }
            let mut branch = json!({"before_sha256":record["route_sha256"],"accepted":false});
            match reinforce::try_repair(d, &b, &routes, evidence, &mut branch) {
                Err(e) => branch["rejected"] = json!(e),
                Ok((relocated, next)) => {
                    let active = relocated.as_ref().unwrap_or(&b);
                    let mut revised = json!({"assess":[]});
                    if assess(active, &next, &mut revised) {
                        if let Some(board) = relocated {
                            branch["before_key"] = d["key"].clone();
                            d["board"] = json!(board.d);
                            d["key"] = json!(board.key);
                            d["base_key"] = d["key"].clone();
                            record["key"] = d["key"].clone();
                        }
                        branch["baseline_thermal"] = record["assess"].take();
                        record["assess"] = revised["assess"].take();
                        routes = next;
                        record["route_sha256"] = json!(hash(&json!(routes).to_string()));
                        branch["accepted"] = json!(true);
                    } else {
                        branch["rejected"] = revised;
                    }
                }
            }
            record["reinforcement"] = branch;
            record["ordered_ports"] = result;
        }
        record["ok"] = json!(clear);
        records.push(record);
        if clear {
            d["routes"] = json!(routes);
            return Ok(true);
        }
    }
    Ok(false)
}

fn apply_clock(d: &mut Value, deck: &Value, intent: &Value, limits: &Limits) -> V {
    require(
        intent["bus_hz"] == 400000 && intent["clock_hz"] == 8000000,
        "clock contract scope",
    )?;
    let signal = |v: &Value| {
        clock::run(
            &json!({"op":"clock_margin","design":v,"contract":true,"detail":true,
        "bus_pf":intent["bus_pf"],"er":[deck["face_er"],deck["face_er"]],
        "anchor":{"dielectric_um":180,"stray_pf":10},
        "ambient_c":[limits.ambient_c[0],limits.ambient_c[1]+limits.max_temperature_rise_c],
        "test":{"face_um":deck["face_um"]}}),
        )
    };
    let initial = signal(d)?;
    let next = &initial["contract"]["candidate"];
    require(
        next["routes"] == d["routes"] && next["key"].is_string(),
        "clock copper drift",
    )?;
    let delta = json!({"before":d["key"],"after":next["key"],"old":initial["current"],"new":initial["selected"],
          "from":d["schematic"]["bom"],"to":next["schematic"]["bom"]});
    for key in ["board", "key", "schematic"] {
        d[key] = next[key].clone();
    }
    d["base_key"] = d["key"].clone();
    let mut report = initial;
    report.as_object_mut().unwrap().remove("candidate");
    report["contract"]
        .as_object_mut()
        .unwrap()
        .remove("candidate");
    d["timing"] = report;
    Ok(delta)
}

// This result is scoped to the declared fixed-ratio model. The six
// independent acceptance groups are evaluated outside the synthesizer.
fn signals(t: &Value, intent: &Value) -> V {
    let c = &t["contract"];
    let tree = &c["clock_tree"]["selected"];
    let required = number(intent, "bus_hz")?;
    let nominal = number(tree, "nominal_hz")?;
    let frequency = required - number(tree, "fast_hz")?;
    let rise = number(intent, "rise_ns")? - number(c, "rise_ns")?;
    let high = number(tree, "high_margin_ns")?;
    let low = number(tree, "low_margin_ns")?;
    let mut failed = vec![];
    if nominal != required {
        failed.push("nominal_rate_hz");
    }
    for (k, v) in [
        ("rate_margin_hz", frequency),
        ("rise_margin_ns", rise),
        ("high_margin_ns", high),
        ("low_margin_ns", low),
    ] {
        if v < 0. {
            failed.push(k);
        }
    }
    let mut report = json!({"status":if failed.is_empty(){"conditional"}else{"failed"},"failures":failed,
        "rate_margin_hz":frequency,"rise_margin_ns":rise,"high_margin_ns":high,"low_margin_ns":low,
        "unverified":c["not_verified"],"scope":"Selected fixed ratio with rated fast crystal. Mounted frequency and edge feedback are not guaranteed."});
    if tree.get("upper_hz_if_slope_zero").is_some() {
        let proof = &c["fitted_proof"];
        let service = &proof["m07"];
        require(
            proof["schema"] == "InstalledClock/1" && c["limits"]["bus_hz"] == required,
            "clock evidence or target",
        )?;
        if service["status"] == "FAIL" {
            report["failures"]
                .as_array_mut()
                .ok_or("E_CLOCK failures")?
                .push(json!("physical_service"));
            report["status"] = json!("failed");
        }
        report["scope"] = json!(
            "Rated timing counters and bounded passive release. See fitted_proof for installed electrical limits."
        );
        report["hardware"] = proof["hardware"].clone();
        report["service"] = json!({"nominal_counter_hz":nominal,
            "target_hz":required,"guaranteed_hz":service["guaranteed_hz"],
            "settled_release_high_hz":tree["fast_hz"],"ideal_edge_high_hz":tree["upper_hz_if_slope_zero"],
            "finite_edges_reach_target":tree["reaches_400k_with_finite_edges_in_model"],"status":service["status"]});
    }
    Ok(report)
}

pub(in crate::hdi) fn search(plan: &Value, common: &Value) -> V {
    let start = Instant::now();
    let mut source = plan["spec"].clone();
    let lim = limits(common, &source)?;
    source["detail"] = json!(true);
    source["max_rise_c"] = json!(lim.max_temperature_rise_c);
    source["max_drop_fraction"] = json!(lim.dc_path_drop_fraction_max);
    let options = crate::design::mcu_brief::candidates(&source)?;
    let mut best = None;
    let mut decisions = Vec::new();
    let mut first_failure = None;
    let mut rank = usize::MAX;
    for original in options {
        let id = &original["mcu"];
        if start.elapsed().as_secs() >= lim.budget.time_s {
            break;
        }
        if original["ok"] != true {
            decisions.push(json!({"controller":id,"ok":false,"stage":"circuit","reason":original}));
            continue;
        }
        let checked = evaluate_controller(plan, source.clone(), &lim, &original, start);
        let v = match checked {
            Ok(v) => v,
            Err(err) => {
                decisions.push(json!({"controller":id,"ok":false,"stage":"physical","reason":err}));
                continue;
            }
        };
        if v["ok"] != true {
            decisions.push(json!({"controller":id,"ok":false,"stage":"review","status":v["status"],"trials":v["earlier_attempts"]}));
            if first_failure.is_none() {
                first_failure = Some(v);
            }
            continue;
        }
        let d = &v["design"];
        let screen = &d["signal_check"];
        let failures = screen["failures"]
            .as_array()
            .ok_or("E_PROJECT signal record")?
            .len();
        let choose = failures < rank;
        decisions.push(json!({"controller":id,"ok":true,"key":d["key"],
           "routes_sha256":d["timing"]["routes_sha256"],"screen":screen,"parts":d["schematic"]["bom"].as_object().map(|m|m.len()),
           "supply":d["supply_audit"]["holds"],"trials":v["earlier_attempts"]}));
        if choose {
            rank = failures;
            best = Some(v);
        }
        if rank == 0 {
            break;
        }
    }
    let mut result=best.or(first_failure).unwrap_or_else(||json!({"ok":false,"engine":"mcu_carrier","status":"no_screened_candidate","holds":["controller"],"earlier_attempts":[]}));
    if start.elapsed().as_secs() >= lim.budget.time_s {
        result["ok"] = json!(false);
        result["status"] = json!("time_budget");
    }
    let selected = result["design"]["mux"]["mpn"].clone();
    let trials = result["earlier_attempts"]
        .as_array_mut()
        .ok_or("E_PROJECT missing trials")?;
    for record in &mut decisions {
        if record["key"].is_string() && record["controller"] == selected {
            record.as_object_mut().unwrap().remove("trials");
        }
    }
    trials.push(json!({"stage":"controller_search","selected":selected,"criteria":"Complete electronics and copper screen, then fewer failed interface checks. Unknown operating conditions remain open.","options":decisions}));
    Ok(result)
}

fn evaluate_controller(
    plan: &Value,
    source: Value,
    lim: &Limits,
    original: &Value,
    start: Instant,
) -> V {
    let lib = library()?;
    let t = &original["design"]["trace"];
    let c = bind::bind(t, &lib)?;
    let mut attempts = vec![];
    let mut winner = None;
    let stock: Value = serde_json::from_str(include_str!("../../../library/laminate/choices.json"))
        .map_err(|e| e.to_string())?;
    let mut stocks: Vec<_> = stock["choices"]
        .as_array()
        .ok_or("E_PROJECT material list")?
        .iter()
        .collect();
    // Prioritize short through-dielectric paths to the first internal plane.
    stocks.sort_by_key(|deck| deck["dielectric_um"][0].as_u64().unwrap_or(u64::MAX));
    let mut queue = vec![];
    for candidate in
        supply::options(&c, original).map_err(|e| format!("E_PROJECT alternatives {e}"))?
    {
        let evidence = supply::cases(&candidate, original)
            .map_err(|e| format!("E_PROJECT load case {} {e}", attempts.len()))?;
        let selected = evidence["preferred_ratings"] == true;
        let peak = evidence["cases"]
            .as_array()
            .ok_or("E_PROJECT load cases")?
            .iter()
            .filter_map(|v| v["conditions"]["watts"].as_object())
            .flat_map(|v| v.values())
            .filter_map(Value::as_f64)
            .fold(0.0_f64, f64::max);
        let resistance = evidence["pull_override"]["ohm"]
            .as_f64()
            .unwrap_or(number(&original["pull"], "ohm")?);
        require(peak > 0. && resistance > 0., "candidate screen quantities")?;
        attempts.push(json!({"stage":"supply","changes":candidate.moves,"checks":evidence["checks"],"eligible":selected,
            "contact_limits":evidence["contacts"],"peak_pin_w":peak,"pull_ohm":resistance,"part":evidence["part"],"holds":evidence["holds"]}));
        if selected {
            let bias_unverified = evidence["contacts"]["boot_divider"]["screen"] != true;
            queue.push((
                bias_unverified,
                peak,
                resistance,
                evidence["contacts"].is_null(),
                candidate,
                evidence,
            ));
        }
    }
    // Prefer a verified idle strap voltage range, then lower peak
    // dissipation, faster edges and current-limited contacts.
    queue.sort_by(|a, b| {
        a.0.cmp(&b.0)
            .then_with(|| a.1.total_cmp(&b.1))
            .then_with(|| a.2.total_cmp(&b.2))
            .then_with(|| a.3.cmp(&b.3))
    });
    for (_, _, _, _, candidate, evidence) in queue {
        let seed = supply::plan(t, &candidate, &original["intent"])
            .map_err(|e| format!("E_PROJECT plan {e}"))?;
        let variants = [
            (Layout::Surface, Some(15)),
            (Layout::Surface, Some(0)),
            (Layout::Project, Some(0)),
            (Layout::Project, None),
        ];
        for (mode, loss, deck) in variants
            .into_iter()
            .flat_map(|(mode, loss)| stocks.iter().map(move |&d| (mode, loss, d)))
        {
            if start.elapsed().as_secs() >= lim.budget.time_s {
                break;
            }
            let mut q =
                traced(seed.clone(), deck).map_err(|e| format!("E_PROJECT laminate {e}"))?;
            let drill = loss.map(|um| drill::plan(deck, um)).transpose()?;
            if let Some(ref window) = drill {
                q["board"]["through_um"] = window["through_um"].clone();
            }
            attempts.push(json!({"stage":"mounting","stock":deck["entry"],"surface":mode==Layout::Surface,"drill":drill}));
            let mut d = match base(t, &candidate, &q, &lib, mode, &evidence) {
                Ok(d) if d["ok"] == true => d,
                Ok(d) => {
                    attempts.push(json!({"stock":deck,"problem":d}));
                    continue;
                }
                Err(e) => {
                    attempts.push(json!({"stock":deck,"error":e}));
                    continue;
                }
            };
            if let Some(robust) = drill {
                d["drill_design"] = robust;
            }
            let revised;
            let evidence = if mode == Layout::Surface {
                let next = smt_headers::rebind(&candidate, &d["substitution"])?;
                revised = supply::cases(&next, original)?;
                if revised["preferred_ratings"] != true {
                    attempts.push(json!({"stage":"surface_ratings","checks":revised["checks"]}));
                    continue;
                }
                d["header_design"] = d
                    .as_object_mut()
                    .unwrap()
                    .remove("substitution")
                    .ok_or("E_PROJECT missing header design")?;
                d["header_design"].as_object_mut().unwrap().remove("board");
                &revised
            } else {
                &evidence
            };
            let clock_delta = match apply_clock(&mut d, deck, &original["intent"], lim) {
                Ok(change) => change,
                Err(e) => {
                    attempts.push(json!({"stage":"clock","stock":deck,"error":e}));
                    continue;
                }
            };
            if d["timing"]["candidate_key"] != d["key"] {
                let old = d["key"].clone();
                apply_clock(&mut d, deck, &original["intent"], lim)?;
                require(d["key"] == old, "unstable selection before copper search")?;
            }
            d["source"] = source.clone();
            d["regulation"] = evidence["regulation"].clone();
            d["physical"] = json!({"cases":evidence["cases"]});
            let mut tries = vec![];
            let good = repair(&mut d, &lib, evidence, &mut tries)
                .map_err(|e| format!("E_PROJECT repair {e}"))?;
            let copper_trial = attempts.len();
            attempts.push(json!({"stage":"copper","clock":clock_delta,"stock":deck,"revision":d["key"],"ok":good,"trials":tries,"history":d["history"]}));
            if !good {
                continue;
            }
            let review = fabrication::first_review(
                &json!({"op":"fabrication_review","design":d,"detail":true,"fixture":d["fixture"]}),
            )?;
            require(
                review["board"] == d["key"] && review["candidate"]["routes"] == d["routes"],
                "final copper revision",
            )?;
            if review["ok"] != true || review["power"]["ok"] != true {
                attempts
                    .push(json!({"stage":"final","power":review["power"],"holds":review["holds"]}));
                continue;
            }
            d["physical"]["all_screens_met"] = review["power"]["ok"].clone();
            let revision = d["key"].clone();
            let timing = apply_clock(&mut d, deck, &original["intent"], lim)?;
            require(
                timing["before"] == revision && d["key"] == revision,
                "clock not stable",
            )?;
            require(
                d["timing"]["parent"] == d["key"]
                    && d["timing"]["routes_sha256"] == hash(&d["routes"].to_string()),
                "clock evidence not bound",
            )?;
            d["signal_check"] = signals(&d["timing"], &original["intent"])?;
            if clock_delta["after"] != d["key"] {
                d["clock_placement_before_reroute"] = clock_delta.clone();
                d["clock_change"] = json!({"before":clock_delta["before"],"after":d["key"],
                    "old":clock_delta["old"],"new":d["timing"]["selected"],
                    "from":clock_delta["from"],"to":d["schematic"]["bom"]});
            } else {
                d["clock_change"] = clock_delta;
            }
            attempts[copper_trial]["clock"] = d["clock_change"].clone();
            d["supply_audit"] = evidence.clone();
            d["laminate"] = deck.clone();
            d["stock_provenance"] = json!({"source":stock["source"],"scope":stock["scope"],
                "sha256":hash(include_str!("../../../library/laminate/choices.json"))});
            let mut gaps = evidence["holds"]
                .as_array()
                .cloned()
                .ok_or("E_PROJECT evidence")?;
            gaps.extend([
                json!("clock_and_signal_paths"),
                json!("assembly_and_process_limits"),
                json!("external_common_requirements_and_resource_budget"),
                json!("thermal_mesh_and_exposure"),
            ]);
            winner = Some(
                json!({"design":d,"review":review,"key":review["board"],"ok":true,"status":"conditional",
              "power":review["power"],"access":review["access"],"holds":review["holds"],"evidence_gaps":gaps}),
            );
            break;
        }
        if winner.is_some() {
            break;
        }
    }
    let mut full=winner.unwrap_or_else(||json!({"ok":false,"status":"no_screened_candidate","holds":["supply_or_copper"],"evidence_gaps":["no qualified solution"]}));
    if start.elapsed().as_secs() >= lim.budget.time_s {
        full["ok"] = json!(false);
        full["status"] = json!("time_budget");
    }
    full["earlier_attempts"] = json!(attempts);
    full["engine"] = json!("mcu_carrier");
    full["spec"] = source;
    full["base_spec"] = plan["spec"].clone();
    full["policy_sha256"] = plan["policy_sha256"].clone();
    Ok(full)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn optional_rails_bind_to_source_terminals() {
        let req: Value = serde_json::from_str(include_str!(
            "../../../examples/acceptance/hardware-project.json"
        ))
        .unwrap();
        let mut brief = req["brief"].clone();
        brief["stage"] = json!("compile");
        let plan = crate::hdi::brief::run(&brief, None).unwrap();
        let mut source = plan["spec"].clone();
        source["detail"] = json!(true);
        let lib = library().unwrap();
        let d = crate::design::mcu_brief::candidates(&source)
            .unwrap()
            .into_iter()
            .find(|r| r["mcu"] == "STM32F072C8T6")
            .unwrap();
        assert_eq!(d["ok"], true, "{d}");
        let t = &d["design"]["trace"];
        let c = bind::bind(t, &lib).unwrap();
        let mut eligible = 0;
        for option in supply::options(&c, &d).unwrap() {
            let evidence = supply::cases(&option, &d).unwrap();
            if evidence["preferred_ratings"] == true {
                eligible += 1;
                let seed = supply::plan(t, &option, &d["intent"]).unwrap();
                assert!(!seed["board"]["parts"].as_array().unwrap().is_empty());
                assert!(evidence["cases"].as_array().unwrap().len() >= 2);
            }
        }
        assert!(eligible > 0);
    }
    #[test]
    fn report_time_and_rate_margins_independently() {
        let mut t = json!({"contract":{"rise_ns":260,"clock_tree":{"selected":{"nominal_hz":100000,"fast_hz":100006,"low_margin_ns":15,"high_margin_ns":7}}}});
        let intent = json!({"bus_hz":100000,"rise_ns":300});
        assert_eq!(
            signals(&t, &intent).unwrap()["failures"],
            json!(["rate_margin_hz"])
        );
        t["contract"]["clock_tree"]["selected"]["fast_hz"] = json!(100000);
        assert_eq!(signals(&t, &intent).unwrap()["status"], "conditional");
        t["contract"]["rise_ns"] = json!(301);
        assert_eq!(
            signals(&t, &intent).unwrap()["failures"],
            json!(["rise_margin_ns"])
        );
        t["contract"]["rise_ns"] = Value::Null;
        assert!(signals(&t, &intent).is_err());
    }
    #[test]
    fn pressure_does_not_follow_the_order_of_the_records() {
        let mut d = json!({"physical":{"cases":[{"id":"local","conditions":{"watts":{"D":0.2}}},{"id":"load","conditions":{"watts":{"P":0.15,"S":0.13}}},{"id":"standby","conditions":{"watts":{"P":0.04}}}]}});
        assert_eq!(worst_case(&d).unwrap()["id"], "load");
        d["physical"]["cases"].as_array_mut().unwrap().reverse();
        assert_eq!(worst_case(&d).unwrap()["id"], "load");
        d["physical"]["cases"][0]["conditions"]["watts"]["P"] = json!(-0.1);
        assert!(worst_case(&d).is_err());
    }
}
