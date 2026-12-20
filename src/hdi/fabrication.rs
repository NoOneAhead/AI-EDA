//! Bind physical artwork to a complete editable design. Only compare literal
//! input bytes. No user-provided file name is ever read from the filesystem.
use super::*;
mod edit;
pub(super) use edit::{Batch, EditReview};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    design: Value,
    #[serde(default)]
    repair: bool,
    #[serde(default)]
    allow_walk: bool,
    search_reserve_um: Option<i32>,
    #[serde(default)]
    detail: bool,
    fixture: Option<Value>,
    budget: Option<usize>,
    files: Option<Map<String, String>>,
}

// Two legacy producers list unanswered qualification questions in holds.
// Only an intact review register can accompany a geometry review. Unknown
// entries, failed checks, and any hard failures always block the artwork.
fn review_gaps(v: &Value, items: &[Value]) -> bool {
    v["ok"] == true
        && v["qualified"] == false
        && v["measured"] == false
        && [fpga::REVIEW_GAPS, carrier::mixed::REVIEW_GAPS]
            .iter()
            .any(|known| items == *known)
}

pub(super) fn valid_power_cases(rows: &[Value]) -> bool {
    (1..=8).contains(&rows.len())
        && rows.iter().all(|row| {
            row["ok"] == true
                && row["conditions"].is_object()
                && row["result"]["ok"] != false
                && row["result"]["converged"] != false
        })
}

// The linked mask revision is a process-specific engineering candidate.
// A generic through opening, a BGA or a plane alone carries no such hold.
fn pending_window(board: &Value) -> bool {
    board["rules"]["through_opening_um"].is_number()
        && board["parts"].as_array().is_some_and(|parts| {
            parts.iter().any(|part| {
                let pkg = &part["package"];
                pkg["kind"] == "BGA" && pkg["source"].get("mask_card_sha256").is_some()
            })
        })
}

/// CAM and drawings must agree even when a legacy solver separates
/// its board, routing and schematic into different containers.
pub(super) fn upstream_blocked(d: &Value) -> bool {
    d["ok"] != true
        || [d, &d["solution"], &d["result"]].into_iter().any(|v| {
            v.get("ok").is_some_and(|ok| ok != true)
                || pending_window(&v["board"])
                || v["mode"] == "standalone_buck"
                || matches!(
                    v["status"].as_str(),
                    Some("structure_only" | "converter_review_required")
                )
                || (v["status"] == "geometry_pass" && v["cam"] == false)
                || ["status", "power_status", "temperature_screen"]
                    .iter()
                    .any(|field| {
                        v[field].as_str().is_some_and(|s| {
                            s.split('_').any(|w| {
                                matches!(w, "fail" | "failed" | "blocked" | "rejected" | "over")
                            })
                        })
                    })
                || v.get("power_cases")
                    .is_some_and(|rows| rows.as_array().is_none_or(|a| !valid_power_cases(a)))
                || v["physical"]["all_screens_met"] == false
                || v["electrical"]["nominal_screen"] == false
                || v["coupled"]["ok"] == false
                || v["geometry_ok"] == false
                || v["board_screen"]["ok"] == false
                || v.get("engineering_hold").is_some_and(|h| !h.is_null())
                || ["holds", "hard_failures"].iter().any(|field| {
                    v.get(field).is_some_and(|list| {
                        !list.is_null()
                            && list.as_array().is_none_or(|a| {
                                !a.is_empty() && (*field != "holds" || !review_gaps(v, a))
                            })
                    })
                })
        })
}

