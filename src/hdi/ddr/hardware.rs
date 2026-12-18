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
                if detail {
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
    if started.elapsed().as_secs() >= seconds {
        status = "time_budget";
        holds.push(status.into());
    }
    holds.push("flight_time_impedance_power_access_and_cam_unverified".into());
    let mut result = json!({"engine":plan["engine"],"status":status,"ok":false,"holds":holds,
        "route_screen":report,"earlier_attempts":[],"spec":plan["spec"],
        "base_spec":plan["spec"],"policy_sha256":plan["policy_sha256"]});
    if detail {
        d["screen_ok"] = d["ok"].clone();
        d["ok"] = result["ok"].clone();
        d["holds"] = result["holds"].clone();
        result["design"] = d;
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
        assert_eq!(legacy["request"]["board"], baseline);
        assert!(legacy.get("layer_assignment").is_none());
        let mut protected: Deck = parse(&baseline).unwrap();
        protected.coupled[0].reference = control;
        assert_eq!(protected.control_layer().unwrap(), layers);
        let mut missing_return: Deck = parse(&baseline).unwrap();
        missing_return.planes.insert(2, "supply".to_string());
        assert_eq!(missing_return.control_layer().unwrap(), layers);
        assert!(spare.get("layer_assignment").is_none());
        assert_eq!(legacy["request"]["board_limit"], req["board_limit"]);
        assert_eq!(legacy["hard_failures"], trial["hard_failures"]);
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
