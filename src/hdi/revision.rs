//! Opt-in, content-addressed alternatives to canonical HDI library footprints.
//! Both the unchanged original and the complete, typed replacement are bound.
//! A package may never authorize its own replacement by supplying a digest.
use super::*;

pub(super) fn load(path: &Path, lib: &mut Value) -> Res<()> {
    let file = path.join("revisions.json");
    let digest = path.join("revisions.sha256");
    if !file.exists() && !digest.exists() {
        return Ok(());
    }
    let raw = fs::read_to_string(file).map_err(|e| format!("E_HDI_LIB {e}"))?;
    require(
        fs::read_to_string(digest).is_ok_and(|s| s.trim() == hash(&raw)),
        "revision digest",
    )?;
    let docs: Value = serde_json::from_str(&raw).map_err(|e| format!("E_HDI_LIB {e}"))?;
    require(
        docs["schema"] == "PackageRevisions/1"
            && docs["entries"].is_object()
            && lib.get("package_revisions").is_none(),
        "package revision index",
    )?;
    lib["package_revisions"] = docs["entries"].clone();
    Ok(())
}

pub(super) fn info<'a>(lib: &'a Value, mpn: &str, version: &str) -> Res<&'a Value> {
    let row = &lib["package_revisions"][mpn][version];
    let old = &lib["entries"][mpn];
    require(
        ident(version)
            && old.is_object()
            && row.is_object()
            && row["base_sha256"] == hash(&old.to_string())
            && row["source_sha256"].as_str().is_some_and(|s| s.len() == 64)
            && row["source_sha256"] == old["source"]["sha256"],
        "unregistered or stale package revision",
    )?;
    Ok(row)
}

pub(super) fn validate(lib: &Value, mpn: &str, pkg: &Package) -> Res<()> {
    let version = pkg.source.get("footprint_revision");
    if version.is_none() {
        return require(lib["entries"][mpn].is_null(), "shadowed library part");
    }
    let version = version
        .and_then(Value::as_str)
        .ok_or("E_HDI invalid package revision")?;
    let row = info(lib, mpn, version)?;
    require(
        row["package_sha256"] == hash(&json!(pkg).to_string()),
        "package revision contents",
    )
}

/// Only selected MPNs change, with all instances sharing one approved revision.
/// Start with the card, preserving the legacy envelope, then verify its digest.
pub(super) fn automatic_revisions(a: &assembly::Assembly, lib: &Value) -> Res<Map<String, String>> {
    let mut choices = Map::new();
    for mpn in a.bom.values() {
        if let Some(rows) = lib["package_revisions"].get(mpn) {
            let mut versions = rows.as_object().ok_or("E_BOOK revision index")?.keys();
            let version = versions.next().ok_or("E_BOOK empty revision index")?;
            require(versions.next().is_none(), "ambiguous package revision")?;
            choices.insert(mpn.clone(), version.clone());
        }
    }
    Ok(choices)
}

pub(super) fn apply(
    a: &assembly::Assembly,
    lib: &Value,
    choices: &Map<String, String>,
) -> Res<Vec<Value>> {
    let mut mapped = assembly::mapped_parts(a, lib)?;
    if choices.is_empty() {
        return Ok(mapped);
    }
    let mut found = Set::new();
    for (part, original) in mapped.iter_mut().zip(&a.parts) {
        let mpn = assembly::text(original, "mpn")?;
        let Some(version) = choices.get(mpn) else {
            continue;
        };
        let row = info(lib, mpn, version)?;
        let old: Package = parse(&lib["entries"][mpn])?;
        let mut pkg: Package = parse(&original["package"])?;
        let court = parse::<i32>(&row["court_um"])?;
        require(
            (pkg.court..=3000).contains(&court)
                && pkg.tolerance >= old.tolerance
                && pkg.height >= old.height
                && old.body_offset == pkg.body_offset
                && old.overhang_um == pkg.overhang_um
                && old.route_exclusion_um == pkg.route_exclusion_um,
            "revision mechanical scope",
        )?;
        for (before, after) in [(old.body.0, pkg.body.0), (old.body.1, pkg.body.1)] {
            require(
                i64::from(after) + 2 * (i64::from(court) + i64::from(pkg.tolerance))
                    >= i64::from(before) + 2 * (i64::from(old.court) + i64::from(old.tolerance)),
                "revision courtyard",
            )?;
        }
        pkg.court = court;
        pkg.source["footprint_revision"] = json!(version);
        validate(lib, mpn, &pkg)?;
        part["package"] = json!(pkg);
        found.insert(mpn);
    }
    require(
        found.len() == choices.len(),
        "revision requested for absent part",
    )?;
    Ok(mapped)
}
