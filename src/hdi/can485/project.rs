//! Automatic manufacture-aware alternatives for separate transceiver ports.
//! Retain failed load screens and review holds. Export eligibility belongs to the caller.
use super::*;
const DECKS: &str = include_str!("../../../library/laminate/choices.json");

fn catalog() -> V {
    serde_json::from_str(DECKS).map_err(|e| e.to_string())
}

pub(super) fn stock(entry: u64) -> V {
    let book = catalog()?;
    let mut matches = book["choices"]
        .as_array()
        .ok_or("E_PROJECT materials")?
        .iter()
        .filter(|d| d["entry"] == entry);
    let d = matches.next().ok_or("E_PROJECT unknown laminate")?;
    let [left, core, right]: [i32; 3] = parse(&d["dielectric_um"])?;
    let layers: [i32; 4] = parse(&d["copper_um"])?;
    require(
        matches.next().is_none()
            && left == right
            && left > 0
            && core > 0
            && layers.iter().all(|v| *v > 0),
        "ambiguous or unsupported material",
    )?;
    let drill = carrier::project::drill::plan(d, 15)?;
    Ok(
        json!({"laminate":d,"drill_design":drill,"stock_provenance":{"source":book["source"],"scope":book["scope"],"sha256":hash(DECKS)}}),
    )
}

pub(super) fn apply(board: &mut Value, material: &Value) -> Res<()> {
    let d = &material["laminate"];
    board["copper"] = d["copper_um"].clone();
    board["dielectric"] = d["dielectric_um"].clone();
    board["through_um"] = material["drill_design"]["through_um"].clone();
    board["rules"]["edge_um"] = json!(400);
    board["rules"]["probe_opening_um"] = json!(600);
    for part in board["parts"].as_array_mut().ok_or("E_PROJECT parts")? {
        // mapped_parts deliberately omits canonical packages (e.g. the
        // original LDO). Board::compile validates these in the HDI library.
        if part.get("package").is_none() && part["mpn"].is_string() {
            continue;
        }
        for land in part["package"]["lands"]
            .as_object_mut()
            .ok_or("E_PROJECT package lands")?
            .values_mut()
        {
            let size: Pt = parse(&land["size"])?;
            let mask: Pt = parse(&land["mask"])?;
            land["mask"] = json!(Pt(
                mask.0.max(size.0.checked_add(100).ok_or("E_PROJECT land")?),
                mask.1.max(size.1.checked_add(100).ok_or("E_PROJECT land")?)
            ));
        }
    }
    Ok(())
}

// Acquisition and controller boards share the common constraint validator.
// This carrier's power model currently has one explicit rise/drop envelope.
fn bounds(spec: &Value, common: &Value) -> Res<u64> {
    let [_, hot]: [f64; 2] = parse(&common["ambient_c"])?;
    require(
        hot == number(&spec["screening"], "ambient_c")?
            && number(common, "max_temperature_rise_c")? == 30.
            && number(common, "dc_path_drop_fraction_max")? == 0.03,
        "unsupported interface power scenario",
    )?;
    parse(&common["budget"]["time_s"])
}

pub(super) fn remove_solver_times(sol: &mut Value) {
    if let Some(m) = sol.as_object_mut() {
        m.remove("search_us");
        if let Some(rows) = m.get_mut("reports").and_then(Value::as_array_mut) {
            for item in rows {
                if let Some(report) = item.as_object_mut() {
                    report.remove("search_us");
                }
            }
        }
    }
}

fn inputs() -> V {
    let mut books = json!({});
    for (name, schema) in [
        ("can485", "Can485Parts/1"),
        ("thermal_parts", "ThermalParts/1"),
        ("ddr", "DdrParts/1"),
    ] {
        let (_, raw) = Book::document(name, schema)?;
        books[name] = json!(hash(&raw));
    }
    let root = crate::catalog::root()?.join("hdi");
    let rev = fs::read_to_string(root.join("revisions.json")).map_err(|e| e.to_string())?;
    let digest = hash(&rev);
    require(
        fs::read_to_string(root.join("revisions.sha256")).is_ok_and(|s| s.trim() == digest),
        "revision file drift",
    )?;
    Ok(json!({"library_evidence":books,"hdi_revisions_sha256":digest}))
}

