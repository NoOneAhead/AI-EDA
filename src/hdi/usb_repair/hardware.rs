//! Adapt the in-process search only. No external repair results are accepted.
use super::*;

// Timings belong to the call envelope. Keep all counts and decisions in
// source.json, including unsuccessful trials and pre-repair measurements.
fn stable_search(s: &mut Value) {
    let strip = |row: &mut Value| {
        if let Some(fields) = row.as_object_mut() {
            for name in ["route_us", "audit_us", "elapsed_us", "search_us"] {
                fields.remove(name);
            }
        }
    };
    for path in ["", "/baseline", "/search_cost", "/candidate/design/result"] {
        if let Some(row) = s.pointer_mut(path) {
            strip(row);
        }
    }
    for path in [
        "/history",
        "/thermal/history",
        "/candidate/design/result/reports",
    ] {
        if let Some(rows) = s.pointer_mut(path).and_then(Value::as_array_mut) {
            rows.iter_mut().for_each(strip);
        }
    }
}

fn covered(row: &Value, common: &Value, key: &Value) -> bool {
    let c = &row["conditions"];
    let target =
        |name: &str, expected: &Value| c[name].is_number() && c[name].as_f64() == expected.as_f64();
    row["screened"].is_boolean()
        && key.is_string()
        && row["audit"]["board"] == *key
        && target("ambient_c", &common["ambient_c"][1])
        && target("max_rise_c", &common["max_temperature_rise_c"])
        && target("max_drop_fraction", &common["dc_path_drop_fraction_max"])
}

// Keep the on-board service limits, including the launch and via constraints.
// The search only owns trace dimensions, laminate/foil, and fold reserve.
fn preserves(base: &Value, q: &Value) -> bool {
    let mut expected = base.clone();
    for name in ["line_um", "pitch_um", "detail"] {
        expected[name] = q[name].clone();
    }
    if let Some(exact) = q["launch"].get("ep_corners") {
        if exact != true {
            return false;
        }
        expected["launch"]["ep_corners"] = json!(true);
    }
    for name in ["outer_um", "fold_reserve_um", "thermal"] {
        if let Some(v) = q["launch"].get(name) {
            expected["launch"][name] = v.clone();
        }
    }
    q["detail"] == true && q["line_um"].is_number() && q["pitch_um"].is_number() && expected == *q
}

fn same_copper(screens: &mut Value, a: &Value, link: &Value, ports: &Value) -> Res<()> {
    let rows = screens.as_array_mut().ok_or("E_USB missing checks")?;
    let mut board = a["board"].clone();
    let pins = &board["coupled"][0]["pins"];
    require(
        rows.len() == 2
            && pins[0] == ports["primary"]
            && pins[1] == ports["sink"]
            && match ports.get("cable") {
                Some(w) => {
                    w["primary"] == json!(["A6", "A7", "A5"])
                        && w["reverse"] == json!(["B6", "B7", "B5"])
                        && w["rd_ohm"] == json!([5100, 5100])
                        && ports["primary"] == ports["reverse"]
                }
                None => ports["primary"] != ports["reverse"],
            },
        "USB missing orientation",
    )?;
    let routes = hash(&a["routes"].to_string());
    for (side, screen) in ["primary", "reverse"].into_iter().zip(rows) {
        // Only the active contacts may change. A cabled receptacle switches
        // off board. Either way, replay exactly the same post-DFT copper.
        board["coupled"][0]["pins"][0] = ports[side].clone();
        let test = &screen["candidate"];
        let selected = &screen["selected"];
        require(
            screen["orientation"] == side
                && ports.get("cable").is_none_or(|w| {
                    screen["type_c_contacts"] == w[side] && screen["board_pins"] == ports[side]
                })
                && test["board"] == board
                && test["routes"] == a["routes"]
                && test["link"] == *link
                && selected["source"] == true
                && selected["ok"] == true
                && selected["routes"] == routes
                && selected["key"].is_string()
                && (side != "primary" || selected["key"] == a["key"])
                && ["audit", "refined_audit"].iter().all(|name| {
                    let check = &screen[*name];
                    check["ok"] == true
                        && check["geometry_drc"] == true
                        && check["open"].as_array().is_some_and(Vec::is_empty)
                        && check["link"]["board_key"] == selected["key"]
                        && check["link"]["routes_sha256"] == routes
                }),
            "USB orientation evidence mismatch",
        )?;
        screen
            .as_object_mut()
            .ok_or("E_USB invalid check")?
            .remove("candidate");
    }
    Ok(())
}

