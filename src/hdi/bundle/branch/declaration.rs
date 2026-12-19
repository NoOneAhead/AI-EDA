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

fn apply(rows: &mut Vec<Value>, change: Change) -> Res<()> {
    match change {
        Change::Set { id, param, value } => {
            let i = find(rows, &id)?;
            rows[i]["params"][param] = value;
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

impl Branch {
    pub(super) fn recompile(
        &self,
        raw: &Value,
        live: bool,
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
        match parent.index["engine"].as_str() {
            Some("module_assembly") => brief::modules::physical::verify(&parent.design)?,
            Some("mixed_capture") => carrier::mixed::verify(&parent.design)?,
            _ => return Err("E_MODULE editable module declaration required".into()),
        }
        let mut q = parent.index["execution"].clone();
        let rows = q["brief"]["instances"]
            .as_array_mut()
            .ok_or("E_MODULE declaration required")?;
        for change in step.changes {
            apply(rows, change)?;
        }
        require(q != parent.index["execution"], "no module changes")?;
        // Replay and unguarded edits always start cold. Never take geometry
        // from a client, a prior preview, or a different history branch.
        let mut previous = parent
            .layout
            .as_ref()
            .filter(|_| live)
            .map(|layout| carrier::mixed::Previous { layout, hit: false });
        let mut branch = Self::begin_with_layout(&q, previous.as_mut(), Some(rejected))?;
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
        let mut result = next.report("candidate");
        result["recompiled"] = json!(true);
        if previous.is_some_and(|p| p.hit) {
            result["layout_reused"] = json!(true);
        }
        Ok((branch, result))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn malformed_add_cannot_poison_later_bind_or_set() {
        for instance in [
            json!({"id":"x","bind":1}),
            json!({"id":"x","bind":{},"params":false}),
        ] {
            let mut rows = vec![];
            assert!(apply(&mut rows, Change::Add { instance }).is_err());
            assert!(rows.is_empty());
        }
        assert!(parse::<Patch>(&json!({"from":"root","changes":[],"shifts":[]})).is_err());
    }
}
