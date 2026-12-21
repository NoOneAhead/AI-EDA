//! One placement and one bounded route of the controller generated from the brief.
//! Partial copper remains diagnostic and cannot enter the review-package path.
use super::*;

// Reuse the same single metered solve as the historical controller work.
// The planner may reuse an interior ground layer on a generated deck.
// This changes the board key. Recompile before locality and route checks.
pub(super) fn assign(board: &mut Value) -> Res<(usize, Option<Value>)> {
    let deck: Deck = parse(board)?;
    let control = deck.control_layer()?;
    let Some(prior) = deck.planes.get(&control) else {
        return Ok((control, None));
    };
    require(
        *prior == deck.ground && deck.coupled.iter().all(|p| p.reference != control),
        "DDR protected reference",
    )?;
    let map = board["planes"]
        .as_object_mut()
        .ok_or("E_DDR missing planes")?;
    map.remove(&control.to_string())
        .ok_or("E_DDR missing control sheet")?;
    let retained = deck
        .planes
        .iter()
        .filter_map(|(&l, k)| (k == prior && l != control).then_some(l))
        .collect::<Vec<_>>();
    Ok((
        control,
        Some(json!({"layer":control,"from":prior,"to":"signal",
        "ground_layers":retained,"return_path":"unverified"})),
    ))
}

// Both arrays must share the actual reference input network.
pub(super) fn routing(b: &Board, req: &mut Value, control: usize) -> Res<()> {
    require(
        (1..=b.n()).contains(&control) && !b.d.planes.contains_key(&control),
        "DDR control layer unavailable",
    )?;
    let mut references = Map::<String, Set<String>>::new();
    for p in &b.pins {
        if p.array
            && p.role == "input"
            && !p.net.is_empty()
            && !b.d.planes.values().any(|v| *v == p.net)
            && p.name.split('_').any(|s| s.starts_with("VREF"))
        {
            let (owner, _) = p.id.split_once('.').ok_or("E_DDR missing array owner")?;
            references
                .entry(p.net.clone())
                .or_default()
                .insert(owner.to_string());
        }
    }
    let refs: Vec<_> = references
        .into_iter()
        .filter_map(|(net, owners)| (owners.len() > 1).then_some(net))
        .collect();
    require(
        !refs.is_empty(),
        "DDR shared input reference not identified",
    )?;
    req["bus_access"] = json!("cluster_match");
    req["bus_recover"] = json!(true);
    req["bus_control_layer"] = json!(control);
    req["bus_mesh"] = json!(true);
    req["surface_repair"] = json!(true);
    req["bus_domains"] =
        json!({"references":refs,"remap":true,"augment":true,"transfer":true,"retune":true});
    Ok(())
}

fn budget(limit: usize, per_net: usize, nets: usize, sol: &Value) -> Res<()> {
    let cap = limit.min(per_net.saturating_mul(nets));
    let expanded = parse::<usize>(&sol["expanded"])?;
    let diag = &sol["diagnostic"];
    let work = parse::<Map<String, usize>>(&diag["work"])?;
    require(
        limit > 0
            && per_net > 0
            && expanded <= cap
            && diag["remaining"] == cap - expanded
            && work.values().all(|v| *v <= per_net)
            && work.values().try_fold(0usize, |n, v| n.checked_add(*v)) == Some(expanded),
        "DDR work accounting",
    )
}

fn replay(q: &Value, sol: &Value) -> V {
    let board = Board::compile(parse(&q["board"])?, &library()?)?;
    let nets = board.nets.len();
    let limit: usize = parse(&q["board_limit"])?;
    let per_net = board.d.budget;
    budget(limit, per_net, nets, sol)?;
    require(
        sol["key"] == board.key
            && sol["board"] == json!(board.d)
            && sol["pins"] == json!(board.pins)
            && sol["revision"] == session::digest(sol)
            && sol["nets"] == nets
            && sol["geometry_drc"] == true
            && sol["diagnostic"]["work"]
                .as_object()
                .is_some_and(|w| w.keys().all(|key| board.nets.contains_key(key)))
            && sol["diagnostic"]["method"] == "bus"
            && sol["diagnostic"]["access_policy"] == q["bus_access"],
        "DDR route identity",
    )?;
    let runs: Vec<Run> = parse(&sol["routes"])?;
    let mut checks = board::RouteChecks::default();
    let open = board.verify_observed(&runs, Some(&mut checks))?;
    require(
        sol["open"] == json!(open)
            && sol["ok"] == open.is_empty()
            && sol["connected"] == nets - open.len()
            && sol["coupled"] == json!(pair::review(&board, &runs)?),
        "DDR route replay mismatch",
    )?;
    let constraints = board.d.pairs.len();
    Ok(json!({
        "board":board.key,"revision":sol["revision"],"geometry_drc":true,
        "nets":nets,"physical_open":checks.disconnected,"physical_connected":nets-checks.disconnected.len(),
        "open":open,"connected":nets-open.len(),"board_limit":limit,"per_net":per_net,
        "expanded":sol["expanded"],"length_rules":constraints,"length_checked":checks.tested,
        "length_not_checked":constraints-checks.tested,"length_failed":checks.failed.len(),
        "failed_pair_index_delta_um":checks.failed,
        "flight_time":"unverified","impedance":"unverified"
    }))
}

