//! Read-only projections. The optional importer cannot be invoked by an MCP query.
use crate::{catalog, fab::hash, model::Res};
use serde_json::{Value, json};
use std::{fs, path::PathBuf};

fn base() -> Res<PathBuf> {
    Ok(catalog::root()?.join("knowledge"))
}

fn valid(s: &str) -> bool {
    (1..=40).contains(&s.len())
        && s.as_bytes()[0].is_ascii_alphanumeric()
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-+".contains(&b))
}

fn read(path: &std::path::Path, digest: &str) -> Res<Value> {
    let err = || {
        format!(
            "E_KNOWLEDGE unreadable {}",
            path.file_name().unwrap_or_default().to_string_lossy()
        )
    };
    if fs::metadata(path).map_err(|_| err())?.len() > 4_194_304 {
        return Err("E_LIMIT projection".into());
    }
    let raw = fs::read_to_string(path).map_err(|_| err())?;
    if hash(&raw) != digest {
        return Err("E_DIGEST knowledge mismatch".into());
    }
    serde_json::from_str(&raw).map_err(|_| err())
}

fn index() -> Res<Value> {
    let p = base()?.join("index.json");
    let digest =
        fs::read_to_string(p.with_extension("sha256")).map_err(|_| "E_MISSING knowledge index")?;
    let v = read(&p, digest.trim())?;
    if v["format"] != 1 || !v["parts"].is_object() {
        return Err("E_KNOWLEDGE index format".into());
    }
    Ok(v)
}

fn record(idx: &Value, id: &str) -> Res<Value> {
    if !valid(id) {
        return Err("E_ARGUMENT mpn".into());
    }
    let row = &idx["parts"][id];
    let c = read(
        &base()?.join("records").join(format!("{id}.json")),
        row["sha256"].as_str().ok_or("E_MISSING component")?,
    )?;
    if c["mpn"] != id
        || c["format"] != 1
        || c["capabilities"] != row["capabilities"]
        || c["status"] != row["status"]
    {
        return Err("E_KNOWLEDGE record mismatch".into());
    }
    Ok(c)
}

/// Mechanical bounds from the same sealed, layout-qualified device projection.
pub(crate) fn body_um(id: &str, digest: &str) -> Res<Option<[i32; 3]>> {
    let idx = index()?;
    if idx["parts"].get(id).is_none() {
        return Ok(None);
    }
    let c = record(&idx, id)?;
    if !has(&c, "layout") || c["status"] != "qualified" || c["projections"]["devices"] != digest {
        return Err(format!("E_CAPABILITY {id} unbound mechanical data"));
    }
    let mut size = [0; 3];
    for (out, key) in size.iter_mut().zip(["length_m", "width_m", "height_m"]) {
        let fields = &c["fields"][key];
        let f = &fields[0];
        let high = f["value"][1]
            .as_f64()
            .filter(|v| (0.000001..=0.1).contains(v))
            .ok_or_else(|| format!("E_CAPABILITY {id} envelope {key}"))?;
        if fields.as_array().map(Vec::len) != Some(1)
            || f["kind"] != "geometry"
            || !matches!(f["state"].as_str(), Some("verified_source" | "extracted"))
            || f["evidence"]
                .as_u64()
                .and_then(|i| c["evidence"].get(i as usize))
                .is_none()
        {
            return Err(format!("E_CAPABILITY {id} unresolved envelope {key}"));
        }
        *out = (high * 1e6).ceil() as i32;
    }
    Ok(Some(size))
}

fn has(c: &Value, cap: &str) -> bool {
    c["capabilities"]
        .as_array()
        .is_some_and(|items| items.iter().any(|v| v == cap))
}

pub fn additions() -> Res<Vec<String>> {
    let idx = index()?;
    Ok(idx["parts"]
        .as_object()
        .unwrap()
        .iter()
        .filter(|(_, r)| has(r, "synthesis") && has(r, "export") && r["status"] == "qualified")
        .map(|(id, _)| id.clone())
        .collect())
}

