//! Generate transactions from measured violations, preserving every hard requirement.
use super::*;

pub fn with_mech(code: &str, config: &Value) -> String {
    let mut raw = String::new();
    for l in code.lines() {
        if l.trim_start().starts_with("manufacture ") {
            continue;
        }
        raw.push_str(l);
        raw.push('\n');
        if l.trim_start().starts_with("board ") {
            raw.push_str(&format!("manufacture {config}\n"))
        }
    }
    raw
}
fn rules(src: &str, values: &[(&str, i32)]) -> String {
    let mut raw = String::new();
    for line in src.lines() {
        if line.trim_start().starts_with("rules ") {
            let kept: Vec<_> = line
                .split_whitespace()
                .skip(1)
                .filter(|x| {
                    !values
                        .iter()
                        .any(|(k, _)| x.split_once('=').is_some_and(|(name, _)| name == *k))
                })
                .collect();
            raw.push_str("rules");
            for (k, v) in values {
                raw.push_str(&format!(" {k}={}mm", mm(*v)))
            }
            raw.push(' ');
            raw.push_str(&kept.join(" "));
        } else {
            raw.push_str(line)
        }
        raw.push('\n')
    }
    raw
}
pub fn record(kind: &str, why: &str, args: Value, rank: u64) -> Value {
    let (domain, risk) = match kind {
        "move" | "rotate" => (
            "placement routing probes manufacturing fields",
            "bypass, route or courtyard conflict",
        ),
        "probe" => (
            "topology terminals routing manufacturing electrical SI",
            "extra branch, capacitance or inaccessible contact",
        ),
        "process" | "panel" => (
            "openings assembly test panel cost",
            "mask exposure, stencil release or extra units",
        ),
        "rebind" | "synthesize" => (
            "functional graph BOM electrical PCB manufacturing fields",
            "topology, tolerances and model scope change",
        ),
        _ => (
            "geometry routing DRC manufacturing fields",
            "clearance or routing regression",
        ),
    };
    json!({"kind":kind,"why":why,"parameters":args,"rank":rank,"invalidated":domain,"risk":risk,"inverse":"restore parent snapshot","verification":"all applicable gates","cost_class":if kind=="process"{"low"}else{"full"}})
}
fn frozen(input: &Value, p: &Part) -> bool {
    list(&input["freeze"]["parts"]).iter().any(|v| v == &p.id)
}
fn poses(input: &Value, s: &Snapshot, issue: &Value) -> Res<Vec<(String, Value)>> {
    let b = &s.d.board;
    let mut out = vec![];
    let step = b.rules.grid.max(1);
    let shift =
        ((1 - issue["margin"].as_i64().unwrap_or(0) as i32).max(1) + step - 1) / step * step;
    for (a, z) in [("object", "impact"), ("impact", "object")] {
        let Some(p) = b.parts.iter().find(|x| issue[a] == x.id) else {
            continue;
        };
        if frozen(input, p) || matches!(b.poses[&p.id], crate::place::Placement::Fixed(_)) {
            continue;
        }
        let Some(other) = b.parts.iter().find(|x| issue[z] == x.id) else {
            continue;
        };
        let c = p.center;
        let offset = c.minus(other.center);
        let x = Pt(if offset.0 >= 0 { shift } else { -shift }, 0);
        let y = Pt(0, if offset.1 >= 0 { shift } else { -shift });
        let mut candidates = vec![x, y, x.plus(y), x.plus(x), y.plus(y)];
        candidates.sort_by(|x, y| {
            let dist = |d: Pt| {
                crate::footprint::geometry(p)
                    .1
                    .shifted(d)
                    .clearance(crate::footprint::geometry(other).1)
            };
            dist(*y).total_cmp(&dist(*x))
        });
        let locked = crate::edit::replay(&s.code, b)?;
        for (d, angle) in candidates
            .into_iter()
            .map(|d| (d, p.rot))
            .chain([(Pt(0, 0), (p.rot + 90) % 360)])
        {
            let at = c.plus(d);
            if crate::place::validate_lock(p, &b.poses[&p.id], at, angle).is_err() {
                continue;
            }
            let proposed = crate::edit::override_source(
                &locked,
                &BTreeMap::from([(p.id.clone(), (at, angle))]),
            )?;
            let mv = record(
                if angle == p.rot { "move" } else { "rotate" },
                "assembly_gap",
                json!({"id":p.id,"other":other.id,"from":[c.0,c.1,p.rot],"at_um":[at.0,at.1],"rot":angle}),
                10 + out.len() as u64,
            );
            out.push((proposed, mv))
        }
    }
    Ok(out)
}
fn failed(e: &Value, k: &str) -> bool {
    list(&e["constraints"])
        .iter()
        .any(|c| c["id"] == k && c["status"] != "pass")
}
pub fn next(
    input: &Value,
    spec: &Value,
    snap: Option<&Rc<Snapshot>>,
    e: &Value,
) -> Res<Vec<(Value, Value)>> {
    let mut options = vec![];
    let Some(s) = snap.filter(|s| spec["source"] == s.code) else {
        return Ok(options);
    };
    let b = &s.d.board;
    let m = &e["manufacturing"];
    let p = &m["profile"]["limits"];
    let issues: Vec<_> = list(&m["dfm"]["issues"])
        .iter()
        .chain(list(&m["dfa"]["issues"]))
        .filter(|x| x["severity"] == "error")
        .collect();
    let has = |k: &str| issues.iter().any(|x| x["rule"] == k);
    let mut push_code = |code: String, a: Value| {
        let mut child = spec.clone();
        child["source"] = json!(code);
        options.push((child, a))
    };
    if let Some(item) = issues.iter().find(|x| x["rule"] == "assembly_gap") {
        for (code, action) in poses(input, s, item)? {
            push_code(code, action)
        }
    }
    if has("edge")
        || has("via_ring")
        || has("gap")
        || has("width")
        || has("finished")
        || failed(e, "edge_um")
    {
        let wanted = list(&input["goals"])
            .iter()
            .filter(|g| g["metric"] == "edge_um")
            .filter_map(|x| x["min"].as_f64())
            .fold(0., f64::max)
            .ceil() as i32;
        let edge = (uint(&p["edge"]) as i32)
            .saturating_add(wanted)
            .max(b.rules.edge);
        let drill = b.rules.drill.max(uint(&p["finished"]) as i32);
        let via = b.rules.via.max(drill + 2 * uint(&p["via_ring"]) as i32);
        let width = b.rules.width.max(uint(&p["width"]) as i32);
        let gap = b.rules.gap.max(uint(&p["gap"]) as i32);
        if edge <= 1_000_000 && via <= 3000 {
            let code = crate::edit::replay(&s.code, b)?;
            let changes = [
                ("edge", edge),
                ("via", via),
                ("drill", drill),
                ("width", width),
                ("gap", gap),
            ];
            push_code(
                rules(&code, &changes),
                record(
                    "reroute",
                    "copper limits",
                    json!({"before":[b.rules.edge,b.rules.via,b.rules.drill,b.rules.width,b.rules.gap],"after":changes}),
                    5,
                ),
            )
        }
    }
    if failed(e, "coverage_ppm") || failed(e, "accessible") || failed(e, "required_probes") {
        let missing = list(&m["plan"]["missing"]);
        let block = list(&input["protect"]);
        let mut order = list(&input["requirements"]["required_probes"]).to_vec();
        order.extend_from_slice(list(&input["priority_nets"]));
        let priority = &order;
        let mut nets: Vec<_> = missing
            .iter()
            .filter(|n| {
                !block.contains(n)
                    && !list(&b.mech.spec["test"]["no_stub"]).contains(n)
                    && !list(&spec["process"]["test"]["no_stub"]).contains(n)
            })
            .filter(|n| priority.is_empty() || priority.contains(n))
            .filter(|n| !list(&b.mech.spec["test"]["add"]).contains(n))
            .cloned()
            .collect();
        nets.sort_by_key(|n| priority.iter().position(|x| x == n));
        let pinned = crate::edit::replay(&s.code, b)?;
        for take in [nets.len(), 1] {
            if take == 0 || nets.is_empty() {
                break;
            }
            let mut mech = b.mech.spec.clone();
            if spec["process"]["test"].is_object() {
                mech["test"] = spec["process"]["test"].clone()
            }
            let mut combined = list(&b.mech.spec["test"]["add"]).to_vec();
            combined.extend(nets[..take].iter().cloned());
            mech["test"]["add"] = json!(combined);
            if spec["process"]["test"]["face"] == "bottom" {
                mech["test"]["face"] = json!("bottom")
            }
            let args =
                json!({"nets":&nets[..take],"protected":block,"preserve":"all prior placements"});
            push_code(
                with_mech(&pinned, &mech),
                record("probe", "coverage_ppm", args, 12 + u64::from(take == 1)),
            );
            if take == 1 {
                break;
            }
        }
    }
    if has("paste_overhang") && spec["process"]["paste"].is_object() {
        let mut n = spec.clone();
        let mut reset = vec![];
        for i in &issues {
            if i["rule"] == "paste_overhang"
                && let Some(id) = i["object"].as_str()
                && n["process"]["paste"][id]["offset"].is_array()
            {
                n["process"]["paste"][id]["offset"] = json!([0, 0]);
                reset.push(id)
            }
        }
        if !reset.is_empty() {
            options.push((
                n,
                record("process", "paste_overhang", json!({"center":reset}), 1),
            ))
        }
    }
    if has("legend_missing") && spec["process"]["marks"].is_array() {
        for (x, y) in [(0, 4000), (4000, 0), (-4000, 0), (0, -4000), (6000, 6000)] {
            let mut n = spec.clone();
            for mark in n["process"]["marks"].as_array_mut().unwrap() {
                if issues
                    .iter()
                    .any(|z| z["rule"] == "legend_missing" && z["impact"] == mark["text"])
                {
                    mark["at"] = json!([
                        mark["at"][0].as_i64().unwrap_or(0) + x,
                        mark["at"][1].as_i64().unwrap_or(0) + y
                    ]);
                }
            }
            options.push((
                n,
                record(
                    "process",
                    "move blocked marks",
                    json!({"delta_um":[x,y]}),
                    4,
                ),
            ))
        }
    }
    if has("mask_bridge")
        || has("mask_expand")
        || has("mask_exposure")
        || has("paste_gap")
        || has("paste_overhang")
        || has("paste_min")
        || has("route_gap")
        || has("legend_missing")
    {
        let mut q = spec["process"].clone();
        q["op"] = json!("manufacturing_repair");
        q["detail"] = json!(true);
        // Reuse the native transaction generator. Adopt only settings, never geometry from a process trial.
        let current = s.clone();
        if let Ok(test) = mfg::request(&current, &q, None, &mut mfg::Cache::default())
            && test["repair"]["result"] == "candidate"
        {
            let mut trial = spec.clone();
            let after = &test["repair"]["settings_after"];
            for key in ["mask_um", "paste_ppm", "marks", "panel"] {
                if after.get(key).is_some() && after[key] != test["repair"]["settings_before"][key]
                {
                    trial["process"][key] = after[key].clone()
                }
            }
            options.push((
                trial,
                record(
                    "process",
                    "aperture or process errors",
                    test["repair"]["actions"].clone(),
                    2,
                ),
            ))
        }
    }
    if (failed(e, "cash") || failed(e, "supply") || failed(e, "total_usd"))
        && spec["intent"].is_object()
        && input["source"].is_null()
        && input["requirements"]["allow_rebind"] == true
    {
        let pool = &m["cost"]["supply"];
        let mut excluded = BTreeSet::new();
        for item in list(&pool["shortages"]) {
            if let Some(id) = item["mpn"].as_str().or_else(|| item[0].as_str()) {
                excluded.insert(id);
            }
        }
        if excluded.is_empty() {
            for t in list(&pool["top"]) {
                if let Some(id) = t[0].as_str() {
                    excluded.insert(id);
                }
            }
        }
        for mpn in excluded {
            let mut request = spec["intent"].clone();
            let mut denied = list(&request["parts"]["forbid"]).to_vec();
            if denied.contains(&json!(mpn)) {
                continue;
            }
            denied.push(json!(mpn));
            request["parts"]["forbid"] = json!(denied);
            let next = json!({"seed":request,"process":spec["process"],"options":spec["options"]});
            options.push((
                next,
                record(
                    "rebind",
                    "supply or performance",
                    json!({"exclude":mpn}),
                    18,
                ),
            ))
        }
    }

    if failed(e, "conversion_usd")
        || failed(e, "total_usd")
        || list(&input["objectives"])
            .iter()
            .any(|x| x == "conversion_usd" || x == "total_usd")
    {
        for config in list(&input["variants"]) {
            let mut branch = spec.clone();
            branch["process"]["panel"] = config.clone();
            options.push((
                branch,
                record("panel", "conversion cost", config.clone(), 7),
            ))
        }
    }
    Ok(options)
}

