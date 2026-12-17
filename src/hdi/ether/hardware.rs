//! Editable, held controller designs. Reuse the native search and audit the
//! actual post-probe copper. Neither a stack trial nor DFT qualifies the board.
use super::*;

pub(in crate::hdi) fn geometry_spec(spec: &Value) -> V {
    let q: Request = parse(spec)?;
    q.check()?;
    require(q.stage == "route", "controller project requires routing")?;
    let size = q.size_mm.map(|x| (x * 1000.).round() as i32);
    Ok(json!({"size_um":size,"layers":q.layers}))
}

fn linked(check: &Value, key: &str, sha: &str) -> bool {
    check["ok"] == true
        && check["open"] == json!([])
        && check["link"]["ok"] == true
        && check["link"]["board_key"] == key
        && check["link"]["routes_sha256"] == sha
}

// Use the same signed high-frequency input constraints as the standalone
// power cells. Verify the post-probe copper, including layer transitions.
pub(super) fn input_paths(board: &Board, runs: &[Run], power: &Value) -> Res<()> {
    let links = power["branches"]
        .as_array()
        .ok_or("E_BUCK missing branches")?
        .iter()
        .map(|branch| {
            let part = crate::catalog::load(text(branch, "input_hf")?, false)?;
            buck::standard::input_bypass(branch, &part.raw["parameters"])
        })
        .collect::<Res<Vec<_>>>()?;
    carrier::fanout::check_bypass(board, runs, &json!(links))?;
    Ok(())
}

fn finish(d: &mut Value, spec: &Value, common: &Value, history: &mut Vec<Value>) -> V {
    let mut access = d["access_trial"].take();
    d.as_object_mut().unwrap().remove("access_trial");
    let opt = &d["optimization"];
    let base = &d["initial"];
    history.push(json!({"stage":"stack_search","selected":base["selected"],
        "holds":base["holds"],"optimization_attempts":opt["evaluated"]}));
    require(
        opt["ok"] == true
            && opt["selected"]["ok"] == true
            && opt["source_audit"]["link"]["board_key"] == base["solution"]["key"]
            && opt["source_audit"]["link"]["routes_sha256"]
                == hash(&base["solution"]["routes"].to_string()),
        "no verified controller link variant on routed copper",
    )?;
    let chosen = &opt["candidate"];
    let link = &chosen["link"];
    let lib = library()?;
    let pre = Board::compile(parse(&chosen["board"])?, &lib)?;
    let digest = hash(&chosen["routes"].to_string());
    require(
        link["full_trunk"] == true
            && *link == base["candidate"]["link"]
            && opt["selected"]["key"] == pre.key
            && opt["selected"]["routes"] == digest
            && linked(&opt["audit"], &pre.key, &digest)
            && linked(&opt["refined_audit"], &pre.key, &digest),
        "controller link revision mismatch",
    )?;
    carrier::project::check_rules(common, &geometry_spec(spec)?, &chosen["board"])?;
    require(access["ok"] == true, "incomplete controller DFT or link")?;
    let b = Board::compile(parse(&access["board"])?, &lib)?;
    let runs: Vec<Run> = parse(&access["routes"])?;
    input_paths(&b, &runs, &d["review"]["power"])?;
    let mut expected = pre.d;
    expected.probes = b.d.probes.clone();
    let sha = hash(&access["routes"].to_string());
    require(
        access["base_key"] == pre.key
            && access["key"] == b.key
            && json!(expected) == access["board"]
            && access["link"] == *link
            && b.verify(&runs)?.is_empty()
            && linked(&access["verification"], &b.key, &sha),
        "controller DFT revision or link",
    )?;
    // DFT has already solved the coarse mesh on this revision. Refine that
    // exact trunk without allowing another geometry proposal.
    let mut mesh = json!({});
    let fine = pair::link::tune::refine(
        &json!({"op":"check","board":access["board"],
        "routes":access["routes"],"link":link,"detail":true}),
        &access["verification"],
        &mut mesh,
    )?;
    if mesh["ok"] != true || !linked(&fine, &b.key, &sha) {
        history.push(json!({"stage":"post_probe_mesh","board":b.key,"routes":sha,"check":mesh}));
        d["failed_access"] = access;
        d["failed_mesh"] = fine;
        return Err("E_HDI controller post-probe mesh".into());
    }
    d["signal_check"] = json!({"ok":true,"board_key":b.key,"routes_sha256":sha,
        "mesh":mesh["mesh"],"qualified":false,"protocol":false,"measured":false,
        "scope":"Post-probe coupled trunks under declared corners. Launches, finite return, model error, EMC and protocol compliance remain open."});
    d["refinement"] = json!({"result":fine,"check":mesh});
    d["mode"] = json!("ether_controller");
    d["key"] = json!(b.key);
    d["geometry_ok"] = json!(true);
    d["link_ok"] = json!(true);
    d["link"] = access["link"].clone();
    d["fixture"] = access["fixture"].clone();
    d["required_access"] = access["nets"].clone();
    let deck = access["board"].take();
    let copper = access["routes"].take();
    d["solution"] = json!({"board":deck,"routes":copper,"key":b.key,"ok":true,"open":[],
        "status":"geometry_only","dft":access});
    let review = fabrication::run(
        &json!({"op":"fabrication_review","design":d,
        "repair":false,"fixture":d["fixture"],"detail":true}),
        None,
    )?;
    let final_board = &review["candidate"];
    require(
        review["ok"] == false
            && review["holds"] == json!(["upstream"])
            && final_board["ok"] == true
            && final_board["key"] == b.key
            && final_board["board"] == d["solution"]["board"]
            && final_board["routes"] == d["solution"]["routes"]
            && final_board["contacts"] == access["contacts"]
            && final_board["nets"] == access["nets"]
            && final_board["added"] == json!([]),
        "controller read-only review changed copper, fixture or holds",
    )?;
    Ok(review)
}

