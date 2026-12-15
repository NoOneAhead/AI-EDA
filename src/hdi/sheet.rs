//! Read-only projection of a bound schematic and PCB. An exact pin binding
//! says nothing about route quality, power margins or manufacturing readiness.
use super::*;
mod channel;
mod layout;
mod render;
mod symbols;
#[cfg(test)]
mod tests;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    design: Value,
    net: Option<String>,
    part: Option<String>,
    preview_page: Option<usize>,
    #[serde(default)]
    books: Vec<String>,
    path: Option<channel::Selector>,
    #[serde(default)]
    detail: bool,
}
struct Evidence {
    open: Set<String>,
    status: &'static str,
    held: bool,
    full: Value,
}
fn evidence(design: &Value, b: &Board, container: &Value) -> Res<Evidence> {
    let mut reports = Set::new();
    let mut conflicts = vec![];
    let mut claims = Vec::new();
    let mut runs = None;
    // Last non-null route set is the one attached to the selected board.
    for c in [&design["result"], design, container] {
        if let Some(v) = c.get("open").filter(|v| !v.is_null()) {
            let claim: Set<_> = parse::<Vec<String>>(v)?.into_iter().collect();
            reports.extend(claim.iter().cloned());
            claims.push(claim);
        }
        if let Some(v) = c.get("routes").filter(|v| !v.is_null()) {
            if runs.is_some_and(|old| old != v) {
                conflicts.push(json!({"issue":"different_route_sets"}));
            }
            runs = Some(v);
        }
    }
    if claims.iter().any(|s| *s != reports) {
        conflicts.push(json!({"issue":"different_reported_open_lists"}));
    }
    let mut cold = None;
    let mut route_hash = None;
    if let Some(values) = runs {
        route_hash = Some(hash(&values.to_string()));
        match parse::<Vec<Run>>(values).and_then(|rs| b.verify(&rs)) {
            Ok(v) => cold = Some(v.into_iter().collect::<Set<String>>()),
            Err(e) => conflicts.push(json!({"issue":"route_verification","reason":e})),
        }
    }
    let mut open = reports.clone();
    if let Some(observed) = &cold {
        if !claims.is_empty() && *observed != reports {
            conflicts.push(
                json!({"issue":"open_list_changed","reported":reports.len(),"cold":observed.len()}),
            );
        }
        open.extend(observed.iter().cloned());
    }
    for r in [design, container] {
        if let Some(k) = r.get("key").and_then(Value::as_str)
            && k != b.key
        {
            conflicts.push(json!({"issue":"board_key_changed","reported":k}));
        }
    }
    let status = if runs.is_none() {
        "unrouted"
    } else if cold.is_none() {
        "invalid"
    } else if !open.is_empty() {
        "open_or_unmatched"
    } else {
        "no_cold_opens"
    };
    let upstream = json!({"ok":design["ok"],"status":design["status"],"solution_ok":container["ok"],
        "power_status":design["power_status"],"hard_failures":design["hard_failures"],
        "solution_status":container["status"],"result_ok":design["result"]["ok"],
        "temperature_screen":design["temperature_screen"],"rise_c":design["rise_c"],
        "holds":design["holds"],"geometry_ok":design["geometry_ok"],"board_screen_ok":design["board_screen"]["ok"]});
    let held = design["ok"] != true
        || container["ok"] == false
        || design["result"]["ok"] == false
        || [design, container].iter().any(|v| {
            ["status", "power_status", "temperature_screen"]
                .iter()
                .any(|field| {
                    v[field].as_str().is_some_and(|s| {
                        s.split('_')
                            .any(|w| matches!(w, "failed" | "blocked" | "rejected" | "over"))
                    })
                })
        })
        || design["geometry_ok"] == false
        || design["board_screen"]["ok"] == false
        || design["hard_failures"]
            .as_array()
            .is_some_and(|a| !a.is_empty())
        || design["holds"].as_array().is_some_and(|a| !a.is_empty())
        || status != "no_cold_opens"
        || !conflicts.is_empty();
    let full = json!({"upstream":upstream,"cold_open":cold,"reported_open":reports,"route_state":status,
        "routes_sha256":route_hash,"conflicts":conflicts,"held":held,"measured":false,"qualified":false,
        "scope":"Open includes pair-length violations from the native verifier. No ERC beyond board compilation, SI, power, manufacturing or physical sign-off."});
    Ok(Evidence {
        open,
        status,
        held,
        full,
    })
}