// Both PCB and electrical entry points require the same sealed acceptance record.
pub fn projection(id: &str, group: &str) -> Res<PathBuf> {
    if !valid(id) {
        return Err("E_DEVICE invalid id".into());
    }
    let idx = index()?;
    let c = record(&idx, id)?;
    if c["status"] != "qualified"
        || !has(&c, "export")
        || !has(&c, "simulation")
        || c["test"]["status"] != "pass"
        || c["order"] != "listed"
        || c["orientation"] != "nonpolar"
        || c["pins"].as_array().is_none_or(|v| v.len() != 2)
    {
        return Err(format!("E_CAPABILITY {id} missing release checks"));
    }
    for key in ["nominal", "tolerance", "rated_v"] {
        let fields = &c["fields"][key];
        if fields.as_array().is_none_or(|x| x.len() != 1)
            || !matches!(
                fields[0]["state"].as_str(),
                Some("verified_source" | "derived" | "extracted")
            )
            || fields[0]["evidence"]
                .as_u64()
                .and_then(|n| c["evidence"].get(n as usize))
                .is_none()
        {
            return Err(format!("E_CAPABILITY {id} unresolved {key}"));
        }
    }
    let fixture = base()?.join("fixtures").join(format!("{id}.circuit"));
    read(
        &fixture,
        c["test"]["sha256"]
            .as_str()
            .ok_or("E_CAPABILITY missing test")?,
    )?;
    let p = base()?.join(group).join(format!("{id}.json"));
    let obj = read(
        &p,
        c["projections"][group]
            .as_str()
            .ok_or("E_CAPABILITY projection missing")?,
    )?;
    let cap = c["package"] == "C0805";
    let number = if group == "electrical" {
        &obj["parameters"]["nominal"]
    } else {
        &obj["parameters"]["value"]
    };
    let nominal = crate::electric::ir::num(number, if cap { "F" } else { "Ohm" })?;
    let expected = c["fields"]["nominal"][0]["si"]
        .as_f64()
        .ok_or("E_CAPABILITY missing value")?;
    if (!cap && c["package"] != "R0805")
        || expected <= 0.
        || (nominal / expected - 1.).abs() > 1e-10
        || (group == "electrical"
            && obj["parameters"]["rated_v"] != c["fields"]["rated_v"][0]["si"])
        || obj["mpn"] != id
        || obj["revision"] != c["revision"]
        || (group == "devices"
            && (obj["geometry"] != c["geometry"]
                || obj["pins"] != c["pins"]
                || obj["package"] != c["package"]))
        || (group == "electrical"
            && obj["parameters"]["tolerance"] != c["fields"]["tolerance"][0]["si"])
    {
        return Err("E_KNOWLEDGE projection fields changed".into());
    }
    Ok(p)
}

fn compare(a: &Value, b: &Value) -> Value {
    let fields = |c: &Value| {
        c["fields"]
            .as_object()
            .map(|m| m.keys().cloned().collect::<Vec<_>>())
            .unwrap_or_default()
    };
    let mut diff = json!({});
    for k in fields(a).into_iter().chain(fields(b)) {
        if a["fields"][&k] != b["fields"][&k] {
            diff[&k] = json!([
                a["fields"][&k][0]
                    .get("si")
                    .or_else(|| a["fields"][&k][0].get("value")),
                b["fields"][&k][0]
                    .get("si")
                    .or_else(|| b["fields"][&k][0].get("value"))
            ]);
        }
    }
    let pkg = a["package"] == b["package"] && a["package_code"] == b["package_code"];
    let pins = has(a, "export") && has(b, "export") && a["pins"] == b["pins"];
    let geo = pkg && a["geometry"].is_string() && a["geometry"] == b["geometry"];
    let packing_only = a["family"] == b["family"]
        && pkg
        && a["fields"] == b["fields"]
        && a["reel_qty"].is_number()
        && b["reel_qty"].is_number()
        && a["reel_qty"] != b["reel_qty"]
        && a["temperature_c"] == b["temperature_c"]
        && a["pins"] == b["pins"];
    let class = if a["mpn"] == b["mpn"] {
        "same_mpn"
    } else if a["category"] != b["category"] {
        "not_substitutable"
    } else if packing_only {
        "same_family_packaging"
    } else if !pkg || (pins && !geo) {
        "pcb_redesign"
    } else if !pins || !geo {
        "insufficient_evidence"
    } else if a["fields"]["nominal"][0]["si"] != b["fields"]["nominal"][0]["si"] {
        "recalculate"
    } else {
        "pin_and_land_match"
    };
    json!({"class":class,"from":a["mpn"],"to":b["mpn"],"changed":diff,"pins_verified_equal":pins,
        "same_land":geo,"same_package":pkg,"approved":false,
        "required":["conditions","pin map","ERC","AC/DC","tolerance","layout/DRC","physical","CAM replay"]})
}