// A converged thermal limit failure is evidence for a structural
// review only. Missing cases, DC violations and unconverged rows cannot
// use this path. The independent fabrication replay must agree as well.
fn screen(row: &Value) -> Res<bool> {
    let audit = &row["audit"];
    let rise: f64 = parse(&audit["max_rise_k"])?;
    let limit: f64 = parse(&row["conditions"]["max_rise_c"])?;
    let pass = rise <= limit;
    require(
        rise.is_finite()
            && rise >= 0.
            && limit > 0.
            && audit["converged"] == true
            && audit["ok"] == pass
            && row["screened"] == pass
            && audit["status"] == if pass { "screened" } else { "limit_exceeded" }
            && audit["terminals"].as_array().is_some_and(|v| {
                v.len() == 1 && v[0]["drop_margin_mv"].as_f64().is_some_and(|x| x >= 0.)
            }),
        "inconsistent or incomplete USB rail screen",
    )?;
    Ok(pass)
}

fn operating_points(
    rows: &[Value],
    common: &Value,
    key: &Value,
    ports: &ports::Ports,
    q: &Value,
    e: &Value,
    stock_limit: bool,
) -> Res<f64> {
    let [lo, hi]: [f64; 2] = parse(&q["vbus_v"])?;
    let typical: f64 = parse(if e["topology"] == "bus_ldo_io" {
        &e["normal_typ_ma"]
    } else {
        &e["bridge_and_pullup_typ_ma"]
    })?;
    let stress: f64 = parse(&q["max_ma"])?;
    let mut worst = 0.0_f64;
    for (i, row) in rows.iter().enumerate() {
        let (name, volts, ma) = if i == 0 {
            ("bridge_typical_only", (lo + hi) / 2., typical)
        } else {
            ("budget_stress", hi, stress)
        };
        let (pitch, refinement) = if i == 2 { (250, 2) } else { (500, 4) };
        let c = &row["conditions"];
        let audit = &row["audit"];
        let rise: f64 = parse(&audit["max_rise_k"])?;
        require(
            covered(row, common, key)
                && row["name"] == name
                && c["loads"]
                    == json!([{"source":ports.source,"sink":ports.sink,"amps":ma*0.001,"voltage_v":volts}])
                && [c, audit].iter().all(|x| {
                    x["heat_model"] == "slices"
                        && x["pitch_um"] == pitch
                        && x["plane_refinement"] == refinement
                })
                && screen(row)? == !(stock_limit && i == 1),
            "USB thermal screen does not cover project conditions",
        )?;
        worst = worst.max(rise);
    }
    Ok(worst)
}

