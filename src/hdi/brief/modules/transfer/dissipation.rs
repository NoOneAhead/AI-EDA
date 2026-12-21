//! Apply the standard P70 operating mode before solving. The alternate
//! dissipation and the source are retained without granting extra headroom.
use super::*;

pub(super) struct Book {
    raw: Value,
    digest: String,
    orders: crate::components::Envelopes,
}

impl Book {
    pub(super) fn read() -> Res<Self> {
        let (raw, digest) = crate::system::sealed_record("passive_ratings")
            .map_err(|e| format!("E_MODULE_MODEL passive ratings {e}"))?;
        valid(
            raw["schema"] == "PassiveRatings/1"
                && raw["parts"].is_object()
                && raw["profiles"].is_object(),
            "passive rating schema",
        )?;
        Ok(Self {
            raw,
            digest,
            orders: Default::default(),
        })
    }

    pub(super) fn bind(
        &mut self,
        card: &crate::catalog::Device,
        model: &Value,
        descriptor: &mut Value,
        part: &mut Value,
    ) -> Res<()> {
        let mpn = &card.mpn;
        let Some(entry) = self.raw["parts"].get(mpn) else {
            if part["type"] == "R" && card.indexed {
                descriptor["p70"] = self.orders.standard_power(card, model, part)?;
            }
            return Ok(());
        };
        let key = text(entry, "profile")?;
        let p = &self.raw["profiles"][key];
        let url = text(p, "url")?;
        let source = |d: &Value| {
            d["sources"].as_array().is_some_and(|refs| {
                refs.iter()
                    .any(|r| r.as_str().and_then(|s| s.split_whitespace().next()) == Some(url))
            })
        };
        let w = number(p, "standard_w_70c")?;
        let upper = number(p, "extended_w_70c")?;
        let volts = number(p, "rated_v")?;
        let proof = text(p, "pdf_sha256")?;
        if part["type"] != "R"
            || entry["model_sha256"] != model["sha256"]
            || p["maker"] != card.raw["manufacturer"]
            || p["package"] != card.package
            || model["mpn"] != *mpn
            || !source(&card.raw)
            || !source(model)
            || !url.starts_with("https://")
            || proof.len() != 64
            || !proof.bytes().all(|x| x.is_ascii_hexdigit())
            || w <= 0.
            || w >= upper
            || upper != number(part, "rated_w")?
            || volts <= 0.
            || volts != number(part, "rated_v")?
            || number(p, "film_max_c")? <= 70.
            || text(p, "scope")?.is_empty()
        {
            return Err(format!(
                "E_MODULE_MODEL incompatible P70 evidence for {mpn}"
            ));
        }
        part["rated_w"] = json!(w);
        descriptor["p70"] = json!({"profile":key,"book_sha256":self.digest,"mode":"standard",
           "standard_w":w,"extended_w":upper,"film_max_c":p["film_max_c"],"pdf_sha256":proof});
        Ok(())
    }
}

pub(super) fn select(m: &Value, metrics: &mut Vec<String>) -> Res<BTreeMap<String, f64>> {
    let mut limits = BTreeMap::new();
    for part in m["parts"].as_array().ok_or("E_MODULE_MODEL circuit")? {
        let Some(mpn) = part["mpn"].as_str() else {
            continue;
        };
        if part["type"] != "R" || m["devices"][mpn].get("p70").is_none() {
            continue;
        }
        let id = text(part, "id")?;
        limits.insert(id.to_owned(), number(part, "rated_w")?);
        let key = format!("w:{id}");
        if !metrics.contains(&key) {
            metrics.push(key);
        }
    }
    Ok(limits)
}

pub(super) fn report(limits: &BTreeMap<String, f64>, dc: &Value, transfer: &mut Value) -> Res<()> {
    if limits.is_empty() {
        return Ok(());
    }
    let mut rows = json!({});
    let mut peak = None;
    let mut worst = -1.;
    for (id, &limit) in limits {
        let watts = number(&dc["metrics"], &format!("w:{id}"))?.abs();
        valid(
            limit > 0. && watts <= limit,
            "nonpositive or exceeded dissipation",
        )?;
        rows[id] = json!({"dc_w":display(watts)?,"limit_w":limit,"margin_w":display(limit-watts)?});
        if watts / limit > worst {
            worst = watts / limit;
            peak = Some(id);
        }
    }
    let peak = peak.ok_or("E_MODULE_MODEL missing P70 metrics")?;
    transfer["dc_p70"] = json!({"mode":"standard","count":limits.len(),"limiting":peak,"dc_w":rows[peak]["dc_w"],"limit_w":rows[peak]["limit_w"]});
    transfer["dissipation"] = json!({"nominal":rows,"scope":"DC bias at nominal values against standard P70 only. Film temperature, high-temperature derating, AC heating, drift and pulses unverified."});
    Ok(())
}

pub(super) fn basis(m: &Value, id: &str) -> &'static str {
    if m["parts"].as_array().is_some_and(|parts| {
        parts.iter().any(|p| {
            p["id"] == id
                && p["mpn"].as_str().is_some_and(|n| {
                    let proof = &m["devices"][n]["p70"];
                    proof["mode"] == "standard" && proof["standard_w"] == p["rated_w"]
                })
        })
    }) {
        " basis=standard_p70"
    } else {
        ""
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn stale_or_mixed_rating_sources_cannot_change_an_electrical_limit() {
        let key = "CRCW080533R0FKEA";
        let card = crate::catalog::load(key, false).unwrap();
        let m = model(key).unwrap().unwrap();
        let raw = json!({"type":"R","rated_w":0.25,"rated_v":150});
        let mut b = Book::read().unwrap();
        let mut p = raw.clone();
        let mut evidence = json!({});
        b.bind(&card, &m, &mut evidence, &mut p).unwrap();
        assert_eq!(p["rated_w"], 0.125);
        assert_eq!(evidence["p70"]["extended_w"], 0.25);
        let group = b.raw["parts"][key]["profile"].as_str().unwrap().to_owned();
        for (field, fake) in [
            ("package", json!("R1206")),
            ("url", json!("https://example.invalid")),
            ("extended_w_70c", json!(0.5)),
            ("standard_w_70c", json!(-0.125)),
            ("rated_v", json!(200.)),
        ] {
            let profile = &mut b.raw["profiles"][&group];
            let original = profile[field].take();
            profile[field] = fake;
            let mut p = raw.clone();
            assert!(b.bind(&card, &m, &mut evidence, &mut p).is_err());
            assert_eq!(p, raw);
            b.raw["profiles"][&group][field] = original;
        }
        b.raw["parts"][key]["model_sha256"] = json!("stale");
        assert!(b.bind(&card, &m, &mut evidence, &mut raw.clone()).is_err());
    }
}
