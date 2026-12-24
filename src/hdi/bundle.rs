//! One-shot package of an editable design, its DFT revision, drawing and
//! independently reproducible CAM. The receipt is written last.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    brief: Value,
    common: Option<Value>,
    #[serde(default)]
    books: Vec<String>,
    #[serde(default)]
    detail: bool,
    diagnostic: Option<diagnostic::View>,
}
impl Request {
    fn at_size(&self, size: [i32; 2]) -> Self {
        Self {
            op: self.op.clone(),
            brief: brief::sizing::fixed(&self.brief, size),
            common: self.common.clone(),
            books: self.books.clone(),
            detail: self.detail,
            diagnostic: None,
        }
    }
}

type Files = Map<String, String>;

fn delivery(answer: &mut Value, stored: bool, out: Option<&Path>) {
    answer["artifacts"] = if stored {
        json!([
            "design.json",
            "schematic.json",
            "assembly.svg",
            "cam/BOM.csv",
            "cam/placement.csv",
            "cam/manifest.json"
        ])
    } else {
        json!([])
    };
    answer["next"] = if let Some(folder) = out
        && matches!(
            answer["engine"].as_str(),
            Some("ddr_controller" | "usb_uart" | "ether_controller" | "bga_controller")
        ) {
        json!([
            "python",
            "-B",
            "experiments/general_fab_061.py",
            folder,
            folder.with_extension("fabrication.json")
        ])
    } else if let Some(folder) = out {
        json!([
            "python",
            "-B",
            "experiments/composition.py",
            "--audit",
            folder
        ])
    } else if stored {
        answer["evidence"]["read"].clone()
    } else {
        json!(["aieda", "hdi", "-", "--out", "new-review"])
    };
}

fn debug_summary(d: &Value, answer: &mut Value) {
    if let Some(debug) = d["port"].get("swd") {
        answer["swd"] = debug.clone();
        answer["swd"]["vtref_v"] = d["source"]["digital"]["rail_v"].clone();
    }
}

fn port_summary(d: &Value, answer: &mut Value) {
    let p = &d["port"];
    if p["unit"].is_string() {
        answer["port"] = json!({"unit":p["unit"],"config":p["config"],"hz":p["hz"]});
    }
    let spi = &d["spi_screen"];
    if let Some((name, value)) = spi["logic_margin_v"]
        .as_object()
        .into_iter()
        .flatten()
        .filter_map(|(name, v)| v.as_f64().map(|x| (name, x)))
        .min_by(|a, b| a.1.total_cmp(&b.1))
        && (value <= 0.0 || spi["edge_covered_by_test"] == false)
    {
        answer["spi_risk"] = json!({"least_margin":name,"volts":value,
            "positive":value>0.0,"edge_covered_by_test":spi["edge_covered_by_test"],
            "hold_before_pcb_ns":spi["min_hold_before_pcb_ns"],"verified":false});
    }
}

fn cooling_summary(d: &Value, answer: &mut Value) {
    brief::modules::transfer::shunt::summarize(&d["port"], answer);
    if let Some(copper) = d["source"].get("copper_um") {
        let mut stock = json!({"copper_um":copper,"supplier_verified":false});
        if let Some(entry) = d["laminate"].get("entry") {
            stock["entry"] = entry.clone();
        }
        if let Some(board) = [&d["solution"]["board"], &d["request"]["board"]]
            .into_iter()
            .find(|b| b["line"].is_number() && b["gap"].is_number())
        {
            stock["line_gap_um"] = json!([board["line"], board["gap"]]);
        } else if let Some(pair) = d["source"]["material"].get("line_gap_um") {
            stock["line_gap_um"] = pair.clone();
        }
        answer["stock"] = stock;
    }
    debug_summary(d, answer);
    if let Some(s) = d["port"].get("external_output") {
        answer["external_output"] = json!({"port":s["port"],"net":s["net"],"reg":s["reg"],"do_not_tie_to":"VCC","verified":false});
    }
    if let Some(p) = d.get("thermal_sensitivity") {
        let rises = p["rows"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|v| v["max_rise_k"].as_f64())
            .reduce(f64::max);
        answer["thermal_sensitivity"] = json!({"status":p["status"],"max_rise_k":rises,"limit_k":p["limit_k"],"case":p["case"],"mesh_qualified":false});
    }
    if let Some(others) = d["thermal_sensitivity"]["other_cases"].as_array() {
        let summary = &mut answer["thermal_sensitivity"];
        summary["sampled_cases"] = json!(others.len() + 1);
        summary["declared_cases"] = d["thermal_sensitivity"]["declared_cases"].clone();
        summary["grids"] = json!(d["thermal_sensitivity"]["rows"].as_array().map(Vec::len));
    }
    if let Some(record) = d.get("thermal_search") {
        let trials = record["trials"].as_array();
        let last = trials.and_then(|v| v.last());
        let mut summary = json!({"adopted":record["adopted"],"initial_rise_k":record["initial_max_rise_k"],
            "limit_k":record["limit_k"],"attempts":trials.map(Vec::len),"error":record.get("error").or_else(||last.and_then(|r|r.get("error")))});
        if record["adopted"] == true
            && let Some(row) = last
        {
            answer["conditional_rise_k"] = row["max_rise_k"].clone();
            summary["added_vias"] = json!(
                usize::from(row.get("tap").is_some())
                    + usize::from(row["secondary"]["used"] == true)
            );
            let uniform = row["widths"].as_array().map_or(0, Vec::len);
            let shaped = row["profiles"].as_array().map_or(0, Vec::len);
            summary["widened_segments"] = json!(uniform + shaped);
            if shaped > 0 {
                summary["profiled_segments"] = json!(shaped);
            }
            if let Some(prior) = record.get("previous") {
                summary["prior_nominal_k"] = prior["initial_max_rise_k"].clone();
            }
        }
        summary.as_object_mut().unwrap().retain(|_, v| !v.is_null());
        answer["thermal_search"] = summary;
    }
}