pub(in crate::hdi) fn project(plan: &Value, common: &Value) -> V {
    let start = Instant::now();
    let seconds: u64 = parse(&common["budget"]["time_s"])?;
    require(seconds > 0, "USB project time budget")?;
    let base = &plan["spec"];
    let mut search = super::search(
        &json!({"op":"usb_repair","design":base,
        "options":{"thermal_repair":true},"detail":true}),
        true,
    )?;
    stable_search(&mut search);
    let mut attempts = vec![search["baseline"].take()];
    for trial in search["history"].as_array().into_iter().flatten().chain(
        search["thermal"]["history"]
            .as_array()
            .into_iter()
            .flatten(),
    ) {
        if trial["reason"].is_string() {
            attempts.push(json!({"key":trial["key"],"reason":trial["reason"]}));
        }
    }
    let mut full = json!({"engine":"usb_uart","ok":false,"status":search["status"],
        "earlier_attempts":attempts,"holds":[search["status"]],"acceptance":search["acceptance"],
        "qualified":false,"measured":false,"production":false});
    if start.elapsed().as_secs() >= seconds {
        full["status"] = json!("time_budget");
        full["holds"] = json!(["time_budget"]);
    }
    let stock_limit = search["ok"] == false
        && search["status"] == "stress_failed"
        && search["thermal"]["status"] == "stock_limit"
        && search["candidate"]["design"]["stock"].is_object()
        && search["candidate"]["design"]["electrical"]["topology"] == "bus_ldo_io";
    if (!stock_limit && search["ok"] != true) || full["status"] == "time_budget" {
        full["earlier_attempts"]
            .as_array_mut()
            .unwrap()
            .push(search);
        return Ok(full);
    }
    let mut v = search["candidate"].take();
    let a = v["access"].take();
    let mut d = v["design"].take();
    let q = v["source"].take();
    let mut working = base.clone();
    if d["stock"].is_object() {
        let mut layout = d["board"].clone();
        layout["coupled"][0]["via_pitch_um"] = base["launch"]["via_pitch_um"].clone();
        let original = Board::compile(parse(&layout)?, &library()?)?;
        working["launch"]["via_pitch_um"] = json!(planning::drill_pitch(&original)?);
        require(
            working["launch"]["via_pitch_um"] == d["board"]["coupled"][0]["via_pitch_um"],
            "stock transition drift",
        )?;
    }
    require(
        preserves(&working, &q)
            && (if d["stock"].is_object() {
                q["launch"].get("ep_corners").is_none()
                    && q["launch"]["outer_um"] == d["stock"]["laminate"]["dielectric_um"][0]
            } else {
                q["launch"]["ep_corners"] == true
            })
            && search["source_sha256"] == hash(&base.to_string())
            && (stock_limit || search["status"] == "conditional_screen")
            && search["acceptance"] == "unknown"
            && search["link_ok"] == true
            && d["routed"] == true
            && d["ok"] == true
            && d["link"] == base["link"]
            && d["result"]["routes"].is_array()
            && (if d["ground_bridge"]["changed"] == true {
                d["stock"].is_object()
                    && d["ground_bridge"]["before_sha256"] == d["outer_fill"]["after_sha256"]
                    && d["ground_bridge"]["before_sha256"]
                        == hash(&d["before_surface"]["routes"].to_string())
                    && d["ground_bridge"]["after_sha256"]
                        == hash(&d["result"]["routes"].to_string())
                    && d["ground_bridge"]["board"] == d["result"]["key"]
            } else {
                d.get("before_surface").is_none()
                    && d["outer_fill"]["after_sha256"] == hash(&d["result"]["routes"].to_string())
            })
            && a["ok"] == true
            && a["open"].as_array().is_some_and(Vec::is_empty)
            && a["base_key"].is_string()
            && d["result"]["key"] == a["base_key"],
        "USB project source mismatch",
    )?;
    let board = Board::compile(parse(&a["board"])?, &library()?)?;
    let ports = ports::read(&board, &d)?;
    require(
        board.key == a["key"] && ports.report == search["ports"],
        "USB final port binding",
    )?;
    same_copper(&mut v["screens"], &a, &d["link"], &ports.report)?;
    search["screens"] = v["screens"].take();
    let mut cases = v["power"].take();
    let rows = cases
        .as_array_mut()
        .ok_or("E_USB missing operating points")?;
    require(rows.len() == 2, "USB missing operating point")?;
    match search["thermal"]["status"].as_str() {
        Some("conditional") if q["launch"]["thermal"].is_object() => {
            rows.push(v["fine_stress"].take())
        }
        Some("not_needed" | "stock_limit")
            if (search["thermal"]["status"] == "stock_limit") == stock_limit
                && q["launch"].get("thermal").is_none()
                && v.get("fine_stress").is_none() => {}
        _ => return Err("E_USB inconsistent thermal recovery".into()),
    }
    let worst = operating_points(
        rows,
        common,
        &a["key"],
        &ports,
        &q,
        &d["electrical"],
        stock_limit,
    )?;
    let met = rows.iter().all(|row| row["screened"] == true);
    require(
        met != stock_limit && (!stock_limit || search["rise_k"] == rows[1]["audit"]["max_rise_k"]),
        "USB stress mismatch",
    )?;
    d["physical"] = json!({"all_screens_met":met});
    d["physical"]["cases"] = cases;
    d["key"] = a["base_key"].clone();
    if d["electrical"].get("attachment").is_some() {
        d["required_cable"] = usb::panel::kit(&d["electrical"], &d["board"])?;
    }
    // fabrication_review replays the original probe repair, terminal binding
    // and every rail case. Reject even a legal but different probe revision.
    let review = fabrication::run(
        &json!({"op":"fabrication_review",
        "design":d,"repair":true,"detail":true,"fixture":a["fixture"]}),
        None,
    )?;
    require(
        [
            "key",
            "base_key",
            "board",
            "routes",
            "open",
            "contacts",
            "fixture",
            "drill_pressure_audit",
        ]
        .iter()
        .all(|k| {
            a.get(*k)
                .is_some_and(|v| review["candidate"].get(*k) == Some(v))
        }),
        "USB post-probe review no longer matches the two-orientation check",
    )?;
    require(
        review["power"]["ok"] == met
            && (met
                || (review["ok"] == false
                    && review["artifact"]["status"] == "blocked"
                    && review["holds"] == json!(["upstream", "power_or_thermal"]))),
        "USB power verdict mismatch",
    )?;
    let repeated = review["power"]["cases"]
        .as_array()
        .ok_or("E_USB missing rail replay")?;
    let original = &d["physical"]["cases"];
    require(
        original
            .as_array()
            .is_some_and(|rows| rows.len() == repeated.len())
            && repeated.iter().enumerate().all(|(i, row)| {
                row["index"] == i
                    && row["status"] == original[i]["audit"]["status"]
                    && row["rise_k"] == original[i]["audit"]["max_rise_k"]
            }),
        "USB rail replay mismatch",
    )?;
    let mut gaps: Vec<String> = parse(&d["electrical"]["unknown"])?;
    if let Some(values) = search["thermal"].get("unknown") {
        gaps.extend(parse::<Vec<String>>(values)?);
    }
    gaps.push(parse(&search["scope"])?);
    full["evidence_gaps"] = json!(gaps);
    d["usb_repair"] = search;
    full["spec"] = q;
    full["design"] = d;
    for field in ["power", "holds", "access"] {
        full[field] = review[field].clone();
    }
    full["power"]["max_rise_k"] = json!(worst);
    full["thermal_k"] = json!(worst);
    if start.elapsed().as_secs() >= seconds {
        full["status"] = json!("time_budget");
        full["holds"]
            .as_array_mut()
            .ok_or("E_USB review holds")?
            .push(json!("time_budget"));
    } else if stock_limit {
        full["status"] = json!("stress_failed");
    } else if review["ok"] == true && review["power"]["ok"] == true {
        full["ok"] = review["ok"].clone();
    } else {
        full["status"] = json!("fabrication_review_failed");
    }
    full["key"] = review["board"].clone();
    full["review"] = review;
    Ok(full)
}

