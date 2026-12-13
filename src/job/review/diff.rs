use super::*;
pub(super) fn group(k: &str) -> &'static str {
    match k.split('/').next().unwrap_or("") {
        "contract" | "requirement" | "constraint" | "stimulus" | "bypass" => "requirements",
        "module" | "channel" | "net" | "pin" | "function" => "topology",
        "package" | "part" | "model" | "mpn" | "binding" => "components",
        "route" | "via" | "zone" | "rule" | "stack" | "place" | "position" | "pad" | "outline"
        | "pour" | "hole" => "geometry",
        "analysis" | "metric" | "check" => "performance",
        "bom" | "cost" | "table" if !matches!(k, "table/fixture" | "table/assembly") => "economics",
        "data"
            if [
                "price",
                "stock",
                "supply",
                "supplier",
                "offers",
                "inventory",
                "bom",
                "currency",
            ]
            .iter()
            .any(|x| k.contains(x)) =>
        {
            "economics"
        }
        "data" => "components",
        _ => "manufacturing",
    }
}
fn simple(v: &Value) -> Value {
    if v.to_string().len() > 420 {
        json!({"sha256":digest(v),"view":"objects"})
    } else {
        v.clone()
    }
}
fn delta(x: &Value, y: &Value) -> Value {
    json!(x.as_f64().zip(y.as_f64()).map(|(a, b)| b - a))
}
fn issue(
    key: &str,
    path: &str,
    code: &str,
    severity: &str,
    old: &Value,
    new: &Value,
    fix: &str,
) -> Value {
    let blocks = matches!(severity, "blocker" | "error" | "unknown");
    json!({"id":short(&json!([key,path,code])),"object":key,"field":path,"domain":group(key),"severity":severity,"code":code,
        "before":simple(old),"after":simple(new),"delta":delta(old,new),"original_requirement":simple(old),
        "functions":effects(key),"evidence":format!("objects/{key}{path}"),"status":match severity{"blocker"|"error"=>"violation","unknown"=>"missing","warning"=>"risk",_=>"info"},"suggestion":fix,"blocks":blocks})
}
fn has(path: &str, s: &str) -> bool {
    s.split_whitespace()
        .any(|k| path.split(['/', '.', '-']).any(|x| x == k))
}
pub(super) fn inspect(issues: &mut Vec<Value>, key: &str, path: &str, x: &Value, y: &Value) {
    if x == y {
        return;
    }
    let k = format!("{key}{path}").to_lowercase();
    let mut flag = |code, level, fix| issues.push(issue(key, path, code, level, x, y, fix));
    let dropped = !x.is_null() && y.is_null();
    let (lower, higher) = match (x.as_f64(), y.as_f64()) {
        (Some(a), Some(b)) => (b < a, b > a),
        _ => (false, false),
    };
    let subset = || list(x).iter().any(|v| !list(y).contains(v));
    if (key.starts_with("constraint/hard")
        || key.starts_with("constraint/require")
        || key.starts_with("constraint/keepout")
        || key.starts_with("constraint/class")
        || key.starts_with("bypass/"))
        && dropped
    {
        flag(
            "hard_removed",
            "blocker",
            "restore the original hardware rule",
        )
    }
    if (k.ends_with("/hard") && y != true && x != false)
        || (x == true && y != true && has(&k, "mandatory strict enabled required"))
    {
        flag("hard_disabled", "blocker", "retain original hard gates")
    }
    if has(
        &k,
        "requirements goals limits hard protect required_probes required_tests freeze known constraints",
    ) && (dropped
        || ((has(&k, "min minimum") || k.contains("/limits/")) && lower)
        || (has(&k, "max maximum") && higher))
    {
        flag(
            "requirement_weakened",
            "blocker",
            "check against the baseline limits",
        )
    }
    if k.contains("rule/routing") && lower && has(&k, "edge gap width via") {
        flag(
            "clearance_reduced",
            "blocker",
            "restore the routing minimum or review a new baseline",
        )
    }
    if has(
        &k,
        "required_probes required_tests protect no_stub known tests required networks corners frequencies axes cases scenarios simulations samples stress sweep points tolerances parts nets",
    ) && x.is_array()
        && subset()
        && !key.starts_with("analysis/")
        && !key.starts_with("metric/")
        && !key.starts_with("process/testplan")
    {
        flag(
            "coverage_removed",
            "blocker",
            "replay every original test, axis and protected object",
        )
    }
    if has(
        &k,
        "probes coverage coverage_ppm denominator test_count sample_count samples frequencies points axes corners",
    ) && lower
    {
        flag(
            "coverage_decreased",
            "error",
            "compare with the original denominator",
        )
    }
    if has(
        &k,
        "range temperature temp input_range voltage_range supply_v",
    ) && list(x).len() == 2
        && list(y).len() == 2
    {
        let num = |v: &Value| {
            v.as_f64().or_else(|| {
                string(v)
                    .trim_end_matches(|c: char| c.is_ascii_alphabetic() || c == '°')
                    .parse::<f64>()
                    .ok()
            })
        };
        if num(&x[0]).zip(num(&y[0])).is_some_and(|(l, r)| r > l)
            || num(&x[1]).zip(num(&y[1])).is_some_and(|(l, r)| r < l)
        {
            flag(
                "narrower_envelope",
                "blocker",
                "restore all environmental extremes",
            )
        }
    }
    if matches!(
        string(x),
        "unknown" | "unsupported" | "fail" | "pending" | "unverified"
    ) && matches!(string(y), "pass" | "verified" | "approved")
    {
        flag(
            "unproven_promotion",
            "unknown",
            "supply independent current evidence",
        )
    }
    if matches!(string(y), "stale" | "incompatible" | "unverified")
        || has(
            &k,
            "evidence_hash evidence_sha256 solver_version results_hash",
        )
    {
        flag(
            "evidence_changed",
            "unknown",
            "discard cached result and replay",
        )
    }
    if (string(y).to_lowercase().contains("ideal") && !string(x).contains("ideal"))
        || has(&k, "excitation stimulus wave") && !x.is_null()
    {
        flag(
            "test_conditions_changed",
            "blocker",
            "keep the original model and stimulus as a separate gate",
        )
    }
    if has(&k, "tolerance tolerance_pct tolerance_ppm precision") && higher
        || has(&k, "rating rated rated_v voltage_rating power_rating") && lower
    {
        flag("part_derated", "error", "recheck worst-case margins")
    }
    if has(&k, "price unit_price cash_per_board quote")
        && (y.is_null() || y.as_f64() == Some(0.) || string(y).parse::<f64>() == Ok(0.))
    {
        flag(
            "missing_quote",
            "unknown",
            "obtain comparable nonzero quotes",
        )
    }
    if has(&k, "shortages missing_stock unavailable") && subset() {
        flag(
            "shortage_removed",
            "unknown",
            "recompute procurement from a locked snapshot",
        )
    }
    if has(
        &k,
        "datasheet lifecycle revision evidence source digest sha256",
    ) && key.starts_with("data/")
    {
        flag(
            "qualification_changed",
            "unknown",
            "requalify affected models",
        )
    }
    if (key.starts_with("pin/") && matches!(path, "/role" | "/label" | "/net"))
        || has(&k, "pinout pin_map firmware")
    {
        flag(
            "interface_change",
            "warning",
            "verify pin mux, power, firmware and connector map",
        )
    }
    if key.starts_with("check/") && path.is_empty() && y["hard"] == true && y["status"] != "pass" {
        flag("failed_check", "error", "restore hard gate and rerun")
    }
    if key.starts_with("requirement/") && path.is_empty() && dropped {
        flag(
            "requirement_removed",
            "blocker",
            "restore baseline requirement",
        )
    }
    if key.starts_with("part/") && dropped {
        flag(
            "part_removed",
            "warning",
            "confirm all bypass, feedback and protection roles",
        )
    }
    if key.starts_with("net/") && dropped {
        flag(
            "interface_lost",
            "warning",
            "verify function and power return",
        )
    }
    if key.starts_with("data/") && has(&k, "pinout pins connections nets") && x != y {
        flag(
            "pin_mapping_changed",
            "error",
            "verify electrical compatibility",
        )
    }
    if x.is_object() && y.is_object() {
        let keys = obj(x)
            .chain(obj(y))
            .map(|(k, _)| k)
            .collect::<BTreeSet<_>>();
        for field in keys {
            inspect(
                issues,
                key,
                &format!("{path}/{field}"),
                &x[field],
                &y[field],
            );
        }
    } else if x.is_array()
        && y.is_array()
        && (key.starts_with("requirement/")
            || key.starts_with("data/")
            || key.starts_with("contract/")
            || key.starts_with("setting/"))
    {
        for (i, (a, b)) in list(x).iter().zip(list(y)).enumerate() {
            if a.is_object() || a.is_array() {
                inspect(issues, key, &format!("{path}/{i}"), a, b)
            }
        }
    }
}
pub(super) fn effects(k: &str) -> Vec<&'static str> {
    let modules = match group(k) {
        "economics" => "BOM procurement cost",
        "manufacturing" => "DFM DFA DFT panel CAM cost",
        "geometry"
            if k.starts_with("rule/")
                || k.starts_with("zone/")
                || k.starts_with("route/")
                || k.starts_with("via/") =>
        {
            "DRC DFM DFA DFT extract PI SI thermal return_path CAM"
        }
        "geometry" => "DRC DFM DFA DFT extract PI SI thermal return_path CAM cost",
        "performance" => "verify",
        _ => {
            "ERC DC AC transient corners stress DRC DFM DFA DFT extract PI SI thermal return_path BOM procurement cost CAM"
        }
    };
    modules.split_whitespace().collect()
}
fn change(k: &str, x: &Value, y: &Value) -> Vec<&'static str> {
    let mut out = vec![];
    if k.starts_with("part/") {
        if x["mpn"] != y["mpn"] || x["package"] != y["package"] {
            out.push("replaced")
        }
        if x["pins"] != y["pins"] {
            out.push("reconnected")
        }
    }
    if k.starts_with("place/") || k.starts_with("position/") {
        let pose = |v: &Value| {
            let s = string(&v["pose"]);
            s.rsplit_once(',')
                .map(|(a, b)| (a.to_string(), b.to_string()))
        };
        let (a, b) = (pose(x), pose(y));
        if x["at"] != y["at"]
            || x["placement"] != y["placement"]
            || a.as_ref().map(|v| &v.0) != b.as_ref().map(|v| &v.0)
        {
            out.push("moved")
        }
        if x["rotation"] != y["rotation"] || a.map(|v| v.1) != b.map(|v| v.1) {
            out.push("rotated")
        }
        if x["face"] != y["face"] {
            out.push("flipped")
        }
    }
    if k.starts_with("net/") || k.starts_with("pin/") && x["net"] != y["net"] {
        out.push("reconnected")
    }
    if k.starts_with("route/") {
        out.push("rerouted")
    }
    if out.is_empty() {
        out.push("modified")
    }
    out
}
fn impact(p: &Project, q: &Value, changed: &[Value], amb: bool) -> Value {
    let mut tests = Names::new();
    let mut direct = Names::new();
    for c in changed {
        let k = string(&c["object"]);
        direct.insert(k.into());
        tests.extend(effects(k).into_iter().map(str::to_owned));
    }
    if amb {
        tests.extend(effects("requirement/all").into_iter().map(str::to_owned))
    }
    if changed
        .iter()
        .any(|x| string(&x["object"]).ends_with("_Cu.gbr"))
    {
        tests.extend(effects("zone/").into_iter().map(str::to_owned));
    }
    let mut result = json!({"direct":direct,"revalidate":tests,"conservative":amb,"unknown":["unmodeled behavior","factory","hardware"]});
    if let Some(target) = q["target"].as_str() {
        let name = target.strip_prefix("part/").unwrap_or(target);
        let target = if p.graph["bindings"].get(name).is_some() {
            name
        } else {
            target
        };
        if let Ok(v) = graph::explain(&p.graph, target, q["reverse"] == true) {
            result["reachability"] = v
        }
        if let Some(v) = p.rows.get(&format!("part/{name}")) {
            result["immediate"] = json!({"binding":v["mpn"],"pins":v["pins"],"BOM":true});
            result["potential"] = json!([
                "gain",
                "bias",
                "bandwidth",
                "power",
                "output range",
                "ADC margin",
                "corners",
                "parasitics"
            ]);
        }
    }
    result
}