// The normal path delegates all binding decisions to fabrication::terminals.
// Only expand the individual mismatches after that strict check fails.
fn differences(s: &Value, b: &Board) -> Vec<Value> {
    let mut conflicts = vec![];
    let mut seen = Map::new();
    if let Some(table) = s["bom"].as_object() {
        for part in &b.d.parts {
            if table.get(&part.id).is_none_or(|v| v != &part.mpn) {
                conflicts.push(json!({"issue":"mpn","part":part.id,"board":part.mpn,"schematic":table.get(&part.id)}));
            }
        }
        let known = b.d.parts.iter().map(|p| p.id.as_str()).collect::<Set<_>>();
        for owner in table.keys().filter(|id| !known.contains(id.as_str())) {
            conflicts.push(json!({"issue":"unknown_part","part":owner}));
        }
    }
    let mut add = |pin: &str, net: &str| {
        if seen.insert(pin.to_string(), net.to_string()).is_some() {
            conflicts.push(json!({"issue":"duplicate_pin","pin":pin}));
        }
    };
    if let Some(nets) = s["nets"].as_object() {
        for (net, v) in nets {
            for pin in v.as_array().into_iter().flatten().filter_map(Value::as_str) {
                add(pin, net);
            }
        }
    }
    for pin in s["nc"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
    {
        add(pin, "");
    }
    for pin in &b.pins {
        let claim = seen.remove(&pin.id);
        if claim.as_ref() != Some(&pin.net) {
            conflicts
                .push(json!({"issue":"pin_net","pin":pin.id,"board":pin.net,"schematic":claim}));
        }
    }
    for pin in seen.keys() {
        conflicts.push(json!({"issue":"unknown_pin","pin":pin}));
    }
    conflicts
}
pub(super) fn run(q: &Value, out: Option<&Path>) -> V {
    let mut files = Map::new();
    let result = project(q, out.is_some(), &mut files)?;
    if let Some(dir) = out
        && result["ok"] == true
    {
        cam::write(dir, files)?;
    }
    Ok(result)
}
pub(super) fn project(q: &Value, render: bool, files: &mut Map<String, String>) -> V {
    let req: Request = parse(q)?;
    require(
        req.op == "schematic_review"
            && [req.net.is_some(), req.part.is_some(), req.path.is_some()]
                .iter()
                .filter(|&&x| x)
                .count()
                <= 1,
        "use one sheet filter",
    )?;
    let d = &req.design;
    let container = d
        .get("solution")
        .filter(|s| s.get("board").is_some())
        .or_else(|| d.get("board").map(|_| d))
        .or_else(|| d.get("placement").filter(|v| v["board"].is_object()))
        .or_else(|| d.get("request"))
        .ok_or("E_SHEET missing placed board")?;
    let board = &container["board"];
    let s = d.get("schematic").unwrap_or(d);
    let lib = library()?;
    let b = Board::compile(parse(board)?, &lib)?;
    let binding = match fabrication::terminals(s, &b) {
        Ok(v) => v,
        Err(e) => {
            let mut issues = differences(s, &b);
            if issues.is_empty() {
                issues.push(json!({"issue":"malformed_schematic","reason":e}));
            }
            let limit = if req.detail { issues.len() } else { 3 };
            return Ok(
                json!({"ok":false,"status":"binding_conflict","error_detail":e,
                "upstream_ok":d["ok"],"upstream_status":d["status"],"conflict_count":issues.len(),
                "conflicts":issues.into_iter().take(limit).collect::<Vec<_>>(),"written":false,"qualified":false,"measured":false}),
            );
        }
    };
    let check = evidence(d, &b, container)?;
    let catalog = symbols::load(&b, &req.books)?;
    let channel = req
        .path
        .as_ref()
        .map(|p| channel::build(&b, p, &catalog))
        .transpose()?;
    let mut plan = layout::compile(&b, &lib, &req, channel)?;
    symbols::annotate(&mut plan, &catalog);
    let n = plan.pages.len();
    let preview = req.preview_page.unwrap_or(0);
    require(
        req.preview_page.is_none() || (1..=n).contains(&preview),
        "preview_page outside page range",
    )?;
    let mut pages = vec![];
    let mut size = 0usize;
    let mut image = None;
    for i in 0..n {
        let mut item = plan.page(i);
        if render || preview == i + 1 {
            let svg = render::page(&plan, &check, &b, i)?;
            size += svg.len();
            require(size <= 32 * 1024 * 1024, "schematic SVG byte budget")?;
            item["svg_sha256"] = json!(hash(&svg));
            if preview == i + 1 {
                image = Some(svg.clone());
            }
            if render {
                files.insert(plan.filename(i), svg);
            }
        }
        pages.push(item);
    }
    let mut answer = json!({"ok":true,"status":"schematic_review_only","held":check.held,"route_state":check.status,
        "board":b.key,"schematic_sha256":binding["schematic_sha256"],
        "pages":n,"parts":plan.parts.len(),"terminals":plan.pins.len(),"nets":plan.nets.len(),"nc":plan.nc.len(),
        "open_count":check.open.len(),"conflict_count":check.full["conflicts"].as_array().map(Vec::len),
        "open_sample":check.open.iter().take(6).collect::<Vec<_>>(),
        "upstream_ok":d["ok"],"upstream_status":d["status"],"written":render,
        "coverage":plan.scope,"qualified":false,"measured":false,"electrical_pass":null});
    if req.detail || render {
        let mapping = plan.mapping(&b, &check, &binding, pages);
        if render {
            let bytes = mapping.to_string();
            require(
                bytes.len() <= 16 * 1024 * 1024,
                "schematic mapping byte budget",
            )?;
            answer["mapping_sha256"] = json!(hash(&bytes));
            files.insert("schematic.json".to_string(), bytes);
        }
        if req.detail {
            answer["mapping"] = mapping;
        }
    }
    if let Some(svg) = image {
        answer["preview_svg"] = json!(svg);
    }
    if let Some(chain) = &plan.channel {
        answer["chain"] = json!({"series":chain.series,"unmodelled_taps":chain.unknown.len()});
    }
    Ok(answer)
}