#[test]
fn hardware_history_keeps_failed_trials_and_work_counts() {
    let mut s = json!({"elapsed_us":1, "baseline":{"route_us":2,"reverse":{"ok":false}},
        "history":[{"audit_us":3,"reason":"spacing"}],"thermal":{"history":[{"elapsed_us":4,"route_us":5,"ok":false}]},
        "search_cost":{"route_us":7,"route_jobs":2},
        "candidate":{"design":{"result":{"search_us":8,"reports":[{"search_us":9,"expanded":123}]}}}});
    stable_search(&mut s);
    assert_eq!(
        s,
        json!({"baseline":{"reverse":{"ok":false}}, "history":[{"reason":"spacing"}],
        "thermal":{"history":[{"ok":false}]},"search_cost":{"route_jobs":2},
        "candidate":{"design":{"result":{"reports":[{"expanded":123}]}}}})
    );
}

#[test]
fn orientation_may_change_contacts_only() {
    let p = json!({"primary":["a","b"],"reverse":["c","d"],"sink":["u","v"]});
    let a =
        json!({"board":{"coupled":[{"pins":[p["primary"],p["sink"]]}]},"routes":[1],"key":"base"});
    let routes = hash(&a["routes"].to_string());
    let link = json!({"full_trunk":true});
    let screens = json!([("primary","base"),("reverse","other")].map(|(side,key)| {
        let audit = json!({"ok":true,"geometry_drc":true,"open":[],"link":{"board_key":key,"routes_sha256":routes}});
        json!({"orientation":side,"audit":audit,"refined_audit":audit,
            "selected":{"key":key,"ok":true,"source":true,"routes":routes},
            "candidate":{"board":{"coupled":[{"pins":[p[side],p["sink"]]}]},"routes":a["routes"],"link":link}})
    }));
    assert!(same_copper(&mut screens.clone(), &a, &link, &p).is_ok());
    for path in [
        "/1/candidate/board/coupled/0/pins/1/0",
        "/1/candidate/routes/0",
        "/0/refined_audit/link/routes_sha256",
        "/1/selected/source",
    ] {
        let mut changed = screens.clone();
        *changed.pointer_mut(path).unwrap() = json!("changed");
        assert!(same_copper(&mut changed, &a, &link, &p).is_err());
    }
}