fn bind(d: &Value, review: &Value) -> Res<(Value, Board, Vec<Run>)> {
    let current = &review["candidate"];
    let key = &current["key"];
    require(
        key.is_string()
            && *key == review["board"]
            && current["ok"] == true
            && current["base_key"].is_string()
            && d.get("key").is_none_or(|v| *v == current["base_key"])
            && current["open"].as_array().is_some_and(Vec::is_empty),
        "access candidate not verified",
    )?;
    // Never splice a new route set into a stale solution summary. The
    // pre-DFT history, selection and model outputs remain in source.json.
    let logical = d.get("schematic").unwrap_or(d);
    let mut project = json!({
        "key":key,"board":current["board"],"routes":current["routes"],"open":current["open"],
        "schematic":{"nets":logical["nets"],"bom":logical["bom"],"nc":logical["nc"]},
        "status":"review_only","ok":true,"qualified":false,"measured":false,"production":false,
        "base_key":current["base_key"],"fixture":current["fixture"],"contacts":current["contacts"]
    });
    for field in [
        "holds",
        "required_access",
        "sensor_spec",
        "link",
        "recommended_conditions",
        "package_revisions",
        "regulation",
        "dc_budget",
        "bypass",
        "mixed_cases",
    ] {
        if let Some(item) = d.get(field) {
            project[field] = item.clone();
        }
    }
    if d["electrical"].get("attachment").is_some() {
        project["required_cable"] = usb::panel::kit(&d["electrical"], &project["board"])?;
    }
    if let Some(assessment) = d.get("edited_accuracy") {
        require(
            assessment["board"] == *key
                && d["solution"]["routes"] == current["routes"]
                && d["solution"]["board"] == current["board"]
                && assessment["ok"] == true
                && assessment["qualified"] == false
                && assessment["guaranteed"] == false
                && assessment["ripple_verified"] == false,
            "post-edit precision binding",
        )?;
        // The physical revision includes design.json. Bind both the model
        // and full mesh results while keeping raw evidence in source.json.
        project["precision"] = json!({"model_sha256":d["model_sha256"],
            "assessment_sha256":hash(&assessment.to_string())});
    }
    if d["source"]["op"] == "module_assembly" {
        for k in [
            "source",
            "laminate",
            "drill_design",
            "stock_provenance",
            "evidence_gaps",
        ] {
            project[k] = d[k].clone();
        }
        for k in [
            "library_tier",
            "provisional_parts",
            "verified_parts",
            "third_party_kicad_parts",
            "diff_pairs",
        ] {
            if let Some(v) = d.get(k) {
                project[k] = v.clone();
            }
        }
        // Keep the budget and provenance for regenerated connector edges.
        // The ordinary placement has no alternative drawing to certify.
        if brief::modules::physical::fitted(d) {
            project["candidates"] = d["candidates"].clone();
        }
        brief::modules::physical::verify(&project)?;
    }
    if d.get("mixed_cases").is_some() {
        for k in [
            "source",
            "port",
            "spi_screen",
            "adc",
            "pin_map",
            "analog",
            "electrical",
        ] {
            project[k] = d[k].clone();
        }
        if d["source"].get("material").is_some() {
            for k in [
                "laminate",
                "drill_design",
                "stock_provenance",
                "selection",
                "adc_mpn",
            ] {
                project[k] = d[k].clone();
            }
        }
        carrier::mixed::verify(&project)?;
    }
    if let Some(rows) = d["physical"]["cases"].as_array() {
        project["physical"] = json!({"all_screens_met":review["power"]["ok"],
            "cases":rows.iter().map(|r|json!({"conditions":r["conditions"]})).collect::<Vec<_>>()});
    }
    if let Some(cases) = d["power_cases"].as_array() {
        require(
            fabrication::valid_power_cases(cases),
            "incomplete post-probe operating range",
        )?;
        require(
            project["regulation"]["limits"].is_object(),
            "missing regulator operating limits",
        )?;
        project
            .as_object_mut()
            .unwrap()
            .remove("recommended_conditions");
        project["physical"] = json!({"all_screens_met":cases.iter().all(|r|r["ok"]==true),"cases":cases.iter().map(|r|json!({"conditions":r["conditions"]})).collect::<Vec<_>>()});
    }
    let b = Board::compile(parse(&project["board"])?, &library()?)?;
    let runs: Vec<Run> = parse(&project["routes"])?;
    require(
        b.key == *key && b.verify(&runs)?.is_empty(),
        "final copper mismatch",
    )?;
    let binding = fabrication::terminals(&project["schematic"], &b)?;
    require(binding == review["assembly"], "final schematic mismatch")?;
    Ok((project, b, runs))
}

// Review-only artifacts may be useful for independent DRC and assembly
// inspection while power evidence is blocked. Do not turn them into a
// successful design or make them eligible for the normal edit path.
fn structural(req: &Request, full: &Value) -> bool {
    let report = &full["review"];
    req.op == "hardware_project"
        && (full["engine"] == "module_assembly" && report["power"]["rail_screen"].is_object()
            || matches!(
                full["engine"].as_str(),
                Some(
                    "analog_capture"
                        | "can485_design"
                        | "usb_uart"
                        | "buck_layout"
                        | "bga_controller"
                        | "ddr_controller"
                        | "phase_bridge"
                        | "ether_controller"
                )
            ))
        && full["status"] != "time_budget"
        && full["ok"] == false
        && report["ok"] == false
        && report["artifact"]["status"] == "blocked"
        && report["candidate"]["ok"] == true
        && report["access"]["missing"]
            .as_array()
            .is_some_and(Vec::is_empty)
        && report["holds"].as_array().is_some_and(|rows| {
            !rows.is_empty()
                && rows
                    .iter()
                    .all(|v| matches!(v.as_str(), Some("upstream" | "power_or_thermal")))
        })
}