// Enrich only missing package dimensions. Never overwrite a caller-supplied envelope.
pub fn dimensions(spec: &mut Value) -> Res<()> {
    let b = crate::lang::compile(text(&spec["source"])?, true)?;
    let file = crate::catalog::root()?.join("job/heights.json");
    if !file.exists() {
        return Ok(());
    }
    let known = store::read(&file)?;
    require(
        known["schema"] == 1 && known["unit"] == "um",
        "height schema",
    )?;
    if spec["process"]["assembly"].is_null() && b.mech.spec["assembly"].is_object() {
        spec["process"]["assembly"] = b.mech.spec["assembly"].clone()
    }
    if let Some(obj) = spec["process"].get("assembly") {
        require(obj.is_object(), "assembly fields")?
    }
    for (id, m) in &b.electrical.devices {
        let row = &known["parts"][m];
        if row["height"].is_u64() && spec["process"]["assembly"][id]["height"].is_null() {
            require(
                spec["process"]["assembly"][id].is_null()
                    || spec["process"]["assembly"][id].is_object(),
                "assembly height",
            )?;
            spec["process"]["assembly"][id]["height"] = row["height"].clone();
            spec["dimensions"][id] = json!({"mpn":m,"evidence":row});
        }
    }
    Ok(())
}
fn replace(src: &str, id: &str, mpn: &str) -> Option<String> {
    let mut changed = false;
    let mut result = String::new();
    let device = crate::catalog::load(mpn, false).ok()?;
    for line in src.lines() {
        let mut out = line.to_string();
        if let Some((name, t)) = line.split_once('=')
            && name.trim() == id
            && let Some(after) = t.trim().strip_prefix("device(")
            && let Some((old, t)) = after.split_once(')')
        {
            if changed || old.trim_matches('"') == mpn {
                return None;
            }
            out = format!("{id} = device(\"{}\"){t}", device.mpn);
            changed = true
        }
        result.push_str(&out);
        result.push('\n')
    }
    changed.then_some(result)
}
pub fn parts(input: &Value, spec: &Value, e: &Value) -> Vec<(Value, Value)> {
    let mut trials = vec![];
    let Some(src) = spec["source"].as_str() else {
        return trials;
    };
    if spec["intent"].is_object() || spec["seed"].is_object() {
        return trials;
    }
    let mut allowed = BTreeMap::new();
    for (key, value) in input["requirements"]["bindings"]
        .as_object()
        .into_iter()
        .flatten()
    {
        if let Some(id) = value.as_str() {
            allowed.insert(key.to_owned(), vec![id.to_string()]);
        }
    }
    // Only search alternatives explicitly admitted for a role. A compatible name is not qualification.
    if e["quality"]["eligible"] != true || failed(e, "cash") {
        for group in list(&input["substitutions"]) {
            if let Some(k) = group["part"].as_str() {
                allowed.entry(k.into()).or_default().extend(
                    list(&group["allow"])
                        .iter()
                        .filter_map(Value::as_str)
                        .map(str::to_owned),
                );
            }
        }
    }
    for (id, options) in allowed {
        if list(&input["freeze"]["parts"]).contains(&json!(id)) {
            continue;
        }
        for m in options {
            if let Some(code) = replace(src, &id, &m) {
                let mut child = spec.clone();
                child["source"] = json!(code);
                child["process"] = input.get("manufacturing").cloned().unwrap_or(json!({}));
                child.as_object_mut().unwrap().remove("dimensions");
                trials.push((
                    child,
                    record(
                        "substitute",
                        "binding, simulation or availability",
                        json!({"part":id,"mpn":m}),
                        6,
                    ),
                ));
            }
        }
    }
    trials
}