// Same three correlated, uncalibrated sensitivity points as the historical
// flight screen. The time cap here is a diagnostic limit for the differential
// trunks. Only bus_audit compares each declared data member with its strobe.
fn screen_link(r: &Request) -> Value {
    json!({
        "basis":"Uncalibrated screening. Three correlated corners only.",
        "corners":[
            {"er":4.1,"dielectric_scale":1,"etch_um":0},
            {"er":4.25,"dielectric_scale":0.96,"etch_um":-1},
            {"er":3.95,"dielectric_scale":1.04,"etch_um":1}
        ],
        "min_ohm":r.ck_ohm*(1.-r.impedance_tolerance),
        "max_ohm":r.ck_ohm*(1.+r.impedance_tolerance),
        "full_trunk":true,"max_delay_ps":300,"max_skew_ps":r.max_byte_skew_ps
    })
}

fn signal_report(r: &Request, probe: &Value) -> V {
    let board = Board::compile(parse(&probe["board"])?, &library()?)?;
    let lanes = explore::byte_lanes(&board, r)?;
    let z = [
        r.se_ohm * (1. - r.impedance_tolerance),
        r.se_ohm * (1. + r.impedance_tolerance),
    ];
    let audit = physics::bus::run(&json!({
        "op":"bus_audit","board":probe["board"],"routes":probe["routes"],
        "link":probe["link"],"lanes":lanes,"single_ohm":z,"detail":true
    }))?;
    let earlier = &probe["verification"]["link"];
    require(
        audit["board"] == probe["key"]
            && audit["routes_sha256"].is_string()
            && audit["routes_sha256"] == earlier["routes_sha256"]
            && audit["differential"] == earlier["metrics"]
            && audit["pairs_ok"] == true,
        "DDR final link replay",
    )?;
    Ok(audit)
}

fn signal_summary(r: &Request, audit: &Value) -> V {
    let rows = audit["members"]
        .as_array()
        .ok_or("E_DDR missing flight times")?;
    let failed = |key: &str| {
        rows.iter()
            .filter(|row| {
                row["corners"]
                    .as_array()
                    .is_some_and(|corners| corners.iter().any(|c| c[key] == false))
            })
            .map(|row| row["net"].clone())
            .collect::<Vec<_>>()
    };
    Ok(json!({
        "status":audit["status"], "calibrated":false,
        "signals":audit["signals"],"corners":audit["corners"],
        "differential_ohm":audit["differential"]["full_trunk"]["diff_range_ohm"],
        "single_ohm":audit["single_ohm"],"single_limit_ohm":[r.se_ohm*(1.-r.impedance_tolerance),r.se_ohm*(1.+r.impedance_tolerance)],
        "impedance_failed":failed("impedance_ok"),
        "skew_failed":failed("delay_ok"),
        "max_delta_ps":audit["max_delta_ps"],"limit_ps":r.max_byte_skew_ps
    }))
}