/// A solution wrapper must not drop or contradict the operating conditions
/// that would be recomputed on the standalone design.
fn hidden_inputs(d: &Value, paired: Option<&Value>) -> bool {
    [&d["solution"], &d["result"]].into_iter().any(|v| {
        [
            "recommended_conditions",
            "power_cases",
            "physical",
            "mixed_cases",
            "sensor_spec",
            "regulation",
            "dc_budget",
            "field",
            "coupled",
            "power_domains",
            "power_status",
            "temperature_screen",
            "frontend_source",
            "board_screen",
            "spi_screen",
            "schematic",
            "board",
            "routes",
        ]
        .iter()
        .any(|k| {
            v.get(k).is_some_and(|x| {
                if *k == "coupled" && x.is_array() {
                    // Route reports and electrothermal results share a historical key.
                    // Only the exact array re-derived from final copper is a route report.
                    // A separate, converged electrothermal report can coexist
                    // with the route array. Its inputs are mandatory and the
                    // power audit below is rerun on the final DFT copper.
                    !paired.is_some_and(|actual| {
                        // In-process reports keep binary floats. A reopened
                        // report has passed through our JSON decoder once
                        // (e.g. nonintegral Euclidean return distances).
                        // Compare the two exact representations, no epsilon.
                        actual == x
                            || serde_json::from_str::<Value>(&actual.to_string())
                                .is_ok_and(|decoded| decoded == *x)
                    }) || d.get(k).is_some_and(|y| {
                        y != x
                            && !(y["ok"] == true
                                && y["converged"] == true
                                && y["status"] == "screened"
                                && d["recommended_conditions"].is_object()
                                && d.get("sensor_spec").is_none())
                    })
                } else if matches!(*k, "board" | "routes" | "schematic") {
                    d.get(k).is_some_and(|y| y != x)
                } else {
                    !x.is_null() && d.get(k) != Some(x)
                }
            })
        })
    })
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
    review(q, out, false, &mut EditReview::default())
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
    review(q, None, true, &mut EditReview::default())
}

// Select the operating case from the same container as the routed copper.
// Hidden nested inputs still block release, even if this screen succeeds.
fn rail_conditions<'a>(d: &'a Value, routing: &'a Value) -> Res<Option<&'a Value>> {
    let outer = d.get("recommended_conditions");
    let active = routing.get("recommended_conditions");
    require(
        outer.zip(active).is_none_or(|(a, b)| a == b),
        "conflicting routed power conditions",
    )?;
    Ok(active.or(outer))
}