fn compose(req: &Request, full: &Value) -> Res<(Value, Files, Files, Value)> {
    let review = &full["review"];
    let (mut live, b, copper) = bind(&full["design"], review)?;
    let artwork = cam::render(&b, &copper)?;
    let links = if matches!(
        full["engine"].as_str(),
        Some("mcu_carrier" | "mixed_capture")
    ) {
        Some(carrier::check_links(&b, &copper, &live["bypass"])?)
    } else if full["engine"] == "phase_bridge"
        || (full["engine"] == "module_assembly" && live.get("bypass").is_some())
    {
        Some(carrier::fanout::check_bypass(&b, &copper, &live["bypass"])?)
    } else {
        None
    };
    let hold = structural(req, full);
    if !hold {
        require(
            hash(&artwork["manifest.json"]) == review["artifact"]["manifest_sha256"],
            "DFT manifest changed",
        )?;
    } else {
        require(
            review["artifact"].get("manifest_sha256").is_none(),
            "conflicting blocked manifest",
        )?;
        // DFT connectivity is independent of upstream operating approval.
        // The standalone editable file and its drawings must carry the hold.
        live["geometry_ok"] = json!(true);
        live["ok"] = json!(false);
        live["status"] = json!("structure_only");
        live["holds"] = review["holds"].clone();
    }
    let books = if req.op == "hardware_project" && req.books.is_empty() {
        match full["engine"].as_str() {
            Some("analog_capture") if full["spec"]["max_input_error_mv"].is_number() => {
                json!(["precision", "analog", "can485"])
            }
            Some("analog_capture") => json!(["analog"]),
            Some("can485_design") => json!(["can485", "thermal_parts"]),
            Some("usb_uart") => json!(["usb_parts"]),
            Some("bga_controller") => json!(["bga"]),
            Some("ddr_controller") => json!(["ddr", "bga"]),
            Some("buck_layout") => json!(["buck"]),
            Some("ether_controller") if full["design"]["review"]["line_interface"].is_object() => {
                json!(["ether/imports", "ether/buck", "ether/isolated"])
            }
            Some("ether_controller") => json!(["ether/imports", "ether/buck"]),
            Some("phase_bridge") => json!([
                "phase",
                "phase_control",
                "bga",
                "ddr",
                "ether",
                "phase_control/buck"
            ]),
            _ => json!([]),
        }
    } else {
        json!(req.books)
    };
    let mut files = Files::new();
    let mut projection = sheet::project(
        &json!({"op":"schematic_review","design":live,
        "books":books}),
        true,
        &mut files,
    )?;
    require(
        projection["ok"] == true
            && (!hold || projection["held"] == true)
            && projection["board"] == live["key"]
            && projection["open_count"] == 0
            && projection["conflict_count"] == 0
            && projection["schematic_sha256"] == review["assembly"]["schematic_sha256"],
        "projection does not match current copper",
    )?;
    projection.as_object_mut().unwrap().remove("written");
    files.insert("design.json".into(), live.to_string());
    files.insert("request.json".into(), req.brief.to_string());
    files.insert("source.json".into(), full["design"].to_string());
    files.insert("review.json".into(), review.to_string());
    if let Some(w) = live.get("required_cable") {
        files.insert("BOM-accessories.csv".into(), usb::panel::bom(w)?);
    }
    if full["engine"] == "mcu_carrier" {
        legend::legend(&b, &mut files, &full["design"]["header_design"]["mating"])?;
    } else if req.op == "hardware_project"
        && matches!(
            full["engine"].as_str(),
            Some(
                "analog_capture"
                    | "mixed_capture"
                    | "module_assembly"
                    | "can485_design"
                    | "usb_uart"
                    | "buck_layout"
                    | "bga_controller"
                    | "ddr_controller"
                    | "phase_bridge"
                    | "ether_controller"
            )
        )
    {
        legend::legend(&b, &mut files, &legend::posts(&b)?)?;
        legend::harness(&b, &mut files)?;
    }
    let mut entries = Map::new();
    for (prefix, group) in [("", &files), ("cam/", &artwork)] {
        for (name, data) in group {
            require(
                !name.is_empty()
                    && name != "."
                    && name != ".."
                    && name
                        .bytes()
                        .all(|ch| ch.is_ascii_alphanumeric() || b"-_.".contains(&ch)),
                "internal filename",
            )?;
            entries.insert(format!("{prefix}{name}"), hash(data));
        }
    }
    // Hash the operating state independently of optional profiling fields.
    let revision = hash(
        &json!([
            entries["request.json"],
            entries["design.json"],
            entries["schematic.json"],
            entries["cam/manifest.json"]
        ])
        .to_string(),
    );
    let mut receipt = json!({"schema":"ReviewPackage/1","entries":entries,"revision":revision,
        "source_key":live["base_key"],"board":b.key,"projection":projection,"engine":full["engine"],
        "design_spec":full["spec"],"base_spec":full["base_spec"],"execution":full["execution"],"earlier_attempts":full["earlier_attempts"],"books":books,"brief_digest":hash(&req.brief.to_string()),"execution_digest":full["source_sha256"],"policy_digest":full["policy_sha256"],
        "power":full["power"],"access":full["access"],"holds":full["holds"],
        "evidence_gaps":full["evidence_gaps"],"scope":"Design review only. No independent verification within this operation.",
        "qualified":false,"measured":false,"production":false});
    if full["design"]["source"]["op"] == "module_assembly" {
        if let Some(tier) = live.get("library_tier") {
            receipt["library_tier"] = tier.clone();
        }
        if let Some(ver) = live.get("verified_parts") {
            receipt["verified_parts"] = ver.clone();
        }
        if let Some(kc) = live.get("third_party_kicad_parts") {
            receipt["third_party_kicad_parts"] = kc.clone();
        }
        if let Some(prov) = live.get("provisional_parts") {
            receipt["library_tier"] = json!("provisional");
            receipt["provisional_parts"] = prov.clone();
            receipt["evidence_gaps"] = live["evidence_gaps"].clone();
        }
        if let Some(dp) = live.get("diff_pairs") {
            receipt["diff_pairs"] = dp["summary"].clone();
        }
        if full["design"]["source"].get("access").is_some() {
            receipt["test_access"] = brief::modules::access::summary(full);
        }
    }
    if hold {
        receipt["engineering_hold"] = json!({"status":"structure_only","holds":review["holds"],
          "manifest":hash(&artwork["manifest.json"]),"scope":"Independent data inspection only. Electrical qualification is blocked."});
    }
    if let Some(report) = full.get("route_screen") {
        receipt["route_screen"] = report.clone();
    }
    if full["engine"] == "mixed_capture" {
        require(
            live["spi_screen"]["ok"] == true && review["power"]["ok"] == true,
            "mixed electrical screen",
        )?;
        receipt["spi_screen"] = live["spi_screen"].clone();
    }
    if let Some(check) = full["design"].get("signal_check") {
        receipt["signal_check"] = check.clone();
    }
    if let Some(check) = links {
        receipt["links"] = check;
    }
    if let Some(record) = full.get("sizing") {
        let i: usize = parse(&record["selected"])?;
        let selected = &record["trials"][i];
        require(
            selected["eligible"] == true && selected["size_um"] == live["board"]["size"],
            "E_SIZING selected envelope changed",
        )?;
        let history = record.to_string();
        receipt["entries"]["sizing.json"] = json!(hash(&history));
        files.insert("sizing.json".into(), history);
        receipt["sizing_index"] = json!(i);
        receipt["sizing_origin"] = selected["key"].clone();
    }
    if let Some(record) = full.get("stack_search") {
        let history = record.to_string();
        receipt["entries"]["stack.json"] = json!(hash(&history));
        files.insert("stack.json".into(), history);
        receipt["stack_index"] = record["selected"].clone();
        let selected = record["selected"]
            .as_u64()
            .ok_or("E_PACKAGE invalid stack history")? as usize;
        receipt["stack_origin"] = record["trials"][selected]["key"].clone();
        receipt["stack_scope"] =
            json!("Selection history for starting copper. Use review.json for the current design.");
    }
    Ok((receipt, files, artwork, live))
}

