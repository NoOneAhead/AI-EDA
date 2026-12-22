//! One transient, revision-bound detail report for a live review. The
//! prepared candidate and the undo state are owned exclusively by Branch.
use super::*;

pub(super) struct Report {
    digest: String,
    body: Value,
}

fn copy(from: &Value, to: &mut Value, keys: &[&str]) {
    for key in keys {
        if let Some(v) = from.get(key) {
            to[*key] = v.clone();
        }
    }
}

fn transfer(t: &Value) -> Value {
    let mut r = json!({});
    copy(
        t,
        &mut r,
        &["status", "rating_conflicts", "dc_p70", "dc_v", "output"],
    );
    if let Some(points) = t["ac"].as_array().filter(|v| !v.is_empty()) {
        r["ac_points"] = json!(points.len());
    }
    if let Some(rows) = t["outputs"].as_object() {
        r["outputs"] = json!({});
        for (net, row) in rows {
            r["outputs"][net] =
                json!({"dc_v":row["dc_v"],"ac_points":row["ac"].as_array().map(Vec::len)});
        }
        copy(t, &mut r, &["fixture_solves"]);
    }
    if let Some(rails) = t["rails"].as_object() {
        for (id, rail) in rails {
            copy(
                rail,
                &mut r["rails"][id],
                &[
                    "output_v",
                    "modeled_ma",
                    "limit_ma",
                    "loss_mw",
                    "headroom_mv",
                ],
            );
        }
    }
    if let Some(c) = t.get("corners") {
        copy(c, &mut r["corners"], &["vertices", "dc_v", "interval"]);
    }
    r
}

fn impact(full: &Value) -> Value {
    let mut out = json!({});
    copy(
        full,
        &mut out,
        &["routes_unchanged", "retained_parts", "signal_reuse"],
    );
    if let Some(port) = full.get("port") {
        let mut delta = json!({});
        copy(port, &mut delta, &["unit", "config", "hz"]);
        if let Some(roles) = port["roles"].as_object() {
            delta["roles"] = json!(roles.keys().collect::<Vec<_>>());
        }
        out["port"] = delta;
    }
    for field in [
        "bom",
        "nets",
        "released_parts",
        "rerouted",
        "same_terminals_rerouted",
    ] {
        if let Some(list) = full[field].as_array() {
            out[field] = json!(list.len());
        }
    }
    if let Some(moves) = full["artifacts"].as_object() {
        for (kind, list) in moves {
            if let Some(items) = list.as_array() {
                out["artifacts"][kind] = json!(items.len());
            }
        }
    }
    for field in ["electrical", "access", "layout", "board"] {
        if let Some(map) = full[field].as_object() {
            out[field] = json!(map.keys().collect::<Vec<_>>());
        }
    }
    if let Some(delta) = full["board"].get("resolved_um") {
        out["outline_change_um"] = delta.clone();
    }
    if !full["screen"]["after"]["max_rise_k"].is_null() {
        out["screen"] = full["screen"]["after"].clone();
    }
    out
}

impl Branch {
    pub(super) fn concise(&mut self, reply: Value) -> Value {
        if !self.compact_reports
            || !matches!(
                reply["engine"].as_str(),
                Some("module_assembly" | "mixed_capture")
            )
        {
            return reply;
        }
        let digest = hash(&reply.to_string());
        let head = &self.current.index["revision"];
        let mut out = json!({"delivery":"review_only","more":{"op":"review_read","revision":head,"report_sha256":digest}});
        copy(
            &reply,
            &mut out,
            &[
                "ok",
                "status",
                "engine",
                "revision",
                "receipt_sha256",
                "outline_um",
                "depth",
                "committed",
                "preview_reused",
                "layout_reused",
                "recompiled",
                "next",
                "independent_review",
                "qualified",
                "measured",
                "production",
                "risk",
                "hint",
                "diagnostic",
                "blocked",
                "rejection",
                "candidate",
                "access",
                "rail_screen",
                "surface_estimate",
                "port",
                "swd",
                "thermal_sensitivity",
                "spi_risk",
                "expanded",
                "rail_cases",
                "phases_us",
                "rail_us",
                "rail_workers",
                "rail_phases_us",
            ],
        );
        if reply.get("head").is_some() {
            out["head"] = head.clone();
        }
        // The full, revision-bound report already owns the exact step. For a
        // prepared edit only, let clients confirm it without sending it twice.
        if reply["ok"] == true
            && reply["committed"] == false
            && out["next"]["op"] == "review_move"
            && self.preview.as_ref().is_some_and(|p| {
                out["next"]["expected"] == p.revision && reply["revision"] == p.revision
            })
        {
            out["next"]["step"] = json!("preview");
        }
        if let Some(t) = reply.get("transfer") {
            out["transfer"] = transfer(t);
        }
        if let Some(i) = reply.get("impact").filter(|i| i.is_object()) {
            out["impact"] = impact(i);
        }
        let risks = reply["impact"].get("risks").unwrap_or(&self.current.index);
        if risks["holds"].as_array().is_some_and(|a| !a.is_empty()) {
            out["holds"] = risks["holds"].clone();
        }
        if risks["evidence_gaps"]
            .as_array()
            .is_some_and(|a| !a.is_empty())
        {
            out["evidence_gaps"] = risks["evidence_gaps"].clone();
        }
        if !out["risk"].is_string() {
            out["risk"] = json!("application_unverified");
        }
        if !out["next"].is_object() {
            out["next"] = out["more"].take();
            out.as_object_mut().unwrap().remove("more");
        }
        self.last = Some(Report {
            digest,
            body: reply,
        });
        out
    }

