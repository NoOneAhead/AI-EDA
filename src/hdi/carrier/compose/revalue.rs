//! A live replacement can change package labels and therefore the placement
//! search order. Run placement again. Skip routing only when each new board,
//! with the parent's labels restored, reproduces its exact compiled identity.
use super::*;

fn resistor(p: &Value) -> Option<String> {
    let part = crate::catalog::load(p["mpn"].as_str()?, false).ok()?;
    let pkg = &p["package"];
    let kind = pkg["kind"].as_str()?;
    if !part.package.starts_with('R')
        || !(kind == part.package || part.package.strip_prefix('R') == Some(kind))
        || part.pins.len() != 2
        || part
            .pins
            .iter()
            .any(|(_, role)| *role != crate::erc::Role::Passive)
        || pkg["sites"].as_array()?.len() != 2
        || pkg["sites"]
            .as_array()?
            .iter()
            .any(|pin| pin[2] != "passive")
        || !pkg["source"]["ref"].is_string()
    {
        return None;
    }
    Some(part.package.clone())
}

// Compare the entire plans, including tolerances, process and routing constraints.
// Ignore exactly three identity fields for catalogued, two-pad substitutions.
fn replacements(old: &Value, plan: &Value) -> Option<Vec<usize>> {
    let mut copy = plan.clone();
    let mut indices = vec![];
    for (i, new) in copy["board"]["parts"]
        .as_array_mut()?
        .iter_mut()
        .enumerate()
    {
        let before = old["board"]["parts"].get(i)?;
        if new["mpn"] != before["mpn"] {
            if resistor(new)? != resistor(before)? {
                return None;
            }
            indices.push(i);
            new["mpn"] = before["mpn"].clone();
            new["package"]["kind"] = before["package"]["kind"].clone();
            new["package"]["source"]["ref"] = before["package"]["source"]["ref"].clone();
        }
    }
    (!indices.is_empty() && &copy == old).then_some(indices)
}

fn rebind(field: &mut Value, old: &str, fresh: &str) -> Option<()> {
    if field.as_str()? != old {
        return None;
    }
    *field = json!(fresh);
    Some(())
}

fn trials(rows: &mut Value, old: &str, fresh: &str) -> Option<()> {
    for trial in rows.as_array_mut()? {
        rebind(trial.get_mut("board")?, old, fresh)?;
    }
    Some(())
}

pub(in crate::hdi::carrier) fn reuse_routes(
    old: &Value,
    solution: &Value,
    plan: &Value,
    links: Vec<Link>,
    lib: &Value,
) -> Option<Value> {
    let changes = replacements(old, plan)?;
    let d = source(plan).ok()?;
    if d.copper.len() != 4 {
        return None;
    }
    let zone = side(&d, &pair(&d).ok()?.0.id).ok()?;
    let job = Job {
        d,
        plan,
        zone,
        links,
        lib,
    };
    let old_deck = source(old).ok()?;
    let mut result = solution.clone();
    let rows = result["history"].as_array_mut()?;
    let mut consumed = 0;
    let mut hints = Guidance::default();
    // Decline alternate lattices, failed placements, duplicate boards and
    // connectivity recovery. These require the original cold search.
    for pass in 0..2 {
        let mut next = Guidance::default();
        let p = job.place(&hints, &mut next).ok()?;
        let b = Board::compile(parse(&p["board"]).ok()?, lib).ok()?;
        let mut parent = b.d.clone();
        for &i in &changes {
            let part = parent.parts.get_mut(i)?;
            let before = old_deck.parts.get(i)?;
            if before.id != part.id {
                return None;
            }
            part.mpn.clone_from(&before.mpn);
            part.package.clone_from(&before.package);
        }
        let key = Board::compile(parent, lib).ok()?.key;
        let mut attempt = 0;
        while let Some(row) = rows.get_mut(consumed) {
            if row["pass"] != pass {
                break;
            }
            if row["stage"] != "route"
                || row["alignment"] != p["alignment"]
                || row["attempt"] != attempt
                || attempt >= 12
            {
                return None;
            }
            rebind(row.get_mut("board")?, &key, &b.key)?;
            if let Some(repair) = row.get_mut("repair") {
                trials(repair.get_mut("trials")?, &key, &b.key)?;
            }
            let missed: Vec<String> = parse(&row["open"]).ok()?;
            next.spread |= job.spread(&b, &missed);
            consumed += 1;
            attempt += 1;
        }
        if attempt == 0 {
            return None;
        }
        if consumed == rows.len() {
            if rows.last()?["ok"] != true {
                return None;
            }
            rebind(result.get_mut("key")?, &key, &b.key)?;
            if let Some(rep) = result.get_mut("repairs") {
                trials(rep, &key, &b.key)?;
            }
            if let Some(field) = result.pointer_mut("/process_search/balance/board") {
                rebind(field, &key, &b.key)?;
            }
            result["board"] = json!(b.d);
            return Some(result);
        }
        hints = next;
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    fn input(name: &str) -> Value {
        let path = format!("output/composition-modules/rail-shunts/{name}/package/source.json");
        let source: Value = serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap();
        source["request"].clone()
    }

    #[test]
    fn swap_only_the_compatible_identities() {
        let mut plan = input("loaded");
        let prior = plan.clone();
        let parts = |p: &Value| {
            p["board"]["parts"]
                .as_array()
                .unwrap()
                .iter()
                .position(|v| v["id"] == "sense")
                .unwrap()
        };
        let index = parts(&plan);
        let other = input("plus");
        let change = &other["board"]["parts"][parts(&other)];
        plan["board"]["parts"][index]["mpn"] = change["mpn"].clone();
        plan["board"]["parts"][index]["package"] = change["package"].clone();
        assert_eq!(replacements(&prior, &plan), Some(vec![index]));
        assert_eq!(replacements(&plan, &prior), Some(vec![index]));
        assert!(replacements(&prior, &prior).is_none());
        for (field, value) in [
            ("bind/1", json!("other")),
            ("mpn", json!("not_in_stock")),
            ("package/height", json!(700)),
            ("package/tolerance", json!(49)),
            ("package/sites/0/2", json!("output")),
            ("package/lands/2/mask/1", json!(1540)),
            ("package/kind", json!("C0805")),
            ("package/source/ref", json!(null)),
        ] {
            let mut q = plan.clone();
            *q["board"]["parts"][index]
                .pointer_mut(&format!("/{field}"))
                .unwrap() = value;
            assert!(replacements(&prior, &q).is_none(), "{field}");
        }
        plan["board"]["grid"] = json!(110);
        assert!(replacements(&prior, &plan).is_none());
    }

    #[test]
    fn repair_provenance_cannot_cross_placements() {
        let mut history = json!([{"board":"one"},{"board":"two"}]);
        assert!(trials(&mut history, "one", "next").is_none());
        assert_eq!(history[1]["board"], "two");
    }
}
