//! Mechanical dimensions for reviewed, order-matched component projections.
//! Device and electrical projections keep their own qualification checks.
use super::*;

#[derive(Default)]
pub(crate) struct Envelopes(Option<(Connection, String)>);

impl Envelopes {
    pub(crate) fn dimensions(&mut self, device: &Value) -> Res<([i32; 3], Value)> {
        if self.0.is_none() {
            let c = open()?;
            let digest = sealed_digest(&path()?)?;
            self.0 = Some((c, digest));
        }
        let (c, digest) = self.0.as_ref().unwrap();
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
            if n == 0 {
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