pub fn query(q: &Value) -> Res<Value> {
    if q["op"] == "array" {
        return crate::hdi::query(&json!({"op":"inspect","id":q["mpn"]}), None);
    }
    if let Some(reply) = crate::components::query(q) {
        return reply;
    }
    if !q.is_object()
        || ["op", "mpn", "capability", "prefix", "conditions"]
            .iter()
            .any(|k| q.get(*k).is_some_and(|v| !v.is_string()))
        || q.get("guaranteed").is_some_and(|v| !v.is_boolean())
    {
        return Err("E_QUERY malformed filters".into());
    }
    let idx = index()?;
    let id = q["mpn"].as_str().unwrap_or("");
    let op = q["op"].as_str().unwrap_or(if id.is_empty() {
        "catalog_search"
    } else {
        "get"
    });
    let limit = q["limit"].as_u64().unwrap_or(6).min(100) as usize;
    match op {
        "get" | "explain_parameter" | "validate_component" | "extract_pins" | "extract_package" => {
            let mut c = record(&idx, id)?;
            match op {
                "explain_parameter" => {
                    let field = q["field"].as_str().ok_or("E_ARGUMENT field")?;
                    let mut obs = vec![];
                    for v in c["fields"][field].as_array().into_iter().flatten() {
                        if q.get("conditions").is_some() && q["conditions"] != v["conditions"] {
                            continue;
                        }
                        if q["guaranteed"] == true
                            && (!matches!(
                                v["kind"].as_str(),
                                Some("minimum" | "maximum" | "tolerance")
                            ) || v["state"] != "verified_source"
                                || q["conditions"].as_str().is_none_or(str::is_empty))
                        {
                            continue;
                        }
                        let mut row = v.clone();
                        let src = &c["evidence"]
                            [v["evidence"].as_u64().ok_or("E_DIGEST evidence")? as usize];
                        row["source"] = src.clone();
                        row["document"] = idx["documents"]
                            [src["doc"].as_str().ok_or("E_DIGEST no source")?]
                        .clone();
                        obs.push(row)
                    }
                    Ok(
                        json!({"status":if obs.is_empty(){"unknown"}else if obs.iter().any(|x|x["state"]=="conflicting"){"conflicting"}else{"found"},"mpn":id,"field":field,"observations":obs}),
                    )
                }
                "extract_pins" => Ok(
                    json!({"mpn":id,"pins":c["pins"],"view":c["orientation"],"status":c["status"]}),
                ),
                "extract_package" => Ok(
                    json!({"mpn":id,"package":c["package"],"land":c["land"],"geometry":c["geometry"],"export":has(&c,"export")}),
                ),
                "validate_component" => {
                    if has(&c, "export") {
                        catalog::load(id, false)?;
                        crate::electric::board::model(id)?;
                    }
                    Ok(
                        json!({"mpn":id,"digest":"checked","test":c["test"],"status":c["status"],"missing":c["missing"],"capabilities":c["capabilities"]}),
                    )
                }
                _ if q["detail"] == true => Ok(c),
                _ => {
                    c = json!({"mpn":id,"entry":idx["parts"][id],"missing":c["missing"]});
                    Ok(c)
                }
            }
        }
        "compare_parts" => Ok(compare(
            &record(&idx, id)?,
            &record(&idx, q["other"].as_str().ok_or("E_ARGUMENT other")?)?,
        )),
        "catalog_search" | "find_alternative" => {
            let reference = if op == "find_alternative" {
                Some(record(&idx, id)?)
            } else {
                None
            };
            let mut hits = vec![];
            let mut total = 0;
            let fields = [
                "family",
                "manufacturer",
                "category",
                "package",
                "lifecycle",
                "status",
            ];
            let filters = [
                "op",
                "mpn",
                "prefix",
                "limit",
                "capability",
                "ranges",
                "supply_v",
                "common_mode_v",
                "detail",
            ];
            if q.as_object().is_none_or(|m| {
                m.keys()
                    .any(|k| !fields.contains(&k.as_str()) && !filters.contains(&k.as_str()))
            }) {
                return Err("E_QUERY unsupported filter".into());
            }
            let mut ranges = vec![];
            if let Some(v) = q.get("ranges") {
                for (key, r) in v.as_object().ok_or("E_QUERY ranges")? {
                    let a = r[0].as_f64().ok_or("E_QUERY min")?;
                    let b = r[1].as_f64().ok_or("E_QUERY max")?;
                    if a > b || r.as_array().is_none_or(|v| v.len() != 2) {
                        return Err("E_QUERY interval".into());
                    }
                    ranges.push((key, a, b));
                }
            }
            let cm = if let Some(v) = q.get("common_mode_v") {
                let (Some(a), Some(b), Some(vs)) =
                    (v[0].as_f64(), v[1].as_f64(), q["supply_v"].as_f64())
                else {
                    return Err("E_QUERY common_mode_v requires supply_v".into());
                };
                if a > b {
                    return Err("E_QUERY interval".into());
                }
                Some((a, b, vs))
            } else {
                None
            };
            for (mpn, r) in idx["parts"].as_object().unwrap() {
                if reference
                    .as_ref()
                    .is_some_and(|v| id == mpn || r["category"] != v["category"])
                    || (reference.is_none() && !id.is_empty() && mpn != id)
                    || !mpn.starts_with(q["prefix"].as_str().unwrap_or(""))
                    || fields.iter().any(|k| q.get(*k).is_some() && r[*k] != q[*k])
                    || q["capability"].as_str().is_some_and(|s| !has(r, s))
                    || ranges
                        .iter()
                        .any(|(k, a, b)| r["params"][*k].as_f64().is_none_or(|v| v < *a || v > *b))
                {
                    continue;
                }
                if let Some(v) = q.get("supply_v") {
                    let vs = v.as_f64().ok_or("E_QUERY supply_v")?;
                    if r["params"]["supply_min"].as_f64().is_none_or(|x| x > vs)
                        || r["params"]["supply_max"].as_f64().is_none_or(|x| x < vs)
                    {
                        continue;
                    }
                }
                if let Some((a, b, vs)) = cm
                    && (r["params"]["common_mode"][0].as_f64().is_none_or(|x| x > a)
                        || r["params"]["common_mode"][1]
                            .as_f64()
                            .is_none_or(|x| x + vs < b))
                {
                    continue;
                }
                total += 1;
                if hits.len() < limit {
                    hits.push(if let Some(c) = &reference {
                        let v = compare(c, &record(&idx, mpn)?);
                        json!([mpn, v["class"]])
                    } else if q["detail"] == true {
                        json!([mpn, r])
                    } else {
                        json!([mpn, r["package"], r["status"]])
                    });
                }
            }
            Ok(
                json!({"status":"screening_only","count":total,"hits":hits,"revision":idx["revision"],"approved":false}),
            )
        }
        _ => Err("E_QUERY component operation".into()),
    }
}

pub fn stamp() -> Res<String> {
    Ok(hash(&index()?.to_string()))
}
