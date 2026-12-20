//! Bounded, revision-local views. The design, receipt and CAM are never rewritten here.
use super::*;

const PAGE: usize = 24;

// Both compact and detailed receipts originate in this same fabrication review.
// Never infer a pass or an extremum from a partial set of load cases.
pub(super) fn screen(review: &Value) -> Value {
    let power = &review["power"];
    let cases = power["cases"].as_array();
    let extrema = |value: fn(&Value) -> &Value, reduce: fn(f64, f64) -> f64| {
        let mut rows = cases?.iter();
        let first = value(rows.next()?).as_f64()?;
        rows.try_fold(first, |acc, row| Some(reduce(acc, value(row).as_f64()?)))
    };
    json!({"artifact":review["artifact"]["status"],"access":review["access"]["status"],
        "power_ok":power["ok"],"cases":cases.map(Vec::len),
        "max_rise_k":extrema(|c| &c["rise_k"],f64::max),
        "min_thermal_margin_k":extrema(|c| &c["solved"]["thermal_margin_k"],f64::min)})
}

impl State {
    pub(super) fn net(&self, net: &str, offset: usize) -> V {
        let board = &self.design["board"];
        let fixed = board["rules"]["fixed"].as_array();
        let mut parts = Vec::new();
        let mut count = 0;
        require(!net.is_empty(), "empty net")?;
        for p in board["parts"].as_array().ok_or("E_PACKAGE missing parts")? {
            let Some(bind) = p["bind"].as_object() else {
                continue;
            };
            let pins: Vec<_> = bind
                .iter()
                .filter(|(_, v)| *v == net)
                .map(|(k, _)| k)
                .collect();
            if pins.is_empty() {
                continue;
            }
            if count >= offset && parts.len() < PAGE {
                parts.push(
                    json!({"id":p["id"],"mpn":p["mpn"],"at_um":p["at"],"pins":pins,
                    "bindings":bind.len(),"fixed":fixed.is_some_and(|f| f.contains(&p["id"]))}),
                );
            }
            count += 1;
        }
        require(offset < count, "unknown net or offset")?;
        let end = offset + parts.len();
        let mut r = self.report("net");
        r["selection"] = json!({"net":net,"parts":parts,"count":count,"offset":offset,
            "next_offset":(end<count).then_some(end)});
        Ok(r)
    }

    pub(super) fn changes_from(&self, from: &str) -> V {
        require(self.index["parent"] == from, "wrong review parent")?;
        let mut r = self.report("changes");
        r["impact"] = self.impact.clone().ok_or("E_PACKAGE no review changes")?;
        Ok(r)
    }

