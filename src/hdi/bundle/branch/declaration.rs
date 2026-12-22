//! Apply an atomic declaration edit. The same project compiler checks the
//! resulting graph, before the live branch can observe any change.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Patch {
    from: String,
    changes: Vec<Change>,
    #[serde(default)]
    keep_placement: bool,
    #[serde(default)]
    release_placement: Vec<String>,
}

// A null field cannot silently clear a physical constraint or fixture.
fn supplied<'de, T: Deserialize<'de>, D: serde::Deserializer<'de>>(
    de: D,
) -> Result<Option<T>, D::Error> {
    T::deserialize(de).map(Some)
}

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
enum Change {
    Constrain {
        #[serde(default, deserialize_with = "supplied")]
        electrical: Option<std::collections::BTreeMap<String, Value>>,
        #[serde(default, deserialize_with = "supplied")]
        access: Option<std::collections::BTreeMap<String, Value>>,
        #[serde(default, deserialize_with = "supplied")]
        layout: Option<std::collections::BTreeMap<String, Value>>,
        #[serde(default, deserialize_with = "supplied")]
        layers: Option<usize>,
        #[serde(default, deserialize_with = "supplied")]
        copper_um: Option<brief::CopperSchedule>,
        #[serde(default, deserialize_with = "supplied")]
        laminate_entry: Option<u64>,
        #[serde(default, deserialize_with = "supplied")]
        size_mm: Option<[serde_json::Number; 2]>,
        #[serde(default, deserialize_with = "supplied")]
        sizing: Option<std::collections::BTreeMap<String, Value>>,
    },
    Set {
        id: String,
        param: String,
        value: Value,
    },
    Bind {
        id: String,
        #[serde(default, deserialize_with = "supplied")]
        port: Option<String>,
        #[serde(default, deserialize_with = "supplied")]
        net: Option<Value>,
        #[serde(default, deserialize_with = "supplied")]
        ports: Option<std::collections::BTreeMap<String, Value>>,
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

impl Patch {
    // Compact bindings spend the same budget as individually spelled moves.
    fn len(&self) -> usize {
        self.changes
            .iter()
            .map(|op| match op {
                Change::Bind { ports: Some(m), .. } => m.len().max(1),
                _ => 1,
            })
            .sum()
    }
}
type Bindings = std::collections::BTreeMap<(String, String), String>;

fn apply(brief: &mut Value, change: Change, touched: &mut Bindings) -> Res<()> {
    let rows = brief["instances"]
        .as_array_mut()
        .ok_or("E_MODULE declaration required")?;
    match change {
        Change::Constrain {
            electrical,
            access,
            layout,
            layers,
            copper_um,
            laminate_entry,
            size_mm,
            sizing,
        } => {
            require(
                electrical.is_some()
                    || access.is_some()
                    || layout.is_some()
                    || layers.is_some()
                    || sizing.is_some()
                    || size_mm.is_some()
                    || copper_um.is_some()
                    || laminate_entry.is_some(),
                "empty module constraints",
            )?;
            for (key, changes) in [
                ("electrical", electrical),
                ("access", access),
                ("layout", layout),
            ] {
                if let Some(fields) = changes {
                    if fields.is_empty() {
                        return Err(format!("empty {key} update"));
                    }
                    // A port map replaces the complete fixture termination set.
                    // Keep source and rail constraints when crossing between
                    // the one-port shorthand and the map spelling.
                    if key == "electrical"
                        && let Some(previous) = brief[key].as_object_mut()
                    {
                        if fields.contains_key("outputs") {
                            for name in ["output", "load_ohm", "dc_v", "ac"] {
                                previous.remove(name);
                            }
                        } else if fields.contains_key("output") {
                            previous.remove("outputs");
                        }
                    }
                    for (k, v) in fields {
                        require(key != "layout" || !v.is_null(), "null layout change")?;
                        brief[key][k] = v;
                    }
                }
            }
            if let Some(n) = layers {
                brief["layers"] = json!(n);
            }
            if let Some(foil) = copper_um {
                brief["copper_um"] = json!(foil);
            }
            if let Some(entry) = laminate_entry {
                brief["laminate_entry"] = json!(entry);
            }
            require(
                sizing.is_none() || size_mm.is_none(),
                "E_SIZING conflicting outline change",
            )?;
            if let Some(options) = sizing {
                brief.as_object_mut().unwrap().remove("size_mm");
                brief["sizing"] = json!(options);
            }
            if let Some(size) = size_mm {
                brief.as_object_mut().unwrap().remove("sizing");
                brief["size_mm"] = json!(size);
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
        Change::Bind {
            id,
            port,
            net,
            ports,
        } => {
            let i = find(rows, &id)?;
            let item = &mut rows[i];
            let assignments = match (port, net, ports) {
                (Some(port), Some(net), None) => std::collections::BTreeMap::from([(port, net)]),
                (None, None, Some(m)) if !m.is_empty() => m,
                _ => {
                    return Err(format!(
                        "E_MODULE {id}.bind supply either port with net or a nonempty ports map"
                    ));
                }
            };
            for (port, net) in assignments {
                let key = if item.get("mpn").is_some() {
                    let stored = brief::modules::binding_key(item, &port)?;
                    if let Some(first) = touched.insert((id.clone(), stored.clone()), port.clone())
                        && first != port
                    {
                        return Err(format!(
                            "E_MODULE {id}.{port} same pad already addressed as {first} in this change"
                        ));
                    }
                    stored
                } else {
                    port
                };
                item["bind"][key] = net;
            }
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
            touched.retain(|(item, _), _| item != &id);
        }
    }
    Ok(())
}

fn routed_nets(design: &Value) -> Res<Map<String, &Value>> {
    let rows = design["routes"]
        .as_array()
        .ok_or("E_MODULE missing routes")?;
    let mut nets = Map::new();
    for row in rows {
        require(
            nets.insert(parse(&row["net"])?, row).is_none(),
            "duplicate net in routing report",
        )?;
    }
    Ok(nets)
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

// Legal pin allocations may change even when the bill of materials is
// identical. Compare the solved role bindings, not the requested ports.
fn port_changes(a: &Value, b: &Value) -> Option<Value> {
    let mut delta = json!({});
    for field in ["unit", "config", "hz"] {
        if a[field] != b[field] {
            delta[field] = json!({"before":a[field],"after":b[field]});
        }
    }
    for role in changed_keys(&a["roles"], &b["roles"]) {
        delta["roles"][&role] = json!({"before":a["roles"][&role],"after":b["roles"][&role]});
    }
    (delta != json!({})).then_some(delta)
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
            (1..=16).contains(&step.len())
                && parent.index["moves"]
                    .as_array()
                    .is_none_or(|v| v.iter().all(|x| x.get("shifts").is_none())),
            "1..16 changes, undo physical moves before rebuilding",
        )?;
        let released: Set<_> = step.release_placement.iter().cloned().collect();
        require(
            raw.get("release_placement").is_none()
                || (step.keep_placement
                    && (1..=32).contains(&released.len())
                    && released.len() == step.release_placement.len()
                    && released
                        .iter()
                        .all(|id| parent.design["schematic"]["bom"].get(id).is_some())),
            "release_placement needs keep_placement, 1..32 unique parent refs",
        )?;
        parent.verify_modules()?;
        let mut q = parent.index["execution"].clone();
        let mut touched = Bindings::default();
        for change in step.changes {
            apply(&mut q["brief"], change, &mut touched)?;
        }
        require(q != parent.index["execution"], "no module changes")?;
        let req: Request = parse(&q)?;
        let (full, receipt, layout_reused) = if let Some(saved) = solution {
            // Re-resolve both sets of dependencies, including modules added by
            // this edit. No candidate is supplied by the client or by replay.
            let plan = if let Some(h) = saved.full.get("sizing") {
                let i: usize = parse(&h["selected"])?;
                let size = parse(&h["trials"][i]["size_um"])?;
                let current = brief::sizing::plan(&req.brief, req.common.as_ref())?;
                require(current.matches(h), "E_SIZING preview candidates changed")?;
                plan_project(&req.at_size(size))?
            } else {
                plan_project(&req)?
            };
            require(
                saved.full["execution"] == q
                    && saved.full["engine"] == plan["engine"]
                    && saved.full["base_spec"] == plan["spec"]
                    && saved.full["policy_sha256"] == plan["policy_sha256"],
                "preview declaration changed",
            )?;
            (saved.full, Some(saved.receipt), saved.layout_reused)
        } else {
            let original: Option<Value> =
                if !released.is_empty() && parent.index["engine"] == "module_assembly" {
                    let source = parent
                        .files
                        .get("source.json")
                        .ok_or("E_PACKAGE missing module source")?;
                    require(
                        parent.index["entries"]["source.json"] == hash(source),
                        "parent module source digest",
                    )?;
                    Some(
                        serde_json::from_str(source)
                            .map_err(|_| "E_PACKAGE malformed module source")?,
                    )
                } else {
                    None
                };
            let mut previous = if step.keep_placement {
                Some(carrier::mixed::Previous::retain(arrange::Retention {
                    parent: &parent.design,
                    before_probes: original.as_ref(),
                    released: &released,
                }))
            } else {
                parent
                    .layout
                    .as_ref()
                    .filter(|_| preview || guarded)
                    .map(carrier::mixed::Previous::reuse)
            };
            let full = prepare_project(&req, None, previous.as_mut())?;
            let hit =
                previous.is_some_and(|p| p.hit) && full["design"].get("access_recovery").is_none();
            (full, None, hit)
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
        let retained = if step.keep_placement {
            require(
                next.index["engine"] == parent.index["engine"],
                "keep_placement cannot switch engines",
            )?;
            // A parent-constrained layout is not a canonical cold layout for a later edit.
            next.layout = None;
            Some(arrange::check_retained(
                &a["board"]["parts"],
                &b["board"]["parts"],
                &released,
            )?)
        } else {
            None
        };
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
            if let Some(count) = retained {
                impact["retained_parts"] = json!(count);
                if !released.is_empty() {
                    impact["released_parts"] = json!(released);
                }
                if a["source"]["material"] != b["source"]["material"] {
                    impact["signal_reuse"] = json!("disabled_material_changed");
                } else if a["board"]["size"] != b["board"]["size"] {
                    impact["signal_reuse"] = json!("disabled_outline_changed");
                } else if a["board"]["copper"].as_array().is_none_or(|v| v.len() != 2) {
                    impact["signal_reuse"] = json!("placement_only");
                }
                let (old, new) = (routed_nets(a)?, routed_nets(b)?);
                let net_names: Set<_> = old.keys().chain(new.keys()).collect();
                let changed: Vec<_> = net_names
                    .into_iter()
                    .filter(|n| old.get(*n) != new.get(*n))
                    .collect();
                let unrelated: Vec<_> = changed
                    .iter()
                    .filter(|n| before["nets"][n.as_str()] == after["nets"][n.as_str()])
                    .collect();
                impact["rerouted"] = json!(changed);
                impact["same_terminals_rerouted"] = json!(unrelated);
            }
            if let Some(delta) = port_changes(&a["port"], &b["port"]) {
                impact["port"] = delta;
            }
            if a["board"]["size"] != b["board"]["size"]
                && (parent.index.get("sizing_index").is_some()
                    || next.index.get("sizing_index").is_some())
            {
                impact["board"]["resolved_um"] =
                    json!({"before":a["board"]["size"],"after":b["board"]["size"]});
            }
            for field in ["size_mm", "sizing", "layers", "copper_um", "laminate_entry"] {
                let before = &parent.index["execution"]["brief"][field];
                let after = &q["brief"][field];
                if before != after {
                    impact["board"][field] = json!({"before":before,"after":after});
                }
            }
            for field in ["electrical", "access", "layout"] {
                let (from, to) = (
                    &parent.index["execution"]["brief"][field],
                    &q["brief"][field],
                );
                if from != to {
                    let delta = changed_keys(from, to)
                        .into_iter()
                        .map(|k| {
                            let edit = json!({"before":from[&k], "after":to[&k]});
                            (k, edit)
                        })
                        .collect::<serde_json::Map<_, _>>();
                    impact[field] = Value::Object(delta);
                }
            }
            let from = parent.index["power"].get("rail_screen");
            let to = next.index["power"].get("rail_screen");
            if from.is_some() || to.is_some() {
                impact["rail_screen"] = json!({"before":from,"after":to});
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
    fn package_provenance_and_mask_are_rebuilt_before_reusing_copper() {
        let mut q: Value =
            serde_json::from_str(include_str!("../../../../examples/composition/ladder.json"))
                .unwrap();
        let rows = q["brief"]["instances"].as_array_mut().unwrap();
        rows.iter_mut().find(|x| x["id"] == "R1").unwrap()["mpn"] = json!("CRCW08054K70FKEA");
        let mut b = Branch::begin(&q).unwrap();
        let copper = b.current.design["routes"].clone();
        fn part(d: &Value) -> &Value {
            d["board"]["parts"]
                .as_array()
                .unwrap()
                .iter()
                .find(|p| p["id"] == "R1")
                .unwrap()
        }
        let old = part(&b.current.design).clone();
        for next in ["CRCW08053K30FKEA", "CRCW08053K40FKEA"] {
            let req = json!({"from":b.current.index["revision"],"keep_placement":true,"release_placement":["R1"],
                "changes":[{"op":"set","id":"R1","param":"mpn","value":next}]});
            let committed = b.advance(&req, false, None, false).unwrap();
            assert_eq!(committed["status"], "updated", "{committed}");
            let fresh = part(&b.current.design);
            assert_eq!(b.current.design["routes"], copper);
            assert_eq!(fresh["at"], old["at"]);
            assert_eq!(fresh["mpn"], next);
            assert_ne!(
                fresh["package"]["lands"]["1"]["mask"],
                old["package"]["lands"]["1"]["mask"]
            );
            let source: Value = serde_json::from_str(&b.current.files["source.json"]).unwrap();
            assert_eq!(source["cleanup"]["copper_rechecked"], true);
        }
        let proof = &part(&b.current.design)["package"]["source"]["component"];
        assert!(proof["index_sha256"].is_string());
        assert_eq!(proof["layout"], "conditional");
    }

    #[test]
    fn exception_is_explicit_verified_and_bound_to_the_preview() {
        let q: Value =
            serde_json::from_str(include_str!("../../../../examples/composition/ladder.json"))
                .unwrap();
        let mut branch = Branch::begin(&q).unwrap();
        let initial = branch.current.index.clone();
        let old = branch.current.design["board"]["parts"].clone();
        let mut req = json!({"from":initial["revision"],"keep_placement":true,"release_placement":["R1"],
            "changes":[{"op":"set","id":"R1","param":"mpn","value":"CRCW08051K00FKEA"}]});
        for list in [
            json!([]),
            json!(["R1", "R1"]),
            json!(["R1", "absent"]),
            json!(["C1"]),
            json!(["R1", "C1", "R2", "R3", "io_J"]),
        ] {
            let mut bad = req.clone();
            bad["release_placement"] = list;
            let result = branch.advance(&bad, true, None, false).unwrap();
            assert_ne!(result["ok"], true, "{result}");
            assert_eq!(branch.current.index, initial);
        }
        req["keep_placement"] = json!(false);
        assert_ne!(branch.advance(&req, true, None, false).unwrap()["ok"], true);
        req["keep_placement"] = json!(true);
        let candidate = branch.advance(&req, true, None, false).unwrap();
        assert_eq!(candidate["status"], "candidate", "{candidate}");
        assert_eq!(candidate["impact"]["released_parts"], json!(["R1"]));
        assert_eq!(
            candidate["impact"]["rerouted"],
            json!([]),
            "{}",
            candidate["impact"]
        );
        assert!(candidate["impact"]["nets"].as_array().unwrap().is_empty());
        assert_eq!(
            candidate["impact"]["retained_parts"],
            old.as_array().unwrap().len() - 1
        );
        assert_eq!(branch.current.index, initial);
        let updated = branch
            .advance(&req, false, candidate["revision"].as_str(), false)
            .unwrap();
        assert_eq!(updated["committed"], true);
        assert_eq!(updated["preview_reused"], true);
        assert_eq!(
            branch.current.index["moves"][0]["release_placement"],
            json!(["R1"])
        );
        assert_eq!(
            branch.current.design["schematic"]["bom"]["R1"],
            "CRCW08051K00FKEA"
        );
    }

    #[test]
    fn keep_placement_uses_verified_parent_poses_and_never_seeds_a_free_edit() {
        let q: Value =
            serde_json::from_str(include_str!("../../../../examples/composition/ladder.json"))
                .unwrap();
        let mut b = Branch::begin(&q).unwrap();
        let initial = b.current.index.clone();
        let old = b.current.design["board"]["parts"].clone();
        let mut request = json!({"from":initial["revision"],"keep_placement":true,"changes":[
            {"op":"set","id":"R1","param":"mpn","value":"CRCW08051K00FKEA"}]});
        let bad = b.advance(&request, true, None, false).unwrap();
        assert_eq!(bad["status"], "rejected", "{bad}");
        assert!(
            bad["rejection"]
                .as_str()
                .unwrap()
                .contains("keep_placement"),
            "{bad}"
        );
        assert_eq!(b.current.index, initial);
        request["changes"] = json!([{"op":"add","instance":{"id":"C2",
            "mpn":"C0805C103F5GACTU","bind":{"1":"OUT","2":"GND"}}}]);
        let probe = b.advance(&request, true, None, false).unwrap();
        assert_eq!(probe["status"], "candidate", "{probe}");
        assert_eq!(
            probe["impact"]["retained_parts"],
            old.as_array().unwrap().len()
        );
        assert_eq!(b.current.index, initial);
        let applied = b
            .advance(&request, false, probe["revision"].as_str(), false)
            .unwrap();
        assert_eq!(applied["committed"], true, "{applied}");
        assert_eq!(applied["preview_reused"], true);
        assert!(b.current.layout.is_none());
        let board = &b.current.design["board"];
        assert_eq!(board["rules"]["fixed"], json!([]));
        assert_eq!(
            board["parts"].as_array().unwrap().len(),
            old.as_array().unwrap().len() + 1
        );
        for part in old.as_array().unwrap() {
            assert!(board["parts"].as_array().unwrap().contains(part));
        }
        let mut fresh = Branch::begin(&q).unwrap();
        fresh.advance(&request, false, None, false).unwrap();
        assert_eq!(fresh.current.index, b.current.index);
        // Retaining the pose is a property of one step, not of the next request.
        let drop =
            json!({"from":b.current.index["revision"],"changes":[{"op":"remove","id":"C2"}]});
        let free = b.advance(&drop, true, None, false).unwrap();
        assert_eq!(free["status"], "candidate", "{free}");
        assert!(free.get("layout_reused").is_none());
        assert_eq!(free["board"], initial["board"]);
    }

    #[test]
    fn edits_show_controller_reassignment_and_deleted_roles() {
        let a = json!({"unit":"P","hz":100,"roles":{"CLK":{"pin":"A"},"RX":{"pin":"B"}}});
        let b = json!({"unit":"Q","hz":100,"roles":{"CLK":{"pin":"C"},"TX":{"pin":"B"}}});
        assert_eq!(port_changes(&a, &a), None);
        assert_eq!(port_changes(&Value::Null, &Value::Null), None);
        let delta = port_changes(&a, &b).unwrap();
        assert!(delta.get("hz").is_none());
        assert_eq!(delta["unit"], json!({"before":"P","after":"Q"}));
        assert_eq!(delta["roles"]["CLK"]["after"], b["roles"]["CLK"]);
        assert_eq!(
            delta["roles"]["RX"],
            json!({"before":{"pin":"B"},"after":null})
        );
        assert_eq!(
            delta["roles"]["TX"],
            json!({"before":null,"after":{"pin":"B"}})
        );
    }

    #[test]
    fn fixture_edit_reuses_only_unprobed_routes_and_rebinds_mandatory_signals() {
        let mut q: Value =
            serde_json::from_str(include_str!("../../../../examples/composition/ladder.json"))
                .unwrap();
        q["brief"]["instances"]
            .as_array_mut()
            .unwrap()
            .push(json!({"id":"scope","module":"probe","requires":"=1.0.0","bind":{"P":"OUT"}}));
        let mut b = Branch::begin(&q).unwrap();
        let initial = b.current.index.clone();
        let mut step = json!({"from":initial["revision"],"changes":[{"op":"constrain","access":{"nets":["missing"]}}]});
        let bad = b.advance(&step, true, None, false).unwrap();
        assert_eq!(bad["diagnostic"]["code"], "E_MODULE_ACCESS");
        assert_eq!(b.current.index, initial);
        step["changes"][0]["access"] = json!({"face":"bottom","nets":["MID","IN"]});
        let preview = b.advance(&step, true, None, false).unwrap();
        assert_eq!(preview["layout_reused"], true, "{preview}");
        assert_eq!(preview["access"]["contacts"], 4);
        assert_eq!(
            preview["impact"]["access"]["face"],
            json!({"before":null,"after":"bottom"})
        );
        let applied = b
            .advance(&step, false, preview["revision"].as_str(), false)
            .unwrap();
        assert_eq!(applied["preview_reused"], true);
        let d = &b.current.design;
        assert_eq!(d["required_access"], json!(["IN", "MID", "OUT"]));
        assert!(
            d["contacts"]
                .as_array()
                .unwrap()
                .iter()
                .all(|v| v["layer"] == 2)
        );
        for alternate in [
            Value::Null,
            json!({"face":"both"}),
            json!({"face":"top","drill_pressure":{"xy_each_um":50,"tool_plus_um":75}}),
        ] {
            let r = fabrication::run(
                &json!({"op":"fabrication_review","design":d,"fixture":alternate}),
                None,
            );
            assert!(r.is_err());
        }
        for key in ["fixture", "required_access"] {
            let mut altered = d.clone();
            altered.as_object_mut().unwrap().remove(key);
            assert!(brief::modules::physical::verify(&altered).is_err());
        }
        let restored = Live(Some(b)).request(&applied["next"]).unwrap();
        assert_eq!(restored["revision"], initial["revision"]);
        let mut cold = Branch::begin(&q).unwrap();
        let actual = cold.advance(&step, false, None, false).unwrap();
        assert!(actual.get("layout_reused").is_none());
        assert_eq!(actual["receipt_sha256"], preview["receipt_sha256"]);
    }

    #[test]
    fn confirmation_rechecks_dependencies_and_can_only_consume_one_preview() {
        let root = "output/composition-modules/screen";
        let input = |path: &str| {
            let bytes = std::fs::read(format!("{root}/{path}")).unwrap();
            serde_json::from_slice::<Value>(&bytes).unwrap()
        };
        let mut b = Branch::begin(&input("buffer/input.json")).unwrap();
        let mut step = input("buffer_filter/edit/session.json")["step"].clone();
        let original = b.current.index.clone();
        // The archived parent predates the through-via mask windows.
        assert_ne!(step["from"], original["revision"]);
        assert!(b.advance(&step, true, None, false).is_err());
        assert!(b.preview.is_none() && b.undo.is_none());
        step["from"] = original["revision"].clone();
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
    fn board_and_load_changes_are_atomic() {
        let q: Value = serde_json::from_str(include_str!(
            "../../../../examples/composition/regulated.json"
        ))
        .unwrap();
        let mut branch = Branch::begin(&q).unwrap();
        let parent = branch.current.index.clone();
        let mut step = json!({"from":parent["revision"],"changes":[{"op":"constrain","layers":3,"size_mm":[38,52],"electrical":{"rail_load_ma":{"REF":6,"V33":80}}}]});
        let reject = branch.advance(&step, true, None, false).unwrap();
        assert_eq!(reject["status"], "rejected");
        assert!(reject.to_string().contains("E_MODULE_BOARD"));
        assert_eq!(branch.current.index, parent);
        step["changes"][0]["layers"] = json!(4);
        step["changes"][0]["size_mm"] = json!([12, 12]);
        let failed = branch.advance(&step, true, None, false).unwrap();
        assert_eq!(failed["diagnostic"]["code"], "E_AUTO");
        let proof = &failed["diagnostic"]["placement"];
        assert_eq!(proof["attempts"], 0);
        assert_eq!(proof["tried"], 0);
        assert_eq!(proof["capacity"]["required_um2"], 132670000);
        assert_eq!(proof["capacity"]["available_um2"], 129960000);
        assert_eq!(branch.current.index, parent);
        // This outline has sufficient area but still exhausts placement.
        step["changes"][0]["size_mm"] = json!([12, 13]);
        let failed = branch.advance(&step, true, None, false).unwrap();
        assert_eq!(failed["diagnostic"]["code"], "E_AUTO");
        assert!(failed["diagnostic"]["placement"]["tried"].as_u64().unwrap() > 0);
        assert_eq!(failed["diagnostic"]["placement"]["attempts"], 3);
        assert_eq!(branch.current.index, parent);
        step["changes"][0]["size_mm"] = json!([38, 52]);
        let preview = branch.advance(&step, true, None, false).unwrap();
        let impact = &preview["impact"];
        assert_eq!(impact["board"]["layers"], json!({"before":2,"after":4}));
        assert_eq!(
            impact["board"]["size_mm"],
            json!({"before":[52,38],"after":[38,52]})
        );
        assert_eq!(impact["bom"], json!([]));
        assert_eq!(impact["nets"], json!([]));
        assert_eq!(impact["routes_unchanged"], false);
        assert_eq!(
            impact["transfer"]["after"]["rails"]["REF"]["external_ma"],
            6.
        );
        let receipt = branch
            .advance(&step, false, preview["revision"].as_str(), false)
            .unwrap();
        assert_eq!(receipt["preview_reused"], true);
        assert_eq!(
            branch.current.design["board"]["copper"]
                .as_array()
                .unwrap()
                .len(),
            4
        );
        let mut live = Live(Some(branch));
        let returned = live.request(&receipt["next"]).unwrap();
        assert_eq!(returned["revision"], parent["revision"]);
    }

    #[test]
    fn malformed_constraint_fields_cannot_erase_a_requirement() {
        for value in [
            json!({"op":"constrain","layers":null,"size_mm":[52,38]}),
            json!({"op":"constrain","layers":-1}),
            json!({"op":"constrain","copper_um":null}),
            json!({"op":"constrain","copper_um":[35,70]}),
            json!({"op":"constrain","laminate_entry":null}),
            json!({"op":"constrain","size_mm":[12]}),
            json!({"op":"constrain","size_mm":["12",45]}),
            json!({"op":"constrain","layers":2,"electrical":null}),
            json!({"op":"constrain","sizing":null}),
            json!({"op":"constrain","sizing":[],"layers":2}),
            json!({"op":"constrain","layout":null}),
            json!({"op":"constrain","access":null}),
            json!({"op":"constrain","budget":100}),
        ] {
            assert!(parse::<Change>(&value).is_err(), "{value}");
        }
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
    fn catalog_pad_edit_resolves_both_spellings_without_renaming_or_alias_writes() {
        let mut brief =
            json!({"instances":[{"id":"C","mpn":"C0805C103F5GACTU","bind":{"1":"A","B":"B"}}]});
        let change = |port: &str| Change::Bind {
            id: "C".into(),
            port: Some(port.into()),
            net: Some(json!("X")),
            ports: None,
        };
        let mut used = Bindings::default();
        apply(&mut brief, change("A"), &mut used).unwrap();
        apply(&mut brief, change("2"), &mut used).unwrap();
        assert_eq!(brief["instances"][0]["bind"], json!({"1":"X","B":"X"}));
        for port in ["B", "1", "01", "0", "-1", "3", "a"] {
            assert!(
                apply(&mut brief, change(port), &mut used).is_err(),
                "{port}"
            );
        }
        let item = &mut brief["instances"][0];
        item["bind"]["A"] = json!("Z");
        assert!(brief::modules::binding_key(item, "1").is_err());
    }

    #[test]
    fn packed_ports_count_every_assignment_and_reject_ambiguous_fields() {
        let mut brief = json!({"instances":[{"id":"io","module":"header","bind":{"P":"IN","Q":"OUT","GND":"GND"}}]});
        for bad in [
            json!({"ports":{}}),
            json!({"ports":{"P":"V"},"net":"V","port":"P"}),
            json!({"port":"P"}),
            json!({"net":"X"}),
        ] {
            let mut v = bad;
            v["id"] = json!("io");
            v["op"] = json!("bind");
            let change = parse::<Change>(&v).unwrap();
            assert!(apply(&mut brief, change, &mut Bindings::default()).is_err());
        }
        let batch = |n| {
            (0..n)
                .map(|i| (format!("X{i}"), json!("net")))
                .collect::<std::collections::BTreeMap<_, _>>()
        };
        for n in [1, 15, 16] {
            let patch:Patch=parse(&json!({"from":"parent","changes":[{"op":"bind","id":"io","ports":batch(n)},{"op":"remove","id":"node"}]})).unwrap();
            assert_eq!(patch.len(), n + 1);
        }
    }
    #[test]
    fn malformed_add_cannot_poison_later_bind_or_set() {
        for instance in [
            json!({"id":"x","bind":1}),
            json!({"id":"x","bind":{},"params":false}),
        ] {
            let mut brief = json!({"instances":[]});
            assert!(
                apply(
                    &mut brief,
                    Change::Add { instance },
                    &mut Bindings::default()
                )
                .is_err()
            );
            assert_eq!(brief["instances"], json!([]));
        }
        assert!(parse::<Patch>(&json!({"from":"root","changes":[],"shifts":[]})).is_err());
    }
}
