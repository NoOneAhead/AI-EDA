//! Optional evidence supplements. Never attach a replacement's data to
//! the original MPN or convert a one-sided limit into a two-sided target.
use super::*;

#[derive(Deserialize)]
struct Document {
    maker: String,
    package: String,
    mpns: Vec<String>,
    source: String,
    locator: String,
    basis: String,
    model: String,
    scope: String,
    land_um: Option<[[Option<i32>; 2]; 3]>,
    body_max_um: [i32; 2],
}

pub(super) fn extend(book: &mut Book, expected: &str) -> Res<Value> {
    let path = crate::catalog::root()?.join("coverage/lands.json");
    let err = |e| format!("E_LIBRARY land coverage {e}");
    if std::fs::metadata(&path).map_err(err)?.len() > 1_048_576 {
        return Err(invalid("land coverage size"));
    }
    let data = std::fs::read_to_string(&path).map_err(err)?;
    let digest = hash(&data);
    if digest
        != std::fs::read_to_string(path.with_extension("sha256"))
            .map_err(err)?
            .trim()
    {
        return Err("E_DIGEST land coverage".into());
    }
    let extra: Value =
        serde_json::from_str(&data).map_err(|e| format!("E_LIBRARY coverage {e}"))?;
    if extra["schema"] != "LandCoverage/1"
        || extra["qualification_sha256"] != expected
        || extra["units"] != "um"
        || extra["process"] != "reflow"
        || extra["axes"] != json!(["inner_gap", "axial_pad_length", "transverse_pad_width"])
    {
        return Err("E_CONFLICT land coverage reference or units".into());
    }
    let mut seen = BTreeSet::new();
    let mut omitted = Vec::new();
    let mut count = 0;
    for raw in list(&extra, "documents", 512)? {
        let d: Document = serde_json::from_value(raw.clone())
            .map_err(|e| format!("E_LIBRARY coverage item {e}"))?;
        if d.basis != "manufacturer_family"
            || !d.source.starts_with("https://")
            || d.locator.is_empty()
            || d.scope.is_empty()
            || d.mpns.is_empty()
            || d.body_max_um.iter().any(|v| !(100..=50_000).contains(v))
        {
            return Err(invalid("land document"));
        }
        for id in &d.mpns {
            let part = book
                .parts
                .get_mut(id)
                .ok_or("E_CONFLICT missing base part")?;
            if !seen.insert(id.clone())
                || part.identity_unknown
                || part.maker != d.maker
                || part.package != d.package
                || part.mount != "smt"
                || part.land_um.is_some()
            {
                return Err(format!("E_CONFLICT land coverage {id}"));
            }
            if d.model == "kelvin" && part.count == 4 {
                omitted.push(id.clone());
                continue;
            }
            let limits = d.land_um.ok_or("E_MISSING land limits")?;
            if d.model != "symmetric"
                || part.count != 2
                || limits.iter().any(|ends| {
                    ends.iter().all(Option::is_none)
                        || ends.iter().flatten().any(|v| !(1..=50_000).contains(v))
                        || matches!(ends,[Some(a),Some(b)] if a>b)
                })
            {
                return Err(invalid("two-terminal land limits"));
            }
            part.land_um = Some(limits);
            part.body_max_um = Some(d.body_max_um);
            part.scope = Some(format!(
                "{} {} {} {}",
                part.scope.as_deref().unwrap_or(""),
                d.source,
                d.locator,
                d.scope
            ));
            count += 1;
        }
    }
    Ok(json!({"sha256":digest,"mpns":count,"deferred_geometry":omitted,"process":"reflow"}))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn optional_data_and_one_sided_limits() {
        let q = json!({"op":"qualify_parts","detail":true,"items":[
            {"id":"D1","mpn":"SMBJ26A","geometry":"chip(5mm,2.5mm,2.4mm,5.6mm,4mm)"},
            {"id":"D2","mpn":"SMBJ26A","geometry":"chip(5.4mm,2.5mm,2.4mm,5.6mm,4mm)"}]});
        assert_eq!(execute(&q).unwrap()["rows"][0]["geometry"], "UNKNOWN");
        let mut x = q.clone();
        x["coverage"] = json!(true);
        let v = execute(&x).unwrap();
        assert_eq!(v["rows"][0]["geometry"], "PASS");
        assert_eq!(v["rows"][1]["geometry"], "FAIL");
        assert_eq!(v["rows"][0]["ratings"], "UNKNOWN");
        assert!(v["rows"][1].get("proposal").is_none());
        x["coverage"] = json!(1);
        assert!(execute(&x).is_err());
        let (mut book, _) = Book::open().unwrap();
        assert!(extend(&mut book, "different").is_err());
    }
}