pub(super) mod branch;
mod diagnostic;
pub(super) mod lamination;
mod legend;
pub(super) mod readonly;
fn plan_project(req: &Request) -> V {
    let mut spec = req.brief.clone();
    require(
        spec["op"] == "hardware_brief"
            && spec["stage"] == "review"
            && req.books.len() <= 16
            && spec.as_object().is_some_and(|x| {
                x.keys().all(|k| {
                    matches!(
                        k.as_str(),
                        "op" | "text"
                            | "instances"
                            | "electrical"
                            | "access"
                            | "coupled"
                            | "layout"
                            | "sizing"
                            | "size_mm"
                            | "layers"
                            | "stage"
                            | "copper_um"
                            | "laminate_entry"
                    )
                })
            }),
        "project accepts only original intent",
    )?;
    spec["stage"] = json!("compile");
    brief::run(&spec, None)
}
fn prepare(req: &Request) -> V {
    prepare_until(req, None)
}

fn prepare_until(req: &Request, deadline: Option<Instant>) -> V {
    prepare_project(req, deadline, None)
}

fn prepare_project(
    req: &Request,
    deadline: Option<Instant>,
    previous: Option<&mut carrier::mixed::Previous<'_>>,
) -> V {
    if let Some(view) = &req.diagnostic {
        require(
            req.op == "hardware_project" && req.brief["instances"].is_array() && !req.detail,
            "diagnostic requires a compact module project",
        )?;
        view.validate()?;
    }
    let start = Instant::now();
    if req.op == "hardware_project" {
        let common = req
            .common
            .as_ref()
            .ok_or("E_PROJECT physical constraints")?;
        if brief::sizing::requested(&req.brief) {
            let budget = start
                .checked_add(std::time::Duration::from_secs(parse(
                    &common["budget"]["time_s"],
                )?))
                .ok_or("E_SIZING project budget")?;
            let end = deadline.map_or(budget, |limit| limit.min(budget));
            let plan = brief::sizing::plan(&req.brief, Some(common))?;
            // Replay every independent trial against the same declaration.
            // Explicit pose retention remains a constraint for every size.
            let mut pin = previous.filter(|p| p.retained().is_some());
            let mut full = brief::sizing::explore(plan, Some(end), true, |size| {
                prepare_project(&req.at_size(size), Some(end), pin.as_deref_mut())
            })?;
            full["execution"] =
                json!({"op":req.op,"common":common,"brief":req.brief,"books":req.books});
            full["source_sha256"] = json!(hash(&full["execution"].to_string()));
            return Ok(full);
        }
        let plan = plan_project(req)?;
        let mut full = match plan["engine"].as_str() {
            Some("mcu_brief") => carrier::project::search(&plan, common)?,
            Some("ddr_controller") => super::ddr::project(&plan, common, req.detail)?,
            Some(
                "analog_capture" | "mixed_capture" | "module_assembly" | "can485_design"
                | "usb_uart" | "buck_layout" | "bga_controller" | "phase_bridge"
                | "ether_controller",
            ) => {
                carrier::project::check_conditions(common, &plan["spec"])?;
                let mut result = if matches!(
                    plan["engine"].as_str(),
                    Some("analog_capture" | "bga_controller" | "mixed_capture" | "module_assembly")
                ) {
                    let mut input = req.brief.clone();
                    input["detail"] = json!(true);
                    if plan["spec"]["max_dc_fraction"].is_number() {
                        input["portfolio"] = json!({"adc_choice":"auto"});
                    }
                    let mut review = brief::project(&input, common, deadline, previous)?;
                    review["earlier_attempts"] = if plan["engine"] == "mixed_capture" {
                        let variants = review["design"]["variants"]
                            .as_array()
                            .ok_or("E_PROJECT missing module trials")?;
                        Value::Array(
                            variants
                                .iter()
                                .filter(|r| r["ok"] != true)
                                .cloned()
                                .collect(),
                        )
                    } else if plan["spec"]["max_input_error_mv"].is_number() {
                        let rows = review["design"]["trials"]
                            .as_array()
                            .ok_or("E_PROJECT missing search history")?;
                        Value::Array(rows.iter().filter(|r| r["ok"] != true).cloned().collect())
                    } else {
                        json!([])
                    };
                    review
                } else if plan["engine"] == "can485_design" {
                    super::can485::project(&plan, common)?
                } else if plan["engine"] == "buck_layout" {
                    require(req.brief["layers"] == 4, "buck stack needs four layers")?;
                    super::buck::project(&plan, common)?
                } else if plan["engine"] == "phase_bridge" {
                    super::phase::project(&plan, common)?
                } else if plan["engine"] == "ether_controller" {
                    super::ether::project(&plan, common)?
                } else {
                    super::usb_repair::project(&plan, common)?
                };
                require(
                    result["engine"] == plan["engine"],
                    "controller family changed",
                )?;
                result["base_spec"] = plan["spec"].clone();
                result["policy_sha256"] = plan["policy_sha256"].clone();
                if result["review"]["candidate"]["ok"] == true {
                    // The USB compiler checks the requested layer count but its
                    // route spec has no layers field. Keep the compiled spec intact.
                    let mut rules = plan["spec"].clone();
                    if plan["engine"] == "mixed_capture" {
                        rules = result["spec"].clone();
                    } else if plan["engine"] == "usb_uart" {
                        rules["layers"] = req.brief["layers"].clone();
                    } else if plan["engine"] == "buck_layout" {
                        rules = super::buck::standard::geometry_spec(&rules)?;
                    } else if plan["engine"] == "phase_bridge" {
                        rules = super::phase::geometry_spec(&rules)?;
                    } else if plan["engine"] == "ether_controller" {
                        rules = super::ether::geometry_spec(&rules)?;
                    }
                    carrier::project::check_rules(
                        common,
                        &rules,
                        &result["review"]["candidate"]["board"],
                    )?;
                }
                result
            }
            _ => return Err("E_UNSUPPORTED autonomous physical qualification".into()),
        };
        if matches!(
            full["engine"].as_str(),
            Some("mixed_capture" | "module_assembly")
        ) && start.elapsed().as_secs() >= parse::<u64>(&common["budget"]["time_s"])?
        {
            full["ok"] = json!(false);
            full["status"] = json!("time_budget");
        }
        full["execution"] =
            json!({"op":req.op,"common":common,"brief":req.brief,"books":req.books});
        full["source_sha256"] = json!(hash(&full["execution"].to_string()));
        return Ok(full);
    }
    require(req.common.is_none(), "common requires hardware_project")?;
    require(
        req.op == "review_package"
            && req.brief["op"] == "hardware_brief"
            && req.brief["stage"] == "review"
            && req.books.len() <= 16,
        "review brief required",
    )?;
    let mut spec = req.brief.clone();
    spec["stage"] = json!("compile");
    let wants_carrier = spec["recover"] == true;
    if wants_carrier {
        spec.as_object_mut()
            .ok_or("E_PACKAGE brief")?
            .remove("recover");
    }
    let plan = brief::run(&spec, None)?;
    require(
        wants_carrier == (plan["engine"] == "mcu_brief"),
        "MCU package requires explicit recover",
    )?;
    if wants_carrier {
        spec["recover"] = json!(true);
    }
    require(
        matches!(
            plan["engine"].as_str(),
            Some(
                "bga_controller"
                    | "mcu_brief"
                    | "analog_capture"
                    | "sensor_interface"
                    | "can485_design"
                    | "fpga_carrier"
                    | "rmii_port"
                    | "mixed_capture"
                    | "usb_uart"
            )
        ),
        "package requires an HDI fabrication review",
    )?;
    // The dual SAR compiler already retains all source failures, costs
    // and assembly trials. Search the catalog once, unless the user
    // supplied a narrower policy. Never edit constraints or user choices.
    if plan["engine"] == "analog_capture"
        && plan["spec"].get("max_dc_fraction").is_some()
        && req.brief.get("portfolio").is_none()
    {
        spec["portfolio"] = json!({"adc_choice":"auto"});
    }
    // The coarse historical USB check can be optimistic at the tolerance
    // boundary. Re-evaluate the same source at a finer mesh before export.
    if plan["engine"] == "usb_uart" {
        spec["link_optimize"] = json!(true);
    }
    spec["stage"] = json!("review");
    spec["detail"] = json!(true);
    let mut full = brief::run(&spec, None)?;
    let mut attempts = vec![];
    if wants_carrier {
        let mut recovered = full["recovery"].take();
        attempts.push(
            json!({"engine":full["engine"],"key":full["key"],"status":full["status"],
            "access":full["access"],"electrical":full["electrical"],"artifact":full["artifact"]}),
        );
        full["engine"] = json!("mcu_carrier");
        full["ok"] = json!(
            recovered["ok"] == true
                && recovered["status"] == "conditional"
                && recovered["dft_key"] == recovered["review"]["board"]
                && recovered["design"]["power_cases"].is_array()
        );
        full["status"] = recovered["status"].take();
        full["design"] = recovered["design"].take();
        full["review"] = recovered["review"].take();
        full["access"] = full["review"]["access"].clone();
        full["evidence_gaps"] = recovered["holds"].take();
        full["holds"] = full["review"]["holds"].clone();
        full["power"] = full["review"]["power"].clone();
        full["spec"] = recovered["replay"].take();
    }
    // A failed guided routing can be revisited with the alternate
    // bridge solver. Never retry an explicit routing policy.
    if full["engine"] == "fpga_carrier"
        && req.brief.get("signal_policy").is_none()
        && full["design"]["status"] == "partial"
        && full["ok"] != true
    {
        attempts.push(
            json!({"policy":"guided","status":full["status"],"key":full["key"],
            "connected":full["connected"],"open":full["open"],"history":full["design"]["history"],
            "elapsed_us":full["elapsed_us"]}),
        );
        spec["signal_policy"] = json!("bridge");
        full = brief::run(&spec, None)?;
    }
    full["earlier_attempts"] = json!(attempts);
    full["base_spec"] = plan["spec"].clone();
    full["execution"] = spec;
    Ok(full)
}
pub(super) fn run(q: &Value, out: Option<&Path>) -> V {
    dispatch(q, out, None)
}