    pub(super) fn changes(
        &self,
        child: &State,
        board: &Board,
        next: &Board,
        copper: (&[Run], &[Run]),
        mut details: Value,
    ) -> V {
        let parts = board
            .d
            .parts
            .iter()
            .zip(&next.d.parts)
            .filter(|(a, b)| a.at != b.at)
            .map(|(a, b)| {
                json!({"id":a.id,"mpn":a.mpn,"from_um":a.at,"to_um":b.at,
                "window_um":next.d.rules.window.get(&a.id)})
            })
            .collect::<Vec<_>>();
        let runs: Map<_, _> = copper
            .0
            .iter()
            .zip(copper.1)
            .map(|(a, b)| (a.net.as_str(), (a, b)))
            .collect();
        let nets = details
            .as_array_mut()
            .ok_or("E_PACKAGE missing local details")?;
        for row in nets {
            let net = row["net"].as_str().ok_or("E_PACKAGE missing local net")?;
            let (a, b) = runs.get(net).ok_or("E_PACKAGE missing local run")?;
            let width = next.width(net);
            let spacing = next.spacing(net);
            row["changed"] = json!(a != b);
            row["default_width_um"] = json!(width);
            row["spacing_um"] = json!(spacing);
        }
        let (old, new) = (&self.index, &child.index);
        let changed_files: Set<_> = [old, new]
            .into_iter()
            .filter_map(|i| i["entries"].as_object())
            .flat_map(|e| e.keys())
            .filter(|k| old["entries"][*k] != new["entries"][*k])
            .collect();
        let mut links = Vec::new();
        for kind in ["bypass", "clock"] {
            let a = old["links"][kind].as_array().map_or(&[][..], Vec::as_slice);
            let b = new["links"][kind].as_array().map_or(&[][..], Vec::as_slice);
            for i in 0..a.len().max(b.len()) {
                if a.get(i) != b.get(i) {
                    links.push(json!({"kind":kind,"before":a.get(i),"after":b.get(i)}));
                }
            }
        }
        let (a, b) = (&self.design, &child.design);
        Ok(json!({"from":old["revision"],"parts":parts,"nets":details,
            "constraints":{"rules_unchanged":a["board"]["rules"]==b["board"]["rules"],
                "fixture_unchanged":a["fixture"]==b["fixture"] && a["contacts"]==b["contacts"],
                "changed_links":links},
            "screen":{"before":self.screen,"after":child.screen,
                "opens":new["projection"]["open_count"],"schematic_held":new["projection"]["held"]},
            "artifacts":{"changed":changed_files,"logical_schematic_unchanged":
                old["projection"]["schematic_sha256"]==new["projection"]["schematic_sha256"]},
            "risks":{"holds":new["holds"],"evidence_gaps":new["evidence_gaps"]}}))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample() -> Live {
        let mut parts = vec![json!({"id":"other","bind":{"1":"CLK"}})];
        parts.extend((0..=PAGE).map(|i| {
            json!({
                "id":format!("P{i}"),"bind":{"1":"BUS","3":"BUS","5":"other"},
                "at":[i,10],"mpn":"sample"
            })
        }));
        Live(Some(Branch {
            req: parse(&json!({"op":"hardware_project","brief":{}})).unwrap(),
            provenance: Value::Null,
            library_hash: String::new(),
            undo: None,
            preview: None,
            failure: None,
            compact_reports: false,
            last: None,
            current: State {
                layout: None,
                index: json!({"revision":"current","parent":"previous"}),
                design: json!({"board":{"parts":parts,"rules":{"fixed":["P0"]}}}),
                files: Files::new(),
                artwork: Files::new(),
                screen: Value::Null,
                impact: Some(json!({"from":"previous"})),
            },
        }))
    }

    #[test]
    fn rejected_projection_is_bound_to_parent_and_expires() {
        let raw =
            include_str!("../../../../output/composition-modules/multiple/split20/blocked.json");
        let mut full: Value = serde_json::from_str(raw).unwrap();
        full["source_sha256"] = json!(hash(&full["design"]["source"].to_string()));
        let mut rejection = Rejection::default();
        rejection.capture(&full);
        assert_eq!(rejection.summary["power"], full["power"]);
        assert_eq!(rejection.summary["artifacts"], json!([]));
        assert_eq!(rejection.summary["independent_review"], "UNKNOWN");
        assert!(rejection.summary.get("review").is_none());
        let mut q = rejection.summary["next"].clone();
        q["op"] = json!("review_read");
        q["revision"] = json!("current");
        let mut live = sample();
        live.0.as_mut().unwrap().failure = rejection.failure;
        let reply = live.request(&q).unwrap();
        assert_eq!(reply["head"], "current");
        assert_eq!(reply["diagnostic"]["view"], "power");
        assert_eq!(
            reply["diagnostic"]["cases"][3]["rise_k"],
            full["review"]["power"]["cases"][3]["rise_k"]
        );
        for (key, value) in [
            ("revision", json!("previous")),
            ("diagnostic_sha256", json!("stale")),
            ("diagnostic", Value::Null),
            ("file", json!("receipt.json")),
            ("net", json!("BUS")),
            ("changes_from", json!("previous")),
            ("offset", json!(1)),
        ] {
            let mut bad = q.clone();
            bad[key] = value;
            assert!(live.request(&bad).is_err());
        }
        assert!(live.request(&q).is_ok());
        live.request(&json!({"op":"review_close","revision":"current"}))
            .unwrap();
        assert!(live.request(&q).is_err());
    }

    #[test]
    fn net_pages_do_not_split_parts_or_include_other_pins() {
        let mut live = sample();
        let mut q = json!({"op":"review_read","revision":"current","net":"BUS"});
        let first = live.request(&q).unwrap();
        assert_eq!(first["independent_review"], "UNKNOWN");
        let s = &first["selection"];
        assert_eq!(s["count"], PAGE + 1);
        assert_eq!(s["parts"].as_array().unwrap().len(), PAGE);
        assert_eq!(s["parts"][0]["pins"], json!(["1", "3"]));
        assert_eq!(s["parts"][0]["bindings"], 3);
        assert_eq!(s["parts"][0]["fixed"], true);
        q["offset"] = s["next_offset"].clone();
        let end = live.request(&q).unwrap();
        assert_eq!(end["selection"]["parts"][0]["id"], format!("P{PAGE}"));
        assert!(end["selection"]["next_offset"].is_null());
        q["offset"] = json!(PAGE + 1);
        assert!(live.request(&q).is_err());
    }

    #[test]
    fn stale_or_ambiguous_selectors_do_not_change_history() {
        let mut live = sample();
        for extra in [
            json!({"net":"BUS","file":"receipt.json"}),
            json!({"net":"BUS","changes_from":"previous"}),
            json!({"offset":0}),
            json!({"changes_from":"wrong"}),
            json!({"revision":"old","net":"BUS"}),
            json!({"net":""}),
            json!({"net":"absent"}),
            json!({"net":"BUS","offset":-1}),
        ] {
            let mut q = json!({"op":"review_read","revision":"current"});
            q.as_object_mut()
                .unwrap()
                .extend(extra.as_object().unwrap().clone());
            assert!(live.request(&q).is_err());
        }
        assert!(parse::<Command>(&json!({"op":"review_move","step":{},"expected":null})).is_err());
        let q = json!({"op":"review_read","revision":"current","changes_from":"previous"});
        assert_eq!(live.request(&q).unwrap()["impact"]["from"], "previous");
    }

    #[test]
    fn extrema_require_every_case() {
        let mut review = json!({"power":{"cases":[
            {"rise_k":3.0,"solved":{"thermal_margin_k":2.0}},
            {"rise_k":4.0,"solved":{"thermal_margin_k":1.0}}
        ]}});
        assert_eq!(screen(&review)["max_rise_k"], 4.0);
        assert_eq!(screen(&review)["min_thermal_margin_k"], 1.0);
        review["power"]["cases"][1]["solved"] = Value::Null;
        assert!(screen(&review)["min_thermal_margin_k"].is_null());
        review["power"]["cases"] = json!([]);
        assert!(screen(&review)["max_rise_k"].is_null());
        assert!(screen(&Value::Null)["cases"].is_null());
    }
}
