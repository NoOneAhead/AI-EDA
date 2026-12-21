//! Mechanical dimensions for reviewed, order-matched component projections.
//! Device and electrical projections keep their own qualification checks.
use super::*;

#[derive(Default)]
pub(crate) struct Envelopes(Option<(Connection, String)>);

impl Envelopes {
    fn index(&mut self) -> Res<&(Connection, String)> {
        if self.0.is_none() {
            let c = open()?;
            let digest = sealed_digest(&path()?)?;
            self.0 = Some((c, digest));
        }
        Ok(self.0.as_ref().unwrap())
    }

    pub(crate) fn standard_power(
        &mut self,
        device: &catalog::Device,
        model: &Value,
        part: &Value,
    ) -> V {
        let (c, digest) = self.index()?;
        let card = get(c, &device.mpn)?;
        let mut raw = device.raw.clone();
        raw["sha256"] = json!(device.digest);
        dimensions(&card, &raw)?;
        let mut proof = power(&card, model, part)?;
        proof["index_sha256"] = json!(digest);
        Ok(proof)
    }

    pub(crate) fn dimensions(&mut self, device: &Value) -> Res<([i32; 3], Value)> {
        let (c, digest) = self.index()?;
        let id = text(device, "mpn")?;
        let record = get(c, id)?;
        let (size, mut source) = dimensions(&record, device)?;
        source["index_sha256"] = json!(digest);
        Ok((size, source))
    }
}

fn dimensions(card: &Value, device: &Value) -> Res<([i32; 3], Value)> {
    let mpn = text(device, "mpn")?;
    let invalid = || format!("E_QUALIFICATION component envelope {mpn}");
    let sha = |value: &Value| {
        value
            .as_str()
            .is_some_and(|s| s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit()))
    };
    let proof = &card["review"]["proof"];
    let doc = &card["sources"][0];
    if card["dataset"] != "order_match"
        || card["contract"]["verified"] != true
        || card["category"] != card["contract"]["kind"]
        || !["layout", "assembly", "synthesis"]
            .iter()
            .all(|k| usable(card, k))
        || card["capabilities"]["footprint"]["status"] != "qualified"
        || !card["conflicts"].as_array().is_some_and(Vec::is_empty)
        || [
            "mpn",
            "geometry",
            "pins",
            "manufacturer",
            "package",
            "parameters",
        ]
        .iter()
        .any(|&k| card[k] != device[k])
        || !sha(&card["digests"]["devices"])
        || card["digests"]["devices"] != device["sha256"]
        || !sha(&card["revision"])
        || !sha(&card["review"]["input"])
        || proof["contract"] != true
        || proof["pins"] != true
        || text(proof, "geometry").is_err()
        || !sha(&doc["sha256"])
        || doc["method"] != "manufacturer table"
        || !doc["page"]
            .as_array()
            .is_some_and(|v| !v.is_empty() && v.iter().all(|n| n.as_u64().is_some_and(|x| x > 0)))
        || !text(doc, "url")?.starts_with("https://")
        || doc["url"] != device["sources"][0]
    {
        return Err(invalid());
    }
    let dims: [[i32; 3]; 3] =
        serde_json::from_value(card["dimensions"].clone()).map_err(|_| invalid())?;
    if !dims.iter().all(|&[low, nominal, high]| {
        0 < low && low <= nominal && nominal <= high && high <= 100_000
    }) {
        return Err(invalid());
    }
    let size = dims.map(|row| row[2]);
    let body = crate::footprint::Pattern::parse(text(device, "geometry")?)?.body;
    if [body.0, body.1] != size[..2] {
        return Err(invalid());
    }
    Ok((
        size,
        json!({"revision":card["revision"],"device_sha256":device["sha256"],"drawing":doc,
        "layout":card["capabilities"]["layout"]["status"],"manufacturing":card["capabilities"]["manufacturing"]["status"],
        "scope":"Reviewed component dimensions only. No board or fabrication approval."}),
    ))
}