// Bind the three potentially unbounded failure lists to the full
// diagnostic. Encode f64 bits as unsigned integers so hashes are
// independent of cross-language decimal formatting.
fn module_surface(design: &Value, review: &Value) -> Value {
    let cleanup = &design["cleanup"];
    let surface = &cleanup["surface"];
    let count = |v: &Value| v.as_array().map_or(0, Vec::len);
    if let Some(trace) = surface.get("bridge") {
        let mut repairs = count(&cleanup["simplify"]["seams"]["edits"])
            + count(&surface["fill"]["actions"])
            + count(&surface["ground"]["edits"]);
        if surface["trim"]["retained"] == true {
            repairs += count(&surface["trim"]["edits"]);
        }
        let mut summary = json!({"repairs":repairs,"bridges":count(&trace["bridges"]),
            "planes":design["board"]["planes"]});
        if let Some(s) = surface.get("spread") {
            summary["spread_pads"] = json!(
                s["actions"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .map(|v| &v["pin"])
                    .collect::<Vec<_>>()
            );
        }
        let final_copper = &review["surface_screen"];
        if let Some(issues) = final_copper["openings"].as_object() {
            summary["pending_nets"] = json!(issues.keys().collect::<Vec<_>>());
            summary["outer_balance"] = final_copper["balance"]["all_within_15"].clone();
        } else {
            summary["status"] = json!("UNKNOWN");
            summary["reason"] = final_copper["reason"].clone();
        }
        return summary;
    }
    let simplify = &cleanup["simplify"];
    let trim = &simplify["trim"];
    let repairs = surface["actions"].as_array().map(|actions| {
        let retained = if trim["retained"] == true {
            count(&trim["edits"])
        } else {
            0
        };
        actions.len() + count(&simplify["seams"]["edits"]) + retained
    });
    json!({"repairs":repairs, "held":surface["held"].as_array().map(Vec::len)})
}

fn route_summary(report: &Value) -> V {
    let Some(c) = report.get("copper") else {
        return Ok(report.clone());
    };
    let mut summary = c.as_object().ok_or("E_PACKAGE route screen")?.clone();
    let mut take = |key| {
        summary
            .remove(key)
            .ok_or_else(|| format!("E_PACKAGE missing {key}"))
    };
    let open: Vec<String> = parse(&take("open")?)?;
    let physical: Vec<String> = parse(&take("physical_open")?)?;
    let failures: Vec<(usize, f64)> = parse(&take("failed_pair_index_delta_um")?)?;
    require(
        c["length_failed"] == failures.len()
            && c["nets"]
                == parse::<usize>(&c["connected"])?
                    .checked_add(open.len())
                    .ok_or("E_PACKAGE totals")?
            && c["nets"]
                == parse::<usize>(&c["physical_connected"])?
                    .checked_add(physical.len())
                    .ok_or("E_PACKAGE totals")?,
        "failure counters",
    )?;
    let deltas = failures
        .iter()
        .map(|(k, x)| (*k, x.to_bits()))
        .collect::<Vec<_>>();
    let worst = failures
        .iter()
        .max_by(|a, b| a.1.abs().total_cmp(&b.1.abs()).then_with(|| b.0.cmp(&a.0)));
    summary.insert(
        "issues".into(),
        json!({
            "open":open.len(),"physical_open":physical.len(),
            "first_open":physical.first().or_else(||open.first()),
            "worst_pair_index_delta_um":worst,
            "sha256":hash(&json!([open,physical,deltas]).to_string())
        }),
    );
    let mut result = report.clone();
    result["copper"] = Value::Object(summary);
    Ok(result)
}

fn module_failure(full: &Value, attempts: &[Value], detail: bool, blocked: &mut Value) {
    blocked["artifacts"] = json!([]);
    cooling_summary(&full["design"], blocked);
    blocked["independent_review"] = json!("UNKNOWN");
    blocked["risk"] = json!("design_blocked");
    blocked["open"] = full["open"].clone();
    let holds = full["holds"].as_array();
    let reason = holds
        .and_then(|a| a.first())
        .filter(|h| *h != "no_candidate")
        .or_else(|| attempts.iter().find_map(|r| r.get("error")))
        .unwrap_or(&full["status"]);
    blocked["failure"] = reason.clone();
    if holds.is_some_and(|a| !a.is_empty()) {
        blocked["reason"] = reason.clone();
    }
    if full["power"].is_object() {
        blocked["power"] = full["power"].clone();
    }
    if detail {
        blocked["design"] = full["design"].clone();
        blocked["review"] = full["review"].clone();
    }
    blocked["next"] = json!({"retry_patch":{"detail":true}});
    if !detail {
        blocked.as_object_mut().unwrap().retain(|_, v| !v.is_null());
    }
}

pub(super) fn dispatch(q: &Value, out: Option<&Path>, slot: Option<&mut readonly::Slot>) -> V {
    let start = Instant::now();
    require(
        slot.is_none() || (out.is_none() && q["op"] == "hardware_project"),
        "in-memory project only",
    )?;
    if q["op"] == "hardware_project" {
        schema::check_fields(
            q,
            "hardware_project",
            &["op", "brief", "common"],
            &["op", "brief", "common", "books", "detail", "diagnostic"],
        )?;
        schema::check_fields(
            &q["common"],
            "hardware_project",
            &[
                "ambient_c",
                "outline",
                "solder_mask",
                "finish",
                "max_temperature_rise_c",
                "minimum_trace_gap_mm",
                "min_finished_via_mm",
                "dc_path_drop_fraction_max",
                "interface",
                "manufacture",
                "budget",
            ],
            &[
                "ambient_c",
                "outline",
                "solder_mask",
                "finish",
                "max_temperature_rise_c",
                "minimum_trace_gap_mm",
                "min_finished_via_mm",
                "dc_path_drop_fraction_max",
                "interface",
                "manufacture",
                "budget",
            ],
        )?;
    } else if q["op"] == "review_package" {
        schema::check_fields(
            q,
            "review_package",
            &["op", "brief"],
            &["op", "brief", "common", "books", "detail", "diagnostic"],
        )?;
    }
    let req: Request = parse(q)?;
    if let Some(folder) = out {
        require(!folder.exists(), "new package directory required")?;
    }
    let full = prepare(&req)?;
    let attempts = full["earlier_attempts"]
        .as_array()
        .ok_or("E_PACKAGE missing attempts")?;
    let hold = full.get("sizing").is_none() && structural(&req, &full);
    if !hold && (full["ok"] != true || full["review"]["artifact"]["status"] != "ready") {
        let mut blocked = json!({"ok":false,"status":"blocked","engine":full["engine"],"holds":full["holds"],
            "reason":full["status"],"attempts":if req.detail{Some(attempts)}else{None},"previous":attempts.len(),"written":false,"qualified":false,"measured":false,
            "production":false,"elapsed_us":start.elapsed().as_micros()});
        if req.op == "hardware_project"
            && let Some(report) = full.get("route_screen")
        {
            blocked["route_screen"] = if req.detail {
                report.clone()
            } else {
                route_summary(report)?
            };
            if req.detail {
                blocked["design"] = full["design"].clone();
            }
        }
        if req.op == "hardware_project"
            && matches!(
                full["engine"].as_str(),
                Some("mixed_capture" | "module_assembly")
            )
        {
            module_failure(&full, attempts, req.detail, &mut blocked);
        }
        brief::sizing::report(&full, req.detail, &mut blocked);
        if req.op == "hardware_project"
            && req.brief["instances"].is_array()
            && !req.detail
            && full.get("sizing").is_none()
        {
            diagnostic::attach(&full, req.diagnostic.as_ref(), slot, &mut blocked)?;
            blocked["elapsed_us"] = json!(start.elapsed().as_micros());
        } else if let Some(slot) = slot {
            slot.failure = None;
        }
        return Ok(blocked);
    }
    let (receipt, files, artwork, live) = compose(&req, &full)?;
    let index = receipt.to_string();
    let digest = hash(&index);
    let mut answer = json!({"ok":true,"status":"review_only","engine":full["engine"],"written":out.is_some(),
        "board":receipt["board"],"source_key":receipt["source_key"],"revision":receipt["revision"],
        "pages":receipt["projection"]["pages"],"terminals":receipt["projection"]["terminals"],
        "nets":receipt["projection"]["nets"],"sheet_held":receipt["projection"]["held"],"previous":attempts.len(),
        "adc_mpn":full["adc_mpn"],"signal_policy":full["signal_policy"],
        "cam_files":artwork.len(),"receipt_sha256":digest,"evidence_gaps":full["evidence_gaps"],
        "qualified":false,"measured":false,"production":false});
    brief::sizing::report(&full, req.detail, &mut answer);
    if req.op == "hardware_project" && full["thermal_k"].is_number() {
        answer["conditional_rise_k"] = full["thermal_k"].clone();
    }
    if hold {
        answer["ok"] = json!(false);
        answer["status"] = json!("structure_only");
        answer["holds"] = full["review"]["holds"].clone();
        answer["engineering_hold"] = receipt["engineering_hold"].clone();
    }
    if req.detail
        && req.op == "hardware_project"
        && full["engine"] == "mcu_carrier"
        && let Some(branches) = carrier::control_route::automatic(&full["design"])
    {
        answer["control_alternatives"] = branches;
    }
    if let Some(folder) = out {
        cam::write(folder, files)?;
        cam::write(&folder.join("cam"), artwork)?;
        fs::write(folder.join("receipt.json"), index).map_err(|e| format!("E_PACKAGE {e}"))?;
    } else if let Some(slot) = slot {
        answer["evidence"] = slot.store(&receipt, index, digest, files, artwork)?;
    }
    if req.op == "hardware_project"
        && full["engine"] == "usb_uart"
        && let Some(w) = full["design"]["electrical"].get("attachment")
    {
        let stored = out.is_some() || answer["evidence"]["stored"] == true;
        delivery(&mut answer, stored, out);
        if stored {
            answer["artifacts"]
                .as_array_mut()
                .unwrap()
                .push(json!("BOM-accessories.csv"));
        }
        answer["required_cable"] = w["accessory"].clone();
        answer["cable_risk"] =
            json!("Verify incoming wire order, both Rd values, end-to-end SI and ESD");
        answer["independent_review"] = json!("UNKNOWN");
    }
    if req.op == "hardware_project"
        && matches!(
            full["engine"].as_str(),
            Some("mixed_capture" | "module_assembly")
        )
    {
        let stored = out.is_some() || answer["evidence"]["stored"] == true;
        if full["engine"] == "mixed_capture" {
            answer["channels"] = full["spec"]["analog"]["channels"].clone();
            port_summary(&full["design"], &mut answer);
        }
        if let Some(bus) = full["design"]["port"].get("can") {
            answer["can"] = json!({"mpn":bus["mpn"],"bps":bus["timing"]["nominal_bps"],"termination":bus["termination"],"verified":false});
        }
        if let Some(dp) = full["design"].get("diff_pairs") {
            answer["diff_pairs"] = dp["summary"].clone();
        }
        cooling_summary(&full["design"], &mut answer);
        if let Some(p) = full["design"]["solution"].get("process_search") {
            answer["surface_estimate"] = if let Some(after) = p["after"].as_object() {
                json!({"pending_nets":after.len(),"outer_balance":p["balance"]["after"]["all_within_15"]})
            } else {
                json!({"status":"UNKNOWN","reason":p["reason"]})
            };
        }
        if let Some(prior) = attempts.last() {
            let mut failed = json!({"unit":prior["unit"],"open":prior["open"],"error":prior["error"],
                "connected":prior["connected"],"spi":prior["spi"]});
            failed.as_object_mut().unwrap().retain(|_, v| !v.is_null());
            answer["previous_failure"] = failed;
        }
        answer["independent_review"] = json!("UNKNOWN");
        answer["risk"] = json!("application_unverified");
        if let Some(extra) = full["design"]["port"].get("attachment") {
            answer["conditional_loads"] = extra["loads"].clone();
            answer["loaded_current_limit"] = json!("UNKNOWN");
            if let Some(peak) = full["review"]["power"]["cases"]
                .as_array()
                .and_then(|cases| {
                    cases
                        .iter()
                        .filter_map(|x| x["rise_k"].as_f64())
                        .reduce(f64::max)
                })
            {
                answer["conditional_rise_k"] = json!(peak);
            }
        }
        if full["engine"] == "module_assembly" {
            answer["evidence_gaps"] = full["design"]["evidence_gaps"].clone();
            if let Some(tier) = receipt.get("library_tier") {
                answer["library_tier"] = tier.clone();
            }
            if let Some(ver) = receipt.get("verified_parts") {
                answer["verified_parts"] = json!(
                    ver.as_object()
                        .map(|m| m.keys().cloned().collect::<Vec<_>>())
                        .unwrap_or_default()
                );
            }
            if let Some(kc) = receipt.get("third_party_kicad_parts") {
                answer["third_party_kicad_parts"] = json!(
                    kc.as_object()
                        .map(|m| m.keys().cloned().collect::<Vec<_>>())
                        .unwrap_or_default()
                );
            }
            if let Some(prov) = receipt.get("provisional_parts") {
                answer["library_tier"] = json!("provisional");
                answer["provisional_parts"] = json!(
                    prov.as_object()
                        .map(|m| m.keys().cloned().collect::<Vec<_>>())
                        .unwrap_or_default()
                );
            }
            if let Some(summary) = receipt.get("test_access") {
                answer["access"] = summary.clone();
            }
            if let Some(t) = full["design"]["source"].get("transfer") {
                answer["transfer"] = brief::modules::transfer::summary(t);
            }
            if full["design"]["cleanup"].get("surface").is_some() {
                answer["surface_estimate"] = module_surface(&full["design"], &full["review"]);
            }
        }
        if let Some(s) = full["review"]["power"].get("rail_screen") {
            answer["rail_screen"] = s.clone();
            if hold {
                answer["risk"] = json!("engineering_hold");
                answer["hint"] = json!(
                    "Review the failing cases. Recheck the load and cooling assumptions, adjust the stack or power topology and rerun."
                );
            }
        }
        delivery(&mut answer, stored, out);
        if stored && receipt["entries"].get("cam/Silk1.gbr").is_some() {
            answer["artifacts"]
                .as_array_mut()
                .unwrap()
                .push(json!("cam/Silk1.gbr"));
        }
        if receipt["entries"].get("BOM-harness.csv").is_some() {
            if stored {
                answer["artifacts"]
                    .as_array_mut()
                    .unwrap()
                    .push(json!("BOM-harness.csv"));
            }
            answer["harness_risk"] = json!(
                "Verify mate coding, wire order, crimp, pin/hole tolerances, board supports and mated clearance"
            );
        }
    }
    if req.op == "hardware_project" && full["engine"] == "ddr_controller" {
        let stored = out.is_some() || answer["evidence"]["stored"] == true;
        answer["independent_review"] = json!("UNKNOWN");
        answer["risk"] = json!("engineering_hold");
        answer["blockers"] = receipt["holds"].clone();
        let clock = &receipt["route_screen"]["clock"];
        answer["clock_hz"] = json!({"fast":clock["fast_hz"],"max":clock["max_hz"]});
        let probes = &full["review"]["candidate"];
        answer["access"] = json!({"status":probes["status"],
            "contacts":probes["contacts"].as_array().map(Vec::len),"missing":probes["missing"],
            "checks":probes["checks"],"budget":probes["budget"],
            "drill_pressure_margin_um":probes["drill_pressure_audit"]["worst"]["pressure_margin_um"]});
        delivery(&mut answer, stored, out);
    }
    if req.op == "hardware_project" {
        let rules = &live["board"]["rules"];
        if rules.get("artwork_inspection").is_some() || rules.get("through_inspection").is_some() {
            let stored = out.is_some() || answer["evidence"]["stored"] == true;
            delivery(&mut answer, stored, out);
            answer["independent_review"] = json!("UNKNOWN");
            answer["fabrication"] = json!({"drawing":"cam/process.json",
                 "registration": if rules.get("artwork_inspection").is_some() {
                    "standard_tolerances_insufficient"
                 }else{"special_tooling_required"},
                 "requires":if rules.get("artwork_inspection").is_some(){
                    json!(["IPC-6012F Class 3","fine_pitch_agreement","joint_inspection"])
                 }else{json!(["xray_alignment","tight_panel_tooling","green_ldi"])},
                 "joint_capability":"UNKNOWN","supplier_approval":null,"lot_inspected":null});
        }
    }
    if let Some(check) = receipt.get("signal_check") {
        answer["signal_check"] = check.clone();
    }
    if req.detail {
        answer["receipt"] = receipt;
    } else if req.op == "hardware_project" {
        // Keep the immutable identity and outstanding holds. The manifest
        // covers full drawings, BOM and geometry regardless of verbosity.
        if answer.get("evidence").is_none() {
            answer["evidence"] = if out.is_some() {
                json!({"index":"receipt.json","review":"review.json"})
            } else {
                json!({"stored":false,"rerun":{"detail":true,"artifacts":"--out"}})
            };
        }
        // Scope prose is indexed by the receipt. Keep every numeric margin,
        // failure, unknown and operating condition in the ordinary reply.
        if let Some(fields) = answer
            .get_mut("signal_check")
            .and_then(Value::as_object_mut)
            && fields.get("scope").is_some_and(Value::is_string)
        {
            fields.remove("scope");
        }
        if let Some(gaps) = receipt["evidence_gaps"].as_array()
            && receipt["evidence_gaps"].to_string().len() > 384
        {
            // Omit prose only. Keep machine-readable issue codes and count
            // every item in the indexed detailed register.
            answer["evidence_gap_count"] = json!(gaps.len());
            answer["evidence_gaps"] = json!(
                gaps.iter()
                    .filter(|s| s.as_str().is_some_and(|s| !s.is_empty()
                        && s.len() <= 80
                        && s.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')))
                    .collect::<Vec<_>>()
            );
            answer["evidence"]["register"] = json!("receipt.evidence_gaps");
        }
        answer["risk"] = if hold {
            json!("engineering_hold")
        } else {
            json!("application_unverified")
        };
        if let Some(fields) = answer.as_object_mut() {
            fields.retain(|_, v| !v.is_null());
        }
    }
    if answer["thermal_sensitivity"]["status"] == "FAIL" {
        answer["risk"] = json!("thermal_mesh_limit_exceeded");
    }
    super::preview::design(
        if hold { "hold" } else { "ready" },
        &live,
        &answer["revision"],
    );
    answer["elapsed_us"] = json!(start.elapsed().as_micros());
    Ok(answer)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn two_layer_surface_counts_only_retained_edits() {
        let mut design = json!({"cleanup":{
            "simplify":{"seams":{"edits":[{}]},"trim":{"retained":false,"edits":[{},{}]}},
            "surface":{"actions":[{}],"held":[]}}});
        assert_eq!(module_surface(&design, &Value::Null)["repairs"], 2);
        design["cleanup"]["simplify"]["trim"]["retained"] = json!(true);
        assert_eq!(module_surface(&design, &Value::Null)["repairs"], 4);
        assert!(module_surface(&Value::Null, &Value::Null)["repairs"].is_null());
    }
    #[test]
    fn reject_invalid_inputs_without_synthesis() {
        let mut q = json!({"op":"review_package","brief":{"op":"hardware_brief","stage":"design"}});
        assert!(run(&q, None).is_err());
        q["brief"]["stage"] = json!("review");
        q["authorise"] = json!(true);
        assert!(run(&q, None).is_err());
        q.as_object_mut().unwrap().remove("authorise");
        assert!(
            run(&q, Some(Path::new(".")))
                .unwrap_err()
                .contains("new package")
        );
    }
    #[test]
    fn do_not_relabel_stale_copper() {
        let d = json!({"key":"a"});
        let r = json!({"candidate":{"ok":true,"key":"new","base_key":"b","open":[]},"board":"new"});
        assert!(matches!(bind(&d,&r), Err(e) if e.contains("access candidate")));
    }
    #[test]
    fn repair_requires_source_and_supported_revision() {
        let mut q = json!({"op":"usb_repair","design":{"op":"hardware_brief","stage":"compile"}});
        assert!(usb_repair::run(&q).is_err());
        q["design"] =
            serde_json::from_str(include_str!("../../examples/acceptance/sensor-brief.json"))
                .unwrap();
        assert!(usb_repair::run(&q).is_err());
    }
}
