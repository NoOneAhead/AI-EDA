use super::*;

fn tree(base: &Path) -> Res<Value> {
    fn collect(path: &Path, prefix: &str, out: &mut Value, depth: usize) -> Res<()> {
        if depth > 3 {
            return Err("E_LIMIT tree".into());
        }
        for entry in fs::read_dir(path).map_err(io)? {
            let item = entry.map_err(io)?;
            let path = item.path();
            let name = format!("{prefix}{}", item.file_name().to_string_lossy());
            let ty = item.file_type().map_err(io)?;
            if ty.is_dir() {
                collect(&path, &format!("{name}/"), out, depth + 1)?
            } else if ty.is_file() {
                if name == "seal.json" {
                    continue;
                }
                if item.metadata().map_err(io)?.len() > 67108864 {
                    return Err("E_LIMIT evidence".into());
                }
                out[name] = json!(hash(&fs::read_to_string(path).map_err(io)?))
            } else {
                return Err("E_DIGEST non-regular file".into());
            }
        }
        Ok(())
    }
    let mut result = json!({});
    collect(base, "", &mut result, 0)?;
    Ok(result)
}
pub fn save(input: &str, arg: &str, dir: &Path) -> Res<Value> {
    if dir.exists() {
        return Err("E_EXISTS choose a new output directory".into());
    }
    let mut q: Value = serde_json::from_str(arg).map_err(|e| e.to_string())?;
    if !q.is_object() {
        return Err("E_QUERY object".into());
    }
    q["detail"] = json!(true);
    let report = cli(input, &q.to_string())?;
    if report.get("summary").is_none() {
        return Ok(report);
    }
    if let Some(parent) = dir.parent() {
        fs::create_dir_all(parent).map_err(io)?
    }
    fs::create_dir(dir).map_err(io)?;
    fs::write(dir.join("source.intent"), input).map_err(io)?;
    fs::write(dir.join("search.json"), report.to_string()).map_err(io)?;
    for v in report["candidates"].as_array().unwrap() {
        let code = v["source"].as_str().ok_or("E_MISSING source")?;
        let out = dir.join(v["id"].as_str().unwrap());
        if v.get("pcb").is_some() {
            let s = Snapshot::build(code.into(), None)?;
            if hash(&fab::render(&s.d, code, false)?["manifest.json"]) != v["cam"]["manifest"] {
                return Err("E_DIGEST CAM replay".into());
            }
            fab::export(&s.d, code, &out, true)?;
        } else {
            fs::create_dir(&out).map_err(io)?;
            fs::write(out.join("source.board"), code).map_err(io)?
        }
    }
    let seal = json!({"version":env!("CARGO_PKG_VERSION"),"files":tree(dir)?});
    fs::write(
        dir.join("seal.json"),
        serde_json::to_string_pretty(&seal).unwrap(),
    )
    .map_err(io)?;
    Ok(report["summary"].clone())
}
fn stable(v: &mut Value) {
    if let Some(m) = v.as_object_mut() {
        m.retain(|k, _| !k.ends_with("_us"));
        for x in m.values_mut() {
            stable(x)
        }
    } else if let Some(a) = v.as_array_mut() {
        for x in a {
            stable(x)
        }
    }
}
pub fn verify(dir: &Path) -> Res<Value> {
    let parse = |p: &str| -> Res<Value> {
        serde_json::from_str(&fs::read_to_string(dir.join(p)).map_err(io)?)
            .map_err(|e| format!("E_DIGEST {e}"))
    };
    let seal = parse("seal.json")?;
    let legacy = matches!(
        seal["version"].as_str(),
        Some(
            "0.8.0"
                | "0.9.0"
                | "0.10.0"
                | "0.11.0"
                | "0.12.0"
                | "0.13.0"
                | "0.14.0"
                | "0.15.0"
                | "0.16.0"
                | "0.17.0"
                | "0.18.0"
                | "0.19.0"
                | "0.20.0"
                | "0.21.0"
                | "0.22.0"
        )
    );
    if seal["files"] != tree(dir)? || (!legacy && seal["version"] != env!("CARGO_PKG_VERSION")) {
        return Err("E_DIGEST evidence changed or wrong engine".into());
    }
    let input = fs::read_to_string(dir.join("source.intent")).map_err(io)?;
    let mut old = parse("search.json")?;
    let mut fresh = cli(&input, &old["query"].to_string())?;
    // Normalize a JSON round trip, then compare all non-timing evidence.
    fresh = serde_json::from_str(&fresh.to_string()).unwrap();
    if legacy {
        // Rebuild the historical manifest with only its engine stamp changed.
        // Do not whitelist a mismatching digest from the archived report.
        fn trace_version(v: &mut Value, version: &Value) {
            match v {
                Value::Object(m) => {
                    if let Some(t) = m.get_mut("engine")
                        && *t == env!("CARGO_PKG_VERSION")
                    {
                        *t = version.clone()
                    }
                    m.values_mut().for_each(|v| trace_version(v, version));
                }
                Value::Array(a) => a.iter_mut().for_each(|v| trace_version(v, version)),
                _ => {}
            }
        }
        trace_version(&mut fresh, &seal["version"]);
        for row in fresh["candidates"]
            .as_array_mut()
            .ok_or("E_DIGEST legacy report")?
        {
            if row.get("cam").is_none() {
                continue;
            }
            let code = row["source"].as_str().ok_or("E_DIGEST source")?;
            let s = Snapshot::build(code.into(), None)?;
            let mut manifest: Value =
                serde_json::from_str(&fab::render(&s.d, code, false)?["manifest.json"])
                    .map_err(|e| e.to_string())?;
            manifest["engine"] = seal["version"].clone();
            row["cam"]["manifest"] = json!(hash(&serde_json::to_string_pretty(&manifest).unwrap()));
        }
    }
    stable(&mut fresh);
    stable(&mut old);
    if old != fresh || old.get("summary").is_none() {
        return Err("E_DIGEST search replay mismatch".into());
    }
    for v in old["candidates"].as_array().ok_or("E_DIGEST candidates")? {
        let id = v["id"].as_str().ok_or("E_DIGEST id")?;
        let d = dir.join(id);
        let code = fs::read_to_string(d.join("source.board")).map_err(io)?;
        if code != v["source"] {
            return Err("E_DIGEST source mismatch".into());
        }
        if v.get("pcb").is_some() {
            fab::verify_dir(&d)?;
        }
    }
    Ok(
        json!({"status":"verified","search_status":old["summary"]["status"],"candidates":old["summary"]["retained"],"sha256":hash(&seal.to_string())}),
    )
}