// Preserve the exact router solution in source.json. The verifier inserts
// test contacts on a copy. All post-DFT numbers are bound to its own routes.
fn inspected(r: &Request, spec: &Value, common: &Value, d: &mut Value) -> V {
    let dom = &d["solution"]["diagnostic"]["domains"];
    let mut power: Set<String> = parse(&dom["power"])?;
    power.extend(parse::<Vec<String>>(&dom["references"])?);
    d["required_access"] = json!(power);
    d["link"] = screen_link(r);
    d["mode"] = json!("ddr_controller");
    // Share the project drill sensitivity case with the controller and
    // acquisition flows. This is an extra search reserve, not vendor data.
    d["fixture"] = json!({"drill_pressure":{"xy_each_um":50,"tool_plus_um":75}});
    let mut review = fabrication::run(
        &json!({"op":"fabrication_review","design":d,"repair":true,"detail":true,"allow_walk":true,"search_reserve_um":170}),
        None,
    )?;
    let candidate = &review["candidate"];
    d["fixture"] = candidate["fixture"].clone();
    require(
        review["ok"] == false
            && review["artifact"]["status"] == "blocked"
            && candidate["base_key"] == d["solution"]["key"],
        "DDR unqualified review",
    )?;
    if candidate["ok"] == true {
        carrier::project::check_rules(common, spec, &candidate["board"])?;
        let audit = signal_report(r, candidate)?;
        d["signal_check"] = signal_summary(r, &audit)?;
        review["bus"] = audit;
    }
    Ok(review)
}