pub(in crate::hdi) fn project(plan: &Value, common: &Value) -> V {
    let start = Instant::now();
    let secs: u64 = parse(&common["budget"]["time_s"])?;
    let mut spec = plan["spec"].clone();
    geometry_spec(&spec)?;
    let rise = number(common, "max_temperature_rise_c")?;
    if rise < number(&spec, "max_rise_k")? {
        spec["max_rise_k"] = json!(rise);
    }
    spec["link_optimize"] = json!(true);
    let mut input = spec.clone();
    input["detail"] = json!(true);
    let mut d = super::run_mode(&input, true)?;
    let mut holds: Vec<String> = parse(&d["holds"])?;
    let mut history: Vec<Value> = d["trials"]
        .as_array()
        .ok_or("E_HDI missing controller trials")?
        .iter()
        .filter(|v| v["ok"] != true || v.get("discarded").is_some())
        .cloned()
        .collect();
    let mut result =
        json!({"engine":plan["engine"],"spec":spec,"ok":false,"status":"geometry_blocked"});
    if d["routed"] == true {
        let mut initial = json!({"holds":d["holds"]});
        for key in [
            "solution",
            "candidate",
            "selected",
            "audit",
            "link_ok",
            "stacks",
            "route_request",
        ] {
            initial[key] = d
                .as_object_mut()
                .and_then(|m| m.remove(key))
                .ok_or("E_HDI incomplete controller history")?;
        }
        assembly::stock::remove_solver_times(&mut initial["solution"]);
        d["initial"] = initial;
        match finish(&mut d, &spec, common, &mut history) {
            Ok(review) => {
                holds.retain(|v| v != "differential_impedance_or_timing");
                result["status"] = json!("review_blocked");
                result["access"] = review["access"].clone();
                result["power"] = review["power"].clone();
                result["review"] = review;
            }
            Err(e) => {
                history.push(json!({"stage":"geometry","error":e}));
                holds.push(e);
            }
        }
    } else if d["placed"] != true {
        history.push(json!({"stage":"placement","error":d["error"]}));
        holds.push("placement".into());
    }
    if start.elapsed().as_secs() >= secs {
        result["status"] = json!("time_budget");
    }
    d["holds"] = json!(holds);
    result["holds"] = json!(holds);
    holds.extend(
        [
            "stack_and_drill_process",
            "dc_drop_and_return",
            "bypass_and_plane_return",
            "link_model_and_protocol",
        ]
        .map(str::to_owned),
    );
    result["evidence_gaps"] = json!(holds);
    result["earlier_attempts"] = json!(history);
    result["design"] = d;
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn uses_routed_controller_constraints() {
        let mut q: Value =
            serde_json::from_str(include_str!("../../../examples/acceptance/integrated.json"))
                .unwrap();
        q["size_mm"] = json!([120.333, 90.0]);
        assert_eq!(
            geometry_spec(&q).unwrap(),
            json!({"size_um":[120333,90000],"layers":8})
        );
        q["stage"] = json!("place");
        assert!(geometry_spec(&q).is_err());
        q["stage"] = json!("route");
        q["size_mm"][0] = json!(120.3335);
        assert!(geometry_spec(&q).is_err());
    }

    #[test]
    fn trunk_witness_requires_board_and_copper() {
        let mut check =
            json!({"ok":true,"open":[],"link":{"ok":true,"board_key":"b","routes_sha256":"r"}});
        assert!(linked(&check, "b", "r"));
        assert!(!linked(&check, "other", "r"));
        assert!(!linked(&check, "b", "other"));
        check["open"] = json!(["unrouted"]);
        assert!(!linked(&check, "b", "r"));
    }
}