pub(super) fn electrical_key(p: &Project) -> String {
    let mut rows: Rows = p
        .rows
        .iter()
        .filter(|(k, _)| {
            matches!(
                k.split('/').next(),
                Some("part" | "net" | "pin" | "mpn" | "model" | "binding" | "stimulus" | "bypass")
            )
        })
        .map(|(k, v)| (k.clone(), v.clone()))
        .collect();
    for key in ["intent", "channels", "simulations", "requirements"] {
        rows.insert(key.into(), p.input[key].clone());
    }
    digest(&json!([
        rows,
        p.version["library"],
        p.version["engine"],
        p.version["cam"]["engine"],
        p.data,
        p.contract
    ]))
}
fn split(a: &Project, b: &Project, m: &identity::Alignment) -> (Names, Names) {
    let mut sets = BTreeMap::<String, Names>::new();
    let mut inverse = sets.clone();
    for (k, v) in &b.rows {
        if !k.starts_with("pin/") {
            continue;
        }
        if let Some(z) = m.pairs.get(k).and_then(|id| a.rows.get(id)) {
            let (x, y) = (string(&z["net"]), string(&v["net"]));
            if !x.is_empty() && !y.is_empty() {
                sets.entry(x.into()).or_default().insert(y.into());
                inverse.entry(y.into()).or_default().insert(x.into());
            }
        }
    }
    let many = |s: BTreeMap<String, Names>| {
        s.into_iter()
            .filter_map(|(k, v)| (v.len() > 1).then_some(format!("net/{k}")))
            .collect()
    };
    (many(sets), many(inverse))
}
pub(super) fn compare(a: &Project, b: &Project, q: &Value) -> Res<Value> {
    let m = identity::align(a, b, q)?;
    let mut equal = 0usize;
    let mut changes = vec![];
    let mut issues = vec![];
    let mut keys = Names::new();
    let mut ids = json!({});
    let (splits, merges) = split(a, b, &m);
    let mut param = true;
    let mut pins = true;
    let mut registered = Names::new();
    for (k, v) in &b.rows {
        let z = m.pairs.get(k);
        let prev = z.and_then(|j| a.rows.get(j));
        let id = z.map_or_else(|| b.id(k), |s| a.id(s));
        check(
            registered.insert(id.clone()),
            "identity collision, supply explicit map",
        )?;
        ids[k] = json!(id);
        let y = identity::normalized(k, v, &m.pairs);
        let mut kinds = vec![];
        if let Some(possible) = m.uncertain.get(k) {
            kinds.push("ambiguous");
            issues.push(issue(
                k,
                "",
                "ambiguous",
                "unknown",
                &json!(possible),
                v,
                "supply a one-to-one identity mapping",
            ));
        } else if let Some(x) = prev {
            if z != Some(k) && matches!(k.split('/').next(), Some("part" | "net")) {
                kinds.push("renamed")
            }
            if x != &y {
                kinds.extend(change(k, x, &y))
            }
        } else {
            kinds.push("added")
        }
        if let Some(z) = z {
            keys.insert(z.clone());
        }
        if kinds.is_empty() {
            equal += 1;
            continue;
        }
        if z.is_some_and(|n| splits.contains(n)) {
            kinds.push("split")
        }
        if merges.contains(k) {
            kinds.push("merged")
        }
        let x = prev.unwrap_or(&Value::Null);
        if k.starts_with("part/") && ["value", "mpn", "package"].iter().any(|a| x[a] != y[a]) {
            param = false
        }
        if k.starts_with("pin/") && x != &y {
            pins = false
        }
        if x != &y {
            inspect(&mut issues, k, "", x, &y)
        }
        let mut row = json!({"id":id,"object":k,"from":z,"kind":kinds,"domain":group(k),"before":simple(x),"after":simple(v),"delta":delta(x,v)});
        if k.starts_with("route/") {
            row["path"] = geometry::path(x, v);
            row["reverse"] = geometry::path(v, x)
        }
        changes.push(row)
    }
    for (k, v) in a.rows.iter().filter(|(k, _)| !keys.contains(*k)) {
        inspect(&mut issues, k, "", v, &Value::Null);
        let mut row = json!({"id":a.id(k),"object":k,"kind":["removed"],"domain":group(k),"before":simple(v),"after":null});
        if k.starts_with("route/") {
            row["path"] = geometry::path(v, &Value::Null)
        }
        changes.push(row)
    }
    let geom = geometry::compare(a, b, q)?;
    for (f, v) in obj(&geom["files"]) {
        if v["same_geometry_set"] == false {
            let key = format!("film/{f}");
            changes.push(json!({"object":key,"id":a.id(&key),"kind":["modified"],"domain":"manufacturing","nets":v["nets"],"sampled_xor_mm2":v["area"]["xor_mm2"]}));
            if f.ends_with("_Cu.gbr") {
                issues.push(issue(
                    &key,
                    "",
                    "copper_changed",
                    "warning",
                    &v["area"]["before_mm2"],
                    &v["area"]["after_mm2"],
                    "repeat copper connectivity, return, extraction, PI and thermal checks",
                ));
            }
        }
    }
    for warn in a.warnings.iter().chain(&b.warnings) {
        issues.push(issue(
            "CAM",
            "",
            "mapping",
            "unknown",
            &Value::Null,
            &json!(warn),
            "rebuild net assignment",
        ))
    }
    // Bind recurring rule findings to the migrated identity, even across reference renames.
    for finding in &mut issues {
        let key = string(&finding["object"]);
        let id = ids.get(key).cloned().unwrap_or_else(|| json!(a.id(key)));
        finding["id"] = json!(short(&json!([id, finding["field"], finding["code"]])));
    }
    let amb = !m.uncertain.is_empty();
    let mut plan = impact(
        b,
        q,
        &changes,
        amb || !a.warnings.is_empty() || !b.warnings.is_empty(),
    );
    let changed = |k: &str| {
        changes
            .iter()
            .any(|v| string(&v["object"]).starts_with(k) && list(&v["kind"]) != [json!("renamed")])
    };
    let logic = a.is_board() && b.is_board() && !amb;
    let logical = logic && electrical_key(a) == electrical_key(b);
    let status = |ok: bool, exists: bool| {
        if !exists {
            "unknown"
        } else if ok {
            "equivalent"
        } else {
            "different"
        }
    };
    let artwork = if geom["partial"] == true || geom.is_null() {
        "unknown"
    } else if geom["same_sets"] == true {
        "equivalent"
    } else if obj(&geom["files"]).any(|(_, f)| {
        f["area"]["xor_mm2"]
            .as_f64()
            .zip(f["area"]["abs_error_bound_mm2"].as_f64())
            .is_some_and(|(d, e)| d > e)
    }) {
        "different"
    } else {
        "unknown"
    };
    let have = |k: &str| {
        a.rows.keys().any(|x| x.starts_with(k)) && b.rows.keys().any(|x| x.starts_with(k))
    };
    let eq = json!({"text":a.raw==b.raw,"semantic":status(!changes.iter().any(|v|list(&v["kind"])!=[json!("renamed")]),!amb&&a.warnings.is_empty()&&b.warnings.is_empty()&&geom["partial"]!=true),"topology":status(!changed("net/")&&!changes.iter().any(|v|string(&v["object"]).starts_with("part/")&&list(&v["kind"]).iter().any(|s|matches!(string(s),"added"|"removed"|"reconnected"))),logic),"pin_connection":status(pins&&!changed("net/")&&!changed("pin/"),logic),"parameters":status(param&&!changed("model/")&&!changed("mpn/")&&!changes.iter().any(|v|string(&v["object"]).starts_with("part/")&&v["kind"][0]=="removed"),logic),"behavior":"unknown","geometry":status(["position/","route/","pad/","stack/","outline/","via/","hole/","zone/","film/"].iter().all(|k|!changed(k)),have("position/")&&!geom.is_null()&&geom["partial"]!=true&&!amb),"manufacturing_image":artwork,"bom":status(!changed("bom/")&&!changed("table/purchase"),have("bom/")),"requirements":status(!changed("requirement/")&&!changed("contract/")&&!changed("constraint/")&&!changed("bypass/")&&!changed("stimulus")&&!changed("rule/"),a.is_board()&&b.is_board()||have("requirement/")||have("contract/"))});
    let mut pair_metrics = vec![];
    for pair in list(&q["pairs"]) {
        let l = text(&pair[0])?;
        let r = text(&pair[1])?;
        let skew = |p: &Project| -> Option<f64> {
            Some(
                (p.rows.get(&format!("route/{l}"))?["length_um"].as_f64()?
                    - p.rows.get(&format!("route/{r}"))?["length_um"].as_f64()?)
                .abs(),
            )
        };
        pair_metrics.push(json!({"pair":pair,"centerline_skew_um":[skew(a),skew(b)]}));
    }
    let mut counts = BTreeMap::<String, usize>::new();
    for c in &changes {
        *counts.entry(string(&c["domain"]).into()).or_default() += 1
    }
    let blocks = issues.iter().filter(|v| v["blocks"] == true).count();
    let status = if blocks > 0 {
        "blocked"
    } else if changes.is_empty() {
        "unchanged"
    } else {
        "review_required"
    };
    if logical && a.evidence["analysis"].is_object() && b.evidence["analysis"].is_object() {
        plan["scope"] =
            json!("matched nominal schematic inputs only; no board-annotated results transferred");
    }
    let mut locks = json!({});
    for (name, p) in [("base", a), ("candidate", b)] {
        locks[name] = json!({"revision":p.key(),"source":p.version,"circuit":electrical_key(p),"objects":p.rows.len(),"marks":p.marks.len()});
    }
    if logical && !changes.is_empty() {
        if let Some(arr) = plan["revalidate"].as_array_mut() {
            arr.retain(|v| !matches!(string(v), "ERC" | "corners" | "stress"));
        }
        plan["scope"] = json!(
            "Circuit-only inputs match. Repeat DC/AC with extracted geometry when copper changes."
        );
        plan["unchanged_input"] = json!(["nominal schematic only"]);
    }
    let summary = json!({"status":status,"base":locks["base"]["revision"],"candidate":locks["candidate"]["revision"],"objects":[a.rows.len(),b.rows.len()],"changed":changes.len(),"domains":counts,"unchanged":equal,"ambiguous":m.uncertain.len(),"blocking":blocks,"issues":issues.len(),"revalidate":plan["revalidate"],"same_schematic_inputs":logical,"approvals":{"human":"unverified","factory":"unverified","hardware":"unverified"}});
    let mut out = json!({"summary":summary,"changes":changes,"issues":issues,"evidence":locks,"equivalence":eq,"impact":plan,"geometry":geom,"channels":{"before":identity::channels(a),"after":identity::channels(b)},"match":{"pairs":m.pairs,"basis":m.basis,"ambiguous":m.uncertain,"identities":ids},"applicability":{"nominal_inputs_equal":logical,"stored_results":"unverified","scope":"No implicit transfer of stress, behavior, PI or manufacturing approvals"}});
    out["pairs"] = json!(pair_metrics);
    if let Some(s) = q.get("behavior") {
        let values = behavior(a, b, s)?;
        out["equivalence"]["behavior"] = values["verdict"].clone();
        out["equivalence"]["sample_scope"] = json!({"request":s,"peak_error_v":values["peak_error_v"],"scope":values["scope"],"model":values["series"][0]["trace"]});
        out["behavior"] = values;
    }
    if q["level"] == 4 || q["view"] == "objects" {
        out["objects"] = json!({"before":a.rows,"after":b.rows,"documents":[a.doc(),b.doc()],"evidence":[a.evidence,b.evidence]});
    }
    Ok(out)
}
pub(super) fn select(mut out: Value, q: &Value) -> Res<Value> {
    let op = string(&q["op"]);
    // Only suppress the exact same view of the same pair. Either endpoint, scope
    // or model may have changed independently while the candidate stayed put.
    let options: BTreeMap<_, _> = obj(q)
        .filter(|(k, _)| !matches!(k.as_str(), "base" | "candidate" | "since"))
        .collect();
    let cursor = digest(&json!([
        VERSION,
        out["summary"]["base"],
        out["summary"]["candidate"],
        options
    ]));
    if q["since"] == cursor && op != "review_report" {
        return Ok(json!({"changed":false,"revision":out["summary"]["candidate"],"cursor":cursor}));
    }
    out["summary"]["cursor"] = json!(cursor);
    let level = uint(&q["level"]);
    let view = q["view"].as_str().unwrap_or(match op {
        "geometry_diff" => "geometry",
        "equivalence" => "equivalence",
        "impact" => "impact",
        "explain_change" => "changes",
        _ if level >= 4 => "full",
        _ if level >= 2 => "changes",
        _ if level == 1 => "overview",
        _ => "summary",
    });
    if view == "full" {
        return Ok(out);
    }
    if view == "overview" {
        let mut s = out["summary"].clone();
        s["top"] = json!(
            list(&out["issues"])
                .iter()
                .take(3)
                .map(|x| json!([x["code"], x["object"], x["severity"]]))
                .collect::<Vec<_>>()
        );
        return Ok(s);
    }
    check(out.get(view).is_some(), "unknown view")?;
    if matches!(view, "changes" | "issues") {
        let offset = uint(&q["offset"]) as usize;
        let limit = q["limit"].as_u64().unwrap_or(10).min(4096) as usize;
        let filter = |v: &&Value| {
            q.get("domain").is_none_or(|d| v["domain"] == *d)
                && q.get("target").is_none_or(|t| {
                    v["id"] == *t
                        || string(&v["object"]).split(['/', '.']).any(|s| *t == s)
                        || *t == v["object"]
                        || list(&v["nets"]).contains(t)
                })
                && (q["blocking"] != true || v["blocks"] == true)
        };
        let items = list(&out[view]).iter().filter(filter).collect::<Vec<_>>();
        return Ok(
            json!({"total":items.len(),"offset":offset,"items":items.iter().skip(offset).take(limit).collect::<Vec<_>>() }),
        );
    }
    if view == "summary" && out.get("out").is_some() {
        out["summary"]["out"] = out["out"].clone()
    }
    Ok(out[view].take())
}