// Reuse an existing BOM value only if the ERC describes a missing topology and
// that same component already performs this role on the board.
pub fn peripherals(input: &Value, spec: &Value, error: &str) -> Vec<(Value, Value)> {
    let mut options = vec![];
    if !error.contains("E_ERC_PULLUP") && !error.contains("E_ERC_BYPASS") {
        return options;
    }
    let Some(src) = spec["source"].as_str() else {
        return options;
    };
    if spec["intent"].is_object() {
        return options;
    }
    let Ok(b) = crate::lang::compile(src, true) else {
        return options;
    };
    let raw = b.electrical.report(&b, None);
    for x in list(&raw["issues"]) {
        let pull = x["code"] == "E_ERC_PULLUP";
        if !pull && x["code"] != "E_ERC_BYPASS" {
            continue;
        }
        if list(&input["protect"]).contains(&x["net"]) {
            continue;
        }
        let Some(net) = x["net"].as_str() else {
            continue;
        };
        let mut seen = BTreeSet::new();
        for p in &b.parts {
            let Some((supply, other)) = (if pull {
                let known = raw["pullups"]
                    .as_object()
                    .into_iter()
                    .flatten()
                    .find(|(_, ids)| list(ids).contains(&json!(p.id)));
                known.and_then(|(name, _)| {
                    b.pads
                        .iter()
                        .find(|pin| pin.id.starts_with(&format!("{}.", p.id)) && pin.net != *name)
                        .map(|pin| (pin.net.as_str(), net))
                })
            } else {
                if !b
                    .electrical
                    .links
                    .iter()
                    .any(|v| v.capacitor == format!("{}.1", p.id))
                    || !x["detail"].as_str().is_some_and(|s| {
                        !p.value.is_empty() && s.contains(&format!(" {} ", p.value))
                    })
                {
                    continue;
                }
                x["pins"][1]
                    .as_str()
                    .and_then(|id| b.pad(id).ok().map(|pin| (net, pin.net.as_str())))
            }) else {
                continue;
            };
            if list(&input["protect"])
                .iter()
                .any(|n| n == supply || n == other)
            {
                continue;
            }
            let def = if let Some(m) = b.electrical.devices.get(&p.id) {
                format!("device({})", json!(m))
            } else {
                format!("part({}, {})", json!(p.kind), json!(p.value))
            };
            if !seen.insert(def.clone()) {
                continue;
            }
            let Some(id) = (1..=128)
                .map(|i| format!("{}X{i}", if pull { "R" } else { "C" }))
                .find(|n| !b.parts.iter().any(|p| p.id == *n))
            else {
                continue;
            };
            let mut code = String::new();
            let mut module = false;
            let mut changed = 0;
            for l in src.lines() {
                if l.starts_with("module ") {
                    module = true
                }
                if l.trim() == "end" {
                    module = false
                }
                let mut line = l.to_owned();
                if !module
                    && let Some((k, rest)) = l.strip_prefix("net ").and_then(|t| t.split_once('='))
                    && let Some(end) = rest.find(']')
                    && (k.trim() == supply || k.trim() == other)
                {
                    let pin = if k.trim() == supply { 1 } else { 2 };
                    line = format!("net {k}={},{id}.{pin}{}", &rest[..end], &rest[end..]);
                    changed += 1
                }
                code.push_str(&line);
                code.push('\n');
            }
            if changed != 2 {
                continue;
            }
            code.push_str(&format!("{id} = {def} | auto()\n"));
            if !pull {
                let Some(pin) = x["pins"][0].as_str() else {
                    continue;
                };
                code.push_str(&format!("bypass {id}.1 = {pin}\n"))
            }
            let mut child = spec.clone();
            child["source"] = json!(code);
            options.push((
                child,
                record(
                    "peripheral",
                    error,
                    json!({"id":id,"from":p.id,"component":def,"nets":[supply,other]}),
                    3,
                ),
            ));
        }
    }
    options
}
