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
}
type Files = Map<String, String>;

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
        "sensor_spec",
        "link",
        "recommended_conditions",
        "package_revisions",
        "regulation",
        "bypass",
        "mixed_cases",
    ] {
        if let Some(item) = d.get(field) {
            project[field] = item.clone();
        }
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
        carrier::mixed::verify(&project)?;
    }
    if let Some(rows) = d["physical"]["cases"].as_array() {
        project["physical"] = json!({"all_screens_met":review["power"]["ok"],
            "cases":rows.iter().map(|r|json!({"conditions":r["conditions"]})).collect::<Vec<_>>()});
    }
    if let Some(cases) = d["power_cases"].as_array() {
        require(
            !cases.is_empty()
                && cases.len() <= 8
                && cases
                    .iter()
                    .all(|r| r["ok"] == true && r["conditions"].is_object()),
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

fn compose(req: &Request, full: &Value) -> Res<(Value, Files, Files, Value)> {
    let review = &full["review"];
    let (live, b, copper) = bind(&full["design"], review)?;
    let artwork = cam::render(&b, &copper)?;
    let links = if matches!(
        full["engine"].as_str(),
        Some("mcu_carrier" | "mixed_capture")
    ) {
        Some(carrier::check_links(&b, &copper, &live["bypass"])?)
    } else {
        None
    };
    require(
        hash(&artwork["manifest.json"]) == review["artifact"]["manifest_sha256"],
        "DFT manifest changed",
    )?;
    let mut files = Files::new();
    let mut projection = sheet::project(
        &json!({"op":"schematic_review","design":live,
        "books":req.books}),
        true,
        &mut files,
    )?;
    require(
        projection["ok"] == true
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
    if full["engine"] == "mcu_carrier" {
        legend::legend(&b, &mut files, &full["design"]["header_design"]["mating"])?;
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
        "design_spec":full["spec"],"base_spec":full["base_spec"],"execution":full["execution"],"earlier_attempts":full["earlier_attempts"],"books":req.books,"brief_digest":hash(&req.brief.to_string()),"execution_digest":full["source_sha256"],"policy_digest":full["policy_sha256"],
        "power":full["power"],"access":full["access"],"holds":full["holds"],
        "evidence_gaps":full["evidence_gaps"],"scope":"Design review only. No independent verification within this operation.",
        "qualified":false,"measured":false,"production":false});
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
pub(super) mod lamination;
mod legend;
fn prepare(req: &Request) -> V {
    if req.op == "hardware_project" {
        let common = req
            .common
            .as_ref()
            .ok_or("E_PROJECT physical constraints")?;
        let mut spec = req.brief.clone();
        require(
            spec["op"] == "hardware_brief"
                && spec["stage"] == "review"
                && req.books.len() <= 16
                && spec.as_object().is_some_and(|x| {
                    x.keys().all(|k| {
                        matches!(k.as_str(), "op" | "text" | "size_mm" | "layers" | "stage")
                    })
                }),
            "project accepts only original intent",
        )?;
        spec["stage"] = json!("compile");
        let plan = brief::run(&spec, None)?;
        let mut full = match plan["engine"].as_str() {
            Some("mcu_brief") => carrier::project::search(&plan, common)?,
            _ => return Err("E_UNSUPPORTED autonomous physical qualification".into()),
        };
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
    let start = Instant::now();
    let req: Request = parse(q)?;
    if let Some(folder) = out {
        require(!folder.exists(), "new package directory required")?;
    }
    let full = prepare(&req)?;
    let attempts = full["earlier_attempts"]
        .as_array()
        .ok_or("E_PACKAGE missing attempts")?;
    if full["ok"] != true || full["review"]["artifact"]["status"] != "ready" {
        return Ok(
            json!({"ok":false,"status":"blocked","engine":full["engine"],"holds":full["holds"],
            "reason":full["status"],"attempts":if req.detail{Some(attempts)}else{None},"previous":attempts.len(),"written":false,"qualified":false,"measured":false,
            "production":false,"elapsed_us":start.elapsed().as_micros()}),
        );
    }
    let (receipt, files, artwork, _) = compose(&req, &full)?;
    let index = receipt.to_string();
    let mut answer = json!({"ok":true,"status":"review_only","engine":full["engine"],"written":out.is_some(),
        "board":receipt["board"],"source_key":receipt["source_key"],"revision":receipt["revision"],
        "pages":receipt["projection"]["pages"],"terminals":receipt["projection"]["terminals"],
        "nets":receipt["projection"]["nets"],"sheet_held":receipt["projection"]["held"],"previous":attempts.len(),
        "adc_mpn":full["adc_mpn"],"signal_policy":full["signal_policy"],
        "cam_files":artwork.len(),"receipt_sha256":hash(&index),"evidence_gaps":full["evidence_gaps"],
        "qualified":false,"measured":false,"production":false});
    if req.op == "hardware_project"
        && let Some(branches) = carrier::control_route::automatic(&full["design"])
    {
        answer["control_alternatives"] = branches;
    }
    if let Some(folder) = out {
        cam::write(folder, files)?;
        cam::write(&folder.join("cam"), artwork)?;
        fs::write(folder.join("receipt.json"), index).map_err(|e| format!("E_PACKAGE {e}"))?;
    }
    if let Some(check) = receipt.get("signal_check") {
        answer["signal_check"] = check.clone();
    }
    if req.detail {
        answer["receipt"] = receipt;
    }
    answer["elapsed_us"] = json!(start.elapsed().as_micros());
    Ok(answer)
}

#[cfg(test)]
mod tests {
    use super::*;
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