pub(in crate::hdi) fn project(plan: &Value, common: &Value, detail: bool) -> V {
    let started = Instant::now();
    let seconds: u64 = parse(&common["budget"]["time_s"])?;
    let mut spec = plan["spec"].clone();
    let input: Request = parse(&spec)?;
    require(
        input.complete() && input.stage == "place" && input.candidate == 0 && input.trim_um == 0,
        "DDR project requires an autonomous full controller",
    )?;
    carrier::project::check_conditions(common, &spec)?;
    spec["detail"] = json!(true);
    if input.placement_policy.is_none() {
        spec["placement_policy"] = json!("distributed");
    }
    let mut d = super::assemble(&spec, true)?;
    let mut holds: Vec<String> = parse(&d["hard_failures"])?;
    let req = &mut d["request"];
    carrier::project::check_rules(common, &spec, &req["board"])?;
    require(
        req["op"] == "solve" && req["solver"] == "bus",
        "DDR route mode",
    )?;
    let mut report = json!({"attempts":0,"strict_length_rules":d["strict_length_rules"],
        "clock":d["screen"]["clock"],"hard_failures":holds,"access":"unverified",
        "selector":{"policy":spec["placement_policy"],"candidate":d["candidate"],
            "launch":d["layout"]["launch"],"control_layer":d["request"]["bus_control_layer"],
            "references":d["request"]["bus_domains"]["references"]}});
    if let Some(change) = d.get("layer_assignment") {
        report["selector"]["layer_assignment"] = change.clone();
    }
    let mut status = "review_blocked";
    if started.elapsed().as_secs() < seconds {
        report["attempts"] = json!(1);
        match query(&d["request"], None) {
            Ok(mut sol) => {
                match replay(&d["request"], &sol) {
                    Ok(evidence) => {
                        if sol["ok"] != true {
                            status = "geometry_blocked";
                            holds.push("open_or_length".into());
                        }
                        d["routed"] = sol["ok"].clone();
                        report["return_screen"] = json!({
                            "interruptions":sol["return_risk"][0],"distant_vias":sol["return_risk"][1],
                            "unused_wall_um":sol["return_risk"][2],"verified":false
                        });
                        report["copper"] = evidence;
                    }
                    Err(reason) => {
                        status = "replay_error";
                        report["replay_error"] = json!(reason);
                        holds.push(status.into());
                    }
                }
                if detail || d["routed"] == true {
                    assembly::stock::remove_solver_times(&mut sol);
                    d["solution"] = sol;
                }
            }
            Err(reason) => {
                status = "route_error";
                report["route_error"] = json!(reason);
                holds.push(status.into());
            }
        }
    }
    let mut review = Value::Null;
    d["screen_ok"] = d["ok"].clone();
    d["ok"] = json!(false);
    let mut gaps = vec!["flight_time_impedance_power_access_and_cam_unverified"];
    if d["routed"] == true && started.elapsed().as_secs() < seconds {
        d["holds"] = json!(holds);
        match inspected(&input, &spec, common, &mut d) {
            Ok(proof) => {
                report["access"] = proof["access"].clone();
                if proof["candidate"]["ok"] == true {
                    gaps = vec![
                        "uncalibrated_si",
                        "command_address_timing",
                        "return_path",
                        "power_and_thermal",
                        "fixture_and_manufacturing",
                        "independent_readback",
                    ];
                    if proof["bus"]["ok"] != true {
                        holds.push("impedance_or_flight_time".into());
                    }
                    holds.push("electrical_qualification_pending".into());
                } else {
                    holds.push("access_or_geometry".into());
                }
                review = proof;
            }
            Err(reason) => {
                report["review_error"] = json!(reason);
                status = "review_error";
                holds.push(status.into());
            }
        }
    }
    if started.elapsed().as_secs() >= seconds {
        status = "time_budget";
        holds.push(status.into());
    }
    if review["candidate"]["ok"] != true {
        holds.push("flight_time_impedance_power_access_and_cam_unverified".into());
    }
    let mut result = json!({"engine":plan["engine"],"status":status,"ok":false,"holds":holds,
        "route_screen":report,"earlier_attempts":[],"spec":plan["spec"],
        "base_spec":plan["spec"],"policy_sha256":plan["policy_sha256"],"evidence_gaps":gaps});
    if detail || review["candidate"]["ok"] == true {
        d["holds"] = result["holds"].clone();
        result["design"] = d;
    }
    if review.is_object() {
        result["access"] = review["access"].clone();
        result["power"] = review["power"].clone();
        result["review"] = review;
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn launch_policy_retains_the_problem_and_legacy_api() {
        let mut q: Value =
            serde_json::from_str(include_str!("../../../examples/acceptance/ddr.json")).unwrap();
        q["power_tree"] = json!("buffered");
        q["zq"] = json!("precision");
        q["stack"] = json!("symmetric");
        q["placement_policy"] = json!("distributed");
        q["detail"] = json!(true);
        let trial = super::super::assemble(&q, true).unwrap();
        let req = &trial["request"];
        let board = &req["board"];
        assert_eq!(req["bus_access"], "cluster_match");
        assert_eq!(req["bus_domains"]["transfer"], true);
        assert_eq!(req["bus_domains"]["references"], json!(["REF_DDR"]));
        assert!(
            board["planes"]
                .get(req["bus_control_layer"].to_string())
                .is_none()
        );
        let layers = board["copper"].as_array().unwrap().len();
        let control = req["bus_control_layer"].as_u64().unwrap() as usize;
        assert!((3..layers - 1).contains(&control));
        assert_eq!(trial["layer_assignment"]["layer"], control);
        assert_eq!(
            trial["layer_assignment"]["ground_layers"],
            json!([2, layers - 1])
        );
        let mut alternate = q.clone();
        alternate["stack"] = json!("dual_ground");
        let spare = super::super::assemble(&alternate, true).unwrap();
        assert_ne!(spare["request"]["bus_control_layer"], layers);
        assert_eq!(spare["request"]["board_limit"], req["board_limit"]);
        q["candidate"] = trial["candidate"].clone();
        let legacy = super::super::run(&q).unwrap();
        let mut baseline = board.clone();
        baseline["planes"][control.to_string()] = trial["layer_assignment"]["from"].clone();
        let revised = trial["package_revisions"].as_object().unwrap();
        assert!(!revised.is_empty() && legacy.get("package_revisions").is_none());
        let lib = library().unwrap();
        let mut count = 0;
        for part in baseline["parts"].as_array_mut().unwrap() {
            let mpn = part["mpn"].as_str().unwrap();
            if let Some(version) = revised.get(mpn) {
                let pkg: Package = parse(&part["package"]).unwrap();
                assert_eq!(pkg.source["footprint_revision"], *version);
                revision::validate(&lib, mpn, &pkg).unwrap();
                part["package"] = Value::Null;
                count += 1;
            }
        }
        assert_eq!(count, revised.len());
        assert_eq!(req["surface_repair"], true);
        assert!(legacy["request"].get("surface_repair").is_none());
        let clock = baseline["parts"]
            .as_array_mut()
            .unwrap()
            .iter_mut()
            .find(|part| part["id"] == "X1")
            .unwrap();
        assert_ne!(clock["mpn"], legacy["conditions"]["oscillator"]["mpn"]);
        let revised_clock = clock["mpn"].clone();
        // Apply only the stock and signed land changes to the legacy
        // declaration. The old API must still return its original stack.
        let mut stock_board = legacy["request"]["board"].clone();
        let original_clock = stock_board["parts"]
            .as_array_mut()
            .unwrap()
            .iter_mut()
            .find(|part| part["id"] == "X1")
            .unwrap();
        assert_eq!(
            original_clock["mpn"],
            legacy["conditions"]["oscillator"]["mpn"]
        );
        original_clock["mpn"] = revised_clock;
        let mut seed =
            json!({"copper":stock_board["copper"],"dielectric":stock_board["dielectric"]});
        assert_eq!(
            stock_board["copper"],
            json!([18, 18, 18, 18, 18, 18, 18, 18])
        );
        assert_eq!(stock_board["through_um"], json!([254, 214, 460]));
        assert!(legacy.get("fine_stock").is_none());
        let material = crate::hdi::assembly::fine::install(&mut stock_board, true)
            .unwrap()
            .unwrap();
        assert_eq!(material, trial["fine_stock"]);
        crate::hdi::assembly::fine::finalize(&mut stock_board, &material, &mut seed).unwrap();
        assert_eq!(seed, req["bus_seed_stack"]);
        assert_eq!(stock_board, baseline);
        assert!(legacy.get("layer_assignment").is_none());
        let mut protected: Deck = parse(&baseline).unwrap();
        protected.coupled[0].reference = control;
        assert_eq!(protected.control_layer().unwrap(), layers);
        let mut missing_return: Deck = parse(&baseline).unwrap();
        missing_return.planes.insert(2, "supply".to_string());
        assert_eq!(missing_return.control_layer().unwrap(), layers);
        assert!(spare.get("layer_assignment").is_none());
        assert_eq!(legacy["request"]["board_limit"], req["board_limit"]);
        assert_eq!(
            legacy["hard_failures"],
            json!(["MPU_FMAX_CORNER", "DDR_CL6_CWL5_CORNER"])
        );
        assert_eq!(trial["hard_failures"], json!([]));
        assert!(legacy["request"].get("bus_mesh").is_none());
        assert!(legacy["layout"].get("launch").is_none());
    }

    #[test]
    fn work_limit_covers_failed_nets_and_recovery() {
        let mut sol = json!({"expanded":5,"diagnostic":{"remaining":1,"work":{"A":2,"B":3}}});
        assert!(budget(10, 3, 2, &sol).is_ok());
        assert!(budget(4, 3, 2, &sol).is_err());
        sol["diagnostic"]["work"] = json!({"A":1,"B":4});
        assert!(budget(6, 3, 2, &sol).is_err());
        sol["diagnostic"]["work"] = json!({"A":2,"B":2});
        assert!(budget(6, 3, 2, &sol).is_err());
    }

    #[test]
    fn physical_break_and_length_failure_are_different() {
        let mut parts = vec![];
        let mut wires = vec![];
        for (k, y, end) in [("A", 4000, 12000), ("B", 9000, 14000)] {
            for x in [3000, end] {
                parts.push(json!({"id":format!("{k}{x}"),"mpn":"singlePad","at":[x,y],
                    "bind":{"1":k},"package":{"kind":"1pad","body":[1800,1800],"height":600,
                    "court":100,"tolerance":100,"source":{"basis":"synthetic"},
                    "sites":[["1",k,"passive",[0,0],"m"]],
                    "lands":{"m":{"size":[1000,1000],"mask":[1060,1060],"paste":[900,900]}}}}));
            }
            wires.push(json!({"net":k,"lines":[[[3000,y],[end,y],1]]}));
        }
        let input = json!({"parts":parts,"line":150,"gap":150,"grid":100,"size":[20000,16000],
            "copper":[35,35,35,35],"dielectric":[180,1100,180],"planes":{},
            "process":"ML23","ground":"RETURN","pairs":[["A","B",1000]]});
        let board = Board::compile(parse(&input).unwrap(), &library().unwrap()).unwrap();
        let runs: Vec<Run> = parse(&json!(wires)).unwrap();
        let mut proof = board::RouteChecks::default();
        let open = board.verify_observed(&runs, Some(&mut proof)).unwrap();
        assert_eq!(open, board.verify(&runs).unwrap());
        assert_eq!(open, ["A", "B"]);
        assert!(proof.disconnected.is_empty());
        assert_eq!(proof.tested, 1);
        assert_eq!(proof.failed, [(0, 2000.0)]);
        let open = board.verify_observed(&runs[..1], Some(&mut proof)).unwrap();
        assert_eq!(open, ["B"]);
        assert_eq!(proof.disconnected, Set::from(["B".to_owned()]));
        assert_eq!(proof.tested, 0);
        assert!(proof.failed.is_empty());
    }
}
