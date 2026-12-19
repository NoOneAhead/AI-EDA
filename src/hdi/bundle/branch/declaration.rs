//! Apply an atomic declaration edit. The same project compiler checks the
//! resulting graph, before the live branch can observe any change.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Patch {
    from: String,
    changes: Vec<Change>,
}

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
enum Change {
    Constrain {
        electrical: std::collections::BTreeMap<String, Value>,
    },
    Set {
        id: String,
        param: String,
        value: Value,
    },
    Bind {
        id: String,
        port: String,
        net: Value,
    },
    Mux {
        id: String,
        unit: String,
        group: Value,
    },
    Add {
        instance: Value,
    },
    Remove {
        id: String,
    },
}

fn find(rows: &[Value], id: &str) -> Res<usize> {
    rows.iter()
        .position(|v| v["id"] == id)
        .ok_or_else(|| format!("E_MODULE absent instance {id}"))
}

fn apply(rows: &mut Vec<Value>, fixture: &mut Value, change: Change) -> Res<()> {
    match change {
        Change::Constrain { electrical } => {
            require(!electrical.is_empty(), "empty electrical update")?;
            for (k, v) in electrical {
                (*fixture)[k] = v;
            }
        }
        Change::Set { id, param, value } => {
            let i = find(rows, &id)?;
            if rows[i].get("mpn").is_some() {
                require(
                    param == "mpn" && value.is_string(),
                    "catalog part expects mpn",
                )?;
                rows[i]["mpn"] = value;
            } else {
                rows[i]["params"][param] = value;
            }
        }
        Change::Bind { id, port, net } => {
            let i = find(rows, &id)?;
            rows[i]["bind"][port] = net;
        }
        Change::Mux { id, unit, group } => {
            let i = find(rows, &id)?;
            let groups = rows[i]["mux"]
                .as_array_mut()
                .ok_or("E_MODULE pin groups required")?;
            let target = groups
                .iter_mut()
                .find(|g| g["unit"] == unit)
                .ok_or("E_MODULE absent unit")?;
            *target = group;
        }
        Change::Add { instance } => {
            require(
                instance["id"].is_string()
                    && instance["bind"].is_object()
                    && instance.get("params").is_none_or(Value::is_object)
                    && rows.iter().all(|v| v["id"] != instance["id"]),
                "duplicate id or invalid module fields",
            )?;
            rows.push(instance);
        }
        Change::Remove { id } => {
            rows.remove(find(rows, &id)?);
        }
    }
    Ok(())
}

fn changed_keys(a: &Value, b: &Value) -> Vec<String> {
    let keys: Set<_> = [a, b]
        .into_iter()
        .filter_map(Value::as_object)
        .flat_map(|m| m.keys())
        .collect();
    keys.into_iter()
        .filter(|k| a[*k] != b[*k])
        .cloned()
        .collect()
}

pub(super) struct Solution {
    full: Value,
    receipt: String,
    layout_reused: bool,
}

impl State {
    fn verify_modules(&self) -> Res<()> {
        match self.index["engine"].as_str() {
            Some("module_assembly") => brief::modules::physical::verify(&self.design),
            Some("mixed_capture") => carrier::mixed::verify(&self.design),
            _ => Err("E_MODULE editable module declaration required".into()),
        }
    }
}

