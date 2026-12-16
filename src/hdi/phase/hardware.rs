//! Transfer a generated offline bridge to the common editable review path.
//! DC access and trunk checks do not certify switching or fault behaviour.
use super::*;

pub(in crate::hdi) fn geometry_spec(spec: &Value) -> V {
    let q: Request = parse(spec)?;
    q.check()?;
    require(q.stage == "route", "phase project requires routed design")?;
    let size = q.size_mm.map(|x| (x * 1000.).round() as i32);
    Ok(json!({"size_um":size,"layers":q.layers}))
}

// Instance names follow supply::build. Check actual model, nets and polarity
// before using the shared input bypass rule. Never label SW as a DC rail.
fn obligations(supply: &Value, deck: &Value) -> Res<(Value, Set<String>)> {
    let rows = supply["branches"].as_array().ok_or("E_PHASE branches")?;
    let parts = deck["parts"].as_array().ok_or("E_PHASE parts")?;
    let ground = text(deck, "ground")?;
    require(!rows.is_empty(), "empty phase supply")?;
    let mut rules = vec![];
    let mut rails = Set::from([ground.to_owned()]);
    let mut owners = Set::new();
    for row in rows {
        let id = text(row, "id")?;
        let part = |prefix: &str, field: &str| -> Res<&Value> {
            let label = format!("{prefix}{id}");
            let p = parts
                .iter()
                .find(|p| p["id"] == label)
                .ok_or("E_PHASE absent supply part")?;
            require(p["mpn"] == text(row, field)?, "phase supply identity")?;
            Ok(&p["bind"])
        };
        let u = part("U", "regulator")?;
        let c = part("C", "input_hf")?;
        let l = part("L", "inductor")?;
        let vin = text(u, "3")?;
        let out = text(l, "2")?;
        let sw = text(u, "2")?;
        require(
            owners.insert(id)
                && vin != ground
                && vin != out
                && u["1"] == ground
                && c["1"] == vin
                && c["2"] == ground
                && l["1"] == sw
                && sw != out
                && sw != vin
                && sw != ground
                && rails.insert(out.to_owned()),
            "phase auxiliary supply polarity or output",
        )?;
        rails.insert(vin.to_owned());
        let name = text(row, "input_hf")?;
        let cap = crate::catalog::load(name, false)?;
        require(supply["sources"][name] == cap.digest, "phase bypass digest")?;
        rules.push(buck::standard::input_bypass(row, &cap.raw["parameters"])?);
    }
    Ok((json!(rules), rails))
}

fn finish(d: &mut Value, spec: &Value, common: &Value, history: &mut Vec<Value>) -> V {
    let lib = library()?;
    let s = &d["solution"];
    require(
        d["routed"] == true
            && s["ok"] == true
            && d["audit"]["power_paths"]["ok"] == true
            && s["board"] == d["placement"]["board"]
            && s["board"] == d["route_request"]["board"]
            && s["board"]["rules"]["power"] == d["request"]["board"]["rules"]["power"],
        "phase routing, placement or trunk mismatch",
    )?;
    carrier::project::check_rules(common, &geometry_spec(spec)?, &s["board"])?;
    let board = Board::compile(parse(&s["board"])?, &lib)?;
    require(
        board.key == s["key"] && s["key"] == d["placement"]["key"],
        "phase placement identity",
    )?;
    let (rules, rails) = obligations(&d["supply"], &s["board"])?;
    let mut runs: Vec<Run> = parse(&s["routes"])?;
    if let Err(reason) = carrier::fanout::check_bypass(&board, &runs, &rules) {
        history.push(json!({"stage":"bypass","key":board.key,"routes_sha256":hash(&s["routes"].to_string()),"error":reason}));
    }
    let append = carrier::bypass::append(&board, &mut runs, &rules)?;
    let surface = carrier::seams::signals(&board, &mut runs, &rules)?;
    let power_face = carrier::seams::power_face::repair(&board, &mut runs, &rules)?;
    let joints = carrier::seams::joints::repair(&board, &mut runs, &rules)?;
    let balance = carrier::copper_bridge::sparse::add(&board, &mut runs, &rules)?;
    let mesh = carrier::inner_mesh::add(&board, &mut runs, &rules)?;
    let mut access = dft::run(
        &json!({"op":"power_access","board":s["board"],"routes":runs,
        "nets":rails,"detail":true,"repair":true,
        "fixture":{"drill_pressure":{"xy_each_um":50,"tool_plus_um":75}}}),
        None,
    )?;
    if access["ok"] != true {
        history.push(
            json!({"stage":"power_access","status":access["status"],"missing":access["missing"],
                            "blocked":access["blocked"],"checks":access["checks"]}),
        );
        return Err("E_PHASE incomplete probe access".into());
    }
    let b = Board::compile(parse(&access["board"])?, &lib)?;
    let r: Vec<Run> = parse(&access["routes"])?;
    let mut expected = board.d.clone();
    expected.probes = b.d.probes.clone();
    require(
        access["base_key"] == board.key
            && access["key"] == b.key
            && json!(expected) == access["board"]
            && b.verify(&r)?.is_empty()
            && access["nets"] == json!(rails),
        "phase DFT revision or coverage",
    )?;
    let bypass = carrier::fanout::check_bypass(&b, &r, &rules)?;
    let trunks = route::power_audit(&b, &r)?;
    require(trunks["ok"] == true, "phase post-probe trunk failure")?;

    // Keep pre-DFT observations on their own revision. Never attach old
    // per-net statistics or geometry to revised copper.
    let mut original = d["solution"].take();
    require(original.is_object(), "E_PHASE solution")?;
    // Profiling belongs to the invocation. Keep deterministic search diagnostics.
    assembly::stock::remove_solver_times(&mut original);
    d["initial"] =
        json!({"solution":original,"audit":d["audit"].take(),"copper":d["copper"].take()});
    let deck = access["board"].take();
    let copper = access["routes"].take();
    d["solution"] = json!({"board":deck,"routes":copper,"key":b.key,"open":[],"ok":true,
        "status":"geometry_only","dft":access,"trunks":trunks,"bypass":bypass,
        "append":append,"surface":surface,"power_face":power_face,"inner_mesh":mesh,"balance":balance,"joints":joints});
    d["mode"] = json!("phase_bridge");
    d["key"] = json!(b.key);
    d["fixture"] = access["fixture"].clone();
    d["bypass"] = rules;
    d["required_access"] = json!(rails);
    d["geometry_ok"] = json!(true);
    let review = fabrication::run(
        &json!({"op":"fabrication_review","design":d,
        "repair":false,"fixture":d["fixture"],"detail":true}),
        None,
    )?;
    let candidate = &review["candidate"];
    require(
        review["ok"] == false
            && review["holds"] == json!(["upstream"])
            && candidate["ok"] == true
            && candidate["key"] == b.key
            && candidate["board"] == d["solution"]["board"]
            && candidate["routes"] == d["solution"]["routes"]
            && candidate["nets"] == d["required_access"]
            && candidate["contacts"] == access["contacts"]
            && candidate["added"] == json!([]),
        "phase read-only review changed revision, access or holds",
    )?;
    Ok(review)
}