// Only accept explicit P70 ratings. A nominal power figure or a generic
// manufacturer limit without an operating condition is not interchangeable.
fn power(card: &Value, model: &Value, part: &Value) -> V {
    let invalid = || format!("E_QUALIFICATION component P70 {}", card["mpn"]);
    let attrs = card["attributes"].as_array().ok_or_else(invalid)?;
    let document = &card["sources"][0];
    if card["category"] != "resistor"
        || card["review"]["proof"]["power"] != true
        || card["capabilities"]["electrical"]["status"] != "qualified"
        || card["mpn"] != model["mpn"]
        || card["digests"]["electrical"] != model["sha256"]
        || text(model, "sha256")?.len() != 64
        || document["url"] != model["sources"][0]
        || part["type"] != "R"
        || model["parameters"]["nominal"] != card["parameters"]["value"]
    {
        return Err(invalid());
    }
    for (key, unit, condition) in [
        ("rated_w", "W", "P70 standard, specified substrate"),
        ("rated_v", "V", "operating voltage, subject to power limit"),
    ] {
        let mut matches = attrs.iter().filter(|a| a["key"] == key);
        let a = matches.next().ok_or_else(invalid)?;
        if matches.next().is_some()
            || a["source"] != 0
            || a["kind"] != "rating"
            || a["unit"] != unit
            || a["condition"] != condition
            || card["conditions"][key] != condition
            || !a["value"].as_f64().is_some_and(|v| v > 0.)
            || a["value"] != model["parameters"][key]
            || a["value"] != card["parameters"][key]
            || a["value"] != part[key]
        {
            return Err(invalid());
        }
    }
    Ok(
        json!({"profile":"component_rating","mode":"standard","standard_w":part["rated_w"],
        "revision":card["revision"],"pdf_sha256":document["sha256"],
        "condition":card["conditions"]["rated_w"]}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn order_matched_sizes_are_bound_to_review_and_projection() {
        let c = open().unwrap();
        let mut stmt=c.prepare("SELECT p.mpn,d.body,d.sha FROM part p JOIN projection d ON d.mpn=p.mpn AND d.kind='devices' WHERE p.dataset='order_match'").unwrap();
        let mut n = 0;
        for r in stmt
            .query_map([], |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                ))
            })
            .unwrap()
        {
            let (mpn, data, sha) = r.unwrap();
            let mut d = decoded((data, sha.clone())).unwrap();
            d["sha256"] = json!(sha);
            let p = get(&c, &mpn).unwrap();
            let (size, evidence) = dimensions(&p, &d).unwrap();
            assert_eq!(size[2], p["dimensions"][2][2].as_i64().unwrap() as i32);
            assert_eq!(evidence["revision"], p["revision"]);
            let mut m = decoded(
                c.query_row(
                    "SELECT body,sha FROM projection WHERE mpn=? AND kind='electrical'",
                    [&mpn],
                    |r| Ok((r.get(0)?, r.get(1)?)),
                )
                .unwrap(),
            )
            .unwrap();
            m["sha256"] = p["digests"]["electrical"].clone();
            let params = &m["parameters"];
            let part = json!({"type":"R","rated_v":params["rated_v"],"rated_w":params["rated_w"]});
            assert_eq!(
                power(&p, &m, &part).unwrap()["standard_w"],
                params["rated_w"]
            );
            if n == 0 {
                for (ptr, value) in [
                    ("/review/proof/power", json!(false)),
                    ("/attributes/2/condition", json!("unspecified")),
                    ("/attributes/2/kind", json!("nominal")),
                    ("/attributes/2/source", json!(1)),
                    ("/capabilities/electrical/status", json!("blocked")),
                    ("/digests/electrical", json!("stale")),
                    ("/conditions/rated_w", Value::Null),
                    ("/parameters/rated_v", json!(0)),
                ] {
                    let mut bad = p.clone();
                    *bad.pointer_mut(ptr).unwrap() = value;
                    assert!(power(&bad, &m, &part).is_err(), "{ptr}");
                }
                let mut boosted = part.clone();
                boosted["rated_w"] = json!(5.);
                assert!(power(&p, &m, &boosted).is_err());
                for (ptr, value) in [
                    ("/digests/devices", json!("stale")),
                    ("/package", json!("other")),
                    ("/dimensions/0/2", json!(25000)),
                    ("/dimensions/2/2", json!(0)),
                    ("/capabilities/layout/status", json!("blocked")),
                    ("/sources/0/sha256", Value::Null),
                    ("/pins/0/role", json!("nc")),
                    ("/contract/verified", json!(false)),
                    ("/conflicts", json!(["conflict"])),
                ] {
                    let mut bad = p.clone();
                    *bad.pointer_mut(ptr).unwrap() = value;
                    assert!(dimensions(&bad, &d).is_err(), "{ptr}");
                }
            }
            n += 1;
        }
        assert!(n > 0);
        assert_eq!(
            n,
            c.query_row(
                "SELECT count(*) FROM part WHERE dataset='order_match'",
                [],
                |r| r.get::<_, i32>(0)
            )
            .unwrap()
        );
    }
}