impl Branch {
    pub(super) fn recompile(
        &mut self,
        raw: &Value,
        preview: bool,
        guarded: bool,
        solution: Option<Solution>,
        rejected: &mut Rejection,
    ) -> Res<(Branch, Value)> {
        let step: Patch = parse(raw)?;
        self.check(&step.from)?;
        let parent = &self.current;
        require(
            (1..=16).contains(&step.changes.len())
                && parent.index["moves"]
                    .as_array()
                    .is_none_or(|v| v.iter().all(|x| x.get("shifts").is_none())),
            "1..16 changes, undo physical moves before rebuilding",
        )?;
        parent.verify_modules()?;
        let mut q = parent.index["execution"].clone();
        let rows = q["brief"]["instances"]
            .as_array_mut()
            .ok_or("E_MODULE declaration required")?;
        let mut fixture = parent.index["execution"]["brief"]["electrical"].clone();
        for change in step.changes {
            apply(rows, &mut fixture, change)?;
        }
        if !fixture.is_null() {
            q["brief"]["electrical"] = fixture;
        }
        require(q != parent.index["execution"], "no module changes")?;
        let req: Request = parse(&q)?;
        let (full, receipt, layout_reused) = if let Some(saved) = solution {
            // Re-resolve both sets of dependencies, including modules added by
            // this edit. No candidate is supplied by the client or by replay.
            let plan = plan_project(&req)?;
            require(
                saved.full["execution"] == q
                    && saved.full["engine"] == plan["engine"]
                    && saved.full["base_spec"] == plan["spec"]
                    && saved.full["policy_sha256"] == plan["policy_sha256"],
                "preview declaration changed",
            )?;
            (saved.full, Some(saved.receipt), saved.layout_reused)
        } else {
            let mut previous = parent
                .layout
                .as_ref()
                .filter(|_| preview || guarded)
                .map(|layout| carrier::mixed::Previous { layout, hit: false });
            let full = prepare_project(&req, None, previous.as_mut())?;
            (full, None, previous.is_some_and(|p| p.hit))
        };
        // Keep exact in-memory floating point values. Large reports can still
        // be previewed and confirmed via the ordinary recomputation path.
        let pending = (preview && full["ok"] == true && full.to_string().len() <= 8 * 1024 * 1024)
            .then(|| full.clone());
        let mut branch = Self::from_review(req, full, Some(rejected))?;
        require(
            branch.library_hash == self.library_hash,
            "footprints changed",
        )?;
        let next = &mut branch.current;
        self.lineage(next, &step.from, raw);
        next.index["scope"] = json!(
            "Module declaration recompiled with the project budget. Replay ordered changes from the original request. Independent review required."
        );
        let (a, b) = (&parent.design, &next.design);
        let before = &a["schematic"];
        let after = &b["schematic"];
        next.impact = Some(json!({"from":step.from,"recompiled":true,
            "bom":changed_keys(&before["bom"],&after["bom"]),
            "nets":changed_keys(&before["nets"],&after["nets"]),
            "routes_unchanged":a["routes"]==b["routes"],
            "artifacts":{"changed":changed_keys(&parent.index["entries"],&next.index["entries"])},
            "screen":{"before":parent.screen,"after":next.screen},
            "risks":{"holds":next.index["holds"],"evidence_gaps":next.index["evidence_gaps"]}}));
        if let Some(impact) = &mut next.impact {
            let (from, to) = (
                &parent.index["execution"]["brief"]["electrical"],
                &q["brief"]["electrical"],
            );
            if from != to {
                let delta = changed_keys(from, to)
                    .into_iter()
                    .map(|k| {
                        let edit = json!({"before":from[&k], "after":to[&k]});
                        (k, edit)
                    })
                    .collect::<serde_json::Map<_, _>>();
                impact["electrical"] = Value::Object(delta);
            }
            if let Some(new) = b["source"].get("transfer") {
                let summary = brief::modules::transfer::summary;
                let old = a["source"].get("transfer").map(summary);
                impact["transfer"] = json!({"before":old,"after":summary(new)});
            }
        }
        let mut result = next.report("candidate");
        result["recompiled"] = json!(true);
        if layout_reused {
            result["layout_reused"] = json!(true);
        }
        if let Some(receipt) = receipt {
            next.verify_modules()?;
            // from_review reprojects the editable sheets and renders CAM.
            // The receipt binds every file, including those outside the board key.
            require(
                result["receipt_sha256"] == receipt,
                "preview package changed",
            )?;
            result["preview_reused"] = json!(true);
        }
        if let Some(full) = pending {
            self.preview = Some(Preview {
                step: raw.to_string(),
                revision: parse(&result["revision"])?,
                prepared: Prepared::Modules(Solution {
                    full,
                    receipt: parse(&result["receipt_sha256"])?,
                    layout_reused,
                }),
            });
        }
        Ok((branch, result))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn confirmation_rechecks_dependencies_and_can_only_consume_one_preview() {
        let root = "output/composition-modules/screen";
        let input = |path: &str| {
            let bytes = std::fs::read(format!("{root}/{path}")).unwrap();
            serde_json::from_slice::<Value>(&bytes).unwrap()
        };
        let mut b = Branch::begin(&input("buffer/input.json")).unwrap();
        let step = input("buffer_filter/edit/session.json")["step"].clone();
        let original = b.current.index.clone();
        let preview = b.advance(&step, true, None, false).unwrap();
        let expected = preview["revision"].as_str().unwrap();
        assert_eq!(b.current.index, original);
        for field in ["base_spec", "receipt"] {
            let Prepared::Modules(proposal) = &mut b.preview.as_mut().unwrap().prepared else {
                panic!("missing module solution");
            };
            if field == "receipt" {
                proposal.receipt.clear();
            } else {
                proposal.full[field] = Value::Null;
            }
            let rejected = b.advance(&step, false, Some(expected), false).unwrap();
            assert_eq!(rejected["status"], "rejected");
            assert_eq!(b.current.index, original);
            assert!(b.preview.is_none() && b.undo.is_none());
            assert_eq!(
                b.advance(&step, true, None, false).unwrap()["revision"],
                expected
            );
        }
        let committed = b.advance(&step, false, Some(expected), false).unwrap();
        assert_eq!(committed["preview_reused"], true);
        assert_eq!(committed["receipt_sha256"], preview["receipt_sha256"]);
        assert!(b.preview.is_none());
        let mut live = Live(Some(b));
        let restored = live.request(&committed["next"]).unwrap();
        assert_eq!(restored["revision"], original["revision"]);
        let cold = live.request(&preview["next"]).unwrap();
        assert!(cold.get("preview_reused").is_none());
        assert_eq!(cold["receipt_sha256"], preview["receipt_sha256"]);
    }

    #[test]
    fn fixture_and_part_change_are_atomic() {
        let q: Value = serde_json::from_slice(include_bytes!(
            "../../../../output/composition-modules/transfer/cascade/input.json"
        ))
        .unwrap();
        let mut b = Branch::begin(&q).unwrap();
        let base = b.current.index.clone();
        let mut step = json!({"from":base["revision"],"changes":[{"op":"constrain","electrical":{"tolerance":"corners"}}]});
        let declined = b.advance(&step, true, None, false).unwrap();
        assert_eq!(declined["status"], "rejected");
        assert!(declined.to_string().contains("gain_db@10000Hz"));
        assert_eq!(b.current.index, base);
        assert!(b.preview.is_none() && b.undo.is_none());
        step["changes"]
            .as_array_mut()
            .unwrap()
            .push(json!({"op":"set","id":"R1","param":"mpn","value":"ERA6AEB472V"}));
        let preview = b.advance(&step, true, None, false).unwrap();
        assert_eq!(preview["status"], "candidate", "{preview}");
        let impact = &preview["impact"];
        assert_eq!(
            impact["electrical"],
            json!({"tolerance":{"before":null,"after":"corners"}})
        );
        assert_eq!(impact["transfer"]["after"]["corners"]["vertices"], 8);
        assert_eq!(impact["bom"], json!(["R1"]));
        assert_eq!(impact["nets"], json!([]));
        let revision = preview["revision"].as_str().unwrap();
        let applied = b.advance(&step, false, Some(revision), false).unwrap();
        assert_eq!(applied["preview_reused"], true);
        assert_eq!(
            b.current.index["execution"]["brief"]["electrical"]["tolerance"],
            "corners"
        );
        let mut live = Live(Some(b));
        let restored = live.request(&applied["next"]).unwrap();
        assert_eq!(restored["revision"], base["revision"]);
    }

    #[test]
    fn malformed_add_cannot_poison_later_bind_or_set() {
        for instance in [
            json!({"id":"x","bind":1}),
            json!({"id":"x","bind":{},"params":false}),
        ] {
            let mut rows = vec![];
            assert!(apply(&mut rows, &mut Value::Null, Change::Add { instance }).is_err());
            assert!(rows.is_empty());
        }
        assert!(parse::<Patch>(&json!({"from":"root","changes":[],"shifts":[]})).is_err());
    }
}