fn stocks() -> Res<Vec<(i32, u64)>> {
    let catalog = catalog()?;
    let mut options = vec![];
    for d in catalog["choices"].as_array().ok_or("E_PROJECT materials")? {
        let entry: u64 = parse(&d["entry"])?;
        let m = stock(entry)?;
        options.push((parse(&m["laminate"]["dielectric_um"][0])?, entry));
    }
    // Shortest conduction path to the adjacent plane, then stable catalog index.
    options.sort();
    Ok(options)
}

pub(in crate::hdi) fn project(plan: &Value, common: &Value) -> V {
    let start = Instant::now();
    let spec = &plan["spec"];
    let secs = bounds(spec, common)?;
    let provenance = inputs()?;
    let options = stocks()?;
    let mut source = spec.clone();
    source["detail"] = json!(true);
    source["package_revisions"] = recovery::approved(&Book::read("can485", "Can485Parts/1")?)?;
    source["stock_entry"] = json!(options.first().ok_or("E_PROJECT no materials")?.1);
    let mut d = run(&source, None)?;
    let mut attempts = vec![
        json!({"stage":"original_supply","source":source,"key":d["key"],"ok":d["ok"],"status":d["status"],"trials":d["trials"],"rise_c":d["rise_c"],"coupled":d["coupled"],"schematic":d["schematic"]}),
    ];
    let mut repair = recovery::search(spec, &d, true, Some(&options))?;
    let mut candidate = repair
        .as_object_mut()
        .ok_or("E_PROJECT recovery")?
        .remove("candidate")
        .unwrap_or(Value::Null);
    let changed = repair["conditional_screen"] == true;
    if changed {
        source = candidate["source"].take();
        d = candidate["design"].take();
    }
    attempts.push(json!({"stage":"converter","result":repair}));
    let review = fabrication::run(
        &json!({"op":"fabrication_review","design":d,"repair":true,"detail":true}),
        None,
    )?;
    if changed {
        let selected = &review["candidate"];
        let verified = &candidate["access"];
        require(
            verified["ok"] == true
                && selected["ok"] == true
                && selected["key"] == verified["key"]
                && selected["board"] == verified["board"]
                && selected["routes"] == verified["routes"],
            "converter stress must cover the final copper",
        )?;
        d["conversion_review"] = json!({"key":verified["key"],"sensitivity":candidate["sensitivity"],
            "stress":candidate["stress"],"limits":candidate["limits"],"holds":repair["holds"],
            "scope":repair["scope"]});
    }
    require(
        inputs()? == provenance,
        "interface libraries changed during solve",
    )?;
    for key in ["library_evidence", "hdi_revisions_sha256"] {
        d[key] = provenance[key].clone();
    }
    let timed_out = start.elapsed().as_secs() >= secs;
    let mut gaps = vec![
        "external_logic_and_bus",
        "assembly_and_process_limits",
        "thermal_boundary",
        "external_common_requirements_and_resource_budget",
    ];
    if changed {
        gaps.extend(["converter_efficiency", "dynamic_output_regulation"]);
    }
    Ok(
        json!({"engine":"can485_design","policy_sha256":plan["policy_sha256"],"spec":source,
        "base_spec":spec,"design":d,"review":review,"earlier_attempts":attempts,"power":review["power"],"thermal_k":review["power"]["max_rise_k"],
        "access":review["access"],"holds":review["holds"],"key":review["board"],"evidence_gaps":gaps,
        "ok":review["ok"]==true && !timed_out,"status":if timed_out{json!("time_budget")}else{d["status"].clone()}}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn profiling_cannot_change_recorded_copper() {
        let mut a = json!({"search_us":2,"reports":[{"search_us":1,"expanded":2}],"key":"a"});
        remove_solver_times(&mut a);
        assert_eq!(a, json!({"reports":[{"expanded":2}],"key":"a"}));
    }

    #[test]
    fn material_is_applied_before_solving_and_preserves_stencil() {
        assert!(stock(u64::MAX).is_err());
        let options = stocks().unwrap();
        assert!(!options.is_empty() && options.is_sorted());
        let m = stock(options[0].1).unwrap();
        let mut b = json!({"parts":[{"package":{"lands":{"ep":{"size":[1100,600],"mask":[1208,630],"paste":[1000,500]}}}}]});
        apply(&mut b, &m).unwrap();
        assert_eq!(b["through_um"], m["drill_design"]["through_um"]);
        let land = &b["parts"][0]["package"]["lands"]["ep"];
        assert_eq!(land["mask"], json!([1208, 700]));
        assert_eq!(land["paste"], json!([1000, 500]));
        assert!(apply(&mut json!({"parts":[{}]}), &m).is_err());
    }
}