fn review(q: &Value, out: Option<&Path>, pending: bool, trace: &mut EditReview) -> V {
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
    if d["source"]["op"] == "module_assembly"
        || (d["source"].get("composition").is_some() && d["source"]["op"] != "mixed_capture")
    {
        brief::modules::physical::verify(d)?;
    }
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
    let conditions = rail_conditions(d, routing)?;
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
    // A saved fixture can include a drill-position envelope. Reopening
    // must never silently replace it with the default process.
    if let Some(required) = d["fixture"].get("drill_pressure") {
        require(
            required.is_object()
                && req
                    .fixture
                    .as_ref()
                    .is_none_or(|v| v["drill_pressure"] == *required),
            "probe drill envelope changed",
        )?;
        request["fixture"] = d["fixture"].clone();
    }
    if d["source"]["op"] == "module_assembly" && d["source"].get("access").is_some() {
        require(
            q.get("fixture").is_none_or(|f| *f == d["fixture"]),
            "E_MODULE_ACCESS fixture override",
        )?;
    }
    if let Some(v) = req.fixture {
        request["fixture"] = v;
    }
    if matches!(
        d["source"]["op"].as_str(),
        Some("mixed_capture" | "module_assembly")
    ) && d["source"]["material"].is_object()
    {
        let drill = &d["source"]["material"]["drill_design"];
        let pressure =
            json!({"xy_each_um":drill["position_axis_um"],"tool_plus_um":drill["tool_plus_um"]});
        require(
            request["fixture"]
                .get("drill_pressure")
                .is_none_or(|v| *v == pressure),
            "mixed drill envelope changed",
        )?;
        request["fixture"]["drill_pressure"] = pressure;
        request["search_reserve_um"] = json!(170);
    }
    if let Some(reserve) = req.search_reserve_um {
        require(
            request
                .get("search_reserve_um")
                .is_none_or(|v| *v == reserve),
            "probe search reserve changed",
        )?;
        request["search_reserve_um"] = json!(reserve);
    }
    if req.allow_walk
        || (d["source"]["op"] == "module_assembly" && d["source"]["plane_policy"] == "bypass")
    {
        request["allow_walk"] = json!(true);
    }
    if let Some(v) = req.budget {
        request["budget"] = json!(v);
    }
    if let Some(v) = d.get("link") {
        request["link"] = v.clone();
    }
    // A filtered DC output may have only passive terminals. Preserve those
    // obligations alongside the fixture when reviewing an editable revision.
    if let Some(v) = d.get("required_access") {
        let targets: Set<String> = parse(v)?;
        require(
            !targets.is_empty() && v.as_array().is_some_and(|a| a.len() == targets.len()),
            "invalid access obligations",
        )?;
        request["nets"] = v.clone();
    }
    trace.mark("contract");
    let mut access = dft::solve(
        &request,
        None,
        (d["source"]["op"] == "module_assembly").then_some(&d["source"]),
    )?;
    let board = Board::compile(parse(&access["board"])?, &library()?)?;
    let pins = terminals(s, &board)?;
    let runs: Vec<Run> = parse(&access["routes"])?;
    if d["source"]["op"] == "module_assembly" && d["ok"] == true && d.get("bypass").is_some() {
        carrier::fanout::check_bypass(&board, &runs, &d["bypass"])?;
    }
    let mut holds = vec![];
    let paired = if d["solution"]["coupled"].is_array() || d["result"]["coupled"].is_array() {
        Some(json!(pair::review(&board, &runs)?))
    } else {
        None
    };
    // Never borrow pair metrics from another board or a second route set.
    let mismatched_source = [&d["result"], &d["solution"]].iter().any(|v| {
        v["coupled"].is_array()
            && (v["routes"] != routing["routes"]
                || v.get("key").is_some_and(|key| *key != access["base_key"]))
    });
    // External switched outputs require post-layout regulation evidence.
    // This revision has no such verifier. Losing a self-reported hold or
    // wrapping the board in a different container cannot clear it.
    if upstream_blocked(d)
        || mismatched_source
        || hidden_inputs(d, paired.as_ref())
        || !dft::switched_ports(&board)?.is_empty()
    {
        holds.push("upstream");
    }
    if access["ok"] != true {
        holds.push("access_or_geometry");
    }
    trace.mark("access");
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
    let budget = d.get("dc_budget");
    if budget.is_some() {
        require(
            d.get("regulation").is_none()
                && d.get("mixed_cases").is_none()
                && analog::physical::coverage(&d["physical"]["cases"]),
            "DC budget requires complete acquisition cases",
        )?;
    }
    // The load deck comes from verified part models. Its operating points
    // must follow the actual post-access copper, including on reopen.
    let module = if d["source"]["op"] == "module_assembly" {
        brief::modules::transfer::screen::cases(&d["source"])?
    } else {
        None
    };
    if module.is_some() {
        require(
            conditions.is_none()
                && [
                    "physical",
                    "mixed_cases",
                    "regulation",
                    "sensor_spec",
                    "dc_budget",
                    "power_cases",
                ]
                .iter()
                .all(|k| d.get(k).is_none()),
            "module rail screen cannot be overridden",
        )?;
    }
    if let Some(screens) = module
        .as_ref()
        .or_else(|| d.get("physical"))
        .or_else(|| d.get("mixed_cases"))
    {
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
                && if mixed.is_some() {
                    let n = parse::<usize>(&d["source"]["analog"]["channels"])?;
                    let groups = d["source"]["composition"]
                        .get("spi_groups")
                        .map(parse::<Vec<usize>>)
                        .transpose()?
                        .unwrap_or_default();
                    analog::valid_groups(n, &groups) && cases.len() == 2 * n
                } else if module.is_some() {
                    // Internally regenerated grid only. Preserve the eight cooling
                    // points per density, the external deck limit and the job budget.
                    let samples = d["source"]["electrical"]["rail_screen"]
                        .get("slice_counts")
                        .and_then(Value::as_array)
                        .map_or(1, Vec::len);
                    (1..=4).contains(&samples)
                        && cases.len().is_multiple_of(samples)
                        && (1..=8 * samples).contains(&cases.len())
                } else {
                    (1..=8).contains(&cases.len())
                        && (pending || screens["all_screens_met"].is_boolean())
                },
            "power cases",
        )?;
        if access["open"].as_array().is_some_and(Vec::is_empty) {
            let mut rows = vec![];
            let mut pass = true;
            trace.bind(&board.key, &runs, q, cases.len());
            let (workers, mut answers) = physics::rail::batch::schedule(
                &board,
                &runs,
                cases,
                &d["source"]["common"]["budget"],
                trace.reusing(),
                trace.profiled(),
            )?;
            trace.workers = workers;
            for (i, case) in cases.iter().enumerate() {
                let v = trace.case(i, || answers.next())?;
                pass &= v["ok"] == true;
                let mut row = json!({"index":i,"status":v["status"],"rise_k":v["max_rise_k"]});
                if module.is_some() {
                    pass &= brief::modules::transfer::screen::assess(&d["source"], &mut row, &v)?;
                    if req.detail {
                        row["conditions"] = case["conditions"].clone();
                        row["solved"] = v;
                    }
                } else if let Some(dc) = budget {
                    let check = analog::physical::dc_check(dc, analog::physical::pair_mv(&v)?)?;
                    pass &= check["ok"] == true;
                    row["dc"] = check;
                } else if let Some(scope) = mixed {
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
            if module.is_some() {
                power["rail_screen"] =
                    brief::modules::transfer::screen::summary(&d["source"], &rows)?;
            }
        } else {
            power = json!({"status":"input_open"});
        }
    }
    trace.mark("power");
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
    if d["source"]["op"] == "module_assembly"
        && d["source"]["plane_policy"] == "bypass"
        && access["ok"] == true
    {
        // The final probe stubs can change both balance and same-net openings.
        // This is a search estimate only. The CAM reader owns the independent status.
        answer["surface_screen"] = carrier::compose::process::surface(&board, &runs)
            .unwrap_or_else(|e| json!({"status":"UNKNOWN","reason":e}));
    }
    if req.detail {
        answer["candidate"] = access.take();
    }
    trace.mark("cam");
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
    fn geometry_alone_cannot_clear_an_upstream_hold() {
        let mut board =
            json!({"ok":false,"status":"structure_only","geometry_ok":true,"holds":["upstream"]});
        assert!(upstream_blocked(&board));
        board["ok"] = json!(true);
        assert!(upstream_blocked(&board));
        board["status"] = json!("review_only");
        assert!(upstream_blocked(&board));
        board["holds"] = json!([]);
        assert!(!upstream_blocked(&board));
    }

    #[test]
    fn linked_open_mask_is_not_a_free_geometry_approval() {
        let mut d = json!({"ok":true,"status":"review_only","holds":[],
            "board":{"rules":{"through_opening_um":350},"parts":[{"package":{"kind":"BGA",
                "source":{"mask_revision":"ordinary"}}}]}});
        assert!(!upstream_blocked(&d));
        d["board"]["parts"][0]["package"]["source"]["mask_card_sha256"] = json!(hash("trial"));
        assert!(upstream_blocked(&d));
        for key in ["solution", "result"] {
            let mut wrapper = json!({"ok":true});
            wrapper[key] = d.clone();
            assert!(upstream_blocked(&wrapper));
        }
        d["board"]["rules"] = json!({});
        assert!(!upstream_blocked(&d));
    }

    #[test]
    fn review_gaps_never_override_a_hold() {
        for gaps in [fpga::REVIEW_GAPS, carrier::mixed::REVIEW_GAPS] {
            let d = json!({"ok":true,"measured":false,"qualified":false,"holds":gaps});
            assert!(!upstream_blocked(&d));
            for (field, value) in [
                ("qualified", json!(true)),
                ("ok", json!(false)),
                ("hard_failures", json!(gaps)),
                ("holds", json!(&gaps[1..])),
                ("engineering_hold", json!({"status":"structure_only"})),
            ] {
                let mut altered = d.clone();
                altered[field] = value;
                assert!(upstream_blocked(&altered));
            }
            let mut mixed = d.clone();
            mixed["holds"]
                .as_array_mut()
                .unwrap()
                .push(json!("upstream"));
            assert!(upstream_blocked(&mixed));
        }
    }

    #[test]
    fn route_distances_survive_json_reopen() {
        let distance = 528_f64.hypot(1156.);
        let actual = json!([{"distance_um":distance}]);
        let original = json!({"ok":true,"result":{"coupled":actual}});
        let mut reopened: Value = serde_json::from_str(&original.to_string()).unwrap();
        assert!(!hidden_inputs(&original, Some(&actual)));
        assert!(!hidden_inputs(&reopened, Some(&actual)));
        reopened["result"]["coupled"][0]["distance_um"] = json!(distance + 0.000_001);
        assert!(hidden_inputs(&reopened, Some(&actual)));
    }

    #[test]
    fn nested_pair_report_must_match_recomputed_geometry() {
        let actual = json!([{"nets":["P","N"],"skew_um":12}]);
        for wrapper in ["solution", "result"] {
            let mut d = json!({"ok":true});
            d[wrapper] = json!({"coupled":actual});
            assert!(!hidden_inputs(&d, Some(&actual)));
            assert!(hidden_inputs(&d, None));
            let mut power = d.clone();
            power["coupled"] = json!({"ok":true,"status":"screened","converged":true});
            assert!(hidden_inputs(&power, Some(&actual)));
            power["recommended_conditions"] = json!({"ambient_c":45});
            assert!(!hidden_inputs(&power, Some(&actual)));
            power["coupled"]["converged"] = json!(false);
            assert!(hidden_inputs(&power, Some(&actual)));
            d[wrapper]["coupled"][0]["skew_um"] = json!(13);
            assert!(hidden_inputs(&d, Some(&actual)));
            d[wrapper]["coupled"] = json!({"ok":false});
            assert!(upstream_blocked(&d) && hidden_inputs(&d, Some(&actual)));
        }
    }

    #[test]
    fn nested_review_retains_screen_and_power_inputs() {
        for wrapper in ["solution", "result"] {
            let mut d = json!({"ok":true});
            d[wrapper] = json!({"ok":true,"status":"review_only","routes":[]});
            assert!(!upstream_blocked(&d) && !hidden_inputs(&d, None));
            for sample in [
                json!({"ok":false}),
                json!({"status":"converter_review_required"}),
                json!({"status":"geometry_pass","cam":false}),
                json!({"status":"structure_only"}),
                json!({"holds":["upstream"]}),
                json!({"physical":{"all_screens_met":false}}),
                json!({"power_cases":[{"conditions":{},"ok":false},{"conditions":{},"ok":true}]}),
                json!({"power_cases":[{"conditions":{},"ok":true,"result":{"ok":false}}]}),
                json!({"power_cases":[]}),
                json!({"electrical":{"nominal_screen":false}}),
                json!({"hard_failures":["unsafe"]}),
                json!({"board_screen":{"ok":false}}),
            ] {
                d[wrapper] = sample;
                assert!(upstream_blocked(&d));
            }
            d[wrapper] = json!({"recommended_conditions":{"ambient_c":45}});
            assert!(hidden_inputs(&d, None));
            d["recommended_conditions"] = d[wrapper]["recommended_conditions"].clone();
            assert!(!hidden_inputs(&d, None));
            d["recommended_conditions"]["ambient_c"] = json!(20);
            assert!(hidden_inputs(&d, None));
        }
    }

    #[test]
    fn selected_copper_retains_nested_power_case() {
        let c = json!({"max_rise_c":30,"watts":{"L.1":0.4}});
        let raw = json!({"routes":[],"recommended_conditions":c});
        assert_eq!(rail_conditions(&raw, &raw).unwrap(), Some(&c));
        for wrapper in ["solution", "result"] {
            let mut d = json!({"ok":true});
            d[wrapper] = raw.clone();
            assert_eq!(rail_conditions(&d, &d[wrapper]).unwrap(), Some(&c));
            assert!(hidden_inputs(&d, None));
            d["recommended_conditions"] = c.clone();
            assert_eq!(rail_conditions(&d, &d[wrapper]).unwrap(), Some(&c));
            d["recommended_conditions"]["max_rise_c"] = json!(80);
            assert!(rail_conditions(&d, &d[wrapper]).is_err());
            d["recommended_conditions"] = Value::Null;
            assert!(rail_conditions(&d, &d[wrapper]).is_err());
            d["recommended_conditions"] = c.clone();
            d[wrapper] = json!({"routes":[]});
            assert_eq!(rail_conditions(&d, &d[wrapper]).unwrap(), Some(&c));
        }
        let bare = json!({"routes":[]});
        assert_eq!(rail_conditions(&bare, &bare).unwrap(), None);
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