#[test]
fn service_limits_cannot_be_replanned() {
    let q = json!({"line_um":151,"launch":{"via_pitch_um":800},
        "link":{"max_ohm":105},"max_ma":50});
    let mut candidate = q.clone();
    candidate["detail"] = json!(true);
    candidate["pitch_um"] = json!(380);
    candidate["launch"]["outer_um"] = json!(79);
    assert!(preserves(&q, &candidate));
    for path in ["/link/max_ohm", "/launch/via_pitch_um", "/max_ma"] {
        let mut changed = candidate.clone();
        *changed.pointer_mut(path).unwrap() = json!(1);
        assert!(!preserves(&q, &changed));
    }
}

#[test]
fn structural_failure_requires_a_converged_thermal_overrun() {
    let row = json!({"conditions":{"max_rise_c":20.},"screened":false,"audit":{
        "max_rise_k":21.,"converged":true,"ok":false,"status":"limit_exceeded",
        "terminals":[{"drop_margin_mv":1.}]}});
    assert!(!screen(&row).unwrap());
    for (path, value) in [
        ("/screened", json!(true)),
        ("/audit/ok", json!(true)),
        ("/audit/converged", json!(false)),
        ("/audit/terminals/0/drop_margin_mv", json!(-0.1)),
        ("/audit/max_rise_k", json!(20.)),
        ("/audit/status", json!("screened")),
    ] {
        let mut bad = row.clone();
        *bad.pointer_mut(path).unwrap() = value;
        assert!(screen(&bad).is_err());
    }
}

#[test]
fn thermal_result_must_cover_this_board_and_budget() {
    let req = json!({"ambient_c":[-5,40],"max_temperature_rise_c":21,
        "dc_path_drop_fraction_max":0.02});
    let row = json!({"conditions":{"ambient_c":40,"max_rise_c":21,"max_drop_fraction":0.02},
        "audit":{"board":"a"},"screened":true});
    assert!(covered(&row, &req, &json!("a")));
    assert!(!covered(&row, &req, &json!("b")));
    for name in ["ambient_c", "max_rise_c", "max_drop_fraction"] {
        let mut other = row.clone();
        other["conditions"][name] = json!(0);
        assert!(!covered(&other, &req, &json!("a")));
    }
}
