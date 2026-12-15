//! Bind physical artwork to a complete editable design. Only compare literal
//! input bytes. No user-provided file name is ever read from the filesystem.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    design: Value,
    #[serde(default)]
    repair: bool,
    #[serde(default)]
    detail: bool,
    fixture: Option<Value>,
    budget: Option<usize>,
    files: Option<Map<String, String>>,
}

pub(super) fn terminals(s: &Value, b: &Board) -> V {
    let bom: Map<String, String> = parse(&s["bom"])?;
    require(
        b.d.parts.len() == bom.len() && b.d.parts.iter().all(|p| bom.get(&p.id) == Some(&p.mpn)),
        "assembly BOM mismatch",
    )?;
    let nets: Map<String, Vec<String>> = parse(&s["nets"])?;
    let nc: Vec<String> = parse(&s["nc"])?;
    require(nets.len() == b.nets.len(), "assembly net count")?;
    let mut assigned = Map::new();
    for (n, pins) in &nets {
        require(b.nets.contains_key(n) && !pins.is_empty(), "schematic net")?;
        for pin in pins {
            require(
                assigned.insert(pin, n.as_str()).is_none(),
                "duplicate terminal",
            )?;
        }
    }
    for pin in &nc {
        require(assigned.insert(pin, "").is_none(), "conflicting NC")?;
    }
    require(
        assigned.len() == b.pins.len()
            && b.pins
                .iter()
                .all(|p| assigned.get(&p.id).copied() == Some(p.net.as_str())),
        "schematic to PCB mismatch",
    )?;
    let offsets: Vec<_> =
        b.d.parts
            .iter()
            .filter_map(|p| {
                p.package.as_ref()?.body_offset.map(
                    |offset| json!({"part":p.id,"body_offset_um":offset,"pickup_verified":false}),
                )
            })
            .collect();
    Ok(
        json!({"parts":bom.len(),"nets":nets.len(),"nc":nc.len(),"terminals":assigned.len(),
        "binding":"exact","body_offsets":offsets,"schematic_sha256":hash(&json!([bom,nets,nc]).to_string())}),
    )
}

fn differences(expected: &Map<String, String>, files: &Map<String, String>) -> Vec<Value> {
    let mut errors = vec![];
    for (path, bytes) in expected {
        match files.get(path){
            Some(actual) if actual==bytes=>(),
            Some(actual)=>errors.push(json!({"file":path,"error":"modified","expected":hash(bytes),"actual":hash(actual)})),
            None=>errors.push(json!({"file":path,"error":"missing"}))
        }
    }
    for path in files.keys().filter(|path| !expected.contains_key(*path)) {
        errors.push(json!({"file":path,"error":"unexpected"}));
    }
    errors
}

pub(super) fn run(q: &Value, out: Option<&Path>) -> V {
    review(q, out, false)
}

/// Initial in-process review. Only this path may lack upstream screen results.
/// All screens are computed on the actual routed candidate before export.
pub(super) fn first_review(q: &Value) -> V {
    let d = &q["design"];
    require(
        d["physical"]["cases"].is_array()
            && d["regulation"].is_object()
            && d["physical"].get("all_screens_met").is_none(),
        "pending power evidence",
    )?;
    review(q, None, true)
}