pub(in crate::hdi) fn project(plan: &Value, common: &Value) -> V {
    let start = std::time::Instant::now();
    let secs: u64 = parse(&common["budget"]["time_s"])?;
    let mut spec = plan["spec"].clone();
    geometry_spec(&spec)?;
    let rise = number(common, "max_temperature_rise_c")?;
    if rise < number(&spec, "max_rise_k")? {
        spec["max_rise_k"] = json!(rise);
    }
    let mut input = spec.clone();
    input["detail"] = json!(true);
    let mut d = super::synthesize(&input, true)?;
    let mut history = Vec::new();
    let mut holds = if d["placed"] == true {
        parse::<Vec<String>>(&d["holds"])?
    } else {
        vec!["placement".into()]
    };
    let mut result = json!({"engine":plan["engine"],"spec":spec,"ok":false,"status":d["status"]});
    if d["routed"] == true {
        match finish(&mut d, &spec, common, &mut history) {
            Ok(review) => {
                result["power"] = review["power"].clone();
                result["access"] = review["access"].clone();
                result["review"] = review;
            }
            Err(e) => {
                result["status"] = json!("geometry_blocked");
                history.push(json!({"stage":"geometry","error":e}));
                holds.push(e);
            }
        }
    } else {
        history.push(json!({"stage":d["status"],"error":d["error"],"open":d["solution"]["open"],"copper":d["copper"]}));
    }
    if start.elapsed().as_secs() >= secs {
        result["status"] = json!("time_budget");
    }
    result["holds"] = json!(holds);
    holds.extend(
        [
            "stack_and_drill_process",
            "dc_drop_and_return",
            "phase_terminal_access",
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
    fn fixture() -> Value {
        serde_json::from_str(include_str!("../../../examples/acceptance/phase.json")).unwrap()
    }

    #[test]
    fn phase_project_projects_only_routed_um_precise_six_layer_requests() {
        let mut v = fixture();
        assert!(geometry_spec(&v).is_err());
        v["stage"] = json!("route");
        v["size_mm"] = json!([90.125, 85.5]);
        assert_eq!(
            geometry_spec(&v).unwrap(),
            json!({"size_um":[90125,85500],"layers":6})
        );
        for (field, value) in [
            ("layers", json!(4)),
            ("size_mm", json!([90.1251, 85.5])),
            ("routes", json!([])),
        ] {
            let mut changed = v.clone();
            changed[field] = value;
            assert!(geometry_spec(&changed).is_err());
        }
    }
    #[test]
    fn phase_project_derives_bypass_and_dc_access_from_installed_branches() {
        let request: Request = parse(&fixture()).unwrap();
        let mut b = load().unwrap();
        let d = supply::select(&request, &mut b).unwrap();
        let mut sys = Circuit::new(&b);
        supply::build(&mut sys, &d).unwrap();
        let supply = json!({"branches":d["branches"],"sources":d["sha256"]});
        let mut deck = json!({"parts":sys.a.parts,"ground":"GND"});
        let (rules, rails) = obligations(&supply, &deck).unwrap();
        assert_eq!(
            rules.as_array().unwrap().len(),
            supply["branches"].as_array().unwrap().len()
        );
        assert_eq!(
            rails,
            Set::from(["GND", "BUS", "V33", "VDRV"].map(str::to_owned))
        );
        let mut altered = supply.clone();
        altered["sources"] = json!({});
        assert!(obligations(&altered, &deck).is_err());
        altered["branches"][0] = supply["branches"][1].clone();
        altered["sources"] = supply["sources"].clone();
        assert!(obligations(&altered, &deck).is_err());
        let input = rules[0][0].as_str().unwrap().split_once('.').unwrap().0;
        deck["parts"]
            .as_array_mut()
            .unwrap()
            .iter_mut()
            .find(|p| p["id"] == input)
            .unwrap()["bind"]["1"] = json!("GND");
        assert!(obligations(&supply, &deck).is_err());
    }
}