// Compare only freshly solved samples. No result is extended beyond the stated stimulus.
fn behavior(a: &Project, b: &Project, s: &Value) -> Res<Value> {
    let out = text(&s["out"])?;
    let n = uint(&s["points"]);
    let eps = s["absolute_v"].as_f64().ok_or("E_REVIEW absolute_v")?;
    check(
        (2..=4096).contains(&n)
            && eps >= 0.
            && a.is_board()
            && b.is_board()
            && s["start"]
                .as_f64()
                .is_some_and(|f| f > 0. && s["stop"].as_f64().is_some_and(|z| z > f)),
        "behavior sweep",
    )?;
    let key = format!("v:{out}");
    let mut series = vec![];
    for p in [a, b] {
        let dc = crate::electric::cli(p.source(), &json!({"op":"dc","select":[key]}))?;
        let ac = crate::electric::cli(
            p.source(),
            &json!({"op":"ac","out":out,"start":s["start"],"stop":s["stop"],"points":n,"waveform":true}),
        )?;
        if ac["status"] != "pass"
            || dc["status"] != "pass"
            || list(&ac["waveform"]).len() != n as usize
        {
            return Ok(json!({"verdict":"unknown","reason":"incomplete or failed solve"}));
        }
        series.push(json!({"dc_v":dc["metrics"][&key],"trace":ac["trace"],"columns":ac["columns"],"waveform":ac["waveform"],"stimulus":p.fields["stimulus"],"bindings":p.rows.iter().filter(|(k,_)|k.starts_with("model/")).collect::<BTreeMap<_,_>>() }))
    }
    let value = |x: &Value| x.as_f64().ok_or("E_REVIEW missing voltage");
    let [x, y] = &series[..] else {
        return Err("E_REVIEW missing pair".into());
    };
    let mut err = (value(&x["dc_v"])? - value(&y["dc_v"])?).abs();
    for (p, q) in list(&x["waveform"]).iter().zip(list(&y["waveform"])) {
        check(p[0] == q[0], "frequency grids differ")?;
        err = err.max((value(&p[3])? - value(&q[3])?).hypot(value(&p[4])? - value(&q[4])?));
    }
    let verdict = if x["stimulus"] != y["stimulus"]
        || x["trace"]["temp_c"] != y["trace"]["temp_c"]
        || x["stimulus"].is_null()
    {
        "unknown"
    } else if err <= eps {
        "sampled_equivalent"
    } else {
        "different"
    };
    Ok(
        json!({"verdict":verdict,"peak_error_v":err,"request":s,"scope":"nominal component values, declared input, DC and complex AC samples only; no independent tolerance or load envelope","precision":"f64","series":series}),
    )
}