fn review(q: &Value, out: Option<&Path>, pending: bool) -> V {
    let req: Request = parse(q)?;
    require(
        req.op == "fabrication_review" && !(req.files.is_some() && out.is_some()),
        "separate generation from file comparison",
    )?;
    if let Some(files) = &req.files {
        require(
            files.len() <= 512 && files.keys().all(|k| k.len() <= 128),
            "file comparison limits",
        )?;
    }
    let d = &req.design;
    if d["source"]["op"] == "mixed_capture"
        || d.get("mixed_cases").is_some()
        || d.get("spi_screen").is_some()
    {
        carrier::mixed::verify(d)?;
    }
    let nested = d.get("solution");
    let board = nested.unwrap_or(d);
    let routing = nested.or_else(|| d.get("result")).unwrap_or(d);
    let s = d.get("schematic").unwrap_or(d);
    let conditions = d.get("recommended_conditions");
    require(
        d["ok"].is_boolean() && board["board"].is_object() && routing["routes"].is_array(),
        "detailed editable design required",
    )?;
    require(
        !(d.get("field").is_some()
            || d.get("coupled").is_some()
            || d.get("power_domains").is_some()
            || d.get("power_status").is_some()
            || d.get("temperature_screen").is_some())
            || conditions.is_some_and(Value::is_object),
        "missing power conditions",
    )?;
    let mut request = json!({"op":"power_access","board":board["board"],"routes":routing["routes"],"repair":req.repair,"detail":true});
    if let Some(v) = req.fixture {
        request["fixture"] = v;
    }
    if let Some(v) = req.budget {
        request["budget"] = json!(v);
    }
    if let Some(v) = d.get("link") {
        request["link"] = v.clone();
    }
    let mut access = dft::run(&request, None)?;
    let board = Board::compile(parse(&access["board"])?, &library()?)?;
    let pins = terminals(s, &board)?;
    let runs: Vec<Run> = parse(&access["routes"])?;
    let mut holds = vec![];
    if d["ok"] != true
        || d["status"] == "screen_failed"
        || d["status"] == "geometry_only_screen_failed"
        || d["physical"]["all_screens_met"] == false
        || d["electrical"]["nominal_screen"] == false
        || d["coupled"]["ok"] == false
    {
        holds.push("upstream");
    }
    if access["ok"] != true {
        holds.push("access_or_geometry");
    }
    let mut power = json!({"status":"not_supplied"});
    if d.get("sensor_spec").is_some()
        || d.get("frontend_source").is_some()
        || d.get("board_screen").is_some()
    {
        require(
            d["sensor_spec"].is_object() && d.get("physical").is_none(),
            "sensor spec required without alternate screens",
        )?;
        if access["open"].as_array().is_some_and(Vec::is_empty) {
            power = analog::recheck_sensor(&d["sensor_spec"], &board, &runs)?;
            if power["ok"] != true {
                holds.push("sensor_board_budget");
            }
        } else {
            power = json!({"status":"input_open"});
        }
    } else if let Some(c) = conditions {
        if access["open"].as_array().is_some_and(Vec::is_empty) {
            power = physics::rail::audit(&board, &runs, &json!({"conditions":c}))?;
            if power["ok"] != true {
                holds.push("power_or_thermal");
            }
        } else {
            power = json!({"status":"input_open"});
        }
    }
    if let Some(screens) = d.get("physical").or_else(|| d.get("mixed_cases")) {
        let mixed = d.get("mixed_cases");
        if mixed.is_some() {
            require(
                d.get("physical").is_none()
                    && d.get("regulation").is_none()
                    && d.get("recommended_conditions").is_none(),
                "mixed case conflict",
            )?;
        }
        let cases = screens["cases"]
            .as_array()
            .ok_or("E_HDI missing power cases")?;
        require(
            conditions.is_none()
                && (1..=8).contains(&cases.len())
                && if mixed.is_some() {
                    cases.len() == 4
                } else {
                    pending || screens["all_screens_met"].is_boolean()
                },
            "power cases",
        )?;
        if access["open"].as_array().is_some_and(Vec::is_empty) {
            let mut rows = vec![];
            let mut pass = true;
            for (i, case) in cases.iter().enumerate() {
                let v =
                    physics::rail::audit(&board, &runs, &json!({"conditions":case["conditions"]}))?;
                pass &= v["ok"] == true;
                let mut row = json!({"index":i,"status":v["status"],"rise_k":v["max_rise_k"]});
                if let Some(scope) = mixed {
                    let check =
                        carrier::mixed::power::check(&scope["limits"], &case["conditions"], &v)?;
                    pass &= check["ok"] == true;
                    row["combined"] = check;
                    if req.detail {
                        row["solved"] = v;
                    }
                } else if let Some(target) = d.get("regulation") {
                    let mut check = carrier::check_rail(
                        target,
                        &target["limits"],
                        case["conditions"].clone(),
                        v,
                    )?;
                    pass &= check["ok"] == true;
                    let fields = check
                        .as_object_mut()
                        .ok_or("E_HDI invalid regulation case")?;
                    fields.remove("conditions");
                    let result = fields
                        .remove("result")
                        .ok_or("E_HDI missing final rail result")?;
                    if req.detail {
                        row["solved"] = result;
                    }
                    row["regulation"] = check;
                }
                rows.push(row);
            }
            if mixed.is_some() && d["ok"] == true {
                carrier::check_links(&board, &runs, &d["bypass"])?;
            }
            if !pass {
                holds.push("power_or_thermal");
            }
            power = json!({"ok":pass,"cases":rows,"scope":"declared rail screens only"});
        } else {
            power = json!({"status":"input_open"});
        }
    }
    let mut artifact = json!({"status":"blocked"});
    if holds.is_empty() {
        let files = cam::render(&board, &runs)?;
        let mut mismatches = vec![];
        let status = if let Some(got) = &req.files {
            mismatches = differences(&files, got);
            if mismatches.is_empty() {
                "exact"
            } else {
                holds.push("artifact_mismatch");
                "mismatch"
            }
        } else if out.is_some() {
            "review_export"
        } else {
            "ready"
        };
        artifact = json!({"status":status,"files":files.len(),"manifest_sha256":hash(&files["manifest.json"]),
            "mismatch_count":mismatches.len(),"first":mismatches.first()});
        if req.detail {
            artifact["differences"] = json!(mismatches);
        }
        if let Some(path) = out {
            cam::write(path, files)?;
        }
    }
    let mut answer = json!({"ok":holds.is_empty(),"holds":holds,"board":board.key,"assembly":pins,
        "access":{"status":access["status"],"before":access["before_missing"],"missing":access["missing"],"added":access["added"].as_array().map(Vec::len)},
        "power":power,"artifact":artifact,"qualified":false,"measured":false,"production":false,
        "scope":"Exact regenerated bytes and pin assignments. Requires independent artwork and assembly review. No pickup, process, fixture or device certification."});
    if req.detail {
        answer["candidate"] = access.take();
    }
    Ok(answer)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn internal_review_rejects_supplied_screen_outcome() {
        for summary in [json!(false), json!(true), Value::Null] {
            let q = json!({"design":{"regulation":{},"physical":{"cases":[{}],"all_screens_met":summary}}});
            assert!(
                first_review(&q)
                    .unwrap_err()
                    .contains("pending power evidence")
            );
        }
    }

    #[test]
    fn recomputing_manifest_does_not_repair_modified_artwork() {
        let initial = Map::from([
            ("L1.gbr".into(), "copper".into()),
            ("manifest.json".into(), hash("copper")),
        ]);
        assert!(differences(&initial, &initial).is_empty());
        let mut modified = initial.clone();
        modified.insert("L1.gbr".into(), "changed".into());
        modified.insert("manifest.json".into(), hash("changed"));
        assert_eq!(differences(&initial, &modified).len(), 2);
        modified.remove("L1.gbr");
        modified.insert("../L1.gbr".into(), "copper".into());
        let errors = differences(&initial, &modified);
        assert_eq!(errors.len(), 3);
        assert!(errors.iter().any(|v| v["error"] == "unexpected"));
        assert!(errors.iter().any(|v| v["error"] == "missing"));
    }
}