    pub(super) fn preview_step(&self, expected: Option<&str>) -> V {
        let (last, saved) = self
            .last
            .as_ref()
            .zip(self.preview.as_ref())
            .ok_or("E_PACKAGE no prepared preview")?;
        let next = &last.body["next"];
        require(
            saved.binds(&next["step"], expected)
                && next["expected"].as_str() == expected
                && next["op"] == "review_move"
                && last.body["ok"] == true
                && last.body["committed"] == false
                && last.body["revision"] == saved.revision
                && next["step"]["from"] == self.current.index["revision"],
            "stale or unbound preview",
        )?;
        // Keep the original float values and signed zero. The normal commit
        // path still validates dependencies, the step and the final receipt.
        Ok(next["step"].clone())
    }

    pub(super) fn details(&self, digest: &str) -> V {
        let report = self
            .last
            .as_ref()
            .filter(|r| r.digest == digest)
            .ok_or("E_PACKAGE missing or stale review report")?;
        Ok(
            json!({"ok":true,"status":"details","report_sha256":report.digest,"head":self.current.index["revision"],"report":report.body}),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn run(live: &mut Live, command: &Value) -> Value {
        live.request(command).unwrap()
    }
    fn detail(live: &mut Live, compact: &Value) -> Value {
        let read = compact.get("more").unwrap_or(&compact["next"]);
        let reply = run(live, read);
        let report = reply["report"].clone();
        assert_eq!(reply["head"], read["revision"]);
        assert_eq!(
            hash(&report.to_string()),
            read["report_sha256"].as_str().unwrap()
        );
        for key in ["status", "revision", "receipt_sha256", "ok", "committed"] {
            assert_eq!(compact[key], report[key]);
        }
        report
    }

    #[test]
    fn changed_functions_are_visible_even_without_a_bom_change() {
        let delta = json!({"unit":{"before":"A","after":"B"},
            "roles":{"RX":{"before":{"pin":"P"},"after":{"pin":"Q"}}}});
        let summary = impact(&json!({"port":delta,"bom":[]}));
        assert_eq!(summary["bom"], 0);
        assert_eq!(summary["port"]["unit"], delta["unit"]);
        assert_eq!(summary["port"]["roles"], json!(["RX"]));
        assert!(impact(&json!({})).get("port").is_none());
    }

    #[test]
    fn detail_is_scoped_to_one_report_and_cannot_consume_or_commit_a_candidate() {
        let q = crate::hdi::wire::decode(
            include_str!("../../../../examples/composition/standard-dissipation.json"),
            false,
        )
        .unwrap();
        let mut live = Live::default();
        let mut open = json!({"op":"review_open","package":q});
        let a = run(&mut live, &open);
        let head = &a["revision"];
        assert_eq!(a["delivery"], "review_only");
        assert_eq!(a["independent_review"], "UNKNOWN");
        assert_eq!(a["risk"], "application_unverified");
        assert!(a.get("manifest_sha256").is_none());
        let initial = detail(&mut live, &a);
        assert!(initial["manifest_sha256"].is_string());
        let mut change = json!({"op":"review_move","preview":true,"step":{"from":head,"changes":[{"op":"constrain","electrical":{"bias_v":3.0}}]}});
        let rejected = run(&mut live, &change);
        assert_eq!(rejected["diagnostic"]["code"], "E_MODULE_LIMIT");
        assert_eq!(rejected["revision"], *head);
        assert_eq!(rejected["committed"], false);
        assert_eq!(
            detail(&mut live, &rejected)["rejection"],
            rejected["rejection"]
        );
        assert!(live.request(&a["next"]).is_err());
        change["step"]["changes"][0]["electrical"]["bias_v"] = json!(2.0);
        let candidate = run(&mut live, &change);
        assert_eq!(candidate["head"], *head);
        assert_eq!(candidate["impact"]["nets"], 0);
        assert_eq!(candidate["impact"]["electrical"], json!(["bias_v"]));
        let more = &candidate["more"];
        for (field, v) in [
            ("revision", candidate["revision"].clone()),
            ("report_sha256", json!("stale")),
            ("report_sha256", Value::Null),
            ("net", json!("IN")),
            ("offset", json!(0)),
            ("file", json!("receipt.json")),
            ("changes_from", head.clone()),
            ("diagnostic_sha256", json!("other")),
        ] {
            let mut request = more.clone();
            request[field] = v;
            assert!(live.request(&request).is_err(), "{field}");
        }
        let read = detail(&mut live, &candidate);
        assert_eq!(read["next"]["step"], change["step"]);
        assert_eq!(
            candidate["next"],
            json!({"op":"review_move","expected":candidate["revision"],"step":"preview"})
        );
        for attempt in [
            json!({"op":"review_move","step":"preview"}),
            json!({"op":"review_move","step":"preview","expected":head}),
            json!({"op":"review_move","step":"preview","expected":candidate["revision"],"preview":true}),
            json!({"op":"review_move","step":{"preview":true},"expected":candidate["revision"]}),
        ] {
            assert!(live.request(&attempt).is_err());
        }
        assert_eq!(read, detail(&mut live, &candidate));
        assert_eq!(
            run(&mut live, &json!({"op":"review_read","revision":head}))["revision"],
            *head
        );
        let committed = run(&mut live, &candidate["next"]);
        assert_eq!(committed["preview_reused"], true);
        assert!(live.request(&candidate["next"]).is_err());
        assert_eq!(committed["revision"], candidate["revision"]);
        assert!(live.request(more).is_err());
        detail(&mut live, &committed);
        let restored = run(&mut live, &committed["next"]);
        assert!(live.request(&candidate["next"]).is_err());
        assert_eq!(restored["receipt_sha256"], a["receipt_sha256"]);
        assert!(live.request(more).is_err());
        detail(&mut live, &restored);
        // Replacing a preview changes the confirmation target. A rejection
        // clears it even though the live revision has not moved.
        let again = run(&mut live, &change);
        let mut adjusted = change.clone();
        adjusted["step"]["changes"][0]["electrical"]["bias_v"] = json!(2.1);
        let new = run(&mut live, &adjusted);
        assert_eq!(new["ok"], true, "{new}");
        assert_ne!(again["revision"], new["revision"]);
        assert!(live.request(&again["next"]).is_err());
        assert_eq!(detail(&mut live, &new)["revision"], new["revision"]);
        adjusted["step"]["changes"][0]["electrical"]["bias_v"] = json!(3.0);
        assert_eq!(run(&mut live, &adjusted)["ok"], false);
        assert!(live.request(&new["next"]).is_err());
        let after_reject = run(&mut live, &change);
        let explicit = detail(&mut live, &after_reject);
        let committed = run(&mut live, &explicit["next"]);
        assert_eq!(committed["revision"], after_reject["revision"]);
        run(&mut live, &committed["next"]);
        run(&mut live, &json!({"op":"review_close","revision":head}));
        assert!(live.request(&restored["next"]).is_err());

        open["package"]["detail"] = json!(true);
        let mut full = run(&mut live, &open);
        full.as_object_mut().unwrap().remove("elapsed_us");
        assert_eq!(initial, full);
        assert!(live.request(&candidate["next"]).is_err());
        assert!(live.request(&restored["next"]).is_err());
        let full = run(&mut live, &change);
        assert!(full.get("more").is_none());
        assert_eq!(full["impact"], read["impact"]);
        assert_eq!(full["revision"], read["revision"]);
        let committed = run(&mut live, &full["next"]);
        let again = run(&mut live, &committed["next"]);
        for reply in [&committed, &again] {
            assert!(reply.get("delivery").is_none());
            assert!(reply["design_sha256"].is_string() && reply["manifest_sha256"].is_string());
        }
        assert_eq!(committed["receipt_sha256"], full["receipt_sha256"]);
        assert_eq!(again["receipt_sha256"], initial["receipt_sha256"]);
    }
}
