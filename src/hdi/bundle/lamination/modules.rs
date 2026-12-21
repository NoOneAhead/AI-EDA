//! Compare authorized module declarations. Each option gets new routing,
//! fixturing and power checks. The selected request remains independently runnable.
use super::*;
use crate::system::hierarchy;
use assembly::text;
use std::time::Duration;
mod stress;

#[derive(Deserialize, Serialize, Clone, Copy, Default)]
#[serde(rename_all = "snake_case")]
enum Priority {
    #[default]
    FewerParts,
    LowerRise,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Options {
    op: String,
    package: Value,
    choices: Vec<Choice>,
    #[serde(default)]
    stress_cases: Vec<stress::Case>,
    #[serde(default)]
    contact_grids_um: Vec<[i32; 2]>,
    #[serde(default)]
    min_drill_margin_um: f64,
    #[serde(default)]
    min_rise_margin_k: f64,
    #[serde(default)]
    priority: Priority,
    #[serde(default)]
    detail: bool,
}

#[derive(Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(deny_unknown_fields)]
struct Choice {
    copper_um: [u16; 4],
    laminate_entry: Option<u64>,
    external_rail: String,
}

fn validate(r: &Options) -> Res<usize> {
    let req: Request = parse(&r.package)?;
    require(
        r.op == "stack_search"
            && req.op == "hardware_project"
            && req.diagnostic.is_none()
            && !req.detail
            && req.brief["instances"].is_array()
            && req.brief["layers"] == 4
            && (1..=8).contains(&r.choices.len())
            && r.min_drill_margin_um >= 0.
            && r.min_rise_margin_k >= 0.,
        "structured stack search requires 1..8 choices and nonnegative reserves",
    )?;
    stress::validate(&r.stress_cases)?;
    let mut grids = Set::new();
    require(
        r.contact_grids_um.len() <= 4
            && r.contact_grids_um.iter().all(|&[h, step]| {
                (100..=1500).contains(&h)
                    && h % 2 == 0
                    && (8..h).contains(&step)
                    && h % step == 0
                    && grids.insert((h, step))
            }),
        "expected at most four distinct [even parent, dividing child] contact grids",
    )?;
    let plan = plan_project(&req)?;
    let common = &r.package["common"];
    carrier::project::check_conditions(common, &plan["spec"])?;
    require(
        plan["engine"] == "mixed_capture",
        "structured mixed project required",
    )?;
    let mut host = None;
    for (i, inst) in req.brief["instances"]
        .as_array()
        .unwrap()
        .iter()
        .enumerate()
    {
        // plan_project already checked direct parts and their terminal bindings.
        // Only versioned modules can own a rail option. Keep the original index.
        if inst.get("mpn").is_some() {
            continue;
        }
        let def = hierarchy::library(text(inst, "module")?, text(inst, "requires")?)?;
        if let Some(rails) = def["params"]["external_rail"]["choices"].as_array() {
            require(
                host.replace(i).is_none()
                    && r.choices
                        .iter()
                        .all(|x| rails.contains(&json!(x.external_rail))),
                "one versioned external rail provider and literal option required",
            )?;
        }
    }
    let mut seen = Set::new();
    require(r.choices.iter().all(|v| seen.insert(v)), "duplicate option")?;
    host.ok_or("E_STACK missing versioned external rail parameter".into())
}

fn resolve(base: &Value, host: usize, choice: &Choice) -> Res<Request> {
    let mut req: Request = parse(base)?;
    let b = &mut req.brief;
    b["instances"][host]["params"]["external_rail"] = json!(choice.external_rail);
    b["copper_um"] = json!(choice.copper_um);
    if let Some(id) = choice.laminate_entry {
        b["laminate_entry"] = json!(id);
    } else {
        b.as_object_mut().unwrap().remove("laminate_entry");
    }
    Ok(req)
}

fn peak(samples: &[Value]) -> Res<f64> {
    samples
        .iter()
        .flat_map(|v| v["rows"].as_array().into_iter().flatten())
        .filter_map(|r| r["max_rise_k"].as_f64())
        .chain(samples.iter().filter_map(|r| r["nominal_k"].as_f64()))
        .reduce(f64::max)
        .ok_or("E_STACK no thermal results".into())
}

fn evaluate(
    req: &Request,
    row: &mut Value,
    policy: &Options,
    deadline: Instant,
) -> Res<Option<Value>> {
    let full = prepare_until(req, Some(deadline))?;
    let review = &full["review"];
    let d = &full["design"];
    row["status"] = json!("UNKNOWN");
    if full["ok"] != true
        || review["ok"] != true
        || review["power"]["ok"] != true
        || review["artifact"]["status"] != "ready"
    {
        row["reason"] = json!("project_held");
        row["holds"] = review["holds"].clone();
        row["project_status"] = full["status"].clone();
        row["power"] = full["power"].clone();
        return Ok(None);
    }
    let (_, b, runs) = bind(d, review)?;
    let mat = &d["source"]["material"];
    require(
        mat["laminate"]["entry"] == row["entry"]
            && mat["drill_design"]["margin_um"] == row["drill_margin_um"]
            && d["source"]["composition"]["external_rail"] == row["external_rail"],
        "candidate material or rail changed",
    )?;
    row["key"] = review["board"].clone();
    row["parts"] = json!(b.d.parts.len());
    row["surface"] = carrier::compose::process::surface(&b, &runs)?;
    let cases = d["mixed_cases"]["cases"]
        .as_array()
        .ok_or("E_STACK missing conditions")?;
    let solved = review["power"]["cases"]
        .as_array()
        .ok_or("E_STACK missing power cases")?;
    let hot = &d["thermal_sensitivity"];
    let first: usize = parse(&hot["case"])?;
    require(
        !cases.is_empty() && cases.len() == solved.len() && first < cases.len(),
        "case count",
    )?;
    let limit = number(&policy.package["common"], "max_temperature_rise_c")?;
    let mut samples = Vec::new();
    let scope = physics::rail::batch::Scope::new(&b, &runs);
    let solve = |i: usize| -> V {
        require(Instant::now() < deadline, "stack time budget")?;
        let c = &cases[i]["conditions"];
        let nominal = number(&solved[i], "rise_k")?;
        require(
            solved[i]["index"] == i && number(c, "max_rise_c")? == limit,
            "case ordering or limit",
        )?;
        if i == first {
            Ok(hot.clone())
        } else {
            carrier::thermal_repair::mixed::probe(&scope, c, i, nominal, deadline)
        }
    };
    let mut accept = |_: usize, answer: V| -> Res<bool> {
        let result = answer?;
        require(Instant::now() < deadline, "stack time budget")?;
        let status = result["status"].clone();
        samples.push(result);
        let max = peak(&samples)?;
        row["peak_k"] = json!(max);
        row["rise_margin_k"] = json!(limit - max);
        if max > limit || limit - max < policy.min_rise_margin_k {
            row["status"] = json!("FAIL");
            row["reason"] = json!(if max > limit {
                "rise_limit"
            } else {
                "rise_margin"
            });
            return Ok(false);
        }
        if status != "screened" {
            row["reason"] = json!("incomplete_mesh");
            return Ok(false);
        }
        if row["surface"]["openings"] != json!({})
            || row["surface"]["balance"]["all_within_15"] != true
        {
            row["reason"] = json!("surface_review");
            return Ok(false);
        }
        Ok(true)
    };
    // Check the already solved hottest case before launching any finer grids.
    if accept(first, solve(first))? {
        let rest: Vec<_> = (0..cases.len()).filter(|i| *i != first).collect();
        physics::rail::batch::ordered(
            &policy.package["common"]["budget"],
            false,
            &rest,
            solve,
            accept,
        )?;
    }
    row["samples"] = json!(samples);
    row["case_count"] = json!(cases.len());
    if row.get("reason").is_some() {
        return Ok(None);
    }
    if !stress::contacts(&b, &runs, cases, policy, row, deadline)? {
        return Ok(None);
    }
    if !policy.stress_cases.is_empty() {
        row["nominal_peak_k"] = row["peak_k"].clone();
        row["stresses"] = json!([]);
        for (index, stress) in policy.stress_cases.iter().enumerate() {
            let mut trial = json!({"index":index,"status":"UNKNOWN","samples":[]});
            let result = stress.evaluate(&b, &runs, cases, policy, &mut trial, deadline);
            if let Some(v) = trial["peak_k"].as_f64() {
                let peak = number(row, "peak_k")?.max(v);
                row["peak_k"] = json!(peak);
                row["rise_margin_k"] = json!(limit - peak);
            }
            row["stresses"].as_array_mut().unwrap().push(trial.clone());
            if let Err(reason) = result {
                row["error"] = json!(reason);
                row["reason"] = json!("incomplete_stress");
                return Ok(None);
            }
            if trial["status"] != "screened" {
                row["status"] = trial["status"].clone();
                row["reason"] = trial["reason"].clone();
                return Ok(None);
            }
        }
    }
    let (receipt, _, _, _) = compose(req, &full)?;
    row["revision"] = receipt["revision"].clone();
    row["status"] = json!("screened");
    Ok(Some(full))
}

fn order(a: &Value, b: &Value, p: Priority) -> std::cmp::Ordering {
    let by_parts = || a["parts"].as_u64().cmp(&b["parts"].as_u64());
    let by_copper = || {
        a["copper_sum_um"]
            .as_u64()
            .cmp(&b["copper_sum_um"].as_u64())
    };
    let by_rise = || {
        a["peak_k"]
            .as_f64()
            .unwrap()
            .total_cmp(&b["peak_k"].as_f64().unwrap())
    };
    match p {
        Priority::FewerParts => by_parts().then_with(by_copper).then_with(by_rise),
        Priority::LowerRise => by_rise().then_with(by_parts).then_with(by_copper),
    }
    .then_with(|| {
        b["drill_margin_um"]
            .as_f64()
            .unwrap()
            .total_cmp(&a["drill_margin_um"].as_f64().unwrap())
    })
    .then_with(|| a["revision"].as_str().cmp(&b["revision"].as_str()))
}

pub(super) fn search(q: &Value) -> Res<(Value, Option<Proposal>)> {
    let start = Instant::now();
    let r: Options = parse(q)?;
    let host = validate(&r)?;
    let seconds = parse(&r.package["common"]["budget"]["time_s"])?;
    let deadline = start
        .checked_add(Duration::from_secs(seconds))
        .ok_or("E_STACK time range")?;
    let mut rows = Vec::new();
    let mut intents = vec![];
    let mut seen = Set::new();
    for (i, c) in r.choices.iter().enumerate() {
        let req = resolve(&r.package, host, c)?;
        let mut row = json!({"choice":i,"external_rail":c.external_rail,"copper_um":c.copper_um,
            "copper_sum_um":c.copper_um.iter().copied().map(u32::from).sum::<u32>(),"status":"UNKNOWN"});
        match brief::modules::material(&req.brief) {
            Ok(m) => {
                let entry: u64 = parse(&m["laminate"]["entry"])?;
                require(
                    seen.insert((entry, &c.external_rail)),
                    "duplicate resolved stack",
                )?;
                row["entry"] = json!(entry);
                row["dielectric_um"] = m["laminate"]["dielectric_um"].clone();
                row["material_sha256"] = m["stock_provenance"]["sha256"].clone();
                row["drill_margin_um"] = m["drill_design"]["margin_um"].clone();
                if number(&row, "drill_margin_um")? < r.min_drill_margin_um {
                    row["status"] = json!("FAIL");
                    row["reason"] = json!("drill_margin");
                } else {
                    intents.push((i, req));
                }
            }
            Err(e) => {
                row["reason"] = json!("material_unavailable");
                row["error"] = json!(e);
            }
        }
        rows.push(row);
    }
    let mut winner = None;
    let mut pick: Option<usize> = None;
    for (i, req) in intents {
        let row = &mut rows[i];
        if Instant::now() >= deadline {
            row["reason"] = json!("time_budget");
            continue;
        }
        match evaluate(&req, row, &r, deadline) {
            Ok(Some(full)) => {
                if pick.is_none_or(|j| order(&rows[i], &rows[j], r.priority).is_lt()) {
                    winner = Some(Proposal { req, full });
                    pick = Some(i);
                }
            }
            Ok(None) => {}
            Err(e) => {
                row["reason"] = json!("incomplete_review");
                row["error"] = json!(e);
            }
        }
    }
    let timed_out = Instant::now() >= deadline;
    if timed_out {
        pick = None;
        winner = None;
    }
    let mut request = q.clone();
    request.as_object_mut().unwrap().remove("detail");
    let evidence = json!({"schema":"ModuleStackSearch/1","request":request,"selected":pick,"trials":rows,
        "priority":r.priority,"time_budget_exceeded":timed_out,"qualified":false,"mesh_qualified":false,"measured":false,"production":false});
    let summary: Vec<_> = rows
        .iter()
        .map(|r| {
            let mut s = json!({});
            for k in [
                "choice",
                "entry",
                "external_rail",
                "status",
                "reason",
                "parts",
                "peak_k",
                "nominal_peak_k",
                "contact_peak_k",
                "drill_margin_um",
            ] {
                if let Some(v) = r.get(k) {
                    s[k] = v.clone();
                }
            }
            s
        })
        .collect();
    let mut ans = json!({"engine":"mixed_capture","ok":pick.is_some(),"written":false,"artifacts":[],
        "status":if timed_out {"time_budget"} else if pick.is_some() {"review_only"} else {"no_validated_stack"},
        "selected":pick,"priority":r.priority,"trials":summary,"independent_review":"UNKNOWN",
        "mesh_qualified":false,"qualified":false,"production":false,"measured":false,
        "risks":["conditional_thermal_model","supplier_process_unconfirmed","independent_cam_required"],
        "next":["aieda","hdi","-"],"retry":{"detail":true}});
    if !r.contact_grids_um.is_empty() {
        ans["contact_grids_um"] = json!(r.contact_grids_um);
        ans["risks"]
            .as_array_mut()
            .unwrap()
            .push(json!("contact_mesh_convergence_unverified"));
    }
    if !r.stress_cases.is_empty() {
        ans["stress_cases"] = json!(r.stress_cases.len());
        ans["risks"].as_array_mut().unwrap().push(json!(
            "hypothetical_stack_and_cooling_not_supplier_tolerances"
        ));
    }
    if let (Some(i), Some(Proposal { full, .. })) = (pick, winner.as_mut()) {
        ans.as_object_mut().unwrap().remove("retry");
        ans["board"] = rows[i]["key"].clone();
        ans["rise_margin_k"] = rows[i]["rise_margin_k"].clone();
        ans["dielectric_um"] = rows[i]["dielectric_um"].clone();
        ans["cases"] = rows[i]["case_count"].clone();
        ans["evidence_gaps"] = full["evidence_gaps"].clone();
        cooling_summary(&full["design"], &mut ans);
        full["stack_search"] = evidence.clone();
    }
    if r.detail {
        ans["evidence"] = evidence;
    }
    Ok((ans, winner))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn input() -> Value {
        let mut req: Value = serde_json::from_str(include_str!(
            "../../../../examples/composition/request.json"
        ))
        .unwrap();
        req["brief"]["instances"][0]["requires"] = json!("=1.1.0");
        json!({"op":"stack_search","package":req,"choices":[
            {"external_rail":"shared","copper_um":[35,35,35,35],"laminate_entry":11},
            {"external_rail":"independent","copper_um":[70,35,35,70]}
        ],"min_drill_margin_um":7.0,"detail":true})
    }

    #[test]
    fn reject_before_layout_and_bind_foil_to_dielectric() {
        let mut v = input();
        let (a, p) = search(&v).unwrap();
        assert!(p.is_none() && a["selected"].is_null() && a["ok"] == false);
        let rows = &a["evidence"]["trials"];
        assert_eq!(rows[0]["dielectric_um"], json!([120, 1530, 120]));
        assert_eq!(rows[1]["dielectric_um"], json!([93, 130, 93]));
        assert!(
            rows.as_array()
                .unwrap()
                .iter()
                .all(|r| r["reason"] == "drill_margin" && r.get("key").is_none())
        );
        v["choices"][0]["laminate_entry"] = json!(37);
        assert_eq!(
            search(&v).unwrap().0["trials"][0]["reason"],
            "material_unavailable"
        );
        v["choices"][0]["laminate_entry"] = json!(35);
        let mut same = v["choices"][0].clone();
        same.as_object_mut().unwrap().remove("laminate_entry");
        v["choices"][1] = same;
        assert!(search(&v).is_err());
    }

    #[test]
    fn direct_parts_keep_their_slot_and_cannot_provide_rail_options() {
        let mut v = input();
        let resistor = json!({"id":"RL","mpn":"CRCW08054K70FKEA","bind":{"1":"VCC","2":"GND"}});
        let instances = v["package"]["brief"]["instances"].as_array_mut().unwrap();
        instances.insert(0, resistor.clone());
        let opts: Options = parse(&v).unwrap();
        let host = validate(&opts).unwrap();
        assert_eq!(host, 1);
        let req = resolve(&opts.package, host, &opts.choices[1]).unwrap();
        assert_eq!(req.brief["instances"][0], resistor);
        assert_eq!(
            req.brief["instances"][host]["params"]["external_rail"],
            "independent"
        );
        // Invalid bindings must still be rejected before any candidate routing.
        v["package"]["brief"]["instances"][0]["bind"]["1"] = json!("VIN");
        assert!(validate(&parse(&v).unwrap()).is_err());
    }

    #[test]
    fn refuse_incompatible_or_unbounded_options() {
        for (ptr, value) in [
            ("/package/brief/instances/0/requires", json!("=1.0.0")),
            ("/choices/0/external_rail", json!("parallel")),
            ("/min_drill_margin_um", json!(-0.1)),
            ("/choices", json!([])),
            ("/choices", json!(vec![input()["choices"][0].clone(); 9])),
        ] {
            let mut v = input();
            *v.pointer_mut(ptr).unwrap() = value;
            assert!(search(&v).is_err());
        }
        let mut v = input();
        v["choices"][0]["routes"] = json!([]);
        assert!(search(&v).is_err());
    }

    #[test]
    fn reject_unbounded_or_ambiguous_contact_grids() {
        let mut q = input();
        for grids in [
            json!([[500, 0]]),
            json!([[500, 5]]),
            json!([[300, 300]]),
            json!([[301, 43]]),
            json!([[500, 180]]),
            json!([[500, 250], [500, 250]]),
            json!([[500, 250], [400, 200], [360, 180], [300, 150], [720, 180]]),
        ] {
            q["contact_grids_um"] = grids;
            assert!(validate(&parse(&q).unwrap()).is_err());
        }
        q["contact_grids_um"] = json!([[500, 250], [360, 180]]);
        assert!(validate(&parse(&q).unwrap()).is_ok());
    }

    #[test]
    fn priorities_and_stable_ties() {
        let a = json!({"parts":15,"copper_sum_um":140,"peak_k":18.0,"drill_margin_um":1.5,"revision":"b"});
        let mut b = json!({"parts":19,"copper_sum_um":210,"peak_k":16.0,"drill_margin_um":6.5,"revision":"a"});
        assert!(order(&a, &b, Priority::FewerParts).is_lt());
        assert!(order(&a, &b, Priority::LowerRise).is_gt());
        b = a.clone();
        b["revision"] = json!("a");
        assert!(order(&a, &b, Priority::LowerRise).is_gt());
        assert!(order(&b, &a, Priority::FewerParts).is_lt());
        assert_eq!(
            peak(&[
                json!({"nominal_k":18.,"rows":[{"max_rise_k":17.}]}),
                json!({"rows":[{"max_rise_k":19.}]})
            ])
            .unwrap(),
            19.
        );
    }
}
